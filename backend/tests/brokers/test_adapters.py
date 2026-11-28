"""Adapter normalization tests against golden fixtures from official docs."""

from decimal import Decimal

import httpx
import pyotp
import pytest
import respx

from app.brokers.angel_one import (
    AngelOneBrokerAdapter,
    normalize_totp_code,
    normalize_totp_secret,
)
from app.brokers.base import BrokerSession
from app.brokers.errors import AuthenticationExpiredError, BrokerConfigurationError, RateLimitError
from app.brokers.groww import GrowwAdapter
from app.brokers.kite import KiteAdapter
from app.brokers.upstox import UpstoxAdapter
from app.portfolio.models import Exchange, InstrumentType
from tests.brokers.fixtures import (
    ANGEL_HOLDINGS,
    KITE_HOLDINGS,
    KITE_POSITIONS,
    UPSTOX_HOLDINGS,
)

SESSION = BrokerSession(access_token="test-token")


class TestKiteHoldings:
    @respx.mock
    async def test_normalizes_documented_shape(self) -> None:
        respx.get("https://api.kite.trade/portfolio/holdings").mock(
            return_value=httpx.Response(200, json=KITE_HOLDINGS)
        )
        adapter = KiteAdapter(api_key="k", api_secret="s")
        async with httpx.AsyncClient(base_url="https://api.kite.trade") as client:
            rows = await adapter.fetch_holdings(SESSION, client)

        assert len(rows) == 2
        aaron, sbin = rows
        assert aaron.identity.isin == "INE721Z01010"
        assert aaron.identity.tradingsymbol == "AARON"
        assert aaron.quantity == Decimal("1")
        assert aaron.average_cost == Decimal("161")
        assert aaron.last_price == Decimal("352.95")
        assert aaron.prev_close == Decimal("352.35")
        # The repeating-fraction cost basis from the docs must survive exactly.
        assert sbin.average_cost == Decimal("801.78125")
        assert sbin.instrument_token == "128028676"

    @respx.mock
    async def test_403_maps_to_auth_expired(self) -> None:
        respx.get("https://api.kite.trade/portfolio/holdings").mock(
            return_value=httpx.Response(
                403, json={"status": "error", "message": "expired", "error_type": "TokenException"}
            )
        )
        adapter = KiteAdapter(api_key="k", api_secret="s")
        async with httpx.AsyncClient(base_url="https://api.kite.trade") as client:
            with pytest.raises(AuthenticationExpiredError):
                await adapter.fetch_holdings(SESSION, client)

    @respx.mock
    async def test_429_maps_to_rate_limit(self) -> None:
        respx.get("https://api.kite.trade/portfolio/holdings").mock(
            return_value=httpx.Response(429, json={"status": "error", "message": "too many"})
        )
        adapter = KiteAdapter(api_key="k", api_secret="s")
        async with httpx.AsyncClient(base_url="https://api.kite.trade") as client:
            with pytest.raises(RateLimitError):
                await adapter.fetch_holdings(SESSION, client)


class TestKitePositions:
    @respx.mock
    async def test_uses_net_array_and_drops_flat(self) -> None:
        respx.get("https://api.kite.trade/portfolio/positions").mock(
            return_value=httpx.Response(200, json=KITE_POSITIONS)
        )
        adapter = KiteAdapter(api_key="k", api_secret="s")
        async with httpx.AsyncClient(base_url="https://api.kite.trade") as client:
            rows = await adapter.fetch_positions(SESSION, client)
        # SBIN is flat (quantity 0) and must be dropped; LEADMINI survives.
        assert len(rows) == 1
        assert rows[0].identity.tradingsymbol == "LEADMINI17DECFUT"
        assert rows[0].quantity == Decimal("1")


class TestAngelHoldings:
    @respx.mock
    async def test_strips_eq_suffix_and_normalizes(self) -> None:
        respx.get(
            "https://apiconnect.angelone.in/rest/secure/angelbroking/portfolio/v1/getAllHolding"
        ).mock(return_value=httpx.Response(200, json=ANGEL_HOLDINGS))
        adapter = AngelOneBrokerAdapter(
            api_key="k", client_code="C1", pin="0000", totp_secret="JBSWY3DPEHPK3PXP"
        )
        async with httpx.AsyncClient(base_url="https://apiconnect.angelone.in") as client:
            rows = await adapter.fetch_holdings(SESSION, client)

        assert len(rows) == 2
        tata = rows[0]
        # RELIANCE-EQ style suffix must be stripped for canonical identity.
        assert tata.identity.tradingsymbol == "TATASTEEL"
        assert tata.broker_symbol == "TATASTEEL-EQ"
        assert tata.identity.isin == "INE081A01020"
        assert tata.instrument_token == "3499"
        assert tata.average_cost == Decimal("111.87")
        assert tata.last_price == Decimal("130.15")
        assert tata.prev_close == Decimal("129.6")

    def test_defaults_null_exchange_to_nse(self) -> None:
        holding = AngelOneBrokerAdapter._normalize_holding(
            {
                "tradingsymbol": "RELIANCE-EQ",
                "exchange": None,
                "isin": "INE002A01018",
                "quantity": "1",
                "averageprice": "100",
            }
        )

        assert holding.identity.exchange is Exchange.NSE

    def test_t1_shares_are_not_double_counted(self) -> None:
        holding = AngelOneBrokerAdapter._normalize_holding(
            {
                "tradingsymbol": "AZAD-EQ",
                "exchange": "NSE",
                "isin": "INE02IJ01035",
                "t1quantity": 62,
                "realisedquantity": 0,
                "quantity": 62,
                "averageprice": "1211.23",
            }
        )

        assert holding.quantity == Decimal("62")

    def test_accepts_base32_key_or_otpauth_uri(self) -> None:
        secret = "JBSWY3DPEHPK3PXP"
        uri = pyotp.TOTP(secret).provisioning_uri(name="client", issuer_name="Angel One")
        assert normalize_totp_secret("JBSW Y3DP-EHPK3PXP") == secret
        assert normalize_totp_secret(uri) == secret

    def test_rejects_current_six_digit_code(self) -> None:
        with pytest.raises(BrokerConfigurationError):
            normalize_totp_secret("123456")

    def test_accepts_current_six_digit_code(self) -> None:
        assert normalize_totp_code(" 123456 ") == "123456"


class TestAngelPositions:
    def test_defaults_null_exchange_to_nse(self) -> None:
        position = AngelOneBrokerAdapter._normalize_position(
            {
                "tradingsymbol": "RELIANCE-EQ",
                "exchange": None,
                "instrumenttype": "",
                "netqty": "1",
            }
        )

        assert position.identity.exchange is Exchange.NSE

    def test_reconstructs_carryforward_long_average_price(self) -> None:
        position = AngelOneBrokerAdapter._normalize_position(
            {
                "tradingsymbol": "COALINDIA29SEP26FUT",
                "exchange": "NFO",
                "instrumenttype": "FUTSTK",
                "optiontype": "XX",
                "producttype": "CARRYFORWARD",
                "precision": "2",
                "netqty": "4050",
                "buyqty": "0",
                "sellqty": "0",
                "cfbuyqty": "4050",
                "cfsellqty": "0",
                "buyamount": "0.0",
                "sellamount": "0.0",
                "cfbuyamount": "1712987.59",
                "cfsellamount": "0.0",
                "avgnetprice": "0.0",
                "netprice": "422.95",
                "ltp": "422.95",
                "close": "419.65",
                "realised": "-0.00",
            }
        )

        assert position.identity.instrument_type is InstrumentType.FUTURES
        assert position.average_price == Decimal("422.96")
        assert position.quantity * (position.last_price - position.average_price) == Decimal(
            "-40.50"
        )

    def test_reconstructs_carryforward_short_option_average_price(self) -> None:
        position = AngelOneBrokerAdapter._normalize_position(
            {
                "tradingsymbol": "COALINDIA29SEP26450CE",
                "exchange": "NFO",
                "instrumenttype": "OPTSTK",
                "optiontype": "CE",
                "producttype": "CARRYFORWARD",
                "precision": "2",
                "netqty": "-1350",
                "buyqty": "0",
                "sellqty": "0",
                "cfbuyqty": "0",
                "cfsellqty": "1350",
                "buyamount": "0.0",
                "sellamount": "0.0",
                "cfbuyamount": "0.0",
                "cfsellamount": "2671.24",
                "avgnetprice": "0.0",
                "netprice": "1.97",
                "ltp": "0.6",
                "close": "0.75",
                "realised": "0.00",
            }
        )

        assert position.identity.instrument_type is InstrumentType.OPTIONS
        assert position.identity.option_type == "CE"
        assert position.average_price == Decimal("1.98")
        assert position.quantity * (position.last_price - position.average_price) == Decimal(
            "1863.00"
        )


class TestUpstoxHoldings:
    @respx.mock
    async def test_normalizes_documented_shape(self) -> None:
        respx.get("https://api.upstox.com/v2/portfolio/long-term-holdings").mock(
            return_value=httpx.Response(200, json=UPSTOX_HOLDINGS)
        )
        adapter = UpstoxAdapter(
            client_id="id", client_secret="secret", redirect_uri="http://127.0.0.1:8000/cb"
        )
        async with httpx.AsyncClient(base_url="https://api.upstox.com") as client:
            rows = await adapter.fetch_holdings(SESSION, client)

        assert len(rows) == 2
        yes = rows[0]
        assert yes.identity.isin == "INE528G01035"
        assert yes.identity.tradingsymbol == "YESBANK"
        assert yes.quantity == Decimal("36")
        assert yes.average_cost == Decimal("18.75")
        assert yes.instrument_token == "NSE_EQ|INE528G01035"

    @respx.mock
    async def test_401_maps_to_auth_expired(self) -> None:
        respx.get("https://api.upstox.com/v2/portfolio/long-term-holdings").mock(
            return_value=httpx.Response(401, json={"status": "error"})
        )
        adapter = UpstoxAdapter(
            client_id="id", client_secret="secret", redirect_uri="http://127.0.0.1:8000/cb"
        )
        async with httpx.AsyncClient(base_url="https://api.upstox.com") as client:
            with pytest.raises(AuthenticationExpiredError):
                await adapter.fetch_holdings(SESSION, client)


GROWW_TOTP_SECRET = "JBSWY3DPEHPK3PXP"
GROWW_HOLDINGS = {
    "status": "SUCCESS",
    "payload": {
        "holdings": [
            {"isin": "INE545U01014", "trading_symbol": "RELIANCE", "quantity": 10,
             "average_price": 100, "t1_quantity": 3},
            {"isin": "INE000000000", "trading_symbol": "SOLD", "quantity": 0, "average_price": 5},
        ]
    },
}
GROWW_CASH_POSITIONS = {
    "status": "SUCCESS",
    "payload": {"positions": [
        {"trading_symbol": "RELIANCE", "exchange": "NSE", "symbol_isin": "INE123A01016",
         "quantity": 15, "product": "CNC", "net_price": 12400, "realised_pnl": 500},
    ]},
}
GROWW_FNO_POSITIONS = {
    "status": "SUCCESS",
    "payload": {"positions": [
        {"trading_symbol": "NIFTY25JAN24500CE", "exchange": "NSE", "quantity": -75,
         "product": "NRML", "net_price": 120.5, "realised_pnl": 0},
        {"trading_symbol": "NIFTY25JANFUT", "exchange": "NSE", "quantity": 0,
         "product": "NRML", "net_price": 0, "realised_pnl": 10},
    ]},
}


class TestGroww:
    def test_rejects_six_digit_code_as_secret(self) -> None:
        with pytest.raises(BrokerConfigurationError):
            GrowwAdapter("key", "123456")

    @respx.mock
    async def test_totp_login_and_profile(self) -> None:
        token_route = respx.post("https://api.groww.in/v1/token/api/access").mock(
            return_value=httpx.Response(200, json={"token": "tok", "isActive": True})
        )
        respx.get("https://api.groww.in/v1/user/detail").mock(
            return_value=httpx.Response(
                200, json={"status": "SUCCESS", "payload": {"ucc": "924189"}}
            )
        )
        session = await GrowwAdapter("api-key", GROWW_TOTP_SECRET).login()

        sent = token_route.calls[0].request
        assert sent.headers["Authorization"] == "Bearer api-key"
        body = sent.read().decode()
        assert '"key_type":"totp"' in body.replace(" ", "")
        assert pyotp.TOTP(GROWW_TOTP_SECRET).now() in body
        assert session.access_token == "tok"
        assert session.broker_user_id == "924189"
        assert session.expires_at is not None

    @respx.mock
    async def test_login_rejected_maps_to_auth_expired(self) -> None:
        respx.post("https://api.groww.in/v1/token/api/access").mock(
            return_value=httpx.Response(
                401, json={"status": "FAILURE", "error": {"code": "GA005", "message": "nope"}}
            )
        )
        with pytest.raises(AuthenticationExpiredError):
            await GrowwAdapter("api-key", GROWW_TOTP_SECRET).login()

    @respx.mock
    async def test_holdings(self) -> None:
        respx.get("https://api.groww.in/v1/holdings/user").mock(
            return_value=httpx.Response(200, json=GROWW_HOLDINGS)
        )
        ltp = respx.get("https://api.groww.in/v1/live-data/ltp").mock(
            return_value=httpx.Response(
                200, json={"status": "SUCCESS", "payload": {"NSE_RELIANCE": 1425.2}}
            )
        )
        adapter = GrowwAdapter("k", GROWW_TOTP_SECRET)
        async with httpx.AsyncClient(base_url="https://api.groww.in") as client:
            rows = await adapter.fetch_holdings(SESSION, client)
        assert ltp.calls[0].request.url.params["exchange_symbols"] == "NSE_RELIANCE"
        assert len(rows) == 1
        assert rows[0].last_price == Decimal("1425.2")
        assert rows[0].identity.isin == "INE545U01014"
        assert rows[0].identity.exchange is Exchange.NSE
        assert rows[0].quantity == Decimal("10")
        assert rows[0].average_cost == Decimal("100")

    @respx.mock
    async def test_positions_by_segment(self) -> None:
        respx.get("https://api.groww.in/v1/live-data/ltp").mock(
            return_value=httpx.Response(
                200, json={"status": "SUCCESS", "payload": {"NSE_NIFTY25JAN24500CE": 98.5}}
            )
        )
        route = respx.get("https://api.groww.in/v1/positions/user")
        route.side_effect = lambda request: httpx.Response(
            200,
            json=GROWW_CASH_POSITIONS
            if request.url.params["segment"] == "CASH"
            else GROWW_FNO_POSITIONS,
        )
        adapter = GrowwAdapter("k", GROWW_TOTP_SECRET)
        async with httpx.AsyncClient(base_url="https://api.groww.in") as client:
            rows = await adapter.fetch_positions(SESSION, client)
        assert len(rows) == 2
        cash, option = rows
        assert cash.identity.instrument_type is InstrumentType.EQUITY
        assert cash.realized_pnl == Decimal("500")
        assert option.identity.instrument_type is InstrumentType.OPTIONS
        assert option.identity.exchange is Exchange.NFO
        assert option.identity.option_type == "CE"
        assert option.quantity == Decimal("-75")
        assert option.last_price == Decimal("98.5")
        assert cash.last_price is None

    @respx.mock
    async def test_failure_status_raises(self) -> None:
        respx.get("https://api.groww.in/v1/holdings/user").mock(
            return_value=httpx.Response(
                403, json={"status": "FAILURE", "error": {"code": "GA005", "message": "No plan"}}
            )
        )
        adapter = GrowwAdapter("k", GROWW_TOTP_SECRET)
        async with httpx.AsyncClient(base_url="https://api.groww.in") as client:
            with pytest.raises(AuthenticationExpiredError, match="No plan"):
                await adapter.fetch_holdings(SESSION, client)

    @respx.mock
    async def test_holdings_survive_plan_without_live_data(self) -> None:
        respx.get("https://api.groww.in/v1/holdings/user").mock(
            return_value=httpx.Response(200, json=GROWW_HOLDINGS)
        )
        respx.get("https://api.groww.in/v1/live-data/ltp").mock(
            return_value=httpx.Response(
                403, json={"status": "FAILURE", "error": {"code": "GA005", "message": "No plan"}}
            )
        )
        adapter = GrowwAdapter("k", GROWW_TOTP_SECRET)
        async with httpx.AsyncClient(base_url="https://api.groww.in") as client:
            rows = await adapter.fetch_holdings(SESSION, client)
        assert len(rows) == 1
        assert rows[0].last_price is None
