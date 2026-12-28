"""Thin FastAPI router adapting HTTP/SSE requests onto ``SessionController``.

Together with ``app.main``, this is the only module in the backend that imports
FastAPI. Request validation schemas live in ``app.api.schemas`` and session
orchestration lives in ``app.api.controller``.
"""

from __future__ import annotations

from typing import Any

from fastapi import APIRouter, Depends, HTTPException, Request, status
from fastapi.responses import StreamingResponse

from app.api.controller import SessionConflictError, SessionController
from app.api.schemas import (
    ChatRequest,
    GameWikiBuildRequest,
    GameWikiUpdateRequest,
    HotkeyActionRequest,
    MuteRequest,
    ProviderModelsRequest,
    SessionAskRequest,
    SessionStartRequest,
    SettingsUpdateRequest,
    TTSPreviewRequest,
    TestApiKeyRequest,
    VoicePttStartRequest,
    VoiceTestRequest,
)
from app.capture import CaptureError
from app.engines import EngineError
from app.tts import TTSError
from app.voice import VoiceError


def get_session_controller(request: Request) -> SessionController:
    """FastAPI dependency returning the app's ``SessionController`` instance."""
    controller = getattr(request.app.state, "session_controller", None)
    if not isinstance(controller, SessionController):
        raise RuntimeError("SessionController is not attached to app.state.")
    return controller


router = APIRouter(prefix="/api")


@router.get("/health")
async def get_health(
    controller: SessionController = Depends(get_session_controller),
) -> dict[str, Any]:
    """Lightweight server liveness and current session state summary."""
    return controller.health_payload()


@router.get("/session")
async def get_session(
    controller: SessionController = Depends(get_session_controller),
) -> dict[str, Any]:
    """Return the current uniform session, match-state, and TTS snapshot."""
    return controller.snapshot_payload()


@router.post("/session/start")
async def start_session(
    request_body: SessionStartRequest,
    controller: SessionController = Depends(get_session_controller),
) -> dict[str, Any]:
    """Start watching the requested game window."""
    try:
        return await controller.start(request_body)
    except SessionConflictError as error:
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail=str(error),
        ) from None
    except (CaptureError, ValueError) as error:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail=str(error),
        ) from None
    except EngineError as error:
        raise HTTPException(
            status_code=status.HTTP_502_BAD_GATEWAY,
            detail=str(error),
        ) from None


@router.post("/session/stop")
async def stop_session(
    controller: SessionController = Depends(get_session_controller),
) -> dict[str, Any]:
    """Stop the active session if any (idempotent)."""
    return await controller.stop(reason="user_stop")


@router.post("/session/pause")
async def pause_session(
    controller: SessionController = Depends(get_session_controller),
) -> dict[str, Any]:
    """Pause Watch Loop ticks and interrupt trailing TTS audio."""
    try:
        return await controller.pause()
    except SessionConflictError as error:
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail=str(error),
        ) from None


@router.post("/session/resume")
async def resume_session(
    controller: SessionController = Depends(get_session_controller),
) -> dict[str, Any]:
    """Resume a paused Watch Loop session."""
    try:
        return await controller.resume()
    except SessionConflictError as error:
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail=str(error),
        ) from None


@router.post("/session/toggle-pause")
async def toggle_pause_session(
    request_body: HotkeyActionRequest | None = None,
    controller: SessionController = Depends(get_session_controller),
) -> dict[str, Any]:
    """Atomically toggle an active watch session between running and paused."""
    from_hotkey = request_body.from_hotkey if request_body is not None else False
    try:
        return await controller.toggle_pause(from_hotkey=from_hotkey)
    except SessionConflictError as error:
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail=str(error),
        ) from None


@router.post("/session/cancel")
async def cancel_reply(
    request_body: HotkeyActionRequest | None = None,
    controller: SessionController = Depends(get_session_controller),
) -> dict[str, bool]:
    """Cancel any in-flight voice capture, model reply, and trailing TTS playback."""
    from_hotkey = request_body.from_hotkey if request_body is not None else False
    return await controller.cancel(from_hotkey=from_hotkey)


@router.post("/session/ask")
async def ask_question(
    request_body: SessionAskRequest,
    controller: SessionController = Depends(get_session_controller),
) -> dict[str, Any]:
    """Interrupt any ongoing speech and answer a user question with the live frame."""
    try:
        return await controller.ask(request_body)
    except SessionConflictError as error:
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail=str(error),
        ) from None
    except (CaptureError, ValueError) as error:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail=str(error),
        ) from None
    except (EngineError, TimeoutError) as error:
        raise HTTPException(
            status_code=status.HTTP_502_BAD_GATEWAY,
            detail=str(error),
        ) from None


@router.post("/chat")
async def chat_with_assistant(
    request_body: ChatRequest,
    controller: SessionController = Depends(get_session_controller),
) -> dict[str, Any]:
    """Always-on chat endpoint routing IDLE/agent mode to LangChain and in-game tiers to WatchSession."""
    try:
        return await controller.chat(request_body)
    except SessionConflictError as error:
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail=str(error),
        ) from None
    except (CaptureError, ValueError) as error:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail=str(error),
        ) from None
    except (EngineError, TimeoutError) as error:
        raise HTTPException(
            status_code=status.HTTP_502_BAD_GATEWAY,
            detail=str(error),
        ) from None


@router.post("/chat/clear")
async def clear_chat_history(
    controller: SessionController = Depends(get_session_controller),
) -> dict[str, Any]:
    """Clear controller-lifetime chat history and text conversation turns."""
    return await controller.clear_chat()


@router.post("/session/mute")
async def mute_tts(
    request_body: MuteRequest | None = None,
    controller: SessionController = Depends(get_session_controller),
) -> dict[str, Any]:
    """Toggle or set TTS mute state and broadcast ``tts_status`` to SSE clients."""
    requested_muted = request_body.muted if request_body is not None else None
    from_hotkey = request_body.from_hotkey if request_body is not None else False
    return await controller.mute(muted=requested_muted, from_hotkey=from_hotkey)


@router.get("/settings")
async def get_settings(
    controller: SessionController = Depends(get_session_controller),
) -> dict[str, Any]:
    """Return the secret-free App Settings Center payload and curated presets."""
    return controller.get_settings_payload()


@router.patch("/settings")
async def update_settings(
    request_body: SettingsUpdateRequest,
    controller: SessionController = Depends(get_session_controller),
) -> dict[str, Any]:
    """Persist partial user settings updates and hot-reload live audio/TTS config."""
    try:
        return await controller.update_settings(request_body)
    except SessionConflictError as error:
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail=str(error),
        ) from None
    except ValueError as error:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail=str(error),
        ) from None


@router.post("/settings/test-key")
async def test_api_key(
    request_body: TestApiKeyRequest,
    controller: SessionController = Depends(get_session_controller),
) -> dict[str, Any]:
    """Run a lightweight zero-token connectivity test for one provider API key."""
    try:
        return await controller.test_api_key(request_body)
    except ValueError as error:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail=str(error),
        ) from None


@router.get("/settings/provider-models")
async def list_all_provider_models(
    refresh: bool = False,
    controller: SessionController = Depends(get_session_controller),
) -> dict[str, Any]:
    """Fetch normalized live model catalogs for every configured provider."""
    try:
        return await controller.list_all_provider_models(refresh=refresh)
    except ValueError as error:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail=str(error),
        ) from None


@router.post("/settings/provider-models")
async def fetch_provider_models(
    request_body: ProviderModelsRequest,
    controller: SessionController = Depends(get_session_controller),
) -> dict[str, Any]:
    """Verify credentials and fetch one provider's normalized model catalog."""
    try:
        return await controller.fetch_provider_models(request_body)
    except ValueError as error:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail=str(error),
        ) from None


@router.get("/audio/devices")
async def list_audio_devices(
    controller: SessionController = Depends(get_session_controller),
) -> dict[str, Any]:
    """Enumerate available Windows WASAPI audio output and input devices."""
    return await controller.list_audio_devices()


@router.post("/voice/ptt/start")
async def start_voice_ptt(
    request_body: VoicePttStartRequest | None = None,
    controller: SessionController = Depends(get_session_controller),
) -> dict[str, Any]:
    """Interrupt ongoing speech and start push-to-talk microphone capture."""
    try:
        return await controller.start_voice_ptt(request_body)
    except SessionConflictError as error:
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail=str(error),
        ) from None
    except VoiceError as error:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail=str(error),
        ) from None


@router.post("/voice/ptt/stop")
async def stop_voice_ptt(
    controller: SessionController = Depends(get_session_controller),
) -> dict[str, Any]:
    """Stop push-to-talk recording, transcribe speech, and dispatch into ``chat()``."""
    return await controller.stop_voice_ptt()


@router.post("/voice/ptt/toggle")
async def toggle_voice_ptt(
    request_body: VoicePttStartRequest | None = None,
    controller: SessionController = Depends(get_session_controller),
) -> dict[str, Any]:
    """Toggle push-to-talk recording between started and stopped."""
    try:
        return await controller.toggle_voice_ptt(request_body)
    except SessionConflictError as error:
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail=str(error),
        ) from None
    except VoiceError as error:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail=str(error),
        ) from None


@router.post("/voice/ptt/cancel")
async def cancel_voice_ptt(
    controller: SessionController = Depends(get_session_controller),
) -> dict[str, Any]:
    """Abort active push-to-talk recording or in-flight STT without sending chat."""
    return await controller.cancel_voice_ptt()


@router.post("/voice/test")
async def test_voice_input(
    request_body: VoiceTestRequest | None = None,
    controller: SessionController = Depends(get_session_controller),
) -> dict[str, Any]:
    """Record a short diagnostic microphone clip and test configured STT."""
    try:
        return await controller.test_voice_input(request_body)
    except SessionConflictError as error:
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail=str(error),
        ) from None


@router.post("/tts/preview")
async def preview_tts(
    request_body: TTSPreviewRequest | None = None,
    controller: SessionController = Depends(get_session_controller),
) -> dict[str, Any]:
    """Play a short voice sample with current or unsaved TTS settings."""
    effective_body = request_body if request_body is not None else TTSPreviewRequest()
    try:
        return await controller.preview_tts(effective_body)
    except SessionConflictError as error:
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail=str(error),
        ) from None
    except (TTSError, ValueError) as error:
        detail = str(error)
        status_code = (
            status.HTTP_400_BAD_REQUEST
            if ("KEY" in detail.upper() or "未配置" in detail or "请先" in detail)
            else status.HTTP_502_BAD_GATEWAY
        )
        raise HTTPException(
            status_code=status_code,
            detail=detail,
        ) from None


@router.get("/wiki")
async def get_game_wiki(
    game_name: str | None = None,
    controller: SessionController = Depends(get_session_controller),
) -> dict[str, Any]:
    """Return local game profiles and the selected game's ``wiki.md`` contents."""
    return controller.get_game_wiki(game_name)


@router.patch("/wiki")
async def update_game_wiki(
    request_body: GameWikiUpdateRequest,
    controller: SessionController = Depends(get_session_controller),
) -> dict[str, Any]:
    """Atomically save edited ``wiki.md`` / template / pacing and hot-reload active session."""
    try:
        return await controller.update_game_wiki(request_body)
    except ValueError as error:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail=str(error),
        ) from None


@router.post("/wiki/build")
async def build_game_wiki(
    request_body: GameWikiBuildRequest,
    controller: SessionController = Depends(get_session_controller),
) -> dict[str, Any]:
    """Run grounded search + structured Wiki generation for a game and hot-reload."""
    try:
        return await controller.build_game_wiki(request_body)
    except ValueError as error:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail=str(error),
        ) from None
    except (EngineError, TimeoutError) as error:
        raise HTTPException(
            status_code=status.HTTP_502_BAD_GATEWAY,
            detail=str(error),
        ) from None


@router.get("/events")
async def stream_events(
    controller: SessionController = Depends(get_session_controller),
) -> StreamingResponse:
    """Persistent native JSON Server-Sent Events (SSE) stream."""
    return StreamingResponse(
        controller.subscribe_sse(),
        media_type="text/event-stream",
        headers={
            "Cache-Control": "no-cache",
            "Connection": "keep-alive",
            "X-Accel-Buffering": "no",
        },
    )


__all__ = [
    "get_session_controller",
    "router",
]
