"""Public errors raised by hitcronet."""


class HitCronetError(Exception):
    """Base class for client errors."""


class InitializationError(HitCronetError):
    """The library could not be loaded or the engine could not start."""


class ClientClosedError(HitCronetError):
    """A request was submitted after client shutdown began."""


class RequestError(HitCronetError):
    """A transport or native request operation failed."""

    def __init__(self, message, *, url=None, code=None, internal_code=None):
        super().__init__(message)
        self.url = url
        self.code = code
        self.internal_code = internal_code


class RequestTimeout(RequestError):
    """The total request deadline expired."""


class RequestCancelled(RequestError):
    """The request was cancelled, for example by closing its client."""


class TooManyRedirects(RequestError):
    """The configured redirect limit was exceeded."""


class HTTPError(RequestError):
    """An HTTP 4xx or 5xx response, raised only by raise_for_status()."""

    def __init__(self, message, *, response):
        super().__init__(message, url=response.url, code=response.status_code)
        self.response = response
