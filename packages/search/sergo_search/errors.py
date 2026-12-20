"""Exceptions. Every error the caller can fix is a SearchError.

The CLI prints a SearchError as a one-line message and exits. Anything else is treated as a bug
and keeps its traceback. A FastAPI host can map the subclasses to 404, 409 and 422. They also
inherit from the standard exceptions, so existing code such as `except LookupError` still
catches them.
"""


class SearchError(Exception):
    """An error from this package that the user can fix."""


class NotFound(SearchError, LookupError):
    """No index definition, embedder or reranker has that name."""


class AlreadyExists(SearchError, ValueError):
    """An index definition, embedder or reranker with that name already exists."""


class ConfigError(SearchError, ValueError):
    """The settings are invalid, or the operation is not possible in the current state.

    An example of the latter is a definition that changed during its rebuild.
    """


class NotBuilt(SearchError):
    """No physical index has been built yet, or the remote index is gone. Run index rebuild."""


class EmbedderMismatch(SearchError):
    """The endpoint does not serve the registered model, or its vectors have another shape.

    Raised to stop before vectors from a different model get mixed in.
    """


class RerankerMismatch(SearchError):
    """The endpoint does not serve the registered reranker model, or its response differs.

    Raised to stop before results get ranked by another model's scores.
    """


class AnalyzerMismatch(ConfigError):
    """The analyzer version recorded in the definition is not the installed one.

    Raised to stop before query tokens and index tokens stop matching.
    """
