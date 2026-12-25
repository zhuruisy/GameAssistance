"""Swappable async speech-to-text (STT) providers for push-to-talk voice input.

Supports three zero-extra-dependency backends behind ``SpeechToTextProvider``:
1. ``GeminiSpeechToTextProvider`` (default when ``GEMINI_API_KEY`` is configured):
   calls ``gemini-3.5-transcribe`` via ``google-genai`` ``v1beta``
   ``client.aio.interactions.create`` with inline base64 ``audio/wav``,
   ``mode="smart"``, and dynamic ``custom_vocabulary`` biasing extracted from
   active ``MatchState``. Also supports general multimodal ``gemini-*`` models
   (such as ``gemini-3.6-flash``) via ``generate_content`` when explicitly
   selected.
2. ``OpenRouterSpeechToTextProvider``: calls OpenRouter's OpenAI-compatible
   ``POST /api/v1/audio/transcriptions`` via ``httpx2`` (default
   ``openai/gpt-4o-mini-transcribe``).
3. ``OpenAISpeechToTextProvider``: calls OpenAI's official
   ``AsyncOpenAI.audio.transcriptions.create`` (default
   ``gpt-4o-mini-transcribe``).
"""

from __future__ import annotations

import base64
import io
import time
from typing import Any

from app.config import Settings
from app.voice.base import (
    DEFAULT_GEMINI_STT_MODEL,
    DEFAULT_OPENAI_STT_MODEL,
    DEFAULT_OPENROUTER_STT_MODEL,
    SpeechToTextProvider,
    TranscriptionRequest,
    TranscriptionResult,
    VoiceError,
)

OPENROUTER_TRANSCRIPTIONS_URL = "https://openrouter.ai/api/v1/audio/transcriptions"
DEFAULT_STT_TIMEOUT_SECONDS = 25.0
DEFAULT_GEMINI_MAX_CUSTOM_VOCABULARY = 100


def _redact_api_key(message: str, api_key: str) -> str:
    if not api_key:
        return message
    return message.replace(api_key, "[REDACTED]")


def _clean_transcript_text(raw_text: str | None) -> str:
    if not raw_text:
        return ""
    return " ".join(raw_text.strip().splitlines()).strip()


class GeminiSpeechToTextProvider:
    """Async STT provider using Gemini 3.5 Transcribe (or Gemini multimodal fallback)."""

    def __init__(
        self,
        *,
        api_key: str,
        model: str = DEFAULT_GEMINI_STT_MODEL,
        client: Any | None = None,
    ) -> None:
        stripped_key = api_key.strip()
        if not stripped_key:
            raise VoiceError("未配置 GEMINI_API_KEY，无法使用 Gemini 语音转写。")
        stripped_model = model.strip() or DEFAULT_GEMINI_STT_MODEL
        self._api_key = stripped_key
        self._model = stripped_model
        self._client = client
        self._owns_client = client is None

    @property
    def provider_name(self) -> str:
        return "gemini"

    @property
    def model_name(self) -> str:
        return self._model

    def _ensure_client(self) -> Any:
        if self._client is None:
            from google import genai

            self._client = genai.Client(
                api_key=self._api_key,
                http_options={"api_version": "v1beta"},
            )
            self._owns_client = True
        return self._client

    def _uses_dedicated_transcribe_api(self) -> bool:
        return "transcribe" in self._model.casefold()

    async def transcribe(
        self,
        request: TranscriptionRequest,
    ) -> TranscriptionResult:
        client = self._ensure_client()
        started_at = time.perf_counter()

        try:
            if self._uses_dedicated_transcribe_api():
                encoded_audio = base64.b64encode(request.wav_bytes).decode("ascii")
                transcription_config: dict[str, Any] = {
                    "mode": "smart",
                }
                if request.language_codes:
                    transcription_config["language_codes"] = list(
                        request.language_codes
                    )
                if request.custom_vocabulary:
                    transcription_config["custom_vocabulary"] = list(
                        request.custom_vocabulary[:DEFAULT_GEMINI_MAX_CUSTOM_VOCABULARY]
                    )

                interaction = await client.aio.interactions.create(
                    model=self._model,
                    input=[
                        {
                            "type": "audio",
                            "data": encoded_audio,
                            "mime_type": request.mime_type,
                        }
                    ],
                    generation_config={
                        "transcription_config": transcription_config,
                    },
                )
                interaction_errors = getattr(interaction, "errors", None)
                if interaction_errors:
                    raise VoiceError(
                        _redact_api_key(
                            f"Gemini 语音转写返回错误：{interaction_errors}",
                            self._api_key,
                        )
                    )
                transcript_text = _clean_transcript_text(
                    getattr(interaction, "output_text", None)
                )
            else:
                from google.genai import types

                vocab_clause = (
                    f"参考可能出现的游戏术语/英雄名：{', '.join(request.custom_vocabulary[:60])}。"
                    if request.custom_vocabulary
                    else ""
                )
                prompt_text = (
                    "请将这段玩家语音精确转写为简洁自然的文本，去掉无意义的口癖（如嗯、呃），"
                    "保留中英混说的游戏术语与标点，只输出转写文本本身，不要添加任何解释。"
                    f"{vocab_clause}"
                )
                config = types.GenerateContentConfig(
                    temperature=0.0,
                    max_output_tokens=256,
                    thinking_config=types.ThinkingConfig(thinking_level="minimal"),
                )
                response = await client.aio.models.generate_content(
                    model=self._model,
                    contents=[
                        types.Part.from_bytes(
                            data=request.wav_bytes,
                            mime_type=request.mime_type,
                        ),
                        prompt_text,
                    ],
                    config=config,
                )
                transcript_text = _clean_transcript_text(getattr(response, "text", None))
        except VoiceError:
            raise
        except Exception as error:
            safe_detail = _redact_api_key(
                str(error) or type(error).__name__,
                self._api_key,
            )
            raise VoiceError(f"Gemini 语音转写失败：{safe_detail}") from None

        latency_seconds = max(0.0, time.perf_counter() - started_at)
        return TranscriptionResult(
            text=transcript_text,
            provider=self.provider_name,
            model=self._model,
            latency_seconds=round(latency_seconds, 3),
        )

    async def aclose(self) -> None:
        if self._client is not None and self._owns_client:
            aio_client = getattr(self._client, "aio", None)
            aclose_method = getattr(aio_client, "aclose", None)
            if callable(aclose_method):
                try:
                    await aclose_method()
                except Exception:
                    pass
            self._client = None


class OpenRouterSpeechToTextProvider:
    """Async STT provider using OpenRouter's unified ``/audio/transcriptions`` endpoint."""

    def __init__(
        self,
        *,
        api_key: str,
        model: str = DEFAULT_OPENROUTER_STT_MODEL,
        endpoint_url: str = OPENROUTER_TRANSCRIPTIONS_URL,
        timeout_seconds: float = DEFAULT_STT_TIMEOUT_SECONDS,
        http_client: Any | None = None,
    ) -> None:
        stripped_key = api_key.strip()
        if not stripped_key:
            raise VoiceError("未配置 OPENROUTER_API_KEY，无法使用 OpenRouter 语音转写。")
        self._api_key = stripped_key
        self._model = model.strip() or DEFAULT_OPENROUTER_STT_MODEL
        self._endpoint_url = endpoint_url
        self._timeout_seconds = float(timeout_seconds)
        self._http_client = http_client
        self._owns_http_client = http_client is None

    @property
    def provider_name(self) -> str:
        return "openrouter"

    @property
    def model_name(self) -> str:
        return self._model

    def _ensure_http_client(self) -> Any:
        if self._http_client is None:
            import httpx2

            self._http_client = httpx2.AsyncClient(
                timeout=httpx2.Timeout(self._timeout_seconds),
            )
            self._owns_http_client = True
        return self._http_client

    async def transcribe(
        self,
        request: TranscriptionRequest,
    ) -> TranscriptionResult:
        http_client = self._ensure_http_client()
        started_at = time.perf_counter()

        form_data: dict[str, str] = {"model": self._model}
        if request.prompt_hint:
            form_data["prompt"] = request.prompt_hint
        elif request.custom_vocabulary:
            form_data["prompt"] = ", ".join(request.custom_vocabulary[:50])

        headers = {
            "Authorization": f"Bearer {self._api_key}",
            "HTTP-Referer": "https://github.com/GameAssistance",
            "X-Title": "GameAssistance",
        }
        files = {
            "file": ("voice.wav", request.wav_bytes, request.mime_type),
        }

        try:
            response = await http_client.post(
                self._endpoint_url,
                headers=headers,
                data=form_data,
                files=files,
            )
        except Exception as error:
            safe_detail = _redact_api_key(
                str(error) or type(error).__name__,
                self._api_key,
            )
            raise VoiceError(f"OpenRouter 语音转写请求失败：{safe_detail}") from None

        if response.status_code != 200:
            snippet = _redact_api_key(response.text.strip(), self._api_key)
            if len(snippet) > 180:
                snippet = snippet[:177] + "..."
            raise VoiceError(
                f"OpenRouter 语音转写返回 HTTP {response.status_code}"
                + (f"：{snippet}" if snippet else "。")
            )

        try:
            body = response.json()
        except Exception:
            body = {"text": response.text}

        raw_text = body.get("text") if isinstance(body, dict) else str(body)
        transcript_text = _clean_transcript_text(
            raw_text if isinstance(raw_text, str) else ""
        )
        latency_seconds = max(0.0, time.perf_counter() - started_at)
        return TranscriptionResult(
            text=transcript_text,
            provider=self.provider_name,
            model=self._model,
            latency_seconds=round(latency_seconds, 3),
        )

    async def aclose(self) -> None:
        if self._http_client is not None and self._owns_http_client:
            aclose_method = getattr(self._http_client, "aclose", None)
            if callable(aclose_method):
                try:
                    await aclose_method()
                except Exception:
                    pass
            self._http_client = None


class OpenAISpeechToTextProvider:
    """Async STT provider using OpenAI's official ``audio.transcriptions`` API."""

    def __init__(
        self,
        *,
        api_key: str,
        model: str = DEFAULT_OPENAI_STT_MODEL,
        base_url: str | None = None,
        client: Any | None = None,
    ) -> None:
        stripped_key = api_key.strip()
        if not stripped_key:
            raise VoiceError("未配置 OPENAI_API_KEY，无法使用 OpenAI 语音转写。")
        self._api_key = stripped_key
        self._model = model.strip() or DEFAULT_OPENAI_STT_MODEL
        self._base_url = base_url.strip().rstrip("/") if base_url and base_url.strip() else None
        self._client = client
        self._owns_client = client is None

    @property
    def provider_name(self) -> str:
        return "openai"

    @property
    def model_name(self) -> str:
        return self._model

    def _ensure_client(self) -> Any:
        if self._client is None:
            from openai import AsyncOpenAI

            client_kwargs: dict[str, Any] = {"api_key": self._api_key}
            if self._base_url is not None:
                client_kwargs["base_url"] = self._base_url
            self._client = AsyncOpenAI(**client_kwargs)
            self._owns_client = True
        return self._client

    async def transcribe(
        self,
        request: TranscriptionRequest,
    ) -> TranscriptionResult:
        client = self._ensure_client()
        started_at = time.perf_counter()

        audio_buffer = io.BytesIO(request.wav_bytes)
        audio_buffer.name = "voice.wav"

        kwargs: dict[str, Any] = {
            "model": self._model,
            "file": audio_buffer,
        }
        if request.prompt_hint:
            kwargs["prompt"] = request.prompt_hint
        elif request.custom_vocabulary:
            kwargs["prompt"] = ", ".join(request.custom_vocabulary[:50])

        try:
            response = await client.audio.transcriptions.create(**kwargs)
        except Exception as error:
            safe_detail = _redact_api_key(
                str(error) or type(error).__name__,
                self._api_key,
            )
            raise VoiceError(f"OpenAI 语音转写失败：{safe_detail}") from None

        raw_text = (
            getattr(response, "text", None)
            if not isinstance(response, str)
            else response
        )
        transcript_text = _clean_transcript_text(raw_text)
        latency_seconds = max(0.0, time.perf_counter() - started_at)
        return TranscriptionResult(
            text=transcript_text,
            provider=self.provider_name,
            model=self._model,
            latency_seconds=round(latency_seconds, 3),
        )

    async def aclose(self) -> None:
        if self._client is not None and self._owns_client:
            close_method = getattr(self._client, "close", None)
            if callable(close_method):
                try:
                    await close_method()
                except Exception:
                    pass
            self._client = None


def _extract_secret(secret_holder: Any) -> str:
    if secret_holder is None:
        return ""
    value = secret_holder.get_secret_value()
    return value.strip() if isinstance(value, str) else ""


def create_speech_to_text_provider(
    settings: Settings,
    *,
    provider_override: str | None = None,
    model_override: str | None = None,
) -> SpeechToTextProvider:
    """Create the active ``SpeechToTextProvider`` honoring user preference & available keys."""
    requested_provider = (
        provider_override
        if provider_override is not None
        else settings.voice_stt_provider
    )
    requested_model = (
        model_override.strip()
        if isinstance(model_override, str) and model_override.strip()
        else (
            settings.voice_stt_model.strip()
            if isinstance(settings.voice_stt_model, str)
            and settings.voice_stt_model.strip()
            else None
        )
    )

    gemini_key = _extract_secret(settings.gemini_api_key)
    openrouter_key = _extract_secret(settings.openrouter_api_key)
    openai_key = _extract_secret(settings.openai_api_key)

    resolved_provider = requested_provider
    if resolved_provider == "auto":
        if gemini_key:
            resolved_provider = "gemini"
        elif openrouter_key:
            resolved_provider = "openrouter"
        elif openai_key:
            resolved_provider = "openai"
        else:
            raise VoiceError(
                "尚未配置可用的语音转写 API Key，请先在「API 密钥」中填写 Gemini、OpenRouter 或 OpenAI Key。"
            )

    if resolved_provider == "gemini":
        if not gemini_key:
            raise VoiceError("未配置 GEMINI_API_KEY，无法使用 Gemini 语音转写。")
        return GeminiSpeechToTextProvider(
            api_key=gemini_key,
            model=requested_model or DEFAULT_GEMINI_STT_MODEL,
        )

    if resolved_provider == "openrouter":
        if not openrouter_key:
            raise VoiceError("未配置 OPENROUTER_API_KEY，无法使用 OpenRouter 语音转写。")
        return OpenRouterSpeechToTextProvider(
            api_key=openrouter_key,
            model=requested_model or DEFAULT_OPENROUTER_STT_MODEL,
        )

    if resolved_provider == "openai":
        if not openai_key:
            raise VoiceError("未配置 OPENAI_API_KEY，无法使用 OpenAI 语音转写。")
        from app.config import normalize_openai_base_url

        return OpenAISpeechToTextProvider(
            api_key=openai_key,
            model=requested_model or DEFAULT_OPENAI_STT_MODEL,
            base_url=normalize_openai_base_url(settings.openai_base_url),
        )

    raise VoiceError(f"不支持的语音转写服务商：{resolved_provider!r}。")


__all__ = [
    "DEFAULT_STT_TIMEOUT_SECONDS",
    "GeminiSpeechToTextProvider",
    "OPENROUTER_TRANSCRIPTIONS_URL",
    "OpenAISpeechToTextProvider",
    "OpenRouterSpeechToTextProvider",
    "create_speech_to_text_provider",
]
