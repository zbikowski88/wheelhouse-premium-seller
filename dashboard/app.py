"""Flask dashboard for Wheelhouse Premium Seller."""

import json
import os
import sys
import logging
from datetime import date, datetime
from pathlib import Path
from zoneinfo import ZoneInfo

from flask import Flask, render_template, jsonify

# Add project root to path so we can import the bot modules
PROJECT_ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(PROJECT_ROOT.parent))

from wheelhouse_premium_seller import config
from wheelhouse_premium_seller.trade_logger import load_trade_log
from wheelhouse_premium_seller.utils import parse_osi_symbol, is_market_hours, is_market_holiday
from wheelhouse_premium_seller.backtester import BACKTEST_FILE
from wheelhouse_premium_seller.iv_tracker import get_iv_rank, has_sufficient_history

ET = ZoneInfo("America/New_York")

app = Flask(__name__)
app.config["SEND_FILE_MAX_AGE_DEFAULT"] = 0

logger = logging.getLogger(__name__)


def _resolve_path(filepath: str) -> str:
    """Resolve a config file path relative to the project root."""
    p = Path(filepath)
    if p.is_absolute():
        return filepath
    return str(PROJECT_ROOT / filepath)


def _load_json(filepath: str) -> dict | list:
    path = Path(_resolve_path(filepath))
    if not path.exists():
        return [] if filepath.endswith(".json") else {}
    try:
        with open(path) as f:
            return json.load(f)
    except (json.JSONDecodeError, IOError):
        return [] if filepath.endswith(".json") else {}


def _load_paper_portfolio() -> dict:
    data = _load_json(config.PAPER_PORTFOLIO_FILE)
    if not data:
        return {
            "cash_balance": 5000.0,
            "positions": [],
            "total_premium_collected": 0.0,
            "total_assignments": 0,
            "last_updated": None,
        }
    return data


def _load_log_tail(n: int = 100) -> list[str]:
    """Load last N lines from the log file."""
    path = Path(_resolve_path(config.LOG_FILE))
    if not path.exists():
        return []
    try:
        with open(path) as f:
            lines = f.readlines()
        return [line.rstrip() for line in lines[-n:]]
    except IOError:
        return []


def _compute_metrics(trades: list[dict], portfolio: dict) -> dict:
    """Compute dashboard metrics from trade history and portfolio state."""
    now = datetime.now(ET)
    today = date.today()

    # Trade stats
    total_trades = len(trades)
    filled = [t for t in trades if t.get("status") in ("FILLED", "PENDING")]
    total_premium = sum(t.get("premium_received", 0) for t in filled)
    avg_premium_return = 0.0
    if filled:
        returns = [t.get("premium_return_pct", 0) for t in filled]
        avg_premium_return = sum(returns) / len(returns)

    put_trades = [t for t in filled if t.get("action") == "SELL_PUT"]
    call_trades = [t for t in filled if t.get("action") == "SELL_CALL"]

    # Win rate: trades that are filled and expired (expiration < today)
    expired_trades = [t for t in filled if t.get("expiration") and t["expiration"] < today.isoformat()]
    assignments = portfolio.get("total_assignments", 0)
    wins = len(expired_trades) - assignments
    win_rate = (wins / len(expired_trades) * 100) if expired_trades else 0.0

    # Portfolio state
    positions = portfolio.get("positions", [])
    equity_positions = [p for p in positions if p.get("position_type") == "EQUITY"]
    option_positions = [p for p in positions if p.get("position_type") == "OPTION"]

    cash = portfolio.get("cash_balance", 5000.0)

    # Collateral locked
    collateral = 0.0
    for p in option_positions:
        if p.get("option_type") == "PUT" and p.get("strike"):
            collateral += p["strike"] * 100

    buying_power = cash - collateral

    # Starting balance
    starting_balance = config.STARTING_BALANCE
    equity_value = sum(p.get("quantity", 0) * (p.get("entry_price") or 0)
                       for p in equity_positions)
    portfolio_value = cash + equity_value
    total_return = portfolio_value - starting_balance
    total_return_pct = (total_return / starting_balance) * 100 if starting_balance else 0

    # Drawdown status
    drawdown_pct = max(0, (starting_balance - portfolio_value) / starting_balance * 100)
    drawdown_paused = drawdown_pct >= config.DRAWDOWN_PAUSE_PCT * 100

    # Active positions detail
    active_options = []
    portfolio_theta = 0.0
    portfolio_delta = 0.0
    for p in option_positions:
        osi = p.get("osi_symbol", "")
        exp_str = p.get("expiration", "")
        exp_date = None
        dte = None
        if exp_str:
            try:
                exp_date = date.fromisoformat(str(exp_str))
                dte = (exp_date - today).days
            except ValueError:
                pass

        active_options.append({
            "symbol": p.get("symbol", ""),
            "osi_symbol": osi,
            "option_type": p.get("option_type", ""),
            "strike": p.get("strike", 0),
            "expiration": exp_str,
            "dte": dte,
            "premium_received": p.get("premium_received", 0),
            "quantity": p.get("quantity", 0),
            "current_value": None,  # populated by live P&L endpoint
            "pnl": None,
        })

    active_equity = []
    for p in equity_positions:
        active_equity.append({
            "symbol": p.get("symbol", ""),
            "shares": int(p.get("quantity", 0)),
            "entry_price": p.get("entry_price", 0),
            "cost_basis": (p.get("entry_price") or 0) * int(p.get("quantity", 0)),
            "current_price": None,  # populated by live P&L endpoint
            "pnl": None,
        })

    # Upcoming expirations (within 7 days)
    expiring_soon = [o for o in active_options if o["dte"] is not None and 0 <= o["dte"] <= 7]

    # Recent trades (last 20)
    recent_trades = sorted(trades, key=lambda t: t.get("timestamp", ""), reverse=True)[:20]

    # Premium by month
    monthly_premium = {}
    for t in filled:
        ts = t.get("timestamp", "")
        if ts:
            try:
                month_key = ts[:7]  # YYYY-MM
                monthly_premium[month_key] = monthly_premium.get(month_key, 0) + t.get("premium_received", 0)
            except (IndexError, TypeError):
                pass

    # Premium over time (cumulative)
    cumulative = []
    running = 0.0
    for t in sorted(filled, key=lambda x: x.get("timestamp", "")):
        running += t.get("premium_received", 0)
        cumulative.append({
            "date": t.get("timestamp", "")[:10],
            "total": round(running, 2),
        })

    # IV Rank data for watchlist
    iv_ranks = {}
    for sym in config.WATCHLIST:
        rank = get_iv_rank(sym)
        iv_ranks[sym] = rank  # None if insufficient data

    # Sector exposure
    sector_exposure = {}
    for o in active_options:
        sym = o["symbol"]
        sector = config.SECTOR_MAP.get(sym, "Other")
        sector_exposure[sector] = sector_exposure.get(sector, 0) + 1

    return {
        "mode": "PAPER" if config.PAPER_TRADING else "LIVE",
        "market_open": is_market_hours(),
        "last_updated": portfolio.get("last_updated"),
        "now": now.strftime("%Y-%m-%d %H:%M:%S ET"),
        # Portfolio overview
        "cash_balance": round(cash, 2),
        "buying_power": round(buying_power, 2),
        "collateral_locked": round(collateral, 2),
        "portfolio_value": round(portfolio_value, 2),
        "total_return": round(total_return, 2),
        "total_return_pct": round(total_return_pct, 2),
        "equity_value": round(equity_value, 2),
        # Risk
        "drawdown_pct": round(drawdown_pct, 1),
        "drawdown_paused": drawdown_paused,
        "sector_exposure": sector_exposure,
        # Trade stats
        "total_trades": total_trades,
        "total_premium": round(total_premium, 2),
        "avg_premium_return": round(avg_premium_return * 100, 2),
        "put_count": len(put_trades),
        "call_count": len(call_trades),
        "win_rate": round(win_rate, 1),
        "total_assignments": assignments,
        # Positions
        "active_options": active_options,
        "active_equity": active_equity,
        "expiring_soon": expiring_soon,
        "open_position_count": len(active_options),
        "max_positions": config.MAX_POSITIONS,
        # Watchlist
        "watchlist": config.WATCHLIST,
        "iv_ranks": iv_ranks,
        # History
        "recent_trades": recent_trades,
        "monthly_premium": monthly_premium,
        "cumulative_premium": cumulative,
        # Config
        "min_delta": config.MIN_DELTA,
        "max_delta": config.MAX_DELTA,
        "min_dte": config.MIN_DTE,
        "max_dte": config.MAX_DTE,
        "min_premium_return": config.MIN_PREMIUM_RETURN * 100,
        "price_range": f"${config.MIN_STOCK_PRICE:.0f} - ${config.MAX_STOCK_PRICE:.0f}",
        "run_schedule": f"Every {config.AGGRESSIVE_SCAN_INTERVAL_MINUTES}min (idle) / {config.CHILL_SCAN_INTERVAL_MINUTES}min (deployed)",
        "early_close": f">{config.EARLY_CLOSE_PROFIT_PCT * 100:.0f}% profit, >{config.EARLY_CLOSE_MIN_DTE} DTE" if config.EARLY_CLOSE_ENABLED else "Disabled",
        "max_bid_ask_spread": f"{config.MAX_BID_ASK_SPREAD * 100:.0f}%",
        "iv_rank_min": f"{config.MIN_IV_RANK:.0f}%" if config.IV_RANK_ENABLED else "Disabled",
        "earnings_avoidance": "Enabled" if config.EARNINGS_AVOIDANCE_ENABLED else "Disabled",
        "sector_limit": f"{config.MAX_POSITIONS_PER_SECTOR}/sector",
        "drawdown_limit": f"{config.DRAWDOWN_PAUSE_PCT * 100:.0f}% from ${config.STARTING_BALANCE:,.0f}",
        "notifications": "Enabled" if config.NOTIFICATIONS_ENABLED else "Disabled",
    }


@app.route("/")
def index():
    portfolio = _load_paper_portfolio() if config.PAPER_TRADING else {}
    trade_file = config.PAPER_TRADE_FILE if config.PAPER_TRADING else config.TRADE_LOG_FILE
    trades = load_trade_log(_resolve_path(trade_file))
    metrics = _compute_metrics(trades, portfolio)
    bt = _load_backtest()
    return render_template("index.html", m=metrics, bt=bt)


@app.route("/api/metrics")
def api_metrics():
    portfolio = _load_paper_portfolio() if config.PAPER_TRADING else {}
    trade_file = config.PAPER_TRADE_FILE if config.PAPER_TRADING else config.TRADE_LOG_FILE
    trades = load_trade_log(_resolve_path(trade_file))
    metrics = _compute_metrics(trades, portfolio)
    return jsonify(metrics)


@app.route("/api/live-pnl")
def api_live_pnl():
    """Fetch live quotes for open positions and compute P&L.

    Returns current value and unrealized P&L for each open option and equity position.
    This is a separate endpoint because it makes API calls and is slower.
    """
    portfolio = _load_paper_portfolio() if config.PAPER_TRADING else {}
    positions = portfolio.get("positions", [])

    option_positions = [p for p in positions if p.get("position_type") == "OPTION"]
    equity_positions = [p for p in positions if p.get("position_type") == "EQUITY"]

    result = {"options": [], "equity": [], "portfolio_theta": 0.0, "portfolio_delta": 0.0}

    # Get option quotes
    if option_positions:
        try:
            from wheelhouse_premium_seller.public_api import PublicAPI
            api = PublicAPI()
            try:
                # Quote all options
                instruments = [
                    {"symbol": p.get("osi_symbol", ""), "type": "OPTION"}
                    for p in option_positions if p.get("osi_symbol")
                ]
                if instruments:
                    data = api.get_quotes(instruments)
                    quotes = {q.get("instrument", {}).get("symbol", ""): q
                              for q in data.get("quotes", []) if q.get("outcome") == "SUCCESS"}

                    # Get greeks
                    osi_symbols = [p.get("osi_symbol") for p in option_positions if p.get("osi_symbol")]
                    greeks_data = {}
                    if osi_symbols:
                        try:
                            gdata = api.get_option_greeks(osi_symbols)
                            for entry in gdata.get("greeks", []):
                                greeks_data[entry.get("symbol", "")] = entry.get("greeks", {})
                        except Exception:
                            pass

                    for p in option_positions:
                        osi = p.get("osi_symbol", "")
                        premium_received = p.get("premium_received", 0)
                        quote = quotes.get(osi, {})
                        greeks = greeks_data.get(osi, {})

                        mark = None
                        bid = quote.get("bid")
                        ask = quote.get("ask")
                        if bid and ask:
                            mark = (float(bid) + float(ask)) / 2
                        elif quote.get("last"):
                            mark = float(quote["last"])

                        current_value = mark * 100 if mark else None
                        pnl = (premium_received - current_value) if current_value is not None else None

                        delta = float(greeks.get("delta", "0"))
                        theta = float(greeks.get("theta", "0"))
                        result["portfolio_delta"] += delta * 100  # per contract
                        result["portfolio_theta"] += theta * 100

                        result["options"].append({
                            "osi_symbol": osi,
                            "symbol": p.get("symbol", ""),
                            "mark": round(mark, 4) if mark else None,
                            "current_value": round(current_value, 2) if current_value else None,
                            "premium_received": premium_received,
                            "pnl": round(pnl, 2) if pnl is not None else None,
                            "delta": round(delta, 3),
                            "theta": round(theta, 4),
                        })

                # Quote equity positions
                if equity_positions:
                    eq_instruments = [
                        {"symbol": p.get("symbol", ""), "type": "EQUITY"}
                        for p in equity_positions if p.get("symbol")
                    ]
                    if eq_instruments:
                        eq_data = api.get_quotes(eq_instruments)
                        eq_quotes = {q.get("instrument", {}).get("symbol", ""): q
                                     for q in eq_data.get("quotes", []) if q.get("outcome") == "SUCCESS"}

                        for p in equity_positions:
                            sym = p.get("symbol", "")
                            quote = eq_quotes.get(sym, {})
                            current_price = float(quote.get("last", "0")) if quote.get("last") else None
                            qty = int(p.get("quantity", 0))
                            entry = p.get("entry_price", 0)
                            cost_basis = (entry or 0) * qty
                            current_value = current_price * qty if current_price else None
                            pnl = (current_value - cost_basis) if current_value else None

                            result["equity"].append({
                                "symbol": sym,
                                "shares": qty,
                                "entry_price": entry,
                                "current_price": round(current_price, 2) if current_price else None,
                                "current_value": round(current_value, 2) if current_value else None,
                                "pnl": round(pnl, 2) if pnl is not None else None,
                            })

            finally:
                api.close()
        except Exception:
            logger.exception("Failed to fetch live P&L")

    result["portfolio_delta"] = round(result["portfolio_delta"], 2)
    result["portfolio_theta"] = round(result["portfolio_theta"], 2)
    return jsonify(result)


@app.route("/api/logs")
def api_logs():
    lines = _load_log_tail(200)
    return jsonify({"lines": lines})


def _load_backtest() -> dict:
    path = Path(BACKTEST_FILE)
    if not path.exists():
        return {}
    try:
        with open(path) as f:
            return json.load(f)
    except (json.JSONDecodeError, IOError):
        return {}


@app.route("/api/backtest")
def api_backtest():
    return jsonify(_load_backtest())


@app.route("/api/watchlist", methods=["GET"])
def api_watchlist_get():
    return jsonify({"watchlist": config.WATCHLIST})


@app.route("/api/watchlist", methods=["POST"])
def api_watchlist_update():
    from flask import request
    data = request.get_json()
    if not data:
        return jsonify({"error": "No data provided"}), 400

    action = data.get("action")
    symbol = data.get("symbol", "").upper().strip()

    if not symbol or not symbol.isalpha() or len(symbol) > 5:
        return jsonify({"error": "Invalid symbol"}), 400

    if action == "add":
        if symbol not in config.WATCHLIST:
            config.WATCHLIST.append(symbol)
            config.save_watchlist(config.WATCHLIST)
        return jsonify({"watchlist": config.WATCHLIST, "added": symbol})

    elif action == "remove":
        if symbol in config.WATCHLIST:
            config.WATCHLIST.remove(symbol)
            config.save_watchlist(config.WATCHLIST)
        return jsonify({"watchlist": config.WATCHLIST, "removed": symbol})

    return jsonify({"error": "Invalid action. Use 'add' or 'remove'."}), 400


@app.route("/api/bot/pause", methods=["POST"])
def api_bot_pause():
    flag = Path(PROJECT_ROOT) / ".pause"
    flag.touch()
    return jsonify({"status": "paused"})


@app.route("/api/bot/resume", methods=["POST"])
def api_bot_resume():
    flag = Path(PROJECT_ROOT) / ".pause"
    try:
        flag.unlink(missing_ok=True)
    except OSError:
        pass
    return jsonify({"status": "resumed"})


@app.route("/api/bot/scan", methods=["POST"])
def api_bot_scan():
    flag = Path(PROJECT_ROOT) / ".scan_now"
    flag.touch()
    return jsonify({"status": "scan_triggered"})


@app.route("/api/bot/status")
def api_bot_status():
    paused = (Path(PROJECT_ROOT) / ".pause").exists()
    return jsonify({"paused": paused})


@app.route("/api/option-chain/<symbol>")
def api_option_chain(symbol):
    """Fetch option chain for a symbol with quotes and greeks."""
    from flask import request as flask_req
    symbol = symbol.upper().strip()
    expiration = flask_req.args.get("expiration")

    try:
        from wheelhouse_premium_seller.public_api import PublicAPI
        api = PublicAPI()
    except Exception as e:
        return jsonify({"error": f"API init failed: {e}"}), 500

    try:
        # Stock price
        price = None
        try:
            quotes = api.get_quotes([{"symbol": symbol, "type": "EQUITY"}])
            q_list = quotes.get("quotes", [])
            if q_list and q_list[0].get("outcome") == "SUCCESS":
                price = float(q_list[0].get("last", 0))
        except Exception:
            pass

        # Expirations
        try:
            exp_data = api.get_option_expirations(symbol)
            expirations = exp_data.get("expirations", [])
        except Exception:
            expirations = []

        if not expirations:
            return jsonify({"symbol": symbol, "price": price, "expirations": [], "calls": [], "puts": []})

        # Use requested expiration or default to first
        if not expiration or expiration not in expirations:
            expiration = expirations[0]

        # Option chain
        try:
            chain = api.get_option_chain(symbol, expiration)
        except Exception as e:
            return jsonify({"error": f"Chain fetch failed: {e}"}), 500

        # Parse calls and puts
        def _parse_contracts(raw_list):
            contracts = []
            osi_symbols = []
            for c in (raw_list or []):
                if c.get("outcome") != "SUCCESS":
                    continue
                bid = float(c.get("bid") or 0)
                ask = float(c.get("ask") or 0)
                vol = int(c.get("volume") or 0)
                oi = int(c.get("openInterest") or 0)
                osi = c.get("instrument", {}).get("symbol", "")
                # Parse strike from OSI
                try:
                    parsed = parse_osi_symbol(osi)
                    strike = parsed["strike"]
                except Exception:
                    continue
                mid = round((bid + ask) / 2, 2) if bid > 0 and ask > 0 else 0
                contracts.append({
                    "osi": osi, "strike": strike, "bid": bid, "ask": ask,
                    "mid": mid, "volume": vol, "open_interest": oi,
                    "delta": None, "gamma": None, "theta": None, "iv": None,
                })
                if osi:
                    osi_symbols.append(osi)
            return contracts, osi_symbols

        calls, call_osis = _parse_contracts(chain.get("calls", []))
        puts, put_osis = _parse_contracts(chain.get("puts", []))

        # Fetch greeks for all contracts
        all_osis = call_osis + put_osis
        greeks_map = {}
        if all_osis:
            try:
                greeks_data = api.get_option_greeks(all_osis)
                for entry in greeks_data.get("greeks", []):
                    osi_key = entry.get("symbol", "")
                    g = entry.get("greeks", {})
                    greeks_map[osi_key] = {
                        "delta": _safe_float(g.get("delta")),
                        "gamma": _safe_float(g.get("gamma")),
                        "theta": _safe_float(g.get("theta")),
                        "iv": _safe_float(g.get("impliedVolatility")),
                    }
            except Exception:
                pass

        # Merge greeks
        for c in calls + puts:
            g = greeks_map.get(c["osi"], {})
            c["delta"] = g.get("delta")
            c["gamma"] = g.get("gamma")
            c["theta"] = g.get("theta")
            c["iv"] = g.get("iv")

        # Sort by strike
        calls.sort(key=lambda x: x["strike"])
        puts.sort(key=lambda x: x["strike"])

        return jsonify({
            "symbol": symbol,
            "price": price,
            "expiration": expiration,
            "expirations": expirations[:12],
            "calls": calls,
            "puts": puts,
        })
    finally:
        try:
            api.close()
        except Exception:
            pass


def _safe_float(val):
    if val is None:
        return None
    try:
        return float(val)
    except (ValueError, TypeError):
        return None


@app.template_filter("currency")
def currency_filter(value):
    try:
        v = float(value)
        return f"${v:,.2f}"
    except (ValueError, TypeError):
        return "$0.00"


@app.template_filter("pct")
def pct_filter(value):
    try:
        return f"{float(value):.2f}%"
    except (ValueError, TypeError):
        return "0.00%"


@app.template_filter("shortdate")
def shortdate_filter(value):
    if not value:
        return "—"
    try:
        if isinstance(value, str):
            return value[:10]
        return value.strftime("%Y-%m-%d")
    except Exception:
        return str(value)[:10]


def main():
    import argparse
    parser = argparse.ArgumentParser(description="Wheelhouse Dashboard")
    parser.add_argument("--port", type=int, default=5050)
    parser.add_argument("--host", default="127.0.0.1")
    parser.add_argument("--debug", action="store_true")
    args = parser.parse_args()

    print(f"Starting Wheelhouse Dashboard at http://{args.host}:{args.port}")
    print(f"Mode: {'PAPER' if config.PAPER_TRADING else 'LIVE'}")
    app.run(host=args.host, port=args.port, debug=args.debug)


if __name__ == "__main__":
    main()
