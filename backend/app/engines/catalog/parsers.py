"""Provider catalog response parsers and model classification heuristics."""

from __future__ import annotations

from collections.abc import Mapping
from typing import Any

from app.engines.catalog.models import (
    _GEMINI_NON_CHAT_TOKENS,
    _OPENAI_NON_CHAT_TOKENS,
    _VENDOR_LABEL_MAP,
    _VISION_ID_HINTS,
    DiscoveredModel,
)
from app.engines.routing import format_model_spec


def _infer_vendor_group(model_id: str, *, default_group: str) -> str:
    lowered = model_id.strip().lower()
    if "/" in lowered:
        raw_vendor = lowered.split("/", 1)[0]
        if raw_vendor in _VENDOR_LABEL_MAP:
            return _VENDOR_LABEL_MAP[raw_vendor]
        return raw_vendor.replace("-", " ").title()

    if lowered.startswith(("gemini", "gemma")):
        return "Google"
    if lowered.startswith(("gpt-", "o1", "o3", "o4", "chatgpt")):
        return "OpenAI"
    if lowered.startswith("qwen"):
        return "Qwen"
    if lowered.startswith("deepseek"):
        return "DeepSeek"
    if lowered.startswith(("llama", "meta")):
        return "Meta"
    if lowered.startswith("claude"):
        return "Anthropic"
    if lowered.startswith(("pixtral", "mistral")):
        return "Mistral"
    if lowered.startswith(("glm", "chatglm")):
        return "Zhipu"
    if lowered.startswith("grok"):
        return "xAI"
    return default_group


def _looks_vision_capable(model_id: str) -> bool:
    lowered = model_id.strip().lower()
    return any(token in lowered for token in _VISION_ID_HINTS)


def _is_non_chat_gemini_model(model_id: str) -> bool:
    lowered = model_id.strip().lower()
    if "decision" in lowered:
        return False
    return any(token in lowered for token in _GEMINI_NON_CHAT_TOKENS)


def _is_non_chat_openai_model(model_id: str) -> bool:
    lowered = model_id.strip().lower()
    return any(token in lowered for token in _OPENAI_NON_CHAT_TOKENS)


def _parse_gemini_catalog(payload: Mapping[str, Any]) -> tuple[DiscoveredModel, ...]:
    raw_models = payload.get("models")
    discovered: list[DiscoveredModel] = []
    seen_ids: set[str] = set()

    if isinstance(raw_models, list):
        for entry in raw_models:
            if not isinstance(entry, dict):
                continue
            raw_name = str(entry.get("name") or "").strip()
            if not raw_name:
                continue
            model_id = (
                raw_name[len("models/") :]
                if raw_name.startswith("models/")
                else raw_name
            ).strip()
            if not model_id or model_id in seen_ids:
                continue
            if _is_non_chat_gemini_model(model_id):
                continue

            is_decision = "decision" in model_id.lower()
            supported_methods = entry.get("supportedGenerationMethods")
            if (
                not is_decision
                and isinstance(supported_methods, list)
                and supported_methods
                and "generateContent" not in supported_methods
                and "streamGenerateContent" not in supported_methods
            ):
                continue

            display_name = str(entry.get("displayName") or "").strip() or model_id
            seen_ids.add(model_id)
            discovered.append(
                DiscoveredModel(
                    provider="gemini",
                    id=model_id,
                    spec=format_model_spec("gemini", model_id),
                    label=display_name,
                    vendor_group="Google",
                    supports_vision=True,
                    is_decision_specialist=is_decision,
                )
            )

    if "gemini-decision-2" not in seen_ids:
        discovered.append(
            DiscoveredModel(
                provider="gemini",
                id="gemini-decision-2",
                spec=format_model_spec("gemini", "gemini-decision-2"),
                label="Gemini Decision 2",
                vendor_group="Google",
                supports_vision=True,
                is_decision_specialist=True,
            )
        )

    discovered.sort(
        key=lambda item: (
            0 if item.is_decision_specialist else 1,
            item.vendor_group.lower(),
            item.id.lower(),
        )
    )
    return tuple(discovered)


def _parse_openrouter_catalog(
    payload: Mapping[str, Any],
    *,
    decisions_payload: Mapping[str, Any] | None = None,
) -> tuple[DiscoveredModel, ...]:
    raw_models = payload.get("data")
    discovered: list[DiscoveredModel] = []
    seen_ids: set[str] = set()

    if isinstance(decisions_payload, Mapping):
        raw_decisions = decisions_payload.get("data")
        if isinstance(raw_decisions, list):
            for entry in raw_decisions:
                if not isinstance(entry, dict):
                    continue
                model_id = str(entry.get("id") or "").strip()
                if not model_id or model_id.startswith("~") or model_id in seen_ids:
                    continue
                architecture = entry.get("architecture")
                input_modalities = (
                    architecture.get("input_modalities")
                    if isinstance(architecture, dict)
                    else None
                )
                # GameAssistance decision routing requires image screenshot input;
                # skip text-only decision models that cannot inspect frames.
                if isinstance(input_modalities, list) and input_modalities:
                    supports_image = any(
                        str(modality).strip().lower() in ("image", "video")
                        for modality in input_modalities
                    )
                    if not supports_image:
                        continue
                display_name = str(entry.get("name") or "").strip() or model_id
                seen_ids.add(model_id)
                discovered.append(
                    DiscoveredModel(
                        provider="openrouter",
                        id=model_id,
                        spec=format_model_spec("openrouter", model_id),
                        label=display_name,
                        vendor_group=_infer_vendor_group(model_id, default_group="Other"),
                        supports_vision=True,
                        is_decision_specialist=True,
                    )
                )

    if isinstance(raw_models, list):
        for entry in raw_models:
            if not isinstance(entry, dict):
                continue
            model_id = str(entry.get("id") or "").strip()
            if not model_id or model_id in seen_ids:
                continue
            if _is_non_chat_openai_model(model_id):
                continue

            architecture = entry.get("architecture")
            input_modalities = (
                architecture.get("input_modalities")
                if isinstance(architecture, dict)
                else None
            )
            if isinstance(input_modalities, list) and input_modalities:
                supports_vision = any(
                    str(modality).strip().lower() in ("image", "video")
                    for modality in input_modalities
                )
            else:
                supports_vision = _looks_vision_capable(model_id)

            display_name = str(entry.get("name") or "").strip() or model_id
            seen_ids.add(model_id)
            discovered.append(
                DiscoveredModel(
                    provider="openrouter",
                    id=model_id,
                    spec=format_model_spec("openrouter", model_id),
                    label=display_name,
                    vendor_group=_infer_vendor_group(model_id, default_group="Other"),
                    supports_vision=supports_vision,
                    is_decision_specialist=False,
                )
            )

    discovered.sort(
        key=lambda item: (
            0 if item.is_decision_specialist else 1,
            0 if item.supports_vision else 1,
            item.vendor_group.lower(),
            item.id.lower(),
        )
    )
    return tuple(discovered)


def _parse_openai_compatible_catalog(
    payload: Mapping[str, Any],
) -> tuple[DiscoveredModel, ...]:
    raw_models = payload.get("data")
    if not isinstance(raw_models, list):
        return ()

    discovered: list[DiscoveredModel] = []
    seen_ids: set[str] = set()
    for entry in raw_models:
        if not isinstance(entry, dict):
            continue
        model_id = str(entry.get("id") or "").strip()
        if not model_id or model_id in seen_ids:
            continue
        if _is_non_chat_openai_model(model_id):
            continue

        seen_ids.add(model_id)
        discovered.append(
            DiscoveredModel(
                provider="openai",
                id=model_id,
                spec=format_model_spec("openai", model_id),
                label=model_id,
                vendor_group=_infer_vendor_group(model_id, default_group="Compatible"),
                supports_vision=_looks_vision_capable(model_id),
                is_decision_specialist=False,
            )
        )

    discovered.sort(
        key=lambda item: (
            0 if item.supports_vision else 1,
            item.vendor_group.lower(),
            item.id.lower(),
        )
    )
    return tuple(discovered)
