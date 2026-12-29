"""Host audio output device enumeration and Windows WASAPI Shared helpers."""

from __future__ import annotations

from typing import Any

from app.tts.base import AudioOutputDevice


def _find_wasapi_host_api(
    sounddevice_module: Any,
) -> tuple[int | None, int | None]:
    """Return ``(host_api_index, default_output_device_index)`` for Windows WASAPI."""
    try:
        host_apis = sounddevice_module.query_hostapis()
    except Exception:
        return None, None

    for host_api_index, host_api in enumerate(host_apis):
        name = str(host_api.get("name", ""))
        default_output_device = host_api.get("default_output_device", -1)
        if (
            "WASAPI" in name.upper()
            and isinstance(default_output_device, int)
            and default_output_device >= 0
        ):
            return host_api_index, default_output_device
    return None, None


def _match_device_index_by_name(
    sounddevice_module: Any,
    *,
    preferred_device_name: str,
    host_api_index: int | None,
) -> int | None:
    """Match an output device index by exact or case-insensitive name."""
    target_name = preferred_device_name.strip()
    if not target_name:
        return None
    try:
        devices = sounddevice_module.query_devices()
    except Exception:
        return None

    case_insensitive_match: int | None = None
    lowered_target = target_name.casefold()
    for device_index, device_info in enumerate(devices):
        if not isinstance(device_info, dict):
            continue
        max_outputs = device_info.get("max_output_channels", 0)
        if not isinstance(max_outputs, int) or max_outputs <= 0:
            continue
        if host_api_index is not None and device_info.get("hostapi") != host_api_index:
            continue
        candidate_name = str(device_info.get("name", "")).strip()
        if not candidate_name:
            continue
        if candidate_name == target_name:
            return device_index
        if (
            case_insensitive_match is None
            and candidate_name.casefold() == lowered_target
        ):
            case_insensitive_match = device_index
    return case_insensitive_match


def list_audio_output_devices(
    sounddevice_module: Any | None = None,
) -> list[AudioOutputDevice]:
    """Enumerate available host audio output devices, preferring Windows WASAPI."""
    module = sounddevice_module
    if module is None:
        try:
            import sounddevice
        except Exception:
            return []
        module = sounddevice

    try:
        host_apis = list(module.query_hostapis())
        devices = list(module.query_devices())
    except Exception:
        return []

    wasapi_host_index, wasapi_default_device = _find_wasapi_host_api(module)
    target_host_index = wasapi_host_index
    default_device_index = wasapi_default_device

    if target_host_index is None:
        default_host = getattr(module, "default", None)
        default_host_api = getattr(default_host, "hostapi", None)
        if isinstance(default_host_api, int) and 0 <= default_host_api < len(host_apis):
            target_host_index = default_host_api
            candidate_default = host_apis[default_host_api].get(
                "default_output_device", -1
            )
            default_device_index = (
                candidate_default
                if isinstance(candidate_default, int) and candidate_default >= 0
                else None
            )

    host_api_name = (
        str(host_apis[target_host_index].get("name", "Default"))
        if target_host_index is not None and 0 <= target_host_index < len(host_apis)
        else "Default"
    )
    is_wasapi = "WASAPI" in host_api_name.upper()

    by_name: dict[str, AudioOutputDevice] = {}
    for device_index, device_info in enumerate(devices):
        if not isinstance(device_info, dict):
            continue
        max_outputs = device_info.get("max_output_channels", 0)
        if not isinstance(max_outputs, int) or max_outputs <= 0:
            continue
        if (
            target_host_index is not None
            and device_info.get("hostapi") != target_host_index
        ):
            continue
        device_name = str(device_info.get("name", "")).strip()
        if not device_name:
            continue
        is_default = (
            default_device_index is not None and device_index == default_device_index
        )
        existing = by_name.get(device_name)
        if existing is None or (is_default and not existing.is_default):
            by_name[device_name] = AudioOutputDevice(
                name=device_name,
                host_api=host_api_name,
                is_default=is_default,
                is_wasapi=is_wasapi,
            )

    return sorted(
        by_name.values(),
        key=lambda item: (not item.is_default, item.name.casefold()),
    )


def _resolve_wasapi_shared_settings(
    sounddevice_module: Any,
    *,
    preferred_device_name: str | None = None,
) -> tuple[int | None, Any | None]:
    """Return ``(device_index, WasapiSettings(exclusive=False, auto_convert=True))`` if available."""
    wasapi_settings_class = getattr(sounddevice_module, "WasapiSettings", None)
    if wasapi_settings_class is None:
        return None, None
    wasapi_host_index, default_output_device = _find_wasapi_host_api(sounddevice_module)
    if wasapi_host_index is None or default_output_device is None:
        return None, None

    selected_device = default_output_device
    if preferred_device_name:
        matched_device = _match_device_index_by_name(
            sounddevice_module,
            preferred_device_name=preferred_device_name,
            host_api_index=wasapi_host_index,
        )
        if matched_device is not None:
            selected_device = matched_device

    try:
        return selected_device, wasapi_settings_class(
            exclusive=False,
            auto_convert=True,
        )
    except Exception:
        return None, None
