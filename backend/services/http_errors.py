"""Secret-safe descriptions and wrappers for HTTP client failures.

httpx exceptions can embed the full request URL in their string and traceback.
Several upstreams used by mise put credentials in that URL, so callers must not
log or re-raise the raw exception across a traceback-logging boundary.
"""

import httpx


class UpstreamHTTPError(RuntimeError):
    """An HTTP failure whose message contains no request URL."""

    def __init__(self, message: str, temporary: bool = False):
        super().__init__(message)
        self.temporary = temporary  # Likely to work if tried again later.


def describe_http_error(exc: httpx.HTTPError) -> str:
    """Return useful diagnostics without stringifying ``exc`` or its request."""

    status = getattr(getattr(exc, "response", None), "status_code", None)
    return f"{type(exc).__name__} (status={status})"


def is_temporary(exc: httpx.HTTPError) -> bool:
    """Known passing failures only, so a wrong URL or a redirect loop is not one."""

    if isinstance(exc, httpx.HTTPStatusError):
        return exc.response.status_code == 429 or exc.response.status_code >= 500
    passing = (httpx.TimeoutException, httpx.NetworkError, httpx.RemoteProtocolError)
    return isinstance(exc, passing)


def sanitized_http_error(provider: str, exc: httpx.HTTPError) -> UpstreamHTTPError:
    """Replace a URL-bearing httpx exception before it reaches outer logging."""

    return UpstreamHTTPError(
        f"{provider} request failed: {describe_http_error(exc)}",
        temporary=is_temporary(exc),
    )
