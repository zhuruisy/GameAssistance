"""OpenRouter streaming PCM speech synthesis provider.

Uses a persistent ``httpx2.AsyncClient`` keep-alive pool to stream raw signed
16-bit little-endian linear PCM directly from OpenRouter's unified
``/api/v1/audio/speech`` endpoint with zero intermediate audio decoding.
"""

from __future__ import annotations

from collections.abc import AsyncIterator
from typing import TYPE_CHECKING, Any

import httpx2

from app.tts.base import AudioSpec, PcmAudioStream, TTSConfig, TTSError

if TYPE_CHECKING:
    from app.config import Settings

OPENROUTER_SPEECH_URL = "https://openrouter.ai/api/v1/audio/speech"
DEFAULT_HTTP_REFERER = "https://github.com/GameAssistance"
DEFAULT_APP_TITLE = "GameAssistance"


def parse_pcm_content_type(
    content_type: str,
    *,
    fallback_spec: AudioSpec,
) -> AudioSpec:
    """Parse ``rate`` / ``channels`` parameters from a PCM ``Content-Type`` header.

    Tolerates mixed case, extra whitespace, quoted parameter values, and any
    parameter ordering (for example ``audio/pcm; rate=24000; channels=1``).
    Missing or malformed parameters safely fall back to ``fallback_spec``.
    """
    if not content_type or not content_type.strip():
        return fallback_spec

    parts = [segment.strip() for segment in content_type.split(";") if segment.strip()]
    if not parts:
        return fallback_spec

    sample_rate_hz = fallback_spec.sample_rate_hz
    channels = fallback_spec.channels
    sample_width_bytes = fallback_spec.sample_width_bytes

    for parameter in parts[1:]:
        if "=" not in parameter:
            continue
        raw_key, raw_value = parameter.split("=", 1)
        key = raw_key.strip().lower()
        value = raw_value.strip().strip('"').strip("'")
        if not value:
            continue

        if key in ("rate", "sample_rate", "samplerate"):
            parsed_rate = _parse_positive_int(value)
            if parsed_rate is not None:
                sample_rate_hz = parsed_rate
        elif key == "channels":
            parsed_channels = _parse_positive_int(value)
            if parsed_channels is not None:
                channels = parsed_channels
        elif key in ("bits", "bit_depth"):
            parsed_bits = _parse_positive_int(value)
            if parsed_bits is not None and parsed_bits % 8 == 0:
                sample_width_bytes = parsed_bits // 8

    return AudioSpec(
        sample_rate_hz=sample_rate_hz,
        channels=channels,
        sample_width_bytes=sample_width_bytes,
    )


def _parse_positive_int(raw_value: str) -> int | None:
    try:
        parsed = int(raw_value)
    except ValueError:
        return None
    return parsed if parsed > 0 else None


def align_pcm_chunk(
    raw_chunk: bytes,
    pending_bytes: bytes,
    *,
    frame_bytes: int,
) -> tuple[bytes, bytes]:
    """Align incoming network bytes to whole multi-channel PCM frame boundaries.

    Concatenates ``pending_bytes + raw_chunk``, slices off the largest whole
    multiple of ``frame_bytes``, and returns ``(aligned_chunk, new_pending)``.
    """
    if isinstance(frame_bytes, bool) or not isinstance(frame_bytes, int) or frame_bytes < 1:
        raise ValueError(f"frame_bytes must be a positive integer (got {frame_bytes!r}).")

    if not pending_bytes and not raw_chunk:
        return b"", b""

    combined = raw_chunk if not pending_bytes else pending_bytes + raw_chunk
    remainder = len(combined) % frame_bytes
    if remainder == 0:
        return combined, b""

    aligned_length = len(combined) - remainder
    return combined[:aligned_length], combined[aligned_length:]


def _redact_secret(text: str, *, secret: str) -> str:
    if secret and secret in text:
        return text.replace(secret, "[REDACTED]")
    return text


def _sanitize_error_body(
    raw_body: bytes,
    *,
    api_key: str,
    max_chars: int = 300,
) -> str:
    decoded = raw_body.decode("utf-8", errors="replace")
    collapsed = " ".join(decoded.split())
    redacted = _redact_secret(collapsed, secret=api_key)
    if len(redacted) > max_chars:
        return redacted[: max_chars - 3] + "..."
    return redacted


class _AlignedPcmStream:
    """Async iterator yielding frame-aligned PCM chunks with guaranteed response close.

    Unlike a plain async generator, calling ``await stream.aclose()`` closes the
    underlying ``httpx2.Response`` even if iteration never started.
    """

    def __init__(
        self,
        response: httpx2.Response,
        *,
        frame_bytes: int,
        stream_chunk_bytes: int | None,
        api_key: str,
    ) -> None:
        self._response = response
        self._frame_bytes = frame_bytes
        self._stream_chunk_bytes = stream_chunk_bytes
        self._api_key = api_key
        self._raw_iterator: AsyncIterator[bytes] | None = None
        self._pending_bytes: bytes = b""
        self._closed = False

    def __aiter__(self) -> _AlignedPcmStream:
        return self

    async def __anext__(self) -> bytes:
        if self._closed:
            raise StopAsyncIteration
        if self._raw_iterator is None:
            self._raw_iterator = self._response.aiter_bytes(
                chunk_size=self._stream_chunk_bytes
            )
        try:
            while True:
                raw_chunk = await self._raw_iterator.__anext__()
                if not raw_chunk:
                    continue
                aligned_chunk, self._pending_bytes = align_pcm_chunk(
                    raw_chunk,
                    self._pending_bytes,
                    frame_bytes=self._frame_bytes,
                )
                if aligned_chunk:
                    return aligned_chunk
        except StopAsyncIteration:
            await self.aclose()
            raise
        except httpx2.HTTPError as error:
            await self.aclose()
            safe_message = _redact_secret(str(error), secret=self._api_key)
            raise TTSError(
                f"OpenRouter TTS stream interrupted ({type(error).__name__}): {safe_message}"
            ) from error
        except BaseException:
            await self.aclose()
            raise

    async def aclose(self) -> None:
        if self._closed:
            return
        self._closed = True
        self._raw_iterator = None
        await self._response.aclose()


class OpenRouterSpeechProvider:
    """Async OpenRouter ``/api/v1/audio/speech`` provider streaming raw PCM bytes."""

    def __init__(
        self,
        api_key: str,
        *,
        endpoint_url: str = OPENROUTER_SPEECH_URL,
        http_client: httpx2.AsyncClient | None = None,
        connect_timeout_seconds: float = 10.0,
        read_timeout_seconds: float = 30.0,
        http_referer: str = DEFAULT_HTTP_REFERER,
        app_title: str = DEFAULT_APP_TITLE,
        stream_chunk_bytes: int | None = None,
    ) -> None:
        if not isinstance(api_key, str) or not api_key.strip():
            raise TTSError("OPENROUTER_API_KEY is missing or empty.")
        if stream_chunk_bytes is not None and (
            isinstance(stream_chunk_bytes, bool)
            or not isinstance(stream_chunk_bytes, int)
            or stream_chunk_bytes < 1
        ):
            raise ValueError(
                f"stream_chunk_bytes must be a positive integer or None (got {stream_chunk_bytes!r})."
            )
        if connect_timeout_seconds <= 0 or read_timeout_seconds <= 0:
            raise ValueError("HTTP timeouts must be positive.")

        self._api_key = api_key.strip()
        self._endpoint_url = endpoint_url
        self._http_referer = http_referer
        self._app_title = app_title
        self._stream_chunk_bytes = stream_chunk_bytes
        self._last_content_type: str | None = None
        self._closed = False

        if http_client is not None:
            self._http_client = http_client
            self._owns_http_client = False
        else:
            timeout = httpx2.Timeout(
                connect=connect_timeout_seconds,
                read=read_timeout_seconds,
                write=connect_timeout_seconds,
                pool=connect_timeout_seconds,
            )
            limits = httpx2.Limits(
                max_connections=4,
                max_keepalive_connections=2,
            )
            self._http_client = httpx2.AsyncClient(timeout=timeout, limits=limits)
            self._owns_http_client = True

    @classmethod
    def from_settings(cls, settings: Settings) -> OpenRouterSpeechProvider:
        """Build an ``OpenRouterSpeechProvider`` from validated ``Settings``."""
        if settings.openrouter_api_key is None:
            raise TTSError(
                "OPENROUTER_API_KEY is not configured. Add it to .env to enable voice output."
            )
        return cls(settings.openrouter_api_key.get_secret_value())

    @property
    def last_content_type(self) -> str | None:
        """Raw ``Content-Type`` header returned by the most recent successful request."""
        return self._last_content_type

    def __repr__(self) -> str:
        return f"OpenRouterSpeechProvider(endpoint_url={self._endpoint_url!r})"

    async def synthesize_stream(
        self,
        text: str,
        config: TTSConfig,
    ) -> PcmAudioStream:
        """Open a streamed OpenRouter TTS call and return resolved spec + aligned PCM chunks."""
        if self._closed:
            raise TTSError("OpenRouterSpeechProvider has already been closed.")
        if not text or not text.strip():
            raise TTSError("Cannot synthesize empty text.")
        if config.response_format != "pcm":
            raise TTSError(
                f"Streaming PCM playback requires response_format='pcm' "
                f"(got {config.response_format!r})."
            )

        payload: dict[str, Any] = {
            "model": config.model,
            "input": text,
            "voice": config.voice,
            "response_format": config.response_format,
        }
        if config.speed != 1.0:
            payload["speed"] = config.speed
        if config.instructions is not None:
            payload["instructions"] = config.instructions

        headers = {
            "Authorization": f"Bearer {self._api_key}",
            "Content-Type": "application/json",
            "HTTP-Referer": self._http_referer,
            "X-Title": self._app_title,
        }
        request_timeout = httpx2.Timeout(
            connect=config.connect_timeout_seconds,
            read=config.read_timeout_seconds,
            write=config.connect_timeout_seconds,
            pool=config.connect_timeout_seconds,
        )

        try:
            request = self._http_client.build_request(
                "POST",
                self._endpoint_url,
                headers=headers,
                json=payload,
                timeout=request_timeout,
            )
            response = await self._http_client.send(request, stream=True)
        except httpx2.HTTPError as error:
            safe_message = _redact_secret(str(error), secret=self._api_key)
            raise TTSError(
                f"OpenRouter TTS request failed ({type(error).__name__}): {safe_message}"
            ) from error

        if response.status_code != 200:
            try:
                raw_error_body = await response.aread()
            except httpx2.HTTPError:
                raw_error_body = b""
            finally:
                await response.aclose()
            detail = _sanitize_error_body(raw_error_body, api_key=self._api_key)
            raise TTSError(
                f"OpenRouter TTS HTTP {response.status_code}: {detail or 'empty error body'}"
            )

        content_type = response.headers.get("content-type", "")
        self._last_content_type = content_type
        audio_spec = parse_pcm_content_type(
            content_type,
            fallback_spec=config.fallback_audio_spec,
        )

        aligned_stream = _AlignedPcmStream(
            response,
            frame_bytes=audio_spec.frame_bytes,
            stream_chunk_bytes=self._stream_chunk_bytes,
            api_key=self._api_key,
        )
        return PcmAudioStream(audio_spec=audio_spec, chunks=aligned_stream)

    async def aclose(self) -> None:
        """Close the owned ``httpx2.AsyncClient`` pool cleanly (idempotent)."""
        if self._closed:
            return
        self._closed = True
        if self._owns_http_client:
            await self._http_client.aclose()
