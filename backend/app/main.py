"""Entry point of the GameAssistance FastAPI backend.

Start in development with::

    uv --directory backend run uvicorn app.main:app --reload
"""

from __future__ import annotations

from collections.abc import AsyncIterator
from contextlib import asynccontextmanager

from fastapi import FastAPI
from fastapi.middleware.cors import CORSMiddleware

from app.api import SessionController, router

# Localhost-only CORS policy for Vite/React dev servers and the Tauri v2 desktop shell
# (Windows WebView2 serves bundled assets from http(s)://tauri.localhost; macOS/Linux use tauri://localhost).
LOCAL_CORS_ORIGIN_REGEX = (
    r"^(?:http://(?:localhost|127\.0\.0\.1)(?::\d+)?|tauri://localhost|https?://tauri\.localhost)$"
)


def create_app(controller: SessionController | None = None) -> FastAPI:
    """Assemble the FastAPI application with ``lifespan`` teardown and local CORS."""
    session_controller = (
        controller if controller is not None else SessionController()
    )

    @asynccontextmanager
    async def lifespan(application: FastAPI) -> AsyncIterator[None]:
        application.state.session_controller = session_controller
        try:
            yield
        finally:
            await session_controller.shutdown()

    application = FastAPI(
        title="GameAssistance backend",
        lifespan=lifespan,
    )
    application.state.session_controller = session_controller
    application.add_middleware(
        CORSMiddleware,
        allow_origin_regex=LOCAL_CORS_ORIGIN_REGEX,
        allow_credentials=False,
        allow_methods=["GET", "POST", "PATCH", "OPTIONS"],
        allow_headers=["*"],
    )
    application.include_router(router)
    return application


app = create_app()
