"""Manual smoke-test CLI for the configured model engine.

Keeps connection checks, single-frame vision checks and Gemini model listing
out of ``app/engines/`` so the production engine modules stay focused and easy
to read.

Run from the repository root:

    uv --directory backend run python -m experiments.check_engine
    uv --directory backend run python -m experiments.check_engine --list-models
    uv --directory backend run python -m experiments.check_engine captures/20261130-032042.png
    uv --directory backend run python -m experiments.check_engine captures/20261130-032042.png --tier strong
    uv --directory backend run python -m experiments.check_engine --engine openrouter
    uv --directory backend run python -m experiments.check_engine --engine openai
"""

import argparse
import asyncio
import io
import sys
from pathlib import Path
from typing import get_args

from app.config import EngineName, GeminiResolution, load_settings
from app.engines import (
    Engine,
    EngineError,
    EngineRequest,
    ReplyResult,
    Tier,
    collect_stream,
    create_engine,
)

CHECK_INSTRUCTIONS = "You are a concise, friendly game companion."
CHECK_USER_TEXT = "A player is about to start a game. Wish them luck in one short sentence."

VISION_INSTRUCTIONS = (
    "你是一位正在陪玩家玩《The Bazaar》的朋友。请用自然的中文回复，简洁一点，1 到 2 句话。"
    "如果画面上没有写物品名字，只描述卡图样子和标价，不要猜测或编造物品名。"
)
VISION_USER_TEXT = "看看我现在这个画面，简短说一句。"

THINKING_CHOICES = ("minimal", "low", "medium", "high", "xhigh")
EFFORT_CHOICES = ("none", "minimal", "low", "medium", "high", "xhigh", "max")


def print_stats(result: ReplyResult) -> None:
    ttft_text = f"{result.ttft_s:.2f} s" if result.ttft_s is not None else "n/a"
    print(f"\nModel: {result.model}")
    print(f"Time: TTFT {ttft_text}, total {result.total_s:.2f} s")
    details: list[str] = []
    if result.image_tokens:
        details.append(f"image {result.image_tokens}")
    details.append(f"cached {result.cached_tokens}")
    if result.cache_write_tokens:
        details.append(f"write {result.cache_write_tokens}")
    print(
        f"Tokens: {result.input_tokens} in ({', '.join(details)}), "
        f"{result.output_tokens} out ({result.reasoning_tokens} reasoning)"
    )


def list_gemini_models() -> None:
    """Print every Gemini model the current API key can call with generateContent."""
    from google import genai
    from google.genai import errors

    from app.engines.gemini import _describe_api_error, _describe_unexpected_error, api_key_from

    settings = load_settings()
    client = genai.Client(api_key=api_key_from(settings))
    try:
        models = [
            m for m in client.models.list() if "generateContent" in (m.supported_actions or [])
        ]
    except errors.APIError as err:
        raise EngineError(_describe_api_error(err)) from err
    except Exception as err:
        raise EngineError(_describe_unexpected_error(err)) from err

    for m in sorted(models, key=lambda m: m.name or ""):
        name = (m.name or "").removeprefix("models/")
        print(f"{name:40} {m.display_name or ''}")


def build_engine(args: argparse.Namespace) -> Engine:
    """Load settings, apply any temporary CLI overrides, and create the engine."""
    settings = load_settings()
    if args.engine:
        settings.engine = args.engine

    if args.model:
        if settings.engine == "openrouter":
            if args.tier == "strong":
                settings.openrouter_strong_model = args.model
            elif args.tier == "medium":
                settings.openrouter_medium_model = args.model
            elif args.tier == "utility":
                settings.openrouter_utility_model = args.model
            else:
                settings.openrouter_model = args.model
        elif settings.engine == "gemini":
            if args.tier == "strong":
                settings.gemini_strong_model = args.model
            elif args.tier == "medium":
                settings.gemini_medium_model = args.model
            elif args.tier == "utility":
                settings.gemini_utility_model = args.model
            else:
                settings.gemini_model = args.model
        elif settings.engine == "openai":
            if args.tier == "strong":
                settings.openai_strong_model = args.model
            elif args.tier == "medium":
                settings.openai_medium_model = args.model
            else:
                settings.openai_model = args.model

    engine = create_engine(settings)

    # Apply optional Gemini thinking/resolution or OpenAI effort overrides.
    if settings.engine == "gemini" and hasattr(engine, "fast_model"):
        if args.tier == "strong":
            if args.thinking:
                engine.strong_thinking = args.thinking  # type: ignore[attr-defined]
            if args.resolution:
                engine.strong_resolution = args.resolution  # type: ignore[attr-defined]
        elif args.tier == "medium":
            if args.thinking:
                engine.medium_thinking = args.thinking  # type: ignore[attr-defined]
            if args.resolution:
                engine.medium_resolution = args.resolution  # type: ignore[attr-defined]
        elif args.tier == "utility":
            if args.thinking:
                engine.utility_thinking = args.thinking  # type: ignore[attr-defined]
            if args.resolution:
                engine.fast_resolution = args.resolution  # type: ignore[attr-defined]
        else:
            if args.thinking:
                engine.fast_thinking = args.thinking  # type: ignore[attr-defined]
            if args.resolution:
                engine.fast_resolution = args.resolution  # type: ignore[attr-defined]
    elif settings.engine == "openai":
        if args.tier == "strong" and args.effort:
            engine.strong_effort = args.effort  # type: ignore[attr-defined]
        elif args.tier == "medium" and args.effort:
            engine.medium_effort = args.effort  # type: ignore[attr-defined]
        elif args.effort:
            engine.fast_effort = args.effort  # type: ignore[attr-defined]

    return engine


async def run_check(args: argparse.Namespace) -> None:
    engine = build_engine(args)
    try:
        if args.image is None:
            print(f"Checking text connection (tier={args.tier}): {CHECK_USER_TEXT}")
            request = EngineRequest(
                instructions=CHECK_INSTRUCTIONS,
                text=CHECK_USER_TEXT,
                tier=args.tier,
            )
        else:
            import cv2

            from app.encode import encode_jpeg

            image = cv2.imread(str(args.image), cv2.IMREAD_UNCHANGED)
            if image is None:
                raise SystemExit(f"Could not read an image from {args.image}")
            jpeg = encode_jpeg(image)
            print(
                f"Sending {args.image.name} ({len(jpeg) / 1024:.0f} KB JPEG, tier={args.tier})..."
            )
            request = EngineRequest(
                instructions=VISION_INSTRUCTIONS,
                text=VISION_USER_TEXT,
                images=[jpeg],
                tier=args.tier,
            )

        print("Reply: ", end="", flush=True)
        result = await collect_stream(
            engine.stream(request),
            on_text_delta=lambda chunk: print(chunk, end="", flush=True),
        )
    finally:
        await engine.aclose()

    print_stats(result)


def parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser(
        prog="uv --directory backend run python -m experiments.check_engine",
        description=(
            "Smoke-test the configured async engine. Without an image, runs a "
            "short text check; with an image, sends one JPEG frame."
        ),
    )
    parser.add_argument(
        "image", nargs="?", type=Path, help="screenshot to send, relative to backend/"
    )
    parser.add_argument(
        "--engine",
        choices=get_args(EngineName),
        help="engine to test (default: ENGINE from .env / config.py)",
    )
    parser.add_argument(
        "--tier",
        choices=get_args(Tier),
        default="fast",
        help="utility, fast (companion), medium (tactical), or strong (macro coach)",
    )
    parser.add_argument("--model", help="override model ID for the chosen tier")
    parser.add_argument(
        "--resolution",
        choices=get_args(GeminiResolution),
        help="Gemini image token budget (only applies with an image)",
    )
    parser.add_argument(
        "--thinking",
        choices=THINKING_CHOICES,
        help="Gemini thinking level override",
    )
    parser.add_argument(
        "--effort",
        choices=EFFORT_CHOICES,
        help="OpenAI reasoning effort override",
    )
    parser.add_argument(
        "--list-models",
        action="store_true",
        help="list Gemini models available to GEMINI_API_KEY, then exit",
    )
    args = parser.parse_args()
    if args.resolution and args.image is None:
        parser.error("--resolution only applies when an image is given")
    return args


def main() -> None:
    if isinstance(sys.stdout, io.TextIOWrapper):
        sys.stdout.reconfigure(encoding="utf-8")

    args = parse_args()
    try:
        if args.list_models:
            list_gemini_models()
        else:
            asyncio.run(run_check(args))
    except EngineError as err:
        raise SystemExit(str(err))


if __name__ == "__main__":
    main()
