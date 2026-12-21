"""Everything the TMS client can raise. Messages never contain payloads or customer data."""


class TmsError(Exception):
    """Base class."""


class TmsRejected(TmsError):
    """The TMS understood the request and said no. Retrying won't help."""

    def __init__(self, operation: str, status: int) -> None:
        super().__init__(f"TMS rejected {operation} with status {status}")
        self.operation = operation
        self.status = status


class TmsUnavailable(TmsError):
    """No usable answer in time. For a write, it was definitely not applied by this call."""


class TmsWriteUnconfirmed(TmsUnavailable):
    """A write may have been applied. Call again with the same key and maybe_sent=True."""


class TmsProtocolError(TmsError):
    """The TMS answered with a shape we don't understand."""


class InvalidReattemptDate(TmsError, ValueError):
    """Not today to 3 days ahead in IST, or a Sunday."""
