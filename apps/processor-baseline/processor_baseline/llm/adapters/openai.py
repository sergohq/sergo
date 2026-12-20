"""The OpenAI API style: OpenAI itself and OpenAI-compatible servers (vLLM, in-house serving, the
fake provider for tests). A PDF goes to the Responses API and a picture to chat/completions."""

import openai

from processor_baseline.llm.adapters import base
from sergo_processor.processor import Model, RateLimited, Reject

# The 429s that mean the balance or quota is used up, named in error.code or error.type
NO_CREDITS = {"insufficient_quota", "credit_balance_exhausted"}


async def read_page(model: Model, part: base.Part, prompt: str, max_tokens: int) -> base.Reply:
    client = openai.AsyncOpenAI(api_key=base.key_for(model), base_url=model.endpoint,
                                max_retries=base.sdk_retries())
    ask = _responses if part.kind == "pdf" else _chat_completions
    try:
        return await _mapping_failures(model, part, ask(client, model, part, prompt, max_tokens))
    finally:
        await client.close()


async def _chat_completions(client: openai.AsyncOpenAI, model: Model, part: base.Part,
                            prompt: str, max_tokens: int) -> base.Reply:
    res = await client.chat.completions.create(
        model=model.name,
        max_tokens=max_tokens,
        messages=[{"role": "user", "content": [
            {"type": "text", "text": prompt},
            {"type": "image_url", "image_url": {"url": f"data:image/png;base64,{part.data}"}},
        ]}],
    )
    usage = res.usage
    choice = res.choices[0]
    return base.Reply(choice.message.content or "",
                      usage.prompt_tokens if usage else 0, usage.completion_tokens if usage else 0,
                      cut=choice.finish_reason == "length")


async def _responses(client: openai.AsyncOpenAI, model: Model, part: base.Part,
                     prompt: str, max_tokens: int) -> base.Reply:
    res = await client.responses.create(
        model=model.name,
        max_output_tokens=max_tokens,
        input=[{"role": "user", "content": [
            {"type": "input_text", "text": prompt},
            {"type": "input_file", "filename": "page.pdf",
             "file_data": f"data:application/pdf;base64,{part.data}"},
        ]}],
    )
    usage = res.usage
    return base.Reply(res.output_text or "",
                      usage.input_tokens if usage else 0, usage.output_tokens if usage else 0,
                      cut=res.status == "incomplete")


async def _mapping_failures(model: Model, part: base.Part, call) -> base.Reply:
    """Awaits the call and turns the SDK's exceptions into the failures job.run knows."""
    try:
        return await call
    except openai.RateLimitError as exc:
        if NO_CREDITS & {exc.code, exc.type}:
            # Waiting does not bring credits back: as RateLimited the job would stay Queued forever
            reason = exc.code if exc.code in NO_CREDITS else exc.type
            raise Reject(f"{model.provider} has no credits left ({reason}) — "
                         "add credits with the provider, then process again") from None
        raise RateLimited(str(exc), base.retry_after(exc.response.headers)) from None
    except openai.APIStatusError as exc:
        raise base.status_error(model, part, exc.status_code, exc.message) from None
    except (openai.APIConnectionError, openai.APITimeoutError) as exc:
        raise base.unreachable(model, exc) from None
