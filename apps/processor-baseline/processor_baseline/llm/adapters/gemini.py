"""The Gemini API style (google-genai SDK). PDFs and pictures both go as inline_data. A refusal is a
safety or recitation block: a finish_reason such as SAFETY or RECITATION, or a block_reason in
prompt_feedback."""

import base64
import re

import httpx
from google import genai
from google.genai import errors as genai_errors
from google.genai import types as genai_types

from processor_baseline.llm.adapters import base
from sergo_processor.processor import Model, RateLimited

# Reasons for stopping without an answer that are policy or copyright blocks. Resending gives the
# same result, so they count as refusals.
DECLINED = {"SAFETY", "RECITATION", "BLOCKLIST", "PROHIBITED_CONTENT", "SPII", "IMAGE_SAFETY",
            "IMAGE_PROHIBITED_CONTENT", "IMAGE_RECITATION", "LANGUAGE"}
# Statuses the SDK resends on: its defaults without 429. The SDK does not look at RetryInfo in the
# body and resends after 1 to 2 seconds, which is sure to get another 429 and only uses up quota. A
# 429 goes straight to RateLimited, so the job waits as long as RetryInfo says.
_SDK_RETRY_CODES = [408, 500, 502, 503, 504]


async def read_page(model: Model, part: base.Part, prompt: str, max_tokens: int) -> base.Reply:
    # In this SDK, attempts includes the first call. The +1 gives it the same meaning as max_retries
    # in the other adapters.
    options = genai_types.HttpOptions(
        base_url=model.endpoint,
        retry_options=genai_types.HttpRetryOptions(attempts=base.sdk_retries() + 1,
                                                   http_status_codes=_SDK_RETRY_CODES))
    client = genai.Client(api_key=base.key_for(model), http_options=options).aio
    mime = "application/pdf" if part.kind == "pdf" else "image/png"
    try:
        res = await client.models.generate_content(
            model=model.name,
            contents=[genai_types.Part.from_bytes(data=base64.b64decode(part.data), mime_type=mime),
                      prompt],
            config=genai_types.GenerateContentConfig(max_output_tokens=max_tokens),
        )
    except genai_errors.APIError as exc:
        if exc.code == 429:
            raise RateLimited(str(exc), _retry_delay(exc)) from None
        raise base.status_error(model, part, exc.code, exc.message or str(exc.status)) from None
    except httpx.HTTPError as exc:
        raise base.unreachable(model, exc) from None
    finally:
        await client.aclose()
    return _reply(res)


def _reply(res: genai_types.GenerateContentResponse) -> base.Reply:
    usage = res.usage_metadata
    # Thinking tokens are billed as output too
    used_in = (usage.prompt_token_count or 0) if usage else 0
    used_out = (usage.candidates_token_count or 0) + (usage.thoughts_token_count or 0) \
        if usage else 0
    blocked = res.prompt_feedback is not None and res.prompt_feedback.block_reason is not None
    candidate = res.candidates[0] if res.candidates else None
    reason = candidate.finish_reason.value if candidate and candidate.finish_reason else ""
    text = "".join(p.text for p in (candidate.content.parts or []) if p.text and not p.thought) \
        if candidate and candidate.content else ""
    return base.Reply(text, used_in, used_out, refused=blocked or reason in DECLINED,
                      cut=reason == "MAX_TOKENS")


def _retry_delay(exc: genai_errors.APIError) -> float | None:
    """Returns how long a 429 says to wait. Gemini puts it in RetryInfo ("34s") in the body, not in
    a retry-after header."""
    body = exc.details if isinstance(exc.details, dict) else {}
    for d in (body.get("error") or {}).get("details") or []:
        if str(d.get("@type", "")).endswith("RetryInfo"):
            m = re.match(r"^([\d.]+)s$", str(d.get("retryDelay", "")))
            if m:
                return float(m.group(1))
    return base.retry_after(exc.response.headers if exc.response is not None else None)
