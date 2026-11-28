"""Normalized broker error taxonomy.

Every adapter raises these; the API layer renders the structured envelope.
"""


class BrokerError(Exception):
    code = "BROKER_ERROR"
    http_status = 502

    def __init__(self, message: str, *, broker: str = "", detail: str = "") -> None:
        super().__init__(message)
        self.message = message
        self.broker = broker
        self.detail = detail


class BrokerConnectionError(BrokerError):
    code = "BROKER_UNREACHABLE"


class AuthenticationExpiredError(BrokerError):
    code = "AUTH_EXPIRED"
    http_status = 401


class BrokerConfigurationError(BrokerError):
    code = "INVALID_CREDENTIALS"
    http_status = 400


class RateLimitError(BrokerError):
    code = "RATE_LIMITED"
    http_status = 429

    def __init__(self, message: str, *, broker: str = "", retry_after: float | None = None) -> None:
        super().__init__(message, broker=broker)
        self.retry_after = retry_after


class MarketDataUnavailableError(BrokerError):
    code = "MARKET_DATA_UNAVAILABLE"


class InstrumentResolutionError(BrokerError):
    code = "INSTRUMENT_UNRESOLVED"
