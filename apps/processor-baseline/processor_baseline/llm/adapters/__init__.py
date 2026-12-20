"""Model calls: (one page, prompt) → (text, usage). One adapter module per API style (`model.api`),
each with the same read_page; base holds what they share.

A page goes as a one-page PDF or as a PNG picture (Part). How a PDF is accepted differs by API:

- openai: OpenAI and OpenAI-compatible servers (vLLM, in-house serving, the fake provider for
  tests). A refusal cannot be detected. A PDF only goes through input_file of the Responses API
  (the file part of chat/completions requires a file_id). A picture goes through
  chat/completions, which is all that most compatible servers have
- anthropic: Claude, through the Anthropic SDK. A refusal arrives as stop_reason "refusal". A
  PDF is a document block
- gemini: the Gemini API (google-genai SDK). PDFs and pictures both go as inline_data. A refusal
  is a safety or recitation block (finish_reason SAFETY, RECITATION and so on, or block_reason
  in prompt_feedback)

Failures are mapped to the three that job.run knows. A 429 becomes RateLimited (no attempt is used).
A refused key, a missing model or a malformed request becomes Reject. Any other server error,
timeout or dropped connection becomes Retry. The SDK's own retries run first, except that for Gemini
the SDK does not resend a 429, because it cannot read how long to wait. OpenAI also answers 429 when
the account has no credits left. Waiting does not fix that, so it is a Reject: as RateLimited the
job would stay Queued forever.
"""

from processor_baseline.llm.adapters import anthropic, gemini, openai
from processor_baseline.llm.adapters.base import NotAccepted, Part, Reply, key_for
from sergo_processor.processor import Model, Reject

_ADAPTERS = {"openai": openai, "anthropic": anthropic, "gemini": gemini}


async def read_page(model: Model, part: Part, prompt: str, max_tokens: int) -> Reply:
    """Has the model read one page. Raises NotAccepted when it does not take the page as a PDF."""
    adapter = _ADAPTERS.get(model.api)
    if adapter is None:
        raise Reject(f"Unknown model API {model.api!r}")
    return await adapter.read_page(model, part, prompt, max_tokens)


__all__ = ["NotAccepted", "Part", "Reply", "key_for", "read_page"]
