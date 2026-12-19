"""Send the same screenshots to several models and compare the replies.

Task 005: round 1 picked among OpenAI models for commentary. After the OpenAI
credit expired on 2026-12-02, the script also takes Gemini models, so the same
comparison can pick a Gemini model and its media resolution.

The engine is chosen from each model's name: ``gpt-...`` goes to the OpenAI
engine, and ``gemini-...`` and ``gemma-...`` go to the Gemini engine. One run
can mix both, and it only needs the API keys of the engines it uses.

Each combination of image, size, image setting, prompt and model is sent
exactly once. Sending the same image again could hit the provider's prompt
cache and look faster than real use, where every frame is new. Before the
image calls, each model gets one text-only request per prompt. That warms up
the connection without caching any image, and its token count is subtracted
from the image calls to show what the image itself costs.

The image setting is ``detail`` for OpenAI models (``--details``) and the
media resolution for Gemini models (``--resolutions``). Reasoning is not
varied: each model uses the fastest setting it accepts, which is the
reasoning effort for OpenAI and the thinking level for Gemini.

Run from the repository root:

    uv --directory backend run python -m experiments.compare_models
    uv --directory backend run python -m experiments.compare_models --models gemini-3.5-flash-lite gemini-3.8-flash --prompts comment
    uv --directory backend run python -m experiments.compare_models --models gemini-3.5-flash-lite --resolutions low medium high

The report is written to backend/captures/compare-<time>.md.
"""

import argparse
import asyncio
import io
import sys
import time
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Literal, get_args

import cv2

from app.capture import CAPTURES_DIR
from app.config import load_settings
from app.encode import DEFAULT_MAX_SIDE, encode_jpeg
from app.engines import EngineError, EngineRequest, ReplyResult, collect_stream
from app.engines import gemini, openai_responses

Provider = Literal["openai", "gemini"]

# The default run compares every Gemini API model that reads images and
# writes text, from `--list-models` on 2026-12-02. Left out: the Nano Banana
# models (they make images), the antigravity and deep-research agents, the
# 2.5 models (deprecated, routed to 3.x), and gemini-omni-flash-preview,
# which only answers through the Interactions API, not generate_content.
# Pass --models gpt-6-luna gpt-6.2-sol to compare OpenAI models instead, or
# mix both.
MODELS = [
    # Flash-Lite, the cheapest.
    "gemini-3.1-flash-lite",
    "gemini-3.5-flash-lite",
    # Flash.
    "gemini-3.5-flash",
    "gemini-3.6-flash",
    "gemini-3.7-flash",
    "gemini-3.8-flash",
    # Gemini 4, the newest family, from cheapest to most capable.
    "gemini-4-hydrogen",
    "gemini-4-neon",
    "gemini-4-argon",
    "gemini-4-carbon",
    # Gemma, Google's open models, served by the same API.
    "gemma-4-26b-a4b-it",
    "gemma-4-31b-it",
]

# Two shop frames and one frame with an item's tooltip open.
IMAGES = ["20261130-032042.png", "20261130-032100.png", "20261130-032330.png"]

# Each prompt is (instructions, user text). The instructions become OpenAI's
# developer message or Gemini's system instruction.
PROMPTS = {
    "describe": (
        "你在看玩家玩《The Bazaar》的截图。请用中文客观描述画面，不要评论。"
        "先说现在处在什么阶段（例如商店、战斗、选择事件），"
        "再逐个列出画面上能看到的数字和它们的含义（例如血量、金币、收入、价格），"
        "最后简单描述卡牌的样子。"
        "画面上写了的物品名字和说明照原文读出；没写的只描述卡图，不要猜测或编造物品名。",
        "描述这张截图。",
    ),
    "comment": (
        "你是一位正在陪玩家玩《The Bazaar》的朋友。请用自然的中文回复，简洁一点，1 到 2 句话。"
        "如果画面上没有写物品名字，只描述卡图样子和标价，不要猜测或编造物品名。",
        "看看我现在这个画面，简短说一句。",
    ),
}

# Gemini's media resolutions, plus "default", which sends none and lets the
# server choose. On gemini-3.5-flash-lite the default was 1100 tokens per image.
RESOLUTIONS = ["default", *get_args(gemini.MediaResolution)]

# US dollars per million tokens: (input, cached input, output), standard tier.
# OpenAI: https://developers.openai.com/api/docs/pricing on 2026-11-30.
# Gemini: https://aistudio.google.com/docs/pricing on 2026-12-02. The 3.6 and
# 3.8 Flash prices below double on 2027-01-01. gemini-3.5-flash,
# gemini-3.7-flash and the Gemma models are not on that page, so their cost
# shows as a dash.
PRICES = {
    "gpt-6.2-astra": (8.00, 0.40, 40.00),
    "gpt-6.2-sol": (2.00, 0.10, 10.00),
    "gpt-6.1-terra": (1.00, 0.05, 5.00),
    "gpt-6-luna": (0.10, 0.01, 0.50),
    "gemini-4-carbon": (4.00, 0.20, 20.00),
    "gemini-4-argon": (4.00, 0.20, 20.00),
    "gemini-4-neon": (3.00, 0.15, 15.00),
    "gemini-helium": (1.50, 0.075, 7.50),
    "gemini-4-helium": (1.50, 0.075, 7.50),
    "gemini-4-hydrogen": (1.50, 0.075, 7.50),
    "gemini-3.8-flash": (0.75, 0.075, 3.75),
    "gemini-3.6-flash": (0.75, 0.075, 3.75),
    "gemini-3.5-flash-lite": (0.30, 0.03, 2.50),
    "gemini-3.1-flash-lite": (0.25, 0.025, 1.50),
}


@dataclass
class Call:
    """One request in the comparison, and what came back."""

    model: str
    effort: str  # OpenAI's reasoning effort, or Gemini's thinking level
    prompt: str
    image: str | None = None  # None means a text-only baseline call
    max_side: int | None = None
    # OpenAI's detail or Gemini's media resolution. None on text-only calls.
    image_setting: str | None = None
    jpeg: bytes | None = field(default=None, repr=False)
    result: ReplyResult | None = None
    error: str | None = None


def provider_of(model: str) -> Provider:
    """Pick the engine from the model name.

    Gemma models are served by the same Gemini API, so they use the Gemini
    engine too.
    """
    if model.startswith(("gemini-", "gemma-")):
        return "gemini"
    if model.startswith("gpt-"):
        return "openai"
    raise ValueError(
        f"no engine for {model!r}: model names must start with gpt-, gemini- or gemma-"
    )


def default_effort_for(model: str) -> str:
    """The fastest reasoning setting the model accepts, as its engine picks it."""
    if provider_of(model) == "gemini":
        return gemini.default_thinking_for(model)
    return openai_responses.default_effort_for(model)


def setting_label(call: Call) -> str:
    """Name the image setting the way its engine does, such as "detail high"."""
    name = "resolution" if provider_of(call.model) == "gemini" else "detail"
    return f"{name} {call.image_setting}"


def parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser(
        description=(
            "Send the same screenshots to several models. Models named gpt-... "
            "use the OpenAI engine, and models named gemini-... or gemma-... "
            "the Gemini engine."
        )
    )
    parser.add_argument("--models", nargs="+", default=MODELS)
    parser.add_argument(
        "--images",
        nargs="+",
        type=Path,
        default=[CAPTURES_DIR / name for name in IMAGES],
        help="image files; relative paths start from backend/",
    )
    parser.add_argument("--sizes", nargs="+", type=int, default=[DEFAULT_MAX_SIDE])
    parser.add_argument(
        "--details",
        nargs="+",
        choices=get_args(openai_responses.ImageDetail),
        default=["high"],
        help="image detail for OpenAI models",
    )
    parser.add_argument(
        "--resolutions",
        nargs="+",
        choices=RESOLUTIONS,
        default=["default"],
        help="media resolution for Gemini models; default lets the server choose",
    )
    parser.add_argument(
        "--prompts", nargs="+", choices=list(PROMPTS), default=list(PROMPTS)
    )
    args = parser.parse_args()
    # Check every model name before anything is sent.
    for model in args.models:
        try:
            provider_of(model)
        except ValueError as err:
            parser.error(str(err))
    return args


def estimate_cost(model: str, result: ReplyResult) -> float | None:
    """Dollars for one call at list price. Ignores any cache-write surcharge."""
    if model not in PRICES:
        return None
    input_price, cached_price, output_price = PRICES[model]
    uncached = result.input_tokens - result.cached_tokens
    return (
        uncached * input_price
        + result.cached_tokens * cached_price
        + result.output_tokens * output_price
    ) / 1_000_000


def cost_summary(calls: list[Call]) -> str:
    """The estimated cost of the calls that succeeded, and which it leaves out."""
    total = sum(estimate_cost(c.model, c.result) or 0.0 for c in calls if c.result)
    unpriced = sorted({c.model for c in calls if c.result and c.model not in PRICES})
    text = f"${total:.4f}"
    if unpriced:
        text += f", not counting {', '.join(unpriced)} (no known price)"
    return text


def make_engines(models: list[str]) -> dict[Provider, Any]:
    """Create one async engine for each provider the run uses.

    A run with only Gemini models needs no OpenAI key, and the other way
    round. A missing key stops the run here, before it spends anything.
    """
    settings = load_settings()
    providers = {provider_of(model) for model in models}
    engines: dict[Provider, Any] = {}
    if "openai" in providers:
        engines["openai"] = openai_responses.OpenAIResponsesEngine(
            openai_responses.api_key_from(settings)
        )
    if "gemini" in providers:
        engines["gemini"] = gemini.GeminiEngine(gemini.api_key_from(settings))
    return engines


async def run_call(engines: dict[Provider, Any], call: Call) -> None:
    """Send one request through the model's async engine and store its result or error."""
    instructions, user_text = PROMPTS[call.prompt]
    images = [call.jpeg] if call.jpeg is not None else []
    request = EngineRequest(
        instructions=instructions,
        text=user_text,
        images=images,
        tier="fast",
    )
    try:
        if provider_of(call.model) == "gemini":
            engine: gemini.GeminiEngine = engines["gemini"]
            engine.fast_model = call.model
            engine.fast_thinking = call.effort  # type: ignore[assignment]
            engine.fast_resolution = (
                None if call.image_setting in (None, "default") else call.image_setting  # type: ignore[assignment]
            )
            call.result = await collect_stream(engine.stream(request))
        else:
            oai_engine: openai_responses.OpenAIResponsesEngine = engines["openai"]
            oai_engine.fast_model = call.model
            oai_engine.fast_effort = call.effort  # type: ignore[assignment]
            oai_engine.detail = call.image_setting or "high"  # type: ignore[assignment]
            call.result = await collect_stream(oai_engine.stream(request))
    except EngineError as err:
        # One failing model (for example a name the account cannot use)
        # should not stop the rest of the comparison.
        call.error = str(err)


async def run_all(models: list[str], all_calls: list[Call]) -> None:
    """Run all comparison calls and close every opened engine."""
    engines = make_engines(models)
    try:
        for index, call in enumerate(all_calls, start=1):
            await run_call(engines, call)
            print_progress(call, index, len(all_calls))
    finally:
        for engine in engines.values():
            await engine.aclose()


def describe_call(call: Call) -> str:
    what = (
        f"{Path(call.image).stem} {call.max_side}px {setting_label(call)}"
        if call.image
        else "text only"
    )
    return f"{call.model} ({call.effort}) {call.prompt}, {what}"


def print_progress(call: Call, index: int, total: int) -> None:
    print(f"[{index:>2}/{total}] {describe_call(call)}")
    if call.result is None:
        print(f"        ERROR {call.error}")
        return
    r = call.result
    ttft = f"{r.ttft_s:.2f}" if r.ttft_s is not None else "n/a"
    preview = r.text.replace("\n", " ")[:50]
    print(
        f"        TTFT {ttft} s, total {r.total_s:.2f} s, {r.input_tokens} in "
        f"(cached {r.cached_tokens}), {r.output_tokens} out "
        f"({r.reasoning_tokens} reasoning): {preview}"
    )


def number(value: float | int | None, digits: int = 2) -> str:
    """Format a table cell, with a dash for a missing value."""
    if value is None:
        return "–"
    if isinstance(value, float):
        return f"{value:.{digits}f}"
    return str(value)


def write_report(
    args: argparse.Namespace, baselines: list[Call], image_calls: list[Call]
) -> Path:
    """Write the Markdown report and return its path."""
    baseline_tokens = {
        (c.model, c.prompt): c.result.input_tokens for c in baselines if c.result
    }

    # List only the image settings of the engines this run used.
    providers = {provider_of(model) for model in args.models}
    run_settings = [f"Sizes {args.sizes}"]
    if "openai" in providers:
        run_settings.append(f"OpenAI detail {args.details}")
    if "gemini" in providers:
        run_settings.append(f"Gemini resolution {args.resolutions}")
    run_settings.append(f"prompts {args.prompts}")

    lines = [
        f"# Model comparison, {time.strftime('%Y-%m-%d %H:%M')}",
        "",
        f"{', '.join(run_settings)}.",
        f"Estimated cost of the whole run: {cost_summary(baselines + image_calls)}.",
        "",
        "Image tokens are the input tokens minus those of the text-only call",
        "with the same model and prompt. Costs are estimates from list prices.",
        "Effort is OpenAI's reasoning effort or Gemini's thinking level, and",
        "reasoning counts the tokens spent on either.",
        "",
        "## Text-only calls",
        "",
        "| model | effort | prompt | in | out | reasoning | TTFT s | total s |",
        "|---|---|---|---:|---:|---:|---:|---:|",
    ]
    for c in baselines:
        r = c.result
        if r is None:
            lines.append(f"| {c.model} | {c.effort} | {c.prompt} | error | | | | |")
            continue
        lines.append(
            f"| {c.model} | {c.effort} | {c.prompt} | {r.input_tokens} "
            f"| {r.output_tokens} | {r.reasoning_tokens} "
            f"| {number(r.ttft_s)} | {number(r.total_s)} |"
        )

    lines += [
        "",
        "## Image calls",
        "",
        "| image | size | setting | prompt | model | effort | JPEG KB "
        "| image tok | cached | out | reasoning | TTFT s | total s | cost $ |",
        "|---|---:|---|---|---|---|---:|---:|---:|---:|---:|---:|---:|---:|",
    ]
    for c in image_calls:
        start = (
            f"| {Path(c.image or '').stem} | {c.max_side} | {setting_label(c)} "
            f"| {c.prompt} | {c.model} | {c.effort} | {len(c.jpeg or b'') / 1024:.0f} "
        )
        r = c.result
        if r is None:
            lines.append(start + "| error | | | | | | | |")
            continue
        base = baseline_tokens.get((c.model, c.prompt))
        image_tokens = r.input_tokens - base if base is not None else None
        lines.append(
            start
            + f"| {number(image_tokens)} | {r.cached_tokens} | {r.output_tokens} "
            f"| {r.reasoning_tokens} | {number(r.ttft_s)} | {number(r.total_s)} "
            f"| {number(estimate_cost(c.model, r), 4)} |"
        )

    lines += ["", "## Replies", ""]
    heading = None
    for c in image_calls:
        # image_calls is ordered image -> size -> engine -> image setting ->
        # prompt -> model, so a new heading starts whenever anything but the
        # model changes.
        this_heading = f"### {c.image}, {c.max_side} px, {setting_label(c)}, {c.prompt}"
        if this_heading != heading:
            lines += [this_heading, ""]
            heading = this_heading
        body = c.result.text if c.result else f"ERROR {c.error}"
        lines += [f"**{c.model}** ({c.effort})", ""]
        lines += [f"> {line}" for line in (body.splitlines() or ["(empty)"])]
        lines.append("")

    path = CAPTURES_DIR / f"compare-{time.strftime('%Y%m%d-%H%M%S')}.md"
    # Without an explicit encoding, Windows writes text files in the system
    # code page, which cannot hold Chinese.
    path.write_text("\n".join(lines) + "\n", encoding="utf-8")
    return path


def main() -> None:
    # Same reason as in app.engines.openai_responses: UTF-8 even when the
    # output goes to a pipe or a file.
    if isinstance(sys.stdout, io.TextIOWrapper):
        sys.stdout.reconfigure(encoding="utf-8")

    args = parse_args()

    # Shrink every image before the first request, so a bad path stops the
    # run before it spends anything.
    frames: list[tuple[str, int, bytes]] = []
    for path in args.images:
        image = cv2.imread(str(path), cv2.IMREAD_UNCHANGED)
        if image is None:
            raise SystemExit(f"Could not read an image from {path}")
        for max_side in args.sizes:
            frames.append((path.name, max_side, encode_jpeg(image, max_side=max_side)))

    # The engines in the order their first model appears. dict.fromkeys
    # drops repeats and keeps that order.
    providers = list(dict.fromkeys(provider_of(model) for model in args.models))
    image_settings: dict[Provider, list[str]] = {
        "openai": args.details,
        "gemini": args.resolutions,
    }

    baselines = [
        Call(model=model, effort=default_effort_for(model), prompt=prompt)
        for model in args.models
        for prompt in args.prompts
    ]
    # Each model only gets the image settings of its own engine.
    image_calls = [
        Call(
            model=model,
            effort=default_effort_for(model),
            prompt=prompt,
            image=name,
            max_side=max_side,
            image_setting=setting,
            jpeg=jpeg,
        )
        for name, max_side, jpeg in frames
        for provider in providers
        for setting in image_settings[provider]
        for prompt in args.prompts
        for model in args.models
        if provider_of(model) == provider
    ]

    all_calls = baselines + image_calls
    print(f"{len(baselines)} text-only calls, then {len(image_calls)} image calls.")
    try:
        asyncio.run(run_all(args.models, all_calls))
    except EngineError as err:
        raise SystemExit(str(err))

    report = write_report(args, baselines, image_calls)
    print(f"\nEstimated cost: {cost_summary(all_calls)}")
    print(f"Report: {report}")


if __name__ == "__main__":
    main()
