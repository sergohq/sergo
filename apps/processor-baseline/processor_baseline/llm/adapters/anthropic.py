"""The Anthropic API style: Claude, through the Anthropic SDK. A PDF is a document block and a
picture an image block. A refusal arrives as stop_reason "refusal"."""

import anthropic

from processor_baseline.llm.adapters import base
from sergo_processor.processor import Model, RateLimited


async def read_page(model: Model, part: base.Part, prompt: str, max_tokens: int) -> base.Reply:
    client = anthropic.AsyncAnthropic(api_key=base.key_for(model), base_url=model.endpoint,
                                      max_retries=base.sdk_retries())
    try:
        res = await client.messages.create(
            model=model.name,
            max_tokens=max_tokens,
            messages=[{"role": "user", "content": [_page_block(part),
                                                   {"type": "text", "text": prompt}]}],
        )
    except anthropic.RateLimitError as exc:
        raise RateLimited(str(exc), base.retry_after(exc.response.headers)) from None
    except anthropic.APIStatusError as exc:
        raise base.status_error(model, part, exc.status_code, exc.message) from None
    except (anthropic.APIConnectionError, anthropic.APITimeoutError) as exc:
        raise base.unreachable(model, exc) from None
    finally:
        await client.close()
    text = "".join(b.text for b in res.content if getattr(b, "type", "") == "text")
    return base.Reply(text, res.usage.input_tokens, res.usage.output_tokens,
                      res.stop_reason == "refusal", cut=res.stop_reason == "max_tokens")


def _page_block(part: base.Part) -> dict:
    if part.kind == "pdf":
        return {"type": "document",
                "source": {"type": "base64", "media_type": "application/pdf", "data": part.data}}
    return {"type": "image",
            "source": {"type": "base64", "media_type": "image/png", "data": part.data}}
