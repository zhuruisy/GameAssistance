"""Model registry and unified async runners for Decisions API and generative LLMs."""

from __future__ import annotations

import base64
import json
import time
from collections.abc import Sequence
from dataclasses import dataclass, field
from typing import Any, Literal

from google import genai
from google.genai import errors, types
from pydantic import BaseModel, create_model

from app.engines.gemini import MediaResolution, ThinkingLevel

ModelKind = Literal["decision", "llm"]
QuestionKind = Literal["noul", "choice", "score"]


@dataclass(frozen=True)
class ModelSpec:
    """One model configuration evaluated in the multi-role benchmark."""

    id: str
    label: str
    kind: ModelKind
    model_id: str
    thinking: ThinkingLevel | None
    # Paid-tier USD per 1M tokens: (input, cached_input, output including thinking).
    price_in: float
    price_cached: float
    price_out: float
    # Models sharing the same backend endpoint share a lane when running in parallel.
    endpoint_group: str = ""

    @property
    def lane(self) -> str:
        return self.endpoint_group or self.model_id


# Prices checked against Google AI Studio paid-tier pricing on 2026-12-18.
MODEL_SPECS: dict[str, ModelSpec] = {
    "decision-1": ModelSpec(
        id="decision-1",
        label="Decision 1",
        kind="decision",
        model_id="gemini-decision-1",
        thinking=None,
        price_in=0.10,
        price_cached=0.10,
        price_out=0.00,
    ),
    "decision-2": ModelSpec(
        id="decision-2",
        label="Decision 2",
        kind="decision",
        model_id="gemini-decision-2",
        thinking=None,
        price_in=0.10,
        price_cached=0.10,
        price_out=0.00,
    ),
    "flash-lite-3.5": ModelSpec(
        id="flash-lite-3.5",
        label="3.5 Flash-Lite (minimal)",
        kind="llm",
        model_id="gemini-3.5-flash-lite",
        thinking="minimal",
        price_in=0.30,
        price_cached=0.03,
        price_out=2.50,
    ),
    "flash-3.8": ModelSpec(
        id="flash-3.8",
        label="3.8 Flash (low)",
        kind="llm",
        model_id="gemini-3.8-flash",
        thinking="low",
        price_in=0.75,
        price_cached=0.075,
        price_out=3.75,
    ),
    "helium-minimal": ModelSpec(
        id="helium-minimal",
        label="Helium (minimal)",
        kind="llm",
        model_id="gemini-helium",
        thinking="minimal",
        price_in=1.50,
        price_cached=0.075,
        price_out=7.50,
        endpoint_group="gemini-helium",
    ),
    "helium-low": ModelSpec(
        id="helium-low",
        label="Helium (low)",
        kind="llm",
        model_id="gemini-helium",
        thinking="low",
        price_in=1.50,
        price_cached=0.075,
        price_out=7.50,
        endpoint_group="gemini-helium",
    ),
    "hydrogen-low": ModelSpec(
        id="hydrogen-low",
        label="4 Hydrogen (low)",
        kind="llm",
        model_id="gemini-4-hydrogen",
        thinking="low",
        price_in=1.50,
        price_cached=0.075,
        price_out=7.50,
    ),
    "neon-low": ModelSpec(
        id="neon-low",
        label="4 Neon (low)",
        kind="llm",
        model_id="gemini-4-neon",
        thinking="low",
        price_in=3.00,
        price_cached=0.15,
        price_out=15.00,
    ),
}

DEFAULT_MODEL_IDS: list[str] = list(MODEL_SPECS.keys())


@dataclass(frozen=True)
class QuestionSpec:
    """Single source of truth for a closed-set question shared by Decisions & LLMs."""

    id: str
    kind: QuestionKind
    instructions: str
    criteria: dict[str, str] | list[str]


@dataclass
class CallOutcome:
    """Measured telemetry and parsed payload from one API call."""

    model_spec_id: str
    task: str
    case_id: str
    resolution: str
    elapsed_ms: float = 0.0
    ttft_ms: float | None = None
    input_tokens: int = 0
    image_tokens: int = 0
    cached_tokens: int = 0
    output_tokens: int = 0
    reasoning_tokens: int = 0
    cost_usd: float = 0.0
    # Canonical parsed answers: dict for structured/closed-set tasks, str for free text.
    parsed: dict[str, Any] | None = None
    # Raw probabilities/confidence metadata for Decisions API calls.
    raw_details: dict[str, Any] = field(default_factory=dict)
    text: str = ""
    error: str | None = None


def estimate_cost(
    spec: ModelSpec,
    *,
    input_tokens: int,
    cached_tokens: int,
    output_tokens: int,
) -> float:
    """Estimate list-price USD cost for one call."""
    uncached = max(0, input_tokens - cached_tokens)
    return (
        uncached * spec.price_in
        + cached_tokens * spec.price_cached
        + output_tokens * spec.price_out
    ) / 1_000_000


def to_decision_questions(specs: Sequence[QuestionSpec]) -> dict[str, dict[str, Any]]:
    """Build the ``questions`` dict expected by ``client.aio.decisions.create``."""
    return {
        q.id: {
            "type": q.kind,
            "instructions": q.instructions,
            "criteria": q.criteria,
        }
        for q in specs
    }


def to_llm_pydantic_model(name: str, specs: Sequence[QuestionSpec]) -> type[BaseModel]:
    """Dynamically build a strict Pydantic schema matching ``specs`` for LLM JSON mode."""
    fields: dict[str, Any] = {}
    for q in specs:
        if q.kind == "noul":
            fields[q.id] = (bool, ...)
        elif q.kind == "choice":
            assert isinstance(q.criteria, dict)
            options = tuple(q.criteria.keys())
            fields[q.id] = (Literal[options], ...)  # type: ignore[valid-type]
        elif q.kind == "score":
            fields[q.id] = (int, ...)
        else:
            raise ValueError(f"Unsupported question kind: {q.kind}")
    return create_model(name, **fields)


def to_llm_rubric_text(specs: Sequence[QuestionSpec]) -> str:
    """Render identical instructions & criteria for LLMs so comparisons stay apples-to-apples."""
    lines = [
        "请严格按照以下每个字段的定义和判定标准，输出唯一的 JSON 对象（不要输出多余解释）："
    ]
    for q in specs:
        lines.append(f"\n- 字段 `{q.id}` ({q.kind})：{q.instructions}")
        if q.kind == "noul" and isinstance(q.criteria, dict):
            lines.append(f"  - true: {q.criteria.get('true_description', '是')}")
            lines.append(f"  - false: {q.criteria.get('false_description', '否')}")
        elif q.kind == "choice" and isinstance(q.criteria, dict):
            for opt, desc in q.criteria.items():
                lines.append(f"  - `{opt}`: {desc}")
        elif q.kind == "score" and isinstance(q.criteria, list):
            for idx, desc in enumerate(q.criteria):
                lines.append(f"  - {idx}: {desc}")
    return "\n".join(lines)


def normalize_decision_answers(
    raw_answers: dict[str, Any],
    specs: Sequence[QuestionSpec],
) -> tuple[dict[str, Any], dict[str, Any]]:
    """Convert Decisions API Answer objects into canonical values + raw probability details."""
    canonical: dict[str, Any] = {}
    details: dict[str, Any] = {}
    for q in specs:
        ans = raw_answers.get(q.id)
        if ans is None:
            continue
        kind = getattr(ans, "type", q.kind)
        if kind == "noul":
            p = float(ans.noul)
            conf = float(ans.confidence)
            canonical[q.id] = p >= 0.5
            details[q.id] = {"type": "noul", "noul": p, "confidence": conf}
        elif kind == "choice":
            choice = str(ans.choice)
            conf = float(ans.confidence)
            probs = {k: float(v) for k, v in (ans.probabilities or {}).items()}
            canonical[q.id] = choice
            details[q.id] = {
                "type": "choice",
                "choice": choice,
                "confidence": conf,
                "probabilities": probs,
            }
        elif kind == "score":
            score = float(ans.score)
            conf = float(ans.confidence)
            probs = {str(k): float(v) for k, v in (ans.probabilities or {}).items()}
            canonical[q.id] = round(score)
            details[q.id] = {
                "type": "score",
                "score": score,
                "confidence": conf,
                "probabilities": probs,
            }
    return canonical, details


def _format_error(err: Exception) -> str:
    if isinstance(err, errors.APIError):
        return f"APIError {err.code} {err.status}: {err.message}"
    return f"{type(err).__name__}: {err}"


def _extract_llm_usage(
    usage: types.GenerateContentResponseUsageMetadata | None,
) -> tuple[int, int, int, int, int]:
    """Return (input_tokens, image_tokens, cached_tokens, output_tokens, reasoning_tokens)."""
    if usage is None:
        return 0, 0, 0, 0, 0
    thinking = int(usage.thoughts_token_count or 0)
    img_tok = sum(
        int(d.token_count or 0)
        for d in (usage.prompt_tokens_details or [])
        if d.modality == types.MediaModality.IMAGE
    )
    in_tok = int(usage.prompt_token_count or 0)
    cached = int(usage.cached_content_token_count or 0)
    out_tok = int(usage.candidates_token_count or 0) + thinking
    return in_tok, img_tok, cached, out_tok, thinking


async def eval_closed_questions(
    client: genai.Client,
    spec: ModelSpec,
    *,
    task: str,
    case_id: str,
    blocks: Sequence[tuple[str, bytes | str]],
    questions: Sequence[QuestionSpec],
    resolution: MediaResolution,
    system_preamble: str,
) -> CallOutcome:
    """Evaluate closed-set questions on either a Decision model or a JSON-mode LLM.

    ``blocks`` is an ordered sequence of ``("text", str)`` or ``("image", jpeg_bytes)``
    items so single-frame and multi-frame tasks share one clean interface.
    """
    outcome = CallOutcome(
        model_spec_id=spec.id,
        task=task,
        case_id=case_id,
        resolution=resolution,
    )

    if spec.kind == "decision":
        input_blocks: list[dict[str, Any]] = []
        if system_preamble:
            input_blocks.append({"type": "text", "text": system_preamble})
        for kind, payload in blocks:
            if kind == "text":
                assert isinstance(payload, str)
                input_blocks.append({"type": "text", "text": payload})
            elif kind == "image":
                assert isinstance(payload, (bytes, bytearray))
                input_blocks.append(
                    {
                        "type": "image",
                        "data": base64.b64encode(payload).decode("ascii"),
                        "mime_type": "image/jpeg",
                        "resolution": resolution,
                    }
                )
        q_dict = to_decision_questions(questions)
        started = time.perf_counter()
        try:
            resp = await client.aio.decisions.create(
                model=spec.model_id,
                input=input_blocks,
                questions=q_dict,
                api_version="v1beta",
            )
        except Exception as err:
            outcome.elapsed_ms = (time.perf_counter() - started) * 1000
            outcome.error = _format_error(err)
            return outcome

        outcome.elapsed_ms = (time.perf_counter() - started) * 1000
        outcome.ttft_ms = outcome.elapsed_ms
        usage = resp.usage
        if usage is not None:
            outcome.input_tokens = int(usage.total_input_tokens or 0)
            outcome.output_tokens = int(usage.total_output_tokens or 0)
            outcome.image_tokens = sum(
                int(m.tokens or 0)
                for m in (usage.input_tokens_by_modality or [])
                if m.modality == "image"
            )
        outcome.cost_usd = estimate_cost(
            spec,
            input_tokens=outcome.input_tokens,
            cached_tokens=0,
            output_tokens=outcome.output_tokens,
        )
        canonical, details = normalize_decision_answers(
            dict(resp.answers or {}), questions
        )
        outcome.parsed = canonical
        outcome.raw_details = details
        return outcome

    # Generative LLM path: identical blocks + identical rubric enforced via JSON schema.
    schema_cls = to_llm_pydantic_model(f"Schema_{task}_{case_id}", questions)
    full_system = f"{system_preamble}\n\n{to_llm_rubric_text(questions)}".strip()
    return await eval_json_schema(
        client,
        spec,
        task=task,
        case_id=case_id,
        blocks=blocks,
        schema_cls=schema_cls,
        resolution=resolution,
        system_instruction=full_system,
    )


async def eval_json_schema(
    client: genai.Client,
    spec: ModelSpec,
    *,
    task: str,
    case_id: str,
    blocks: Sequence[tuple[str, bytes | str]],
    schema_cls: type[BaseModel],
    resolution: MediaResolution,
    system_instruction: str,
) -> CallOutcome:
    """Call a generative LLM with strict JSON schema output and parse the response."""
    outcome = CallOutcome(
        model_spec_id=spec.id,
        task=task,
        case_id=case_id,
        resolution=resolution,
    )
    level = f"MEDIA_RESOLUTION_{resolution.upper()}"
    parts: list[types.Part] = []
    for kind, payload in blocks:
        if kind == "text":
            assert isinstance(payload, str)
            parts.append(types.Part.from_text(text=payload))
        elif kind == "image":
            assert isinstance(payload, (bytes, bytearray))
            parts.append(
                types.Part.from_bytes(
                    data=bytes(payload),
                    mime_type="image/jpeg",
                    media_resolution=level,
                )
            )

    config_kwargs: dict[str, Any] = {
        "system_instruction": system_instruction,
        "response_mime_type": "application/json",
        "response_schema": schema_cls,
    }
    if spec.thinking is not None:
        config_kwargs["thinking_config"] = types.ThinkingConfig(
            thinking_level=spec.thinking
        )
    config = types.GenerateContentConfig(**config_kwargs)

    started = time.perf_counter()
    try:
        resp = await client.aio.models.generate_content(
            model=spec.model_id,
            contents=[types.Content(role="user", parts=parts)],
            config=config,
        )
    except Exception as err:
        outcome.elapsed_ms = (time.perf_counter() - started) * 1000
        outcome.error = _format_error(err)
        return outcome

    outcome.elapsed_ms = (time.perf_counter() - started) * 1000
    outcome.ttft_ms = outcome.elapsed_ms
    (
        outcome.input_tokens,
        outcome.image_tokens,
        outcome.cached_tokens,
        outcome.output_tokens,
        outcome.reasoning_tokens,
    ) = _extract_llm_usage(resp.usage_metadata)
    outcome.cost_usd = estimate_cost(
        spec,
        input_tokens=outcome.input_tokens,
        cached_tokens=outcome.cached_tokens,
        output_tokens=outcome.output_tokens,
    )
    raw_text = resp.text or ""
    outcome.text = raw_text
    try:
        data = json.loads(raw_text)
        validated = schema_cls.model_validate(data)
        outcome.parsed = validated.model_dump()
    except Exception as err:
        outcome.error = f"JSON parse/validation error: {err} | raw={raw_text[:200]}"
    return outcome


async def eval_text_stream(
    client: genai.Client,
    spec: ModelSpec,
    *,
    task: str,
    case_id: str,
    system_instruction: str,
    history: Sequence[tuple[str, str]],
    blocks: Sequence[tuple[str, bytes | str]],
    resolution: MediaResolution,
) -> CallOutcome:
    """Stream a free-form companion or strategy reply and measure TTFT + total latency."""
    outcome = CallOutcome(
        model_spec_id=spec.id,
        task=task,
        case_id=case_id,
        resolution=resolution,
    )
    contents: list[types.Content] = []
    for role, text in history:
        gemini_role = "model" if role == "assistant" else "user"
        contents.append(
            types.Content(role=gemini_role, parts=[types.Part.from_text(text=text)])
        )

    level = f"MEDIA_RESOLUTION_{resolution.upper()}"
    parts: list[types.Part] = []
    for kind, payload in blocks:
        if kind == "text":
            assert isinstance(payload, str)
            parts.append(types.Part.from_text(text=payload))
        elif kind == "image":
            assert isinstance(payload, (bytes, bytearray))
            parts.append(
                types.Part.from_bytes(
                    data=bytes(payload),
                    mime_type="image/jpeg",
                    media_resolution=level,
                )
            )
    contents.append(types.Content(role="user", parts=parts))

    config_kwargs: dict[str, Any] = {"system_instruction": system_instruction}
    if spec.thinking is not None:
        config_kwargs["thinking_config"] = types.ThinkingConfig(
            thinking_level=spec.thinking
        )
    config = types.GenerateContentConfig(**config_kwargs)

    chunks: list[str] = []
    ttft_ms: float | None = None
    usage: types.GenerateContentResponseUsageMetadata | None = None
    started = time.perf_counter()
    try:
        stream = await client.aio.models.generate_content_stream(
            model=spec.model_id,
            contents=contents,
            config=config,
        )
        async for chunk in stream:
            text = chunk.text
            if text:
                if ttft_ms is None:
                    ttft_ms = (time.perf_counter() - started) * 1000
                chunks.append(text)
            if chunk.usage_metadata is not None:
                usage = chunk.usage_metadata
    except Exception as err:
        outcome.elapsed_ms = (time.perf_counter() - started) * 1000
        outcome.error = _format_error(err)
        return outcome

    outcome.elapsed_ms = (time.perf_counter() - started) * 1000
    outcome.ttft_ms = ttft_ms
    outcome.text = "".join(chunks).strip()
    (
        outcome.input_tokens,
        outcome.image_tokens,
        outcome.cached_tokens,
        outcome.output_tokens,
        outcome.reasoning_tokens,
    ) = _extract_llm_usage(usage)
    outcome.cost_usd = estimate_cost(
        spec,
        input_tokens=outcome.input_tokens,
        cached_tokens=outcome.cached_tokens,
        output_tokens=outcome.output_tokens,
    )
    return outcome
