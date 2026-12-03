"""Engine that talks to Gemini models through Google's official google-genai SDK.

It uses the Gemini Developer API with a Google AI Studio API key, not Vertex
AI. Every call is stateless: the system prompt, the text and the optional
image are sent in full each time, and the SDK keeps no conversation between
calls.

Data use depends on the key's tier, not on a request option. Google's
pricing page says content sent on the free tier is used to improve its
products, and content sent on the paid tier is not.
"""

import argparse
import io
import sys
import time
from collections.abc import Callable
from dataclasses import dataclass
from pathlib import Path
from typing import Literal, get_args

from google import genai
from google.genai import errors, types

from app.config import Settings, load_settings

ThinkingLevel = Literal["minimal", "low", "medium", "high", "xhigh"]
MediaResolution = Literal["low", "medium", "high", "ultra_high"]

CHECK_SYSTEM_PROMPT = "You are a concise, friendly game companion."
CHECK_USER_TEXT = "A player is about to start a game. Wish them luck in one short sentence."

# The same prompts as the OpenAI engine, so replies from the two can be compared.
VISION_SYSTEM_PROMPT = (
    "你是一位正在陪玩家玩《The Bazaar》的朋友。请用自然的中文回复，简洁一点，1 到 2 句话。"
    "如果画面上没有写物品名字，只描述卡图样子和标价，不要猜测或编造物品名。"
)
VISION_USER_TEXT = "看看我现在这个画面，简短说一句。"


class EngineError(Exception):
    """A model call failed. The message is safe to show to the user."""


@dataclass
class ReplyResult:
    """One completed model call: text, exact model version, timings, and tokens.

    The fields match the OpenAI engine's ``ReplyResult`` so the two can be
    compared, plus ``image_tokens``. ``output_tokens`` includes the thinking
    tokens, as OpenAI's does, because both are billed as output.
    """

    text: str
    model: str
    ttft_s: float | None
    total_s: float
    input_tokens: int
    output_tokens: int
    reasoning_tokens: int
    cached_tokens: int = 0
    image_tokens: int = 0


def create_client(api_key: str) -> genai.Client:
    """Return a Gemini Developer API client that uses ``api_key``."""
    return genai.Client(api_key=api_key)


def api_key_from(settings: Settings) -> str:
    """Return the Gemini key, or raise ``EngineError`` if .env has none."""
    if settings.gemini_api_key is None:
        raise EngineError("GEMINI_API_KEY is missing. Add it to .env.")
    return settings.gemini_api_key.get_secret_value()


def default_thinking_for(model: str) -> ThinkingLevel:
    """Pick the lowest thinking level a Gemini 3 or 4 model accepts.

    Thinking cannot be switched off on these models. ``minimal`` is the
    lowest level for Flash-Lite and most Flash models, but Gemini 4, Pro,
    ``gemini-3.7-flash`` and ``gemini-3.8-flash`` reject it, so their lowest
    is ``low``. This comes from Google's thinking guide, read on 2026-12-02,
    except for ``gemini-3.7-flash``, which the guide does not list: it
    rejected ``minimal`` when tried that day.
    """
    if (
        model.startswith("gemini-4")
        or "pro" in model
        or "3.7-flash" in model
        or "3.8-flash" in model
    ):
        return "low"
    return "minimal"


def build_contents(
    user_text: str,
    image_bytes: bytes | None = None,
    *,
    mime_type: str = "image/jpeg",
    media_resolution: MediaResolution | None = None,
) -> list[types.Content]:
    """Build the one user turn: the image first if there is one, then the text.

    Google's guide recommends putting a single image before the text.
    ``media_resolution`` sets how many tokens the image costs. On Gemini 3
    and 4 that is low 280, medium 560, high 1120 and ultra_high 2240, and
    ``None`` leaves it to the server, which uses 1120. Unlike OpenAI, the
    count does not depend on the image's pixel size.
    """
    parts: list[types.Part] = []
    if image_bytes is not None:
        level = f"MEDIA_RESOLUTION_{media_resolution.upper()}" if media_resolution else None
        parts.append(
            types.Part.from_bytes(data=image_bytes, mime_type=mime_type, media_resolution=level)
        )
    parts.append(types.Part.from_text(text=user_text))
    return [types.Content(role="user", parts=parts)]


def _describe_api_error(err: errors.APIError) -> str:
    """Turn an SDK error into one readable line.

    Google's error replies do not repeat the API key (checked on 2026-12-02
    with a fake key), so the server's own message is safe to show. A bad key
    comes back as 400 INVALID_ARGUMENT with the reason API_KEY_INVALID.
    """
    if "API_KEY_INVALID" in str(err.details):
        return "Gemini rejected the API key. Check GEMINI_API_KEY in .env."
    return f"Gemini request failed: {err.code} {err.status}: {err.message}"


def ask_once(
    client: genai.Client,
    *,
    model: str,
    system_prompt: str,
    user_text: str,
    image_bytes: bytes | None = None,
    mime_type: str = "image/jpeg",
    media_resolution: MediaResolution | None = None,
    thinking: ThinkingLevel | None = None,
    on_text_delta: Callable[[str], None] | None = None,
) -> ReplyResult:
    """Send one streamed generate_content request (text-only or with one image)."""
    chosen_thinking = thinking if thinking is not None else default_thinking_for(model)
    contents = build_contents(
        user_text,
        image_bytes,
        mime_type=mime_type,
        media_resolution=media_resolution,
    )
    config = types.GenerateContentConfig(
        system_instruction=system_prompt,
        thinking_config=types.ThinkingConfig(thinking_level=chosen_thinking),
    )

    chunks: list[str] = []
    ttft_s: float | None = None
    usage: types.GenerateContentResponseUsageMetadata | None = None
    model_version: str | None = None
    finish_reason: types.FinishReason | None = None
    started = time.perf_counter()

    try:
        for chunk in client.models.generate_content_stream(
            model=model,
            contents=contents,
            config=config,
        ):
            if chunk.prompt_feedback and chunk.prompt_feedback.block_reason:
                raise EngineError(
                    f"Gemini blocked the prompt: {chunk.prompt_feedback.block_reason}"
                )
            # .text joins the chunk's text parts and skips thinking parts.
            text = chunk.text
            if text:
                if ttft_s is None:
                    ttft_s = time.perf_counter() - started
                chunks.append(text)
                if on_text_delta is not None:
                    on_text_delta(text)
            # Token counts and the model version can arrive on any chunk, and
            # the last chunk has the final totals, so keep the newest ones.
            if chunk.usage_metadata is not None:
                usage = chunk.usage_metadata
            if chunk.model_version:
                model_version = chunk.model_version
            if chunk.candidates and chunk.candidates[0].finish_reason:
                finish_reason = chunk.candidates[0].finish_reason
    except errors.APIError as err:
        raise EngineError(_describe_api_error(err)) from err

    total_s = time.perf_counter() - started
    text = "".join(chunks)
    if not text and finish_reason != types.FinishReason.STOP:
        raise EngineError(f"Gemini returned no text (finish reason: {finish_reason}).")

    if usage is None:
        usage = types.GenerateContentResponseUsageMetadata()
    thinking_tokens = usage.thoughts_token_count or 0
    image_tokens = sum(
        detail.token_count or 0
        for detail in usage.prompt_tokens_details or []
        if detail.modality == types.MediaModality.IMAGE
    )

    return ReplyResult(
        text=text,
        model=model_version or model,
        ttft_s=ttft_s,
        total_s=total_s,
        input_tokens=usage.prompt_token_count or 0,
        output_tokens=(usage.candidates_token_count or 0) + thinking_tokens,
        reasoning_tokens=thinking_tokens,
        cached_tokens=usage.cached_content_token_count or 0,
        image_tokens=image_tokens,
    )


def _print_stats(result: ReplyResult) -> None:
    ttft_text = f"{result.ttft_s:.2f} s" if result.ttft_s is not None else "n/a"
    print(f"\nModel: {result.model}")
    print(f"Time: TTFT {ttft_text}, total {result.total_s:.2f} s")
    print(
        f"Tokens: {result.input_tokens} in "
        f"(image {result.image_tokens}, cached {result.cached_tokens}), "
        f"{result.output_tokens} out ({result.reasoning_tokens} thinking)"
    )


def list_models() -> None:
    """Print every model this key can call with generate_content."""
    settings = load_settings()
    client = create_client(api_key_from(settings))
    try:
        # The list arrives page by page while it is iterated, so the requests
        # happen inside this comprehension and must stay inside the try.
        models = [
            m for m in client.models.list() if "generateContent" in (m.supported_actions or [])
        ]
    except errors.APIError as err:
        raise EngineError(_describe_api_error(err)) from err

    for m in sorted(models, key=lambda m: m.name or ""):
        name = (m.name or "").removeprefix("models/")
        print(f"{name:40} {m.display_name or ''}")


def check_connection(model: str | None = None, thinking: ThinkingLevel | None = None) -> None:
    """Send one short text request and stream the reply, timings, and tokens."""
    settings = load_settings()
    client = create_client(api_key_from(settings))
    chosen_model = model or settings.gemini_model
    chosen_thinking = thinking or default_thinking_for(chosen_model)

    print(f"Asking {chosen_model} (thinking={chosen_thinking}): {CHECK_USER_TEXT}")
    print("Reply: ", end="", flush=True)
    result = ask_once(
        client,
        model=chosen_model,
        system_prompt=CHECK_SYSTEM_PROMPT,
        user_text=CHECK_USER_TEXT,
        thinking=chosen_thinking,
        on_text_delta=lambda chunk: print(chunk, end="", flush=True),
    )
    _print_stats(result)


def check_vision(
    image_path: Path,
    model: str | None = None,
    thinking: ThinkingLevel | None = None,
    media_resolution: MediaResolution | None = None,
) -> None:
    """Shrink one screenshot to JPEG, send it to the model, and stream the reply."""
    import cv2

    from app.encode import encode_jpeg

    image = cv2.imread(str(image_path), cv2.IMREAD_UNCHANGED)
    if image is None:
        raise SystemExit(f"Could not read an image from {image_path}")

    jpeg = encode_jpeg(image)
    settings = load_settings()
    client = create_client(api_key_from(settings))
    chosen_model = model or settings.gemini_model
    chosen_thinking = thinking or default_thinking_for(chosen_model)

    print(
        f"Sending {image_path.name} ({len(jpeg) / 1024:.0f} KB JPEG) to "
        f"{chosen_model} (thinking={chosen_thinking}, "
        f"resolution={media_resolution or 'server default'})..."
    )
    print("Reply: ", end="", flush=True)
    result = ask_once(
        client,
        model=chosen_model,
        system_prompt=VISION_SYSTEM_PROMPT,
        user_text=VISION_USER_TEXT,
        image_bytes=jpeg,
        media_resolution=media_resolution,
        thinking=chosen_thinking,
        on_text_delta=lambda chunk: print(chunk, end="", flush=True),
    )
    _print_stats(result)


def main() -> None:
    # When output goes to a pipe or a file instead of a console window, Windows
    # Python encodes it with the system code page (such as cp1252), which
    # cannot encode Chinese. UTF-8 can encode every character.
    if isinstance(sys.stdout, io.TextIOWrapper):
        sys.stdout.reconfigure(encoding="utf-8")

    parser = argparse.ArgumentParser(
        prog="uv --directory backend run python -m app.engines.gemini",
        description=(
            "Check the Gemini engine. With no image, send one short sentence. "
            "With an image, send that one frame with a fixed prompt."
        ),
    )
    parser.add_argument(
        "image", nargs="?", type=Path, help="screenshot to send, relative to backend/"
    )
    parser.add_argument("--model", help="model ID (default: GEMINI_MODEL from .env)")
    parser.add_argument(
        "--thinking",
        choices=get_args(ThinkingLevel),
        help="thinking level (default: the lowest the model accepts)",
    )
    parser.add_argument(
        "--resolution",
        choices=get_args(MediaResolution),
        help="image token budget (default: the server's, 1120 tokens on Gemini 3 and 4)",
    )
    parser.add_argument(
        "--list-models",
        action="store_true",
        help="list the models this key can use, then exit",
    )
    args = parser.parse_args()
    if args.resolution and args.image is None:
        parser.error("--resolution only applies when an image is given")

    try:
        if args.list_models:
            list_models()
        elif args.image is None:
            check_connection(model=args.model, thinking=args.thinking)
        else:
            check_vision(
                args.image,
                model=args.model,
                thinking=args.thinking,
                media_resolution=args.resolution,
            )
    except EngineError as err:
        # On the command line, end with one readable line instead of a traceback.
        raise SystemExit(str(err))


if __name__ == "__main__":
    main()
