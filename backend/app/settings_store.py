"""Persistent per-user settings store with Windows DPAPI API-key protection.

This module intentionally does **not** import FastAPI, Starlette, or Uvicorn.
It manages a sparse JSON override file stored outside the git repository
(``%LOCALAPPDATA%\\GameAssistance\\settings.json`` on Windows, overridable via
``GAME_ASSISTANCE_SETTINGS_PATH``) so non-technical desktop users can configure
API keys, real-time TTS volume/device/voice, and model preferences from the UI
without editing ``.env``.

Precedence (highest to lowest):
    1. Explicit per-request / CLI overrides
    2. User ``settings.json`` sparse overrides
    3. Process environment variables / repository ``.env``
    4. Built-in code defaults in ``app.config.Settings``

Security boundary:
    - On Windows, the three API keys (``gemini_api_key``, ``openrouter_api_key``,
      ``openai_api_key``) are encrypted at rest via ``CryptProtectData`` (Windows
      DPAPI, current-user scope) using stdlib ``ctypes`` with zero third-party
      dependencies and stored as ``"dpapi:<base64>"``.
    - ``build_public_view()`` NEVER returns raw API key strings; it exposes only
      ``configured``, ``source``, ``masked_preview``, and ``storage_protection``.
"""

from __future__ import annotations

import base64
import ctypes
import json
import os
import sys
import tempfile
import threading
from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Literal

from pydantic import SecretStr, ValidationError

from app.config import Settings, resolve_data_directory

USER_SETTINGS_ENV_VAR = "GAME_ASSISTANCE_SETTINGS_PATH"
SETTINGS_FILE_VERSION = 1
DPAPI_PREFIX = "dpapi:"

SecretFieldName = Literal[
    "gemini_api_key",
    "openrouter_api_key",
    "openai_api_key",
]
KeySource = Literal["user_settings", "env", "none"]
StorageProtection = Literal["dpapi", "plain"]

SECRET_FIELD_NAMES: tuple[SecretFieldName, ...] = (
    "gemini_api_key",
    "openrouter_api_key",
    "openai_api_key",
)
SECRET_FIELD_SET: frozenset[str] = frozenset(SECRET_FIELD_NAMES)

VOICE_AUDIO_FIELD_NAMES: tuple[str, ...] = (
    "tts_volume",
    "tts_output_device",
    "tts_enabled_default",
    "tts_model",
    "tts_voice",
    "tts_speed",
    "tts_instructions",
    "assistant_persona_prompt",
)

MODEL_FIELD_NAMES: tuple[str, ...] = (
    "engine",
    "openai_base_url",
    "strong_model_spec",
    "medium_model_spec",
    "fast_model_spec",
    "decision_model_spec",
    "utility_model_spec",
    "gemini_model",
    "gemini_utility_model",
    "gemini_medium_model",
    "gemini_strong_model",
    "gemini_decision_model",
    "openrouter_model",
    "openrouter_utility_model",
    "openrouter_medium_model",
    "openrouter_strong_model",
    "openrouter_reasoning_enabled",
    "openai_model",
    "openai_medium_model",
    "openai_strong_model",
    "agent_model",
    "agent_auto_routing",
)

GENERAL_FIELD_NAMES: tuple[str, ...] = (
    "app_language",
    "color_palette",
    "default_pacing",
    "default_video_mode",
    "enable_session_log_default",
    "proactive_commentary_enabled",
    "show_telemetry",
    "overlay_enabled",
    "overlay_opacity",
    "overlay_auto_fade_seconds",
)

SHORTCUT_VOICE_FIELD_NAMES: tuple[str, ...] = (
    "shortcut_ptt",
    "shortcut_cancel",
    "shortcut_mute",
    "shortcut_pause",
    "shortcut_overlay_toggle",
    "voice_trigger_mode",
    "voice_in_game_mode",
    "voice_input_device",
    "voice_stt_provider",
    "voice_stt_model",
    "voice_cue_enabled",
)

USER_EDITABLE_FIELDS: frozenset[str] = frozenset(
    SECRET_FIELD_NAMES
    + VOICE_AUDIO_FIELD_NAMES
    + MODEL_FIELD_NAMES
    + GENERAL_FIELD_NAMES
    + SHORTCUT_VOICE_FIELD_NAMES
)

NULLABLE_STRING_FIELDS: frozenset[str] = frozenset(
    (
        "tts_output_device",
        "tts_instructions",
        "assistant_persona_prompt",
        "openai_base_url",
        "strong_model_spec",
        "medium_model_spec",
        "fast_model_spec",
        "decision_model_spec",
        "utility_model_spec",
        "openrouter_utility_model",
        "openai_medium_model",
        "agent_model",
        "shortcut_ptt",
        "shortcut_cancel",
        "shortcut_mute",
        "shortcut_pause",
        "shortcut_overlay_toggle",
        "voice_input_device",
        "voice_stt_model",
    )
)

CURATED_SETTINGS_PRESETS: dict[str, Any] = {
    "languages": [
        {
            "id": "en",
            "label": "English",
        },
        {
            "id": "zh-CN",
            "label": "简体中文",
        },
    ],
    "color_palettes": [
        {
            "id": "cyber_indigo",
            "label": "Nebula Indigo / 星云靛蓝",
        },
        {
            "id": "aurora_cyan",
            "label": "Aurora Cyan / 极光冰青",
        },
        {
            "id": "emerald_jade",
            "label": "Emerald Jade / 翡翠幽林",
        },
        {
            "id": "amethyst_violet",
            "label": "Amethyst Dusk / 暮光紫晶",
        },
        {
            "id": "rose_neon",
            "label": "Crimson Rose / 绯红霓虹",
        },
        {
            "id": "amber_classic",
            "label": "Warm Amber / 暖曜琥珀",
        },
    ],
    "tts_models": [
        {
            "id": "bytedance-seed/seed-tts-3-0",
            "label": "Seed-TTS 3.0 (Recommended · Bilingual EN/ZH)",
            "default_voice": "multi_female_kailangjiejie_v3_uranus_bigtts",
        },
        {
            "id": "microsoft/mai-voice-2.1-flash",
            "label": "MAI-Voice 2.1 Flash (Fast · Low Cost)",
            "default_voice": "zh-CN-Mei:MAI-Voice-2.1-Flash",
        },
        {
            "id": "minimax/speech-2.8-turbo",
            "label": "MiniMax Speech 2.8 Turbo (Fast · Expressive)",
            "default_voice": "female-shaonv",
        },
    ],
    "tts_voices": [
        {
            "id": "multi_female_kailangjiejie_v3_uranus_bigtts",
            "label": "Cheerful Sister v3 / 开朗姐姐 v3 (Default · EN/ZH)",
            "model": "bytedance-seed/seed-tts-3-0",
        },
        {
            "id": "zh-CN-Mei:MAI-Voice-2.1-Flash",
            "label": "Mei (MAI-Voice)",
            "model": "microsoft/mai-voice-2.1-flash",
        },
        {
            "id": "female-shaonv",
            "label": "Youthful Female / 少女音色 (MiniMax)",
            "model": "minimax/speech-2.8-turbo",
        },
    ],
    "persona_presets": [
        {
            "id": "default",
            "label": "Default Buddy / 默认好友",
            "prompt": "",
        },
        {
            "id": "tsundere_tease",
            "label": "Teasing Buddy / 毒舌嫌弃损友",
            "prompt": "用有点嫌弃、爱吐槽但刀子嘴豆腐心的损友口吻说话，嘴上吐槽但还是替玩家着想",
        },
        {
            "id": "chill_minimal",
            "label": "Chill Minimalist / 冷静极简高手",
            "prompt": "冷静克制、惜字如金，像高手开黑报点一样直说重点，少用感叹词和废话",
        },
        {
            "id": "hype_cheer",
            "label": "Hype Cheerleader / 热情元气捧场",
            "prompt": "热情元气、超级捧场，像最铁的开黑搭子一样给足情绪价值和打气",
        },
    ],
    "llm_models": {
        "gemini": {
            "fast": [
                "gemini-3.6-flash",
                "qwen/qwen3-vl-235b-a22b-instruct",
                "deepseek/deepseek-v4.1-flash",
            ],
            "medium": ["gemini-4-helium", "gemini-4-neon"],
            "strong": ["gemini-4-neon", "gemini-4-helium"],
            "utility": ["gemini-4-helium"],
            "agent": ["gemini-4-helium", "gemini-4-neon"],
        },
        "openrouter": {
            "fast": [
                "qwen/qwen3-vl-30b-a3b-instruct",
                "qwen/qwen3-vl-235b-a22b-instruct",
                "deepseek/deepseek-v4.1-flash",
            ],
            "medium": ["qwen/qwen3-vl-235b-a22b-instruct"],
            "strong": ["qwen/qwen3-vl-235b-a22b-instruct"],
            "utility": ["qwen/qwen3-vl-30b-a3b-instruct"],
            "agent": ["qwen/qwen3-vl-235b-a22b-instruct"],
        },
        "openai": {
            "fast": ["gpt-6-luna"],
            "medium": ["gpt-6.2-sol", "gpt-6-luna"],
            "strong": ["gpt-6.2-sol"],
            "agent": ["gpt-6.2-sol", "gpt-6-luna"],
        },
    },
    "openai_base_urls": [
        {
            "url": "https://api.openai.com/v1",
            "label": "OpenAI Official",
        },
        {
            "url": "https://api.siliconflow.cn/v1",
            "label": "SiliconFlow / 硅基流动",
        },
        {
            "url": "https://dashscope.aliyuncs.com/compatible-mode/v1",
            "label": "DashScope / 阿里云百炼",
        },
        {
            "url": "https://api.deepseek.com/v1",
            "label": "DeepSeek",
        },
        {
            "url": "http://127.0.0.1:11434/v1",
            "label": "Local Ollama (:11434)",
        },
        {
            "url": "http://127.0.0.1:8001/v1",
            "label": "Local vLLM / LM Studio (:8001)",
        },
    ],
    "stt_models": {
        "gemini": [
            {
                "id": "gemini-3.5-transcribe",
                "label": "Gemini 3.5 Transcribe (Recommended · Smart Punctuation & Game Vocab / 推荐)",
            },
            {
                "id": "gemini-3.6-flash",
                "label": "Gemini 3.6 Flash (Multimodal Fallback / 多模态备选)",
            },
        ],
        "openrouter": [
            {
                "id": "openai/gpt-4o-mini-transcribe",
                "label": "GPT-4o Mini Transcribe (OpenRouter)",
            },
        ],
        "openai": [
            {
                "id": "gpt-4o-mini-transcribe",
                "label": "GPT-4o Mini Transcribe (OpenAI)",
            },
        ],
    },
    "default_shortcuts": {
        "shortcut_ptt": "F8",
        "shortcut_cancel": "Alt+Shift+X",
        "shortcut_mute": "Alt+Shift+M",
        "shortcut_pause": "Alt+Shift+P",
        "shortcut_overlay_toggle": "Alt+Shift+O",
    },
}

_CRYPTPROTECT_UI_FORBIDDEN = 0x01


def resolve_user_settings_path(custom_path: Path | None = None) -> Path:
    """Return the platform-appropriate user ``settings.json`` path."""
    if custom_path is not None:
        return Path(custom_path).expanduser()

    env_override = os.environ.get(USER_SETTINGS_ENV_VAR, "").strip()
    if env_override:
        return Path(env_override).expanduser()

    data_directory = resolve_data_directory()
    if data_directory is not None:
        return data_directory / "settings.json"

    if sys.platform == "win32":
        local_app_data = os.environ.get("LOCALAPPDATA", "").strip()
        if local_app_data:
            return Path(local_app_data) / "GameAssistance" / "settings.json"
        return Path.home() / "AppData" / "Local" / "GameAssistance" / "settings.json"

    xdg_config_home = os.environ.get("XDG_CONFIG_HOME", "").strip()
    if xdg_config_home:
        return Path(xdg_config_home) / "game-assistance" / "settings.json"
    return Path.home() / ".config" / "game-assistance" / "settings.json"


def mask_secret_preview(secret_value: str | None) -> str | None:
    """Format a safe masked preview (e.g. ``AIza...9xQp``) without exposing the key."""
    if not secret_value:
        return None
    stripped = secret_value.strip()
    if not stripped:
        return None
    if len(stripped) <= 10:
        return "****"
    return f"{stripped[:4]}...{stripped[-4:]}"


def _is_windows_dpapi_available() -> bool:
    return sys.platform == "win32"


if sys.platform == "win32":
    from ctypes import wintypes

    class _CryptoDataBlob(ctypes.Structure):
        _fields_ = [
            ("cbData", wintypes.DWORD),
            ("pbData", ctypes.POINTER(ctypes.c_char)),
        ]


def _dpapi_protect_bytes(raw_bytes: bytes) -> bytes:
    """Encrypt ``raw_bytes`` for the current Windows user via ``CryptProtectData``."""
    if not _is_windows_dpapi_available():
        raise RuntimeError("Windows DPAPI is only available on win32.")

    crypt32 = ctypes.WinDLL("crypt32", use_last_error=True)
    kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)

    crypt32.CryptProtectData.argtypes = [
        ctypes.POINTER(_CryptoDataBlob),
        ctypes.c_wchar_p,
        ctypes.POINTER(_CryptoDataBlob),
        ctypes.c_void_p,
        ctypes.c_void_p,
        wintypes.DWORD,
        ctypes.POINTER(_CryptoDataBlob),
    ]
    crypt32.CryptProtectData.restype = wintypes.BOOL

    kernel32.LocalFree.argtypes = [ctypes.c_void_p]
    kernel32.LocalFree.restype = ctypes.c_void_p

    input_buffer = ctypes.create_string_buffer(raw_bytes, len(raw_bytes))
    input_blob = _CryptoDataBlob(
        cbData=len(raw_bytes),
        pbData=ctypes.cast(input_buffer, ctypes.POINTER(ctypes.c_char)),
    )
    output_blob = _CryptoDataBlob()

    succeeded = crypt32.CryptProtectData(
        ctypes.byref(input_blob),
        "GameAssistance API Key",
        None,
        None,
        None,
        _CRYPTPROTECT_UI_FORBIDDEN,
        ctypes.byref(output_blob),
    )
    if not succeeded:
        win_error = ctypes.get_last_error()
        raise OSError(win_error, f"CryptProtectData failed with error code {win_error}.")

    try:
        return ctypes.string_at(output_blob.pbData, output_blob.cbData)
    finally:
        if output_blob.pbData:
            kernel32.LocalFree(output_blob.pbData)


def _dpapi_unprotect_bytes(protected_bytes: bytes) -> bytes:
    """Decrypt current-user Windows DPAPI bytes via ``CryptUnprotectData``."""
    if not _is_windows_dpapi_available():
        raise RuntimeError("Windows DPAPI is only available on win32.")

    crypt32 = ctypes.WinDLL("crypt32", use_last_error=True)
    kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)

    crypt32.CryptUnprotectData.argtypes = [
        ctypes.POINTER(_CryptoDataBlob),
        ctypes.POINTER(ctypes.c_wchar_p),
        ctypes.POINTER(_CryptoDataBlob),
        ctypes.c_void_p,
        ctypes.c_void_p,
        wintypes.DWORD,
        ctypes.POINTER(_CryptoDataBlob),
    ]
    crypt32.CryptUnprotectData.restype = wintypes.BOOL

    kernel32.LocalFree.argtypes = [ctypes.c_void_p]
    kernel32.LocalFree.restype = ctypes.c_void_p

    input_buffer = ctypes.create_string_buffer(protected_bytes, len(protected_bytes))
    input_blob = _CryptoDataBlob(
        cbData=len(protected_bytes),
        pbData=ctypes.cast(input_buffer, ctypes.POINTER(ctypes.c_char)),
    )
    output_blob = _CryptoDataBlob()

    succeeded = crypt32.CryptUnprotectData(
        ctypes.byref(input_blob),
        None,
        None,
        None,
        None,
        _CRYPTPROTECT_UI_FORBIDDEN,
        ctypes.byref(output_blob),
    )
    if not succeeded:
        win_error = ctypes.get_last_error()
        raise OSError(
            win_error, f"CryptUnprotectData failed with error code {win_error}."
        )

    try:
        return ctypes.string_at(output_blob.pbData, output_blob.cbData)
    finally:
        if output_blob.pbData:
            kernel32.LocalFree(output_blob.pbData)


def protect_secret_value(plaintext_secret: str) -> tuple[str, StorageProtection]:
    """Encode an API key for disk storage, using Windows DPAPI whenever available."""
    stripped = plaintext_secret.strip()
    if not stripped:
        raise ValueError("Cannot protect an empty secret.")
    if _is_windows_dpapi_available():
        protected_bytes = _dpapi_protect_bytes(stripped.encode("utf-8"))
        encoded = base64.b64encode(protected_bytes).decode("ascii")
        return f"{DPAPI_PREFIX}{encoded}", "dpapi"
    return stripped, "plain"


def unprotect_secret_value(
    stored_value: Any,
) -> tuple[str | None, StorageProtection | None]:
    """Decode one stored secret string, returning ``(plaintext, protection)``.

    Corrupt, non-string, or foreign-user DPAPI blobs degrade cleanly to
    ``(None, None)`` rather than crashing app startup.
    """
    if not isinstance(stored_value, str):
        return None, None
    stripped = stored_value.strip()
    if not stripped:
        return None, None
    if stripped.startswith(DPAPI_PREFIX):
        if not _is_windows_dpapi_available():
            return None, None
        encoded_payload = stripped[len(DPAPI_PREFIX) :]
        try:
            protected_bytes = base64.b64decode(encoded_payload.encode("ascii"), validate=True)
            decrypted_bytes = _dpapi_unprotect_bytes(protected_bytes)
            plaintext = decrypted_bytes.decode("utf-8").strip()
            return (plaintext, "dpapi") if plaintext else (None, None)
        except Exception:
            return None, None
    return stripped, "plain"


def _atomic_write_json(target_path: Path, payload: Mapping[str, Any]) -> None:
    """Write ``payload`` to ``target_path`` atomically so partial writes never corrupt settings."""
    target_path.parent.mkdir(parents=True, exist_ok=True)
    serialized = json.dumps(payload, ensure_ascii=False, indent=2) + "\n"
    temp_file_path: Path | None = None
    try:
        with tempfile.NamedTemporaryFile(
            mode="w",
            encoding="utf-8",
            dir=target_path.parent,
            prefix=f".{target_path.name}.",
            suffix=".tmp",
            delete=False,
        ) as temp_file:
            temp_file_path = Path(temp_file.name)
            temp_file.write(serialized)
            temp_file.flush()
            os.fsync(temp_file.fileno())
        os.replace(temp_file_path, target_path)
    finally:
        if temp_file_path is not None and temp_file_path.exists():
            try:
                temp_file_path.unlink()
            except OSError:
                pass


@dataclass(frozen=True)
class _LoadedRawOverrides:
    """Parsed disk contents of ``settings.json`` separated into raw values & metadata."""

    raw_values: dict[str, Any]
    decrypted_secrets: dict[str, str]
    secret_protections: dict[str, StorageProtection]


class UserSettingsStore:
    """Thread-safe sparse settings store merging ``settings.json`` over ``.env``."""

    def __init__(
        self,
        *,
        settings_path: Path | None = None,
        base_settings_factory: Callable[[], Settings] = Settings,
        secret_protector: Callable[[str], tuple[str, StorageProtection]] = protect_secret_value,
        secret_unprotector: Callable[[Any], tuple[str | None, StorageProtection | None]] = unprotect_secret_value,
    ) -> None:
        self._settings_path = resolve_user_settings_path(settings_path)
        self._base_settings_factory = base_settings_factory
        self._secret_protector = secret_protector
        self._secret_unprotector = secret_unprotector
        self._lock = threading.Lock()

    @property
    def settings_path(self) -> Path:
        return self._settings_path

    def _read_raw_overrides_unlocked(self) -> _LoadedRawOverrides:
        if not self._settings_path.is_file():
            return _LoadedRawOverrides({}, {}, {})

        try:
            raw_text = self._settings_path.read_text(encoding="utf-8")
            parsed = json.loads(raw_text)
        except (OSError, ValueError):
            return _LoadedRawOverrides({}, {}, {})

        if not isinstance(parsed, dict):
            return _LoadedRawOverrides({}, {}, {})

        raw_section = parsed.get("values")
        if not isinstance(raw_section, dict):
            return _LoadedRawOverrides({}, {}, {})

        raw_values: dict[str, Any] = {}
        decrypted_secrets: dict[str, str] = {}
        secret_protections: dict[str, StorageProtection] = {}

        for field_name, stored_value in raw_section.items():
            if field_name not in USER_EDITABLE_FIELDS:
                continue
            if field_name in SECRET_FIELD_SET:
                plaintext, protection = self._secret_unprotector(stored_value)
                if plaintext is not None and protection is not None:
                    raw_values[field_name] = stored_value
                    decrypted_secrets[field_name] = plaintext
                    secret_protections[field_name] = protection
                continue
            raw_values[field_name] = stored_value

        return _LoadedRawOverrides(
            raw_values=raw_values,
            decrypted_secrets=decrypted_secrets,
            secret_protections=secret_protections,
        )

    def _build_merged_settings_unlocked(
        self,
        base_settings: Settings,
        overrides: _LoadedRawOverrides,
    ) -> Settings:
        """Overlay valid ``overrides`` onto ``base_settings`` with full Pydantic validation."""
        merged_fields: dict[str, Any] = {}
        for field_name in Settings.model_fields:
            merged_fields[field_name] = getattr(base_settings, field_name)

        for field_name, raw_value in overrides.raw_values.items():
            if field_name in SECRET_FIELD_SET:
                plaintext = overrides.decrypted_secrets.get(field_name)
                if plaintext:
                    merged_fields[field_name] = SecretStr(plaintext)
                continue
            # Validate each field individually so one corrupted disk value
            # never breaks unrelated settings or startup.
            candidate = dict(merged_fields)
            candidate[field_name] = raw_value
            try:
                validated = Settings(_env_file=None, **candidate)
            except ValidationError:
                continue
            merged_fields[field_name] = getattr(validated, field_name)

        return Settings(_env_file=None, **merged_fields)

    def load_effective_settings(self) -> Settings:
        """Return effective validated ``Settings`` (``settings.json`` > ``.env`` > defaults)."""
        with self._lock:
            base_settings = self._base_settings_factory()
            overrides = self._read_raw_overrides_unlocked()
            return self._build_merged_settings_unlocked(base_settings, overrides)

    def update(
        self,
        patch: Mapping[str, Any],
        *,
        reset_fields: Sequence[str] = (),
    ) -> Settings:
        """Validate, atomically persist sparse updates, and return new effective ``Settings``."""
        if not isinstance(patch, Mapping):
            raise ValueError("patch must be a mapping of field names to values.")

        unknown_patch_fields = sorted(set(patch.keys()) - USER_EDITABLE_FIELDS)
        if unknown_patch_fields:
            raise ValueError(
                f"Unsupported settings field(s): {', '.join(unknown_patch_fields)}."
            )

        normalized_resets: list[str] = []
        for field_name in reset_fields:
            if not isinstance(field_name, str) or field_name not in USER_EDITABLE_FIELDS:
                raise ValueError(f"Unsupported reset field: {field_name!r}.")
            normalized_resets.append(field_name)

        with self._lock:
            base_settings = self._base_settings_factory()
            current_overrides = self._read_raw_overrides_unlocked()
            next_raw_values = dict(current_overrides.raw_values)
            next_decrypted_secrets = dict(current_overrides.decrypted_secrets)
            next_secret_protections = dict(current_overrides.secret_protections)

            for field_name in normalized_resets:
                next_raw_values.pop(field_name, None)
                next_decrypted_secrets.pop(field_name, None)
                next_secret_protections.pop(field_name, None)

            # Build full validation candidate before writing to disk.
            validation_candidate: dict[str, Any] = {}
            for field_name in Settings.model_fields:
                validation_candidate[field_name] = getattr(base_settings, field_name)
            for field_name, existing_value in next_raw_values.items():
                if field_name in SECRET_FIELD_SET:
                    plaintext = next_decrypted_secrets.get(field_name)
                    if plaintext:
                        validation_candidate[field_name] = SecretStr(plaintext)
                else:
                    validation_candidate[field_name] = existing_value

            for field_name, incoming_value in patch.items():
                if field_name in SECRET_FIELD_SET:
                    if incoming_value is None:
                        continue
                    if not isinstance(incoming_value, str):
                        raise ValueError(f"{field_name} must be a string or null.")
                    stripped_secret = incoming_value.strip()
                    if not stripped_secret:
                        # Explicit empty string clears the saved user override.
                        next_raw_values.pop(field_name, None)
                        next_decrypted_secrets.pop(field_name, None)
                        next_secret_protections.pop(field_name, None)
                        validation_candidate[field_name] = getattr(
                            base_settings, field_name
                        )
                    else:
                        encoded_secret, protection = self._secret_protector(
                            stripped_secret
                        )
                        next_raw_values[field_name] = encoded_secret
                        next_decrypted_secrets[field_name] = stripped_secret
                        next_secret_protections[field_name] = protection
                        validation_candidate[field_name] = SecretStr(stripped_secret)
                    continue

                if incoming_value is None:
                    if field_name in NULLABLE_STRING_FIELDS:
                        next_raw_values[field_name] = None
                        validation_candidate[field_name] = None
                    else:
                        # Reset non-nullable field back to .env / built-in default.
                        next_raw_values.pop(field_name, None)
                        validation_candidate[field_name] = getattr(
                            base_settings, field_name
                        )
                    continue

                normalized_value: Any = incoming_value
                if isinstance(incoming_value, str):
                    stripped_value = incoming_value.strip()
                    if not stripped_value:
                        if field_name in NULLABLE_STRING_FIELDS:
                            next_raw_values[field_name] = None
                            validation_candidate[field_name] = None
                        else:
                            next_raw_values.pop(field_name, None)
                            validation_candidate[field_name] = getattr(
                                base_settings, field_name
                            )
                        continue
                    normalized_value = stripped_value

                next_raw_values[field_name] = normalized_value
                validation_candidate[field_name] = normalized_value

            try:
                effective_settings = Settings(_env_file=None, **validation_candidate)
            except ValidationError as error:
                first_issue = error.errors()[0] if error.errors() else None
                detail = (
                    f"{'.'.join(str(part) for part in first_issue['loc'])}: {first_issue['msg']}"
                    if first_issue is not None
                    else str(error)
                )
                raise ValueError(f"Invalid settings update ({detail}).") from None

            # Normalize validated primitive values before persisting.
            persisted_values: dict[str, Any] = {}
            for field_name, stored_value in next_raw_values.items():
                if field_name in SECRET_FIELD_SET:
                    persisted_values[field_name] = stored_value
                else:
                    persisted_values[field_name] = getattr(
                        effective_settings, field_name
                    )

            document = {
                "version": SETTINGS_FILE_VERSION,
                "values": persisted_values,
            }
            _atomic_write_json(self._settings_path, document)
            return effective_settings

    def build_public_view(self) -> dict[str, Any]:
        """Return a JSON-safe, secret-free settings document for external UI clients."""
        with self._lock:
            base_settings = self._base_settings_factory()
            overrides = self._read_raw_overrides_unlocked()
            effective_settings = self._build_merged_settings_unlocked(
                base_settings, overrides
            )

            api_keys_view: dict[str, dict[str, Any]] = {}
            for secret_field in SECRET_FIELD_NAMES:
                user_plaintext = overrides.decrypted_secrets.get(secret_field)
                env_secret_holder = getattr(base_settings, secret_field)
                env_plaintext = (
                    env_secret_holder.get_secret_value().strip()
                    if env_secret_holder is not None
                    else ""
                )

                source: KeySource
                active_plaintext: str | None
                storage_protection: StorageProtection | None
                if user_plaintext:
                    source = "user_settings"
                    active_plaintext = user_plaintext
                    storage_protection = overrides.secret_protections.get(
                        secret_field, "plain"
                    )
                elif env_plaintext:
                    source = "env"
                    active_plaintext = env_plaintext
                    storage_protection = None
                else:
                    source = "none"
                    active_plaintext = None
                    storage_protection = None

                api_keys_view[secret_field] = {
                    "configured": bool(active_plaintext),
                    "source": source,
                    "masked_preview": mask_secret_preview(active_plaintext),
                    "storage_protection": storage_protection,
                    "has_env_fallback": bool(env_plaintext),
                }

            has_any_llm_key = any(
                api_keys_view[name]["configured"] for name in SECRET_FIELD_NAMES
            )

            values_view: dict[str, Any] = {}
            overridden_fields: list[str] = []
            for field_name in (
                VOICE_AUDIO_FIELD_NAMES
                + MODEL_FIELD_NAMES
                + GENERAL_FIELD_NAMES
                + SHORTCUT_VOICE_FIELD_NAMES
            ):
                values_view[field_name] = getattr(effective_settings, field_name)
                if field_name in overrides.raw_values:
                    overridden_fields.append(field_name)

            from app.engines.routing import resolve_effective_model_routes

            resolved_models = resolve_effective_model_routes(effective_settings).to_dict()

            return {
                "settings_path": str(self._settings_path),
                "dpapi_supported": _is_windows_dpapi_available(),
                "has_any_llm_key": has_any_llm_key,
                "api_keys": api_keys_view,
                "values": values_view,
                "resolved_models": resolved_models,
                "overridden_fields": sorted(overridden_fields),
                "presets": CURATED_SETTINGS_PRESETS,
            }


__all__ = [
    "CURATED_SETTINGS_PRESETS",
    "DPAPI_PREFIX",
    "GENERAL_FIELD_NAMES",
    "KeySource",
    "MODEL_FIELD_NAMES",
    "SECRET_FIELD_NAMES",
    "SECRET_FIELD_SET",
    "SETTINGS_FILE_VERSION",
    "SHORTCUT_VOICE_FIELD_NAMES",
    "SecretFieldName",
    "StorageProtection",
    "USER_EDITABLE_FIELDS",
    "USER_SETTINGS_ENV_VAR",
    "UserSettingsStore",
    "VOICE_AUDIO_FIELD_NAMES",
    "mask_secret_preview",
    "protect_secret_value",
    "resolve_user_settings_path",
    "unprotect_secret_value",
]
