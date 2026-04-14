from pydantic import BaseModel
from datetime import date, datetime
from typing import Optional, Literal
from enum import Enum


class PositionType(str, Enum):
    EQUITY = "EQUITY"
    OPTION = "OPTION"


class OrderSide(str, Enum):
    BUY = "BUY"
    SELL = "SELL"


class OrderStatus(str, Enum):
    PENDING = "PENDING"
    FILLED = "FILLED"
    PARTIALLY_FILLED = "PARTIALLY_FILLED"
    CANCELLED = "CANCELLED"
    REJECTED = "REJECTED"


class OptionType(str, Enum):
    CALL = "CALL"
    PUT = "PUT"


class WatchlistStock(BaseModel):
    symbol: str
    current_price: float
    shares_held: int = 0
    has_short_put: bool = False
    has_short_call: bool = False
    action: Optional[Literal["SELL_PUT", "SELL_CALL", "SKIP"]] = None
    skip_reason: Optional[str] = None


class OptionCandidate(BaseModel):
    osi_symbol: str
    base_symbol: str
    option_type: OptionType
    strike: float
    expiration: date
    dte: int
    bid: float
    ask: float
    volume: int
    open_interest: int
    delta: float
    gamma: float
    theta: float
    implied_volatility: float
    premium_return: float  # premium / capital_at_risk as decimal


class TradeRecord(BaseModel):
    timestamp: datetime
    order_id: str
    symbol: str
    osi_symbol: str
    option_type: OptionType
    action: Literal["SELL_PUT", "SELL_CALL"]
    strike: float
    expiration: date
    premium_received: float  # bid * 100
    capital_at_risk: float   # strike * 100 for puts, stock_price * 100 for calls
    premium_return_pct: float
    delta: float
    status: OrderStatus
    is_paper: bool
    fill_price: Optional[float] = None


class PaperPosition(BaseModel):
    symbol: str
    position_type: PositionType
    osi_symbol: Optional[str] = None
    option_type: Optional[OptionType] = None
    quantity: float
    strike: Optional[float] = None
    expiration: Optional[date] = None
    premium_received: Optional[float] = None
    entry_price: Optional[float] = None  # for equity positions


class PaperPortfolio(BaseModel):
    cash_balance: float = 5000.00
    positions: list[PaperPosition] = []
    total_premium_collected: float = 0.0
    total_assignments: int = 0
    last_updated: Optional[datetime] = None
