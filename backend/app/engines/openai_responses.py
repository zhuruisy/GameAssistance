"""Engine that talks to OpenAI models through the official SDK's Responses API."""

import base64
import io
import sys
import time
from collections.abc import Callable
from dataclasses import dataclass
from pathlib import Path
from typing import Literal

import openai
from openai import OpenAI

from app.config import Settings, load_settings

ImageDetail = Literal["low", "high", "auto", "original"]
ReasoningEffort = Literal["none", "minimal", "low", "medium", "high", "xhigh", "max"]

CHECK_DEVELOPER_PROMPT = "You are a concise, friendly game companion."
CHECK_USER_TEXT = "A player is about to start a game. Wish them luck in one short sentence."

VISION_DEVELOPER_PROMPT = (
    "你是一位正在陪玩家玩《The Bazaar》的朋友。请用自然的中文回复，简洁一点，1 到 2 句话。"
    "如果画面上没有写物品名字，只描述卡图样子和标价，不要猜测或编造物品名。"
)
VISION_USER_TEXT = "看看我现在这个画面，简短说一句。"


class EngineError(Exception):
    """A model call failed. The message is safe to show to the user."""


@dataclass
class ReplyResult:
    """One completed model call: text, exact model snapshot, timings, and tokens."""

    text: str
    model: str
    ttft_s: float | None
    total_s: float
    input_tokens: int
    output_tokens: int
    reasoning_tokens: int
    cached_tokens: int = 0
    cache_write_tokens: int = 0


def create_client(api_key: str) -> OpenAI:
    """Return an OpenAI client that uses ``api_key``."""
    return OpenAI(api_key=api_key)


def api_key_from(settings: Settings) -> str:
    """Return the OpenAI key, or raise ``EngineError`` if .env has none."""
    if settings.openai_api_key is None:
        raise EngineError("OPENAI_API_KEY is missing. Add it to .env.")
    return settings.openai_api_key.get_secret_value()


def default_effort_for(model: str) -> ReasoningEffort:
    """Pick the fastest supported reasoning effort for a GPT-6 family model.

    ``gpt-6.1-terra`` and ``gpt-6-luna`` default to ``medium`` on the server,
    so we explicitly pass ``none`` for low latency. ``gpt-6.2-sol`` and
    ``gpt-6.2-astra`` reject ``none``, so their fastest setting is ``low``.
    """
    if "luna" in model or "terra" in model:
        return "none"
    return "low"


def build_input(
    developer_prompt: str,
    user_text: str,
    image_bytes: bytes | None = None,
    *,
    mime_type: str = "image/jpeg",
    detail: ImageDetail = "high",
) -> list[dict]:
    """Build the Responses API ``input`` list with the developer prompt first.

    Putting fixed instructions in the leading ``developer`` message (instead of
    top-level ``instructions``) keeps the stable prefix at the front for
    GPT-6.2 prompt caching.
    """
    user_content: list[dict] = [{"type": "input_text", "text": user_text}]
    if image_bytes is not None:
        b64 = base64.b64encode(image_bytes).decode("ascii")
        user_content.append(
            {
                "type": "input_image",
                "image_url": f"data:{mime_type};base64,{b64}",
                "detail": detail,
            }
        )
    return [
        {
            "role": "developer",
            "content": [{"type": "input_text", "text": developer_prompt}],
        },
        {
            "role": "user",
            "content": user_content,
        },
    ]


def ask_once(
    client: OpenAI,
    *,
    model: str,
    developer_prompt: str,
    user_text: str,
    image_bytes: bytes | None = None,
    mime_type: str = "image/jpeg",
    detail: ImageDetail = "high",
    effort: ReasoningEffort | None = None,
    on_text_delta: Callable[[str], None] | None = None,
) -> ReplyResult:
    """Send one streamed Responses request (text-only or with one image)."""
    chosen_effort = effort if effort is not None else default_effort_for(model)
    payload = build_input(
        developer_prompt,
        user_text,
        image_bytes,
        mime_type=mime_type,
        detail=detail,
    )

    chunks: list[str] = []
    ttft_s: float | None = None
    final_response = None
    started = time.perf_counter()

    try:
        with client.responses.create(
            model=model,
            input=payload,
            reasoning={"effort": chosen_effort},
            store=False,
            stream=True,
        ) as stream:
            for event in stream:
                if event.type == "response.output_text.delta":
                    if ttft_s is None:
                        ttft_s = time.perf_counter() - started
                    chunks.append(event.delta)
                    if on_text_delta is not None:
                        on_text_delta(event.delta)
                elif event.type == "response.completed":
                    final_response = event.response
                elif event.type == "response.incomplete":
                    final_response = event.response
                elif event.type == "response.failed":
                    raise EngineError(f"OpenAI response failed: {event.response.error}")
    except openai.AuthenticationError:
        # OpenAI's own message for this error repeats part of the key, so it
        # is replaced with ours. "from None" keeps the original error out of
        # the traceback, so the key fragment does not reach logs either.
        raise EngineError(
            "OpenAI rejected the API key. Check OPENAI_API_KEY in .env."
        ) from None

    total_s = time.perf_counter() - started
    if final_response is None:
        raise EngineError("OpenAI stream ended without a completed response.")

    usage = final_response.usage
    input_tokens = usage.input_tokens if usage else 0
    output_tokens = usage.output_tokens if usage else 0
    reasoning_tokens = (
        usage.output_tokens_details.reasoning_tokens
        if usage and usage.output_tokens_details
        else 0
    )
    cached_tokens = (
        usage.input_tokens_details.cached_tokens
        if usage and usage.input_tokens_details
        else 0
    )
    cache_write_tokens = (
        usage.input_tokens_details.cache_write_tokens
        if usage and usage.input_tokens_details
        else 0
    )

    return ReplyResult(
        text="".join(chunks) or final_response.output_text,
        model=final_response.model,
        ttft_s=ttft_s,
        total_s=total_s,
        input_tokens=input_tokens,
        output_tokens=output_tokens,
        reasoning_tokens=reasoning_tokens,
        cached_tokens=cached_tokens,
        cache_write_tokens=cache_write_tokens,
    )


def _print_stats(result: ReplyResult) -> None:
    ttft_text = f"{result.ttft_s:.2f} s" if result.ttft_s is not None else "n/a"
    print(f"\nModel: {result.model}")
    print(f"Time: TTFT {ttft_text}, total {result.total_s:.2f} s")
    print(
        f"Tokens: {result.input_tokens} in "
        f"(cached {result.cached_tokens}, write {result.cache_write_tokens}), "
        f"{result.output_tokens} out ({result.reasoning_tokens} reasoning)"
    )


def check_connection() -> None:
    """Send one short text request and stream the reply, timings, and tokens."""
    settings = load_settings()
    client = create_client(api_key_from(settings))
    effort = default_effort_for(settings.openai_model)

    print(f"Asking {settings.openai_model} (effort={effort}): {CHECK_USER_TEXT}")
    print("Reply: ", end="", flush=True)
    result = ask_once(
        client,
        model=settings.openai_model,
        developer_prompt=CHECK_DEVELOPER_PROMPT,
        user_text=CHECK_USER_TEXT,
        effort=effort,
        on_text_delta=lambda chunk: print(chunk, end="", flush=True),
    )
    _print_stats(result)


def check_vision(image_path: Path, model: str | None = None, effort: ReasoningEffort | None = None) -> None:
    """Shrink one screenshot to JPEG, send it to the model, and stream the reply."""
    import cv2

    from app.encode import encode_jpeg

    image = cv2.imread(str(image_path), cv2.IMREAD_UNCHANGED)
    if image is None:
        raise SystemExit(f"Could not read an image from {image_path}")

    jpeg = encode_jpeg(image)
    settings = load_settings()
    chosen_model = model or settings.openai_model
    chosen_effort = effort if effort is not None else default_effort_for(chosen_model)
    client = create_client(api_key_from(settings))

    print(
        f"Sending {image_path.name} ({len(jpeg) / 1024:.0f} KB JPEG) to "
        f"{chosen_model} (effort={chosen_effort})..."
    )
    print("Reply: ", end="", flush=True)
    result = ask_once(
        client,
        model=chosen_model,
        developer_prompt=VISION_DEVELOPER_PROMPT,
        user_text=VISION_USER_TEXT,
        image_bytes=jpeg,
        detail="high",
        effort=chosen_effort,
        on_text_delta=lambda chunk: print(chunk, end="", flush=True),
    )
    _print_stats(result)


def main() -> None:
    # When output goes to a pipe or a file instead of a console window, Windows
    # Python encodes it with the system code page (such as cp1252), which
    # cannot encode Chinese. UTF-8 can encode every character.
    if isinstance(sys.stdout, io.TextIOWrapper):
        sys.stdout.reconfigure(encoding="utf-8")

    if len(sys.argv) > 4:
        print(
            "Usage: uv --directory backend run python -m app.engines.openai_responses "
            "[image_path] [model] [effort]"
        )
        raise SystemExit(1)

    try:
        if len(sys.argv) == 1:
            check_connection()
        else:
            image_path = Path(sys.argv[1])
            model = sys.argv[2] if len(sys.argv) >= 3 else None
            effort = sys.argv[3] if len(sys.argv) == 4 else None
            check_vision(image_path, model=model, effort=effort)  # type: ignore[arg-type]
    except EngineError as err:
        # On the command line, end with one readable line instead of a traceback.
        raise SystemExit(str(err))


if __name__ == "__main__":
    main()
