"""The log prefix `[job 123 doc abc]`, added even when processor code and format libraries use a
plain logger. A helper.

Setting `job_context` to (job_id, document_id) prefixes the log lines of that coroutine. It is a
context variable, so each coroutine sees its own value, and functions run through
asyncio.to_thread inherit it.
"""

import contextvars
import logging

job_context: contextvars.ContextVar[tuple[int, str] | None] = contextvars.ContextVar(
    "job_context", default=None
)


class JobPrefixFilter(logging.Filter):
    def filter(self, record: logging.LogRecord) -> bool:
        ctx = job_context.get()
        record.job = f"[job {ctx[0]} doc {ctx[1]}] " if ctx else ""
        return True


def configure_logging(level: str = "INFO") -> None:
    handler = logging.StreamHandler()
    handler.addFilter(JobPrefixFilter())
    handler.setFormatter(logging.Formatter("%(asctime)s %(levelname)s %(name)s %(job)s%(message)s"))
    logging.basicConfig(level=level, handlers=[handler], force=True)
