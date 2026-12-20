"""The one error shape: a code and one line for people, which also says who can do what about it."""


class ApiError(Exception):
    def __init__(self, status: int, code: str, message: str, headers: dict[str, str] | None = None):
        self.status = status
        self.code = code
        self.message = message
        self.headers = headers  # sent with the response, such as Retry-After on a 429


def not_found() -> ApiError:
    # Missing or not allowed: the caller cannot tell which. 403 is kept for the few refusals
    # about a resource the caller already knows exists
    return ApiError(
        404, "not_found",
        "Not found, or not yours to see — the two are deliberately indistinguishable",
    )


def no_route() -> ApiError:
    # A feature that is switched off on this installation answers like a path that does not exist
    return ApiError(404, "not_found", "No such route, or it isn't implemented yet")
