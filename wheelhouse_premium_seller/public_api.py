"""Thin wrapper around all Public.com API endpoints.

Auth flow: exchange API secret for a JWT access token, then use Bearer auth.
Matches the pattern from openclaw-bot / openclaw-v3.
"""

import logging
import time
import httpx
from wheelhouse_premium_seller import config

logger = logging.getLogger(__name__)

MAX_RETRIES = 3
BACKOFF_BASE = 1  # seconds
RATE_LIMIT_BACKOFF = 5  # seconds
TOKEN_REFRESH_BUFFER_SECONDS = 300  # refresh 5 min before expiry
AUTH_PATH = "/userapiauthservice/personal/access-tokens"
TOKEN_VALIDITY_MINUTES = 60


class PublicAPI:
    def __init__(self, api_secret: str | None = None, account_id: str | None = None,
                 base_url: str | None = None):
        self.base_url = base_url or config.PUBLIC_API_BASE_URL
        self.api_secret = api_secret or config.API_SECRET
        self.account_id = account_id or config.ACCOUNT_ID
        self._access_token = None
        self._token_expires_at = 0.0
        self.client = httpx.Client(
            base_url=self.base_url,
            timeout=30.0,
        )

    def authenticate(self) -> bool:
        """Exchange the API secret for a JWT access token."""
        logger.info("Authenticating with Public.com...")

        if not self.api_secret:
            logger.error("PUBLIC_API_SECRET not configured")
            return False

        try:
            response = self.client.post(
                AUTH_PATH,
                json={
                    "validityInMinutes": TOKEN_VALIDITY_MINUTES,
                    "secret": self.api_secret,
                },
            )

            if response.status_code >= 400:
                logger.error("Auth failed with status %d: %s", response.status_code, response.text)
                return False

            data = response.json()
            self._access_token = data.get("accessToken") or data.get("access_token")

            if not self._access_token:
                logger.error("No accessToken in auth response: %s", data)
                return False

            self._token_expires_at = time.time() + (TOKEN_VALIDITY_MINUTES * 60)
            self.client.headers["Authorization"] = f"Bearer {self._access_token}"
            logger.info("Access token obtained, expires in %d minutes", TOKEN_VALIDITY_MINUTES)
            return True

        except Exception:
            logger.exception("Authentication request failed")
            return False

    def _ensure_token(self) -> bool:
        """Re-authenticate if the token is expired or about to expire."""
        now = time.time()
        if self._access_token and now < (self._token_expires_at - TOKEN_REFRESH_BUFFER_SECONDS):
            return True
        return self.authenticate()

    def _request(self, method: str, path: str, **kwargs) -> dict:
        """Make an API request with auto-auth, retry, and rate limit handling."""
        if not self._ensure_token():
            raise RuntimeError("Failed to authenticate with Public.com")

        for attempt in range(MAX_RETRIES):
            try:
                response = self.client.request(method, path, **kwargs)

                # If we get a 401, try re-authenticating once
                if response.status_code == 401 and attempt == 0:
                    logger.warning("Got 401, re-authenticating...")
                    if self.authenticate():
                        continue
                    response.raise_for_status()

                if response.status_code == 429:
                    logger.warning("Rate limited, backing off %ds", RATE_LIMIT_BACKOFF)
                    time.sleep(RATE_LIMIT_BACKOFF)
                    continue

                if response.status_code >= 400:
                    logger.error("API error %d on %s %s: %s",
                                 response.status_code, method, path, response.text)
                    if attempt < MAX_RETRIES - 1:
                        backoff = BACKOFF_BASE * (2 ** attempt)
                        logger.info("Retrying in %ds (attempt %d/%d)", backoff, attempt + 1, MAX_RETRIES)
                        time.sleep(backoff)
                        continue
                    response.raise_for_status()

                return response.json()

            except httpx.TimeoutException:
                logger.error("Timeout on %s %s (attempt %d/%d)", method, path, attempt + 1, MAX_RETRIES)
                if attempt < MAX_RETRIES - 1:
                    time.sleep(BACKOFF_BASE * (2 ** attempt))
                    continue
                raise

        return {}

    def get_accounts(self) -> dict:
        """GET /userapigateway/trading/account"""
        return self._request("GET", "/userapigateway/trading/account")

    def get_quotes(self, instruments: list[dict]) -> dict:
        """POST /userapigateway/marketdata/{accountId}/quotes"""
        return self._request(
            "POST",
            f"/userapigateway/marketdata/{self.account_id}/quotes",
            json={"instruments": instruments},
        )

    def get_option_expirations(self, symbol: str) -> dict:
        """POST /userapigateway/marketdata/{accountId}/option-expirations"""
        return self._request(
            "POST",
            f"/userapigateway/marketdata/{self.account_id}/option-expirations",
            json={"instrument": {"symbol": symbol, "type": "EQUITY"}},
        )

    def get_option_chain(self, symbol: str, expiration_date: str) -> dict:
        """POST /userapigateway/marketdata/{accountId}/option-chain"""
        return self._request(
            "POST",
            f"/userapigateway/marketdata/{self.account_id}/option-chain",
            json={
                "instrument": {"symbol": symbol, "type": "EQUITY"},
                "expirationDate": expiration_date,
            },
        )

    def get_option_greeks(self, osi_symbols: list[str]) -> dict:
        """GET /userapigateway/option-details/{accountId}/greeks"""
        symbols_param = ",".join(osi_symbols)
        return self._request(
            "GET",
            f"/userapigateway/option-details/{self.account_id}/greeks",
            params={"osiSymbols": symbols_param},
        )

    def preflight_single_leg(self, instrument_symbol: str, limit_price: str,
                             quantity: str = "1") -> dict:
        """POST /userapigateway/trading/{accountId}/preflight/single-leg"""
        return self._request(
            "POST",
            f"/userapigateway/trading/{self.account_id}/preflight/single-leg",
            json={
                "instrument": {"symbol": instrument_symbol, "type": "OPTION"},
                "orderSide": "SELL",
                "orderType": "LIMIT",
                "expiration": {"timeInForce": "GTC"},
                "quantity": quantity,
                "limitPrice": limit_price,
                "openCloseIndicator": "OPEN",
            },
        )

    def place_order(self, order_id: str, instrument_symbol: str, limit_price: str,
                    quantity: str = "1") -> dict:
        """POST /userapigateway/trading/{accountId}/order"""
        return self._request(
            "POST",
            f"/userapigateway/trading/{self.account_id}/order",
            json={
                "orderId": order_id,
                "instrument": {"symbol": instrument_symbol, "type": "OPTION"},
                "orderSide": "SELL",
                "orderType": "LIMIT",
                "expiration": {"timeInForce": "GTC"},
                "quantity": quantity,
                "limitPrice": limit_price,
                "openCloseIndicator": "OPEN",
            },
        )

    def get_order_status(self, order_id: str) -> dict:
        """GET /userapigateway/trading/{accountId}/order/{orderId}"""
        return self._request(
            "GET",
            f"/userapigateway/trading/{self.account_id}/order/{order_id}",
        )

    def cancel_order(self, order_id: str) -> None:
        """DELETE /userapigateway/trading/{accountId}/order/{orderId}"""
        self._request(
            "DELETE",
            f"/userapigateway/trading/{self.account_id}/order/{order_id}",
        )

    def get_portfolio(self) -> dict:
        """GET /userapigateway/trading/{accountId}/portfolio/v2"""
        return self._request(
            "GET",
            f"/userapigateway/trading/{self.account_id}/portfolio/v2",
        )

    def close(self):
        self.client.close()
