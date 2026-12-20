"""What the adapters share: the page that is sent and the reply that comes back, the provider's key,
and how an HTTP status becomes one of the failures job.run knows."""

import os
from dataclasses import dataclass

from sergo_processor import sealed
from sergo_processor.processor import Model, Reject, Retry

# The same failure on every try: fail at once
FINAL = {400, 401, 403, 404, 422}
# When a PDF was sent, these mean the format was not accepted (or there is no Responses API), not
# that the key is wrong. The page is sent again as a picture.
NOT_ACCEPTED = {400, 404, 415, 422}


class NotAccepted(Exception):
    """This provider or model does not take PDF pages. The caller sends a picture instead."""


@dataclass(frozen=True)
class Part:
    """One page, as it is sent."""

    kind: str  # "pdf" or "png"
    data: str  # base64


@dataclass(frozen=True)
class Reply:
    text: str
    input_tokens: int
    output_tokens: int
    refused: bool = False
    cut: bool = False  # cut off at the output cap


def key_for(model: Model) -> str:
    """Returns the provider's key. It arrives sealed on the job, put there at approval (the key
    entered in Admin › Models).

    An OpenAI-compatible server can run without a key. The SDK does not accept an empty key, so any
    value is passed.
    """
    if model.key:
        try:
            return sealed.unseal(model.key)
        except sealed.NoMasterKey as exc:
            raise Reject(f"Can't read the key of provider {model.provider} ({exc}) — "
                         "enter it again in Admin › Models") from None
    if model.api == "openai" and model.endpoint:
        return "none"
    raise Reject(f"No API key for provider {model.provider} — add it in Admin › Models")


def sdk_retries() -> int:
    """Returns how often an SDK resends a failed request by itself, before the failure reaches the
    job."""
    return int(os.environ.get("SERGO_AI_SDK_RETRIES", "2"))


def retry_after(headers) -> float | None:
    """Returns the seconds a retry-after header says to wait, or None without a usable one."""
    try:
        return float(headers.get("retry-after")) if headers and headers.get("retry-after") else None
    except ValueError:
        return None


def status_error(model: Model, part: Part, status: int, message: str) -> Exception:
    """Returns the failure for an HTTP error status other than a 429."""
    if part.kind == "pdf" and status in NOT_ACCEPTED:
        return NotAccepted(f"{model.provider} didn't take a PDF page ({status}): {message}")
    if status in FINAL:
        return Reject(f"{model.provider} refused the request ({status}): {message}")
    return Retry(f"{model.provider} error {status}")


def unreachable(model: Model, exc: Exception) -> Retry:
    """Returns the failure for a dropped connection or a timeout."""
    return Retry(f"{model.provider} unreachable: {exc}")
