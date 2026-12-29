"""Offline unit tests for the LangChain v1 outer agent package (Task 012 Step 12b)."""

from __future__ import annotations

import json
import subprocess
import sys
import tempfile
import unittest
from collections.abc import AsyncIterator, Iterator, Mapping
from dataclasses import dataclass
from pathlib import Path
from typing import Any

import numpy as np
from langchain_core.callbacks import (
    AsyncCallbackManagerForLLMRun,
    CallbackManagerForLLMRun,
)
from langchain_core.language_models.chat_models import BaseChatModel
from langchain_core.messages import (
    AIMessage,
    AIMessageChunk,
    BaseMessage,
    HumanMessage,
    SystemMessage,
    ToolMessage,
)
from langchain_core.outputs import ChatGeneration, ChatGenerationChunk, ChatResult
from langchain_core.tools import tool
from pydantic import BaseModel, Field, PrivateAttr, SecretStr

from app.agent import (
    AgentBackend,
    AgentRunRequest,
    AgentRuntimePort,
    GroundedSearchResult,
    GroundedWebSearcher,
    LangChainAgentBackend,
    ToolActivityEvent,
    build_agent_tools,
    build_game_wiki_files,
    build_langchain_chat_model,
    create_agent_backend,
    resolve_agent_model,
    summarize_latest_session_log,
)
from app.config import Settings
from app.engines.base import (
    EngineError,
    EngineEvent,
    EngineRequest,
    ReplyDone,
    ReplyResult,
    TextDelta,
    Turn,
)
from app.state import HudRegionSpec, atomic_write_text, save_hud_regions_json


@dataclass
class _ScriptedModelStep:
    """One scripted response produced by ``FakeScriptedChatModel``."""

    chunks: tuple[str, ...] = ()
    tool_calls: tuple[dict[str, Any], ...] = ()
    usage_metadata: dict[str, Any] | None = None
    repeat_forever: bool = False


class FakeScriptedChatModel(BaseChatModel):
    """Offline LangChain ``BaseChatModel`` supporting ``bind_tools`` and async streaming."""

    model_name: str = "fake-langchain-model"
    _steps: list[_ScriptedModelStep] = PrivateAttr(default_factory=list)
    _step_cursor: int = PrivateAttr(default=0)
    _recorded_invocations: list[list[BaseMessage]] = PrivateAttr(default_factory=list)
    _bound_tool_names: list[str] = PrivateAttr(default_factory=list)

    def __init__(
        self,
        steps: list[_ScriptedModelStep],
        *,
        model_name: str = "fake-langchain-model",
    ) -> None:
        super().__init__(model_name=model_name)
        self._steps = list(steps)
        self._step_cursor = 0
        self._recorded_invocations = []
        self._bound_tool_names = []

    @property
    def _llm_type(self) -> str:
        return "fake-scripted-chat-model"

    @property
    def recorded_invocations(self) -> list[list[BaseMessage]]:
        return self._recorded_invocations

    @property
    def bound_tool_names(self) -> list[str]:
        return self._bound_tool_names

    def bind_tools(self, tools: Any, **kwargs: Any) -> FakeScriptedChatModel:
        self._bound_tool_names = [
            getattr(tool_item, "name", getattr(tool_item, "__name__", str(tool_item)))
            for tool_item in tools
        ]
        return self

    def _next_step(self, messages: list[BaseMessage]) -> _ScriptedModelStep:
        self._recorded_invocations.append(list(messages))
        if not self._steps:
            return _ScriptedModelStep(chunks=("默认回复",))
        if self._step_cursor < len(self._steps):
            step = self._steps[self._step_cursor]
            if not step.repeat_forever:
                self._step_cursor += 1
            return step
        return self._steps[-1]

    def _generate(
        self,
        messages: list[BaseMessage],
        stop: list[str] | None = None,
        run_manager: CallbackManagerForLLMRun | None = None,
        **kwargs: Any,
    ) -> ChatResult:
        step = self._next_step(messages)
        ai_message = AIMessage(
            content="".join(step.chunks),
            tool_calls=list(step.tool_calls),
            usage_metadata=step.usage_metadata,
            response_metadata={"model_name": self.model_name},
        )
        return ChatResult(generations=[ChatGeneration(message=ai_message)])

    def _stream(
        self,
        messages: list[BaseMessage],
        stop: list[str] | None = None,
        run_manager: CallbackManagerForLLMRun | None = None,
        **kwargs: Any,
    ) -> Iterator[ChatGenerationChunk]:
        step = self._next_step(messages)
        if step.tool_calls:
            chunk = AIMessageChunk(
                content="",
                tool_calls=list(step.tool_calls),
                usage_metadata=step.usage_metadata,
                response_metadata={"model_name": self.model_name},
            )
            yield ChatGenerationChunk(message=chunk)
            return

        total_pieces = len(step.chunks)
        for piece_index, piece in enumerate(step.chunks):
            is_last = piece_index == total_pieces - 1
            chunk = AIMessageChunk(
                content=piece,
                usage_metadata=step.usage_metadata if is_last else None,
                response_metadata={"model_name": self.model_name} if is_last else {},
            )
            if run_manager is not None:
                run_manager.on_llm_new_token(piece, chunk=ChatGenerationChunk(message=chunk))
            yield ChatGenerationChunk(message=chunk)

    async def _astream(
        self,
        messages: list[BaseMessage],
        stop: list[str] | None = None,
        run_manager: AsyncCallbackManagerForLLMRun | None = None,
        **kwargs: Any,
    ) -> AsyncIterator[ChatGenerationChunk]:
        step = self._next_step(messages)
        if step.tool_calls:
            chunk = AIMessageChunk(
                content="",
                tool_calls=list(step.tool_calls),
                usage_metadata=step.usage_metadata,
                response_metadata={"model_name": self.model_name},
            )
            yield ChatGenerationChunk(message=chunk)
            return

        total_pieces = len(step.chunks)
        for piece_index, piece in enumerate(step.chunks):
            is_last = piece_index == total_pieces - 1
            chunk = AIMessageChunk(
                content=piece,
                usage_metadata=step.usage_metadata if is_last else None,
                response_metadata={"model_name": self.model_name} if is_last else {},
            )
            if run_manager is not None:
                await run_manager.on_llm_new_token(
                    piece, chunk=ChatGenerationChunk(message=chunk)
                )
            yield ChatGenerationChunk(message=chunk)


class FakeVisionAndJsonEngine:
    """Offline ``Engine`` + ``StructuredJsonCapable`` fake for wiki, media, and OCR tools."""

    def __init__(
        self,
        *,
        json_text: str = "{}",
        stream_text: str = "画面清晰：团战中己方先手控住对方核心。",
        model_name: str = "fake-vision-model",
    ) -> None:
        self.json_text = json_text
        self.stream_text = stream_text
        self.model_name = model_name
        self.stream_requests: list[EngineRequest] = []
        self.json_requests: list[EngineRequest] = []
        self.closed = False

    async def stream(self, request: EngineRequest) -> AsyncIterator[EngineEvent]:
        self.stream_requests.append(request)
        yield TextDelta(text=self.stream_text)
        yield ReplyDone(
            result=ReplyResult(
                text=self.stream_text,
                model=self.model_name,
                ttft_s=0.05,
                total_s=0.10,
                input_tokens=120,
                output_tokens=24,
                reasoning_tokens=0,
            )
        )

    async def generate_json(
        self,
        request: EngineRequest,
        *,
        response_json_schema: Mapping[str, Any] | None = None,
    ) -> ReplyResult:
        self.json_requests.append(request)
        return ReplyResult(
            text=self.json_text,
            model=self.model_name,
            ttft_s=0.04,
            total_s=0.08,
            input_tokens=150,
            output_tokens=45,
            reasoning_tokens=0,
        )

    async def aclose(self) -> None:
        self.closed = True


class FakeAgentRuntimePort:
    """In-memory ``AgentRuntimePort`` recording every tool action cleanly."""

    def __init__(
        self,
        *,
        games_directory: Path,
        sessions_directory: Path | None = None,
        model_engine: Any | None = None,
        game_slug: str = "dota-2",
        live_frame_jpeg: bytes | None = b"\xff\xd8\xff\xd9",
        live_frame_bgr: np.ndarray | None = None,
        recent_mp4_bytes: bytes | None = b"ftypmp42-fake-clip",
    ) -> None:
        self._games_directory = games_directory
        self._sessions_directory = sessions_directory
        self._model_engine = model_engine
        self.game_slug = game_slug
        self.live_frame_jpeg = live_frame_jpeg
        self.live_frame_bgr = live_frame_bgr
        self.recent_mp4_bytes = recent_mp4_bytes
        self.actions: list[tuple[str, dict[str, Any]]] = []
        self.reloaded_slugs: list[str | None] = []
        self.bootstrap_calls: list[bool] = []
        self.reported_sub_steps: list[tuple[str, str, str]] = []

    def report_tool_sub_step(
        self,
        *,
        tool_name: str,
        sub_step: str,
        detail: str = "",
    ) -> None:
        self.reported_sub_steps.append((tool_name, sub_step, detail))

    @property
    def games_directory(self) -> Path:
        return self._games_directory

    @property
    def model_engine(self) -> Any | None:
        return self._model_engine

    def get_status_and_state(self) -> dict[str, Any]:
        return {
            "active": True,
            "session": {
                "status": "running",
                "game_slug": self.game_slug,
                "bootstrap_completed": True,
            },
            "match_state": {
                "structured_fields": {
                    "player_identity": {
                        "label": "玩家身份",
                        "value": "幽鬼（天辉，绿血条）",
                        "source": "bootstrap",
                    }
                }
            },
        }

    def read_latest_session_log_summary(
        self,
        *,
        game_slug: str | None = None,
    ) -> dict[str, Any] | None:
        if self._sessions_directory is None:
            return None
        return summarize_latest_session_log(
            self._sessions_directory,
            game_slug=game_slug,
        )

    async def start_watch(
        self,
        *,
        window_name: str,
        game_name: str | None = None,
        pacing: str = "auto",
    ) -> dict[str, Any]:
        payload = {
            "window_name": window_name,
            "game_name": game_name,
            "pacing": pacing,
        }
        self.actions.append(("start", payload))
        return {"ok": True, "action": "start", **payload}

    async def stop_watch(self) -> dict[str, Any]:
        self.actions.append(("stop", {}))
        return {"ok": True, "action": "stop"}

    async def pause_watch(self) -> dict[str, Any]:
        self.actions.append(("pause", {}))
        return {"ok": True, "action": "pause"}

    async def resume_watch(self) -> dict[str, Any]:
        self.actions.append(("resume", {}))
        return {"ok": True, "action": "resume"}

    async def set_mute(self, *, muted: bool) -> dict[str, Any]:
        self.actions.append(("mute" if muted else "unmute", {"muted": muted}))
        return {"ok": True, "muted": muted}

    def get_live_frame_jpeg(self) -> bytes | None:
        return self.live_frame_jpeg

    def get_live_frame_bgr(self) -> Any | None:
        return self.live_frame_bgr

    async def get_recent_mp4(self, *, duration_seconds: float = 8.0) -> bytes | None:
        self.actions.append(("recent_mp4", {"duration_seconds": duration_seconds}))
        return self.recent_mp4_bytes

    async def bootstrap_match(self, *, force: bool = True) -> dict[str, Any]:
        self.bootstrap_calls.append(force)
        return {
            "ok": True,
            "anchored_fields": [
                {"field_name": "player_identity", "value": "幽鬼（天辉）"}
            ],
        }

    def reload_active_profile(
        self,
        *,
        game_slug: str | None = None,
    ) -> dict[str, Any]:
        self.reloaded_slugs.append(game_slug)
        return {"reloaded": True, "game_slug": game_slug or self.game_slug}

    async def present_overlay_scene(
        self,
        scene_input: Mapping[str, Any],
    ) -> dict[str, Any]:
        self.actions.append(("present_overlay_scene", dict(scene_input)))
        return {
            "ok": True,
            "card_type": (scene_input.get("card") or {}).get("card_type"),
            "annotations_count": len(scene_input.get("annotations") or ()),
        }

    async def present_overlay_playbook(
        self,
        playbook_input: Mapping[str, Any],
    ) -> dict[str, Any]:
        self.actions.append(("present_overlay_playbook", dict(playbook_input)))
        return {
            "ok": True,
            "title": playbook_input.get("title"),
            "current_step": 1,
            "total_steps": len(playbook_input.get("steps") or ()),
        }


class TestAgentLazyAndIsolation(unittest.TestCase):
    """Verify PEP 562 lazy loading and strict zero-FastAPI boundary."""

    def test_import_app_agent_does_not_eagerly_load_heavy_sdks(self) -> None:
        backend_dir = Path(__file__).resolve().parents[1]
        script = (
            "import sys, app.agent; "
            "forbidden = ['langchain', 'langchain_core', 'langgraph', "
            "'langchain_google_genai', 'langchain_openai', 'google.genai', "
            "'fastapi', 'starlette', 'uvicorn']; "
            "loaded = [name for name in forbidden if name in sys.modules]; "
            "assert not loaded, f'Unexpected eager imports: {loaded}'; "
            "print('OK')"
        )
        completed = subprocess.run(
            [sys.executable, "-c", script],
            cwd=str(backend_dir),
            capture_output=True,
            text=True,
            check=False,
        )
        self.assertEqual(
            completed.returncode,
            0,
            msg=f"stderr={completed.stderr!r}, stdout={completed.stdout!r}",
        )

    def test_agent_submodules_never_import_fastapi(self) -> None:
        backend_dir = Path(__file__).resolve().parents[1]
        script = (
            "import sys; "
            "import app.agent.base, app.agent.wiki, app.agent.tools, app.agent.langchain_backend; "
            "forbidden = ['fastapi', 'starlette', 'uvicorn']; "
            "loaded = [name for name in forbidden if name in sys.modules]; "
            "assert not loaded, f'FastAPI leaked into app.agent: {loaded}'; "
            "print('OK')"
        )
        completed = subprocess.run(
            [sys.executable, "-c", script],
            cwd=str(backend_dir),
            capture_output=True,
            text=True,
            check=False,
        )
        self.assertEqual(
            completed.returncode,
            0,
            msg=f"stderr={completed.stderr!r}, stdout={completed.stdout!r}",
        )


class TestAgentModelResolution(unittest.TestCase):
    """Verify single-framework LangChain model resolution across all 3 providers."""

    def test_resolve_agent_model_defaults_and_overrides(self) -> None:
        gemini_settings = Settings(_env_file=None, engine="gemini")
        self.assertEqual(
            resolve_agent_model(gemini_settings),
            ("gemini", "gemini-4-helium"),
        )

        openrouter_settings = Settings(_env_file=None, engine="openrouter")
        self.assertEqual(
            resolve_agent_model(openrouter_settings),
            ("openrouter", "qwen/qwen3-vl-235b-a22b-instruct"),
        )

        openai_settings = Settings(_env_file=None, engine="openai")
        self.assertEqual(
            resolve_agent_model(openai_settings),
            ("openai", "gpt-6.2-sol"),
        )

        hybrid_settings = Settings(
            _env_file=None,
            engine="gemini",
            agent_model="anthropic/claude-sonnet-4.5",
        )
        self.assertEqual(
            resolve_agent_model(hybrid_settings),
            ("openrouter", "anthropic/claude-sonnet-4.5"),
        )

        prefixed_settings = Settings(
            _env_file=None,
            engine="openrouter",
            agent_model="google_genai:gemini-4-neon",
        )
        self.assertEqual(
            resolve_agent_model(prefixed_settings),
            ("gemini", "gemini-4-neon"),
        )

    def test_build_langchain_chat_model_providers_and_missing_keys(self) -> None:
        with self.assertRaises(EngineError):
            build_langchain_chat_model(
                Settings(_env_file=None, engine="gemini", gemini_api_key=None)
            )

        gemini_model, gemini_name = build_langchain_chat_model(
            Settings(
                _env_file=None,
                engine="gemini",
                gemini_api_key=SecretStr("fake-gemini-key"),
            )
        )
        self.assertEqual(gemini_name, "gemini-4-helium")
        self.assertEqual(type(gemini_model).__name__, "ChatGoogleGenerativeAI")
        self.assertFalse(gemini_model.include_thoughts)

        openrouter_model, openrouter_name = build_langchain_chat_model(
            Settings(
                _env_file=None,
                engine="openrouter",
                openrouter_api_key=SecretStr("fake-or-key"),
            )
        )
        self.assertEqual(openrouter_name, "qwen/qwen3-vl-235b-a22b-instruct")
        self.assertEqual(type(openrouter_model).__name__, "ChatOpenAI")
        self.assertEqual(
            openrouter_model.openai_api_base, "https://openrouter.ai/api/v1"
        )

        openai_model, openai_name = build_langchain_chat_model(
            Settings(
                _env_file=None,
                engine="openai",
                openai_api_key=SecretStr("fake-openai-key"),
            )
        )
        self.assertEqual(openai_name, "gpt-6.2-sol")
        self.assertIs(openai_model.store, False)


class TestLangChainAgentBackend(unittest.IsolatedAsyncioTestCase):
    """Offline contract suite for ``LangChainAgentBackend`` over real ``create_agent``."""

    async def test_stateless_history_and_current_turn_image_only(self) -> None:
        fake_model = FakeScriptedChatModel(
            steps=[
                _ScriptedModelStep(
                    chunks=("看到你选了幽鬼，", "先补个魔棒很稳。"),
                    usage_metadata={
                        "input_tokens": 1200,
                        "output_tokens": 35,
                        "total_tokens": 1235,
                    },
                ),
                _ScriptedModelStep(
                    chunks=("第二轮纯文字回复。",),
                    usage_metadata={
                        "input_tokens": 100,
                        "output_tokens": 12,
                        "total_tokens": 112,
                    },
                ),
            ]
        )
        backend = LangChainAgentBackend(chat_model=fake_model)

        first_events = [
            event
            async for event in backend.stream(
                AgentRunRequest(
                    instructions="你是简洁陪玩助手",
                    user_text="看看我这把怎么出装？",
                    history=(
                        Turn(role="user", text="准备玩 Dota 2"),
                        Turn(role="assistant", text="收到，选好英雄喊我。"),
                    ),
                    images=(b"fake-jpeg-frame-1",),
                )
            )
        ]
        deltas = [e.text for e in first_events if isinstance(e, TextDelta)]
        done_events = [e for e in first_events if isinstance(e, ReplyDone)]
        self.assertEqual("".join(deltas), "看到你选了幽鬼，先补个魔棒很稳。")
        self.assertEqual(len(done_events), 1)
        self.assertEqual(done_events[0].result.input_tokens, 1200)
        self.assertEqual(done_events[0].result.output_tokens, 35)
        self.assertIsNotNone(done_events[0].result.ttft_s)

        first_messages = fake_model.recorded_invocations[0]
        self.assertIsInstance(first_messages[0], SystemMessage)
        self.assertIsInstance(first_messages[1], HumanMessage)
        self.assertEqual(first_messages[1].content, "准备玩 Dota 2")
        self.assertIsInstance(first_messages[2], AIMessage)
        self.assertEqual(first_messages[2].content, "收到，选好英雄喊我。")
        self.assertIsInstance(first_messages[3], HumanMessage)
        self.assertIsInstance(first_messages[3].content, list)
        self.assertEqual(first_messages[3].content[0]["type"], "image")
        self.assertEqual(first_messages[3].content[0]["mime_type"], "image/jpeg")
        self.assertEqual(first_messages[3].content[1]["text"], "看看我这把怎么出装？")

        # Second call with empty history & no image must not retain any checkpointer state.
        second_events = [
            event
            async for event in backend.stream(
                AgentRunRequest(
                    instructions="你是简洁陪玩助手",
                    user_text="只聊文字",
                )
            )
        ]
        self.assertTrue(any(isinstance(e, ReplyDone) for e in second_events))
        second_messages = fake_model.recorded_invocations[1]
        self.assertEqual(len(second_messages), 2)  # SystemMessage + current HumanMessage
        self.assertEqual(second_messages[1].content, "只聊文字")

    async def test_tool_call_lifecycle_streaming_and_usage(self) -> None:
        class LookupArgs(BaseModel):
            keyword: str = Field(description="要查询的关键词")

        executed_keywords: list[str] = []

        @tool("lookup_patch", args_schema=LookupArgs)
        async def lookup_patch(keyword: str) -> str:
            """查询游戏补丁说明。"""
            executed_keywords.append(keyword)
            return f"7.38 补丁：{keyword} 冷却缩短 2 秒。"

        fake_model = FakeScriptedChatModel(
            steps=[
                _ScriptedModelStep(
                    tool_calls=(
                        {
                            "id": "call_patch_1",
                            "name": "lookup_patch",
                            "args": {"keyword": "黑皇杖"},
                        },
                    ),
                    usage_metadata={
                        "input_tokens": 300,
                        "output_tokens": 25,
                        "total_tokens": 325,
                        "output_token_details": {"reasoning": 10},
                    },
                ),
                _ScriptedModelStep(
                    chunks=("查到了，", "新版本黑皇杖冷却缩短了 2 秒。"),
                    usage_metadata={
                        "input_tokens": 420,
                        "output_tokens": 30,
                        "total_tokens": 450,
                        "output_token_details": {"reasoning": 5},
                    },
                ),
            ]
        )
        settings = Settings(_env_file=None, engine="gemini")
        backend = create_agent_backend(
            settings,
            tools=(lookup_patch,),
            chat_model=fake_model,
        )
        self.assertIsInstance(backend, AgentBackend)

        events = [
            event
            async for event in backend.stream(
                AgentRunRequest(
                    instructions="先查工具再简洁回答",
                    user_text="新版本黑皇杖改了啥？",
                )
            )
        ]
        self.assertEqual(executed_keywords, ["黑皇杖"])

        tool_events = [e for e in events if isinstance(e, ToolActivityEvent)]
        self.assertEqual(len(tool_events), 2)
        self.assertEqual(tool_events[0].tool_name, "lookup_patch")
        self.assertEqual(tool_events[0].status, "started")
        self.assertIn("黑皇杖", tool_events[0].arguments_summary)
        self.assertEqual(tool_events[1].status, "completed")
        self.assertIn("冷却缩短 2 秒", tool_events[1].result_summary or "")
        self.assertIsNotNone(tool_events[1].latency_seconds)

        deltas = [e.text for e in events if isinstance(e, TextDelta)]
        self.assertEqual("".join(deltas), "查到了，新版本黑皇杖冷却缩短了 2 秒。")

        done = [e for e in events if isinstance(e, ReplyDone)][0].result
        self.assertEqual(done.input_tokens, 720)
        self.assertEqual(done.output_tokens, 55)
        self.assertEqual(done.reasoning_tokens, 15)

        # Verify ToolMessage was fed back into step 2.
        second_step_messages = fake_model.recorded_invocations[1]
        tool_messages = [m for m in second_step_messages if isinstance(m, ToolMessage)]
        self.assertEqual(len(tool_messages), 1)
        self.assertIn("冷却缩短 2 秒", str(tool_messages[0].content))

    async def test_tool_error_graceful_recovery_and_secret_redaction(self) -> None:
        class BoomArgs(BaseModel):
            target: str = Field(description="目标")

        @tool("failing_tool", args_schema=BoomArgs)
        async def failing_tool(target: str) -> str:
            """总会失败的测试工具。"""
            raise RuntimeError(f"upstream rejected key=SUPER-SECRET-KEY-999 for {target}")

        fake_model = FakeScriptedChatModel(
            steps=[
                _ScriptedModelStep(
                    tool_calls=(
                        {
                            "id": "call_boom_1",
                            "name": "failing_tool",
                            "args": {"target": "dota-2"},
                        },
                    )
                ),
                _ScriptedModelStep(
                    chunks=("工具刚刚报错了，我先根据已有经验给你建议。",),
                ),
            ]
        )
        settings = Settings(
            _env_file=None,
            gemini_api_key=SecretStr("SUPER-SECRET-KEY-999"),
        )
        backend = LangChainAgentBackend(
            settings,
            default_tools=(failing_tool,),
            chat_model=fake_model,
        )

        events = [
            event
            async for event in backend.stream(
                AgentRunRequest(
                    instructions="工具报错时礼貌兜底",
                    user_text="帮我调一下测试工具",
                )
            )
        ]

        tool_events = [e for e in events if isinstance(e, ToolActivityEvent)]
        self.assertEqual([e.status for e in tool_events], ["started", "failed"])
        self.assertIn("[REDACTED]", tool_events[1].result_summary or "")
        self.assertNotIn("SUPER-SECRET-KEY-999", tool_events[1].result_summary or "")

        # Verify the ToolMessage sent back to the model also redacted the secret.
        second_step_messages = fake_model.recorded_invocations[1]
        tool_messages = [m for m in second_step_messages if isinstance(m, ToolMessage)]
        self.assertEqual(len(tool_messages), 1)
        self.assertIn("[REDACTED]", str(tool_messages[0].content))
        self.assertNotIn("SUPER-SECRET-KEY-999", str(tool_messages[0].content))

        done = [e for e in events if isinstance(e, ReplyDone)][0].result
        self.assertEqual(done.text, "工具刚刚报错了，我先根据已有经验给你建议。")

    async def test_max_iterations_recursion_guard(self) -> None:
        class PingArgs(BaseModel):
            step: int = Field(description="轮次")

        call_counter = 0

        @tool("infinite_ping", args_schema=PingArgs)
        async def infinite_ping(step: int) -> str:
            """返回固定文本的测试工具。"""
            nonlocal call_counter
            call_counter += 1
            return f"pong-{step}"

        runaway_model = FakeScriptedChatModel(
            steps=[
                _ScriptedModelStep(
                    tool_calls=(
                        {
                            "id": "call_loop",
                            "name": "infinite_ping",
                            "args": {"step": 1},
                        },
                    ),
                    repeat_forever=True,
                )
            ]
        )
        backend = LangChainAgentBackend(
            default_tools=(infinite_ping,),
            chat_model=runaway_model,
        )

        events = [
            event
            async for event in backend.stream(
                AgentRunRequest(
                    instructions="测试防死循环",
                    user_text="一直调工具",
                    max_iterations=2,
                )
            )
        ]
        self.assertGreaterEqual(call_counter, 1)
        self.assertLessEqual(call_counter, 4)
        done_events = [e for e in events if isinstance(e, ReplyDone)]
        self.assertEqual(len(done_events), 1)
        self.assertIn("Tool call limit reached", done_events[0].result.text)

        zh_events = [
            event
            async for event in backend.stream(
                AgentRunRequest(
                    instructions="测试防死循环",
                    user_text="一直调工具",
                    max_iterations=2,
                    reply_language="zh-CN",
                )
            )
        ]
        zh_done_events = [e for e in zh_events if isinstance(e, ReplyDone)]
        self.assertEqual(len(zh_done_events), 1)
        self.assertIn("已达上限", zh_done_events[0].result.text)


class TestWikiAndGroundedSearch(unittest.IsolatedAsyncioTestCase):
    """Offline tests for ``GroundedWebSearcher`` and atomic ``build_game_wiki_files``."""

    async def test_searcher_degrades_gracefully_without_gemini_key(self) -> None:
        searcher = GroundedWebSearcher(
            Settings(_env_file=None, gemini_api_key=None)
        )
        result = await searcher.search("Dota 2 7.38 改动")
        self.assertFalse(result.available)
        self.assertIn("GEMINI_API_KEY", result.summary_markdown)

    async def test_searcher_extracts_grounding_citations_and_redacts_errors(self) -> None:
        class _FakeWeb:
            def __init__(self, title: str, uri: str) -> None:
                self.title = title
                self.uri = uri

        class _FakeChunk:
            def __init__(self, title: str, uri: str) -> None:
                self.web = _FakeWeb(title, uri)

        class _FakeGroundingMetadata:
            def __init__(self) -> None:
                self.grounding_chunks = [
                    _FakeChunk("Dota 2 Wiki", "https://liquipedia.net/dota2/Patch"),
                    _FakeChunk("Duplicate", "https://liquipedia.net/dota2/Patch"),
                    _FakeChunk("Steam News", "https://store.steampowered.com/news"),
                ]

        class _FakeCandidate:
            grounding_metadata = _FakeGroundingMetadata()

        class _FakeResponse:
            text = "7.38 新增河道机制。"
            model_version = "gemini-4-helium"
            candidates = [_FakeCandidate()]

        class _FakeAsyncModels:
            def __init__(self, *, should_fail: bool = False) -> None:
                self.should_fail = should_fail

            async def generate_content(self, **kwargs: Any) -> Any:
                if self.should_fail:
                    raise RuntimeError("failed with SECRET-GEMINI-ABC")
                return _FakeResponse()

        class _FakeAio:
            def __init__(self, *, should_fail: bool = False) -> None:
                self.models = _FakeAsyncModels(should_fail=should_fail)

            async def aclose(self) -> None:
                return None

        class _FakeGenAiClient:
            def __init__(self, *, should_fail: bool = False) -> None:
                self.aio = _FakeAio(should_fail=should_fail)

        settings = Settings(
            _env_file=None,
            gemini_api_key=SecretStr("SECRET-GEMINI-ABC"),
        )
        searcher = GroundedWebSearcher(
            settings,
            genai_client=_FakeGenAiClient(should_fail=False),
        )
        result = await searcher.search("Dota 2 7.38")
        self.assertTrue(result.available)
        self.assertEqual(len(result.sources), 2)
        rendered = result.render_for_tool()
        self.assertIn("https://liquipedia.net/dota2/Patch", rendered)
        self.assertIn("https://store.steampowered.com/news", rendered)

        failing_searcher = GroundedWebSearcher(
            settings,
            genai_client=_FakeGenAiClient(should_fail=True),
        )
        with self.assertRaises(EngineError) as error_context:
            await failing_searcher.search("Dota 2")
        self.assertIn("[REDACTED]", str(error_context.exception))
        self.assertNotIn("SECRET-GEMINI-ABC", str(error_context.exception))

    async def test_build_game_wiki_files_preserves_existing_profile_tuning(self) -> None:
        with tempfile.TemporaryDirectory() as temporary_directory:
            games_dir = Path(temporary_directory) / "games"
            existing_profile_path = games_dir / "the-bazaar" / "profile.json"
            atomic_write_text(
                existing_profile_path,
                json.dumps(
                    {
                        "pacing": "balanced",
                        "tuning": {"interval_seconds": 9.5},
                    }
                ),
            )

            async def _fake_search(query: str) -> GroundedSearchResult:
                return GroundedSearchResult(
                    query=query,
                    summary_markdown="The Bazaar 是一款异步卡牌自走棋。",
                    sources=(("Bazaar Guide", "https://example.com/bazaar"),),
                    available=True,
                )

            searcher = GroundedWebSearcher(
                Settings(_env_file=None),
                search_handler=_fake_search,
            )
            fake_engine = FakeVisionAndJsonEngine(
                json_text=json.dumps(
                    {
                        "pacing": "strategy",
                        "wiki_markdown": "# The Bazaar\n\n核心机制：按天买牌与联动构建。",
                        "state_template_markdown": "- **英雄**：所选角色\n- **核心联动**：主力卡牌组合",
                    },
                    ensure_ascii=False,
                )
            )

            result = await build_game_wiki_files(
                game_name="The Bazaar",
                focus_topic="Vanessa 武器流",
                searcher=searcher,
                model_engine=fake_engine,
                games_directory=games_dir,
            )

            self.assertEqual(result["game_slug"], "the-bazaar")
            self.assertEqual(result["pacing"], "strategy")
            self.assertEqual(result["grounded_sources_count"], 1)
            self.assertTrue((games_dir / "the-bazaar" / "wiki.md").is_file())
            self.assertTrue((games_dir / "the-bazaar" / "state_template.md").is_file())

            saved_profile = json.loads(
                existing_profile_path.read_text(encoding="utf-8")
            )
            self.assertEqual(saved_profile["pacing"], "strategy")
            self.assertEqual(saved_profile["tuning"], {"interval_seconds": 9.5})


class TestAgentTools(unittest.IsolatedAsyncioTestCase):
    """End-to-end offline tests for all 8 LangChain ``@tool`` definitions."""

    async def test_all_eight_tools_and_privacy_guard(self) -> None:
        with tempfile.TemporaryDirectory() as temporary_directory:
            root = Path(temporary_directory)
            games_dir = root / "games"
            sessions_dir = root / "sessions"
            sessions_dir.mkdir(parents=True, exist_ok=True)

            # Seed one realistic session JSON log for post-match review.
            session_log_path = sessions_dir / "session-20261223-203000-dota-2.json"
            session_log_path.write_text(
                json.dumps(
                    {
                        "game_slug": "dota-2",
                        "target_window": "Dota 2",
                        "status": "stopped",
                        "stop_reason": "window_closed",
                        "started_at_iso": "2026-12-23T20:30:00-05:00",
                        "ended_at_iso": "2026-12-23T21:10:00-05:00",
                        "summary": {"duration_seconds": 2400.0, "replies_completed": 12},
                        "latest_state": {
                            "notes_markdown": "- 核心出装：辉耀 + 分身斧",
                            "match_state": {
                                "structured_fields": {
                                    "player_identity": {
                                        "label": "玩家身份",
                                        "value": "幽鬼（天辉）",
                                        "source": "bootstrap",
                                    }
                                }
                            },
                        },
                        "questions": [
                            {"elapsed_seconds": 900.0, "tier": "medium", "text": "下件出啥？"}
                        ],
                        "replies": [
                            {
                                "elapsed_seconds": 905.0,
                                "origin": "user_ask",
                                "route": "tactical_advice",
                                "text": "对面法系爆发高，先补 BKB 更稳。",
                            }
                        ],
                        "errors": [],
                    },
                    ensure_ascii=False,
                ),
                encoding="utf-8",
            )

            created_temporary_engines: list[FakeVisionAndJsonEngine] = []

            def _make_temp_engine(_settings: Settings) -> FakeVisionAndJsonEngine:
                engine = FakeVisionAndJsonEngine(
                    json_text=json.dumps(
                        {
                            "pacing": "fast",
                            "wiki_markdown": "# Dota 2\n\n顶部为 5v5 阵容栏，己方绿血条。",
                            "state_template_markdown": "- **玩家与阵营**：英雄名与阵营\n- **核心装备**：已成型大件",
                            "regions": [
                                {
                                    "box_id": 1,
                                    "field_name": "match_clock",
                                    "label": "比赛时间",
                                    "extraction_regex": r"\d{1,2}:\d{2}",
                                    "value_type": "str",
                                }
                            ],
                        },
                        ensure_ascii=False,
                    ),
                    stream_text="画面显示天辉正在推中路二塔。",
                )
                created_temporary_engines.append(engine)
                return engine

            async def _fake_search(query: str) -> GroundedSearchResult:
                return GroundedSearchResult(
                    query=query,
                    summary_markdown=f"检索摘要：{query}",
                    sources=(("Wiki", "https://example.com/wiki"),),
                    available=True,
                )

            def _fake_ocr(
                image: np.ndarray,
                *,
                use_det: bool = True,
                use_cls: bool = False,
                use_rec: bool = True,
            ) -> tuple[list[Any], None]:
                if use_det:
                    return (
                        [
                            [
                                [[10, 10], [80, 10], [80, 32], [10, 32]],
                                "24:15",
                                0.98,
                            ]
                        ],
                        None,
                    )
                return ([["24:15", 0.98]], None)

            fake_bgr = np.zeros((180, 320, 3), dtype=np.uint8)
            runtime = FakeAgentRuntimePort(
                games_directory=games_dir,
                sessions_directory=sessions_dir,
                model_engine=None,  # Verify on-demand engine creation + aclose()
                game_slug="dota-2",
                live_frame_bgr=fake_bgr,
            )
            self.assertIsInstance(runtime, AgentRuntimePort)

            settings = Settings(_env_file=None)
            tools = build_agent_tools(
                runtime,
                settings=settings,
                searcher=GroundedWebSearcher(settings, search_handler=_fake_search),
                engine_factory=_make_temp_engine,
                ocr_callable=_fake_ocr,
            )
            self.assertEqual(len(tools), 10)
            tool_by_name = {tool_item.name: tool_item for tool_item in tools}

            # 1. web_search_game_info
            search_output = await tool_by_name["web_search_game_info"].ainvoke(
                {"query": "Dota 2 7.38 BKB"}
            )
            self.assertIn("Dota 2 7.38 BKB", search_output)
            self.assertIn("https://example.com/wiki", search_output)

            # 2. build_or_update_game_wiki (creates + closes temporary engine, hot-reloads profile)
            wiki_output = json.loads(
                await tool_by_name["build_or_update_game_wiki"].ainvoke(
                    {"game_name": "Dota 2", "focus_topic": "装备节奏"}
                )
            )
            self.assertEqual(wiki_output["game_slug"], "dota-2")
            self.assertTrue(wiki_output["active_session_reloaded"])
            self.assertTrue(created_temporary_engines[-1].closed)

            # Seed hud_regions.json + current_state.md and verify tool 3: read_game_knowledge
            save_hud_regions_json(
                games_dir / "dota-2" / "hud_regions.json",
                game_slug="dota-2",
                regions=(
                    HudRegionSpec(
                        field_name="gold",
                        label="金币",
                        normalized_box=(0.7, 0.9, 0.8, 0.96),
                        extraction_regex=r"\d+",
                        value_type="int",
                    ),
                ),
            )
            atomic_write_text(
                games_dir / "dota-2" / "current_state.md",
                "# Current Match State (`dota-2`)\n- 核心：幽鬼",
            )
            knowledge_output = await tool_by_name["read_game_knowledge"].ainvoke(
                {"game_name": "Dota 2"}
            )
            self.assertIn("顶部为 5v5 阵容栏", knowledge_output)
            self.assertIn("gold", knowledge_output)
            self.assertIn("核心：幽鬼", knowledge_output)

            # 4. get_watch_status_and_state (live + post-match session log summary)
            status_output = json.loads(
                await tool_by_name["get_watch_status_and_state"].ainvoke(
                    {"include_recent_session_log": True}
                )
            )
            self.assertTrue(status_output["live_status"]["active"])
            self.assertEqual(
                status_output["recent_session_log"]["log_file"],
                session_log_path.name,
            )
            self.assertEqual(
                status_output["recent_session_log"]["recent_replies"][0]["text"],
                "对面法系爆发高，先补 BKB 更稳。",
            )

            # 5. inspect_live_game_media (single_frame + recent_mp4 + idle fallback)
            frame_output = await tool_by_name["inspect_live_game_media"].ainvoke(
                {"mode": "single_frame", "question": "中路在干嘛？"}
            )
            self.assertIn("天辉正在推中路二塔", frame_output)
            self.assertEqual(
                created_temporary_engines[-1].stream_requests[0].mime_type,
                "image/jpeg",
            )

            mp4_output = await tool_by_name["inspect_live_game_media"].ainvoke(
                {"mode": "recent_mp4", "duration_seconds": 6.0, "question": "刚才谁先手？"}
            )
            self.assertIn("recent 6.0s gameplay clip", mp4_output)
            self.assertEqual(
                created_temporary_engines[-1].stream_requests[0].mime_type,
                "video/mp4",
            )

            runtime.live_frame_jpeg = None
            idle_frame_output = await tool_by_name["inspect_live_game_media"].ainvoke(
                {"mode": "single_frame"}
            )
            self.assertIn("No latest live high-res game frame is available", idle_frame_output)

            # 6. bootstrap_match_roster_and_state
            bootstrap_output = json.loads(
                await tool_by_name["bootstrap_match_roster_and_state"].ainvoke({})
            )
            self.assertTrue(bootstrap_output["ok"])
            self.assertEqual(runtime.bootstrap_calls, [True])

            # 7. calibrate_game_hud_ocr
            calibration_output = json.loads(
                await tool_by_name["calibrate_game_hud_ocr"].ainvoke({})
            )
            self.assertEqual(calibration_output["calibrated_regions_count"], 1)
            self.assertEqual(
                calibration_output["regions"][0]["field_name"], "match_clock"
            )
            self.assertTrue(calibration_output["active_session_reloaded"])

            # 8. control_watch_session — strict privacy check + lifecycle controls
            rejected_start = await tool_by_name["control_watch_session"].ainvoke(
                {"action": "start", "window_name": "   "}
            )
            self.assertIn("拒绝启动观战", rejected_start)
            self.assertFalse(any(action == "start" for action, _ in runtime.actions))

            started = json.loads(
                await tool_by_name["control_watch_session"].ainvoke(
                    {"action": "start", "window_name": "Dota 2", "pacing": "fast"}
                )
            )
            self.assertTrue(started["ok"])
            self.assertEqual(started["window_name"], "Dota 2")

            await tool_by_name["control_watch_session"].ainvoke({"action": "pause"})
            await tool_by_name["control_watch_session"].ainvoke({"action": "resume"})
            await tool_by_name["control_watch_session"].ainvoke({"action": "mute"})
            await tool_by_name["control_watch_session"].ainvoke({"action": "unmute"})
            await tool_by_name["control_watch_session"].ainvoke({"action": "stop"})

            recorded_actions = [name for name, _ in runtime.actions]
            for expected_action in ("start", "pause", "resume", "mute", "unmute", "stop"):
                self.assertIn(expected_action, recorded_actions)

            # 9. present_smart_overlay
            overlay_output = json.loads(
                await tool_by_name["present_smart_overlay"].ainvoke(
                    {
                        "card_type": "item_recommendation",
                        "title": "下件装备",
                        "items": [
                            {
                                "name": "Black King Bar",
                                "status": "buy_now",
                                "category": "defense",
                                "reason_tag": "反控",
                            }
                        ],
                        "annotations": [
                            {
                                "annotation_id": "shop-1",
                                "box_2d": [720, 810, 790, 900],
                                "label": "点击购买",
                                "style": "pulse_ring",
                                "tone": "recommend",
                                "step_number": 1,
                            }
                        ],
                    }
                )
            )
            self.assertTrue(overlay_output["ok"])
            self.assertEqual(overlay_output["card_type"], "item_recommendation")
            self.assertEqual(overlay_output["annotations_count"], 1)

            # Verify Step 21e path + text_overlays + zones + new card pass-through.
            route_output = json.loads(
                await tool_by_name["present_smart_overlay"].ainvoke(
                    {
                        "card_type": "win_condition",
                        "title": "先避战刷三角区",
                        "win_verdict": "farm_avoid",
                        "advantage_score": -25,
                        "ally_edge_tags": ["后期更强"],
                        "enemy_risk_tags": ["潮汐有大"],
                        "paths": [
                            {
                                "path_id": "farm-route",
                                "points": [[860, 120], [820, 160], [790, 130]],
                                "interpolation": "curve",
                                "line_style": "animated_flow",
                                "tone": "recommend",
                                "label": "安全发育路线",
                            }
                        ],
                        "text_overlays": [
                            {
                                "overlay_id": "tx-1",
                                "box_2d": [650, 40, 760, 320],
                                "placement": "cover",
                                "title": "译文",
                                "lines": [{"speaker": "Enemy", "text": "打盾", "tone": "enemy"}],
                            }
                        ],
                        "zones": [
                            {
                                "zone_id": "danger-1",
                                "box_2d": [450, 460, 560, 620],
                                "shape": "ellipse",
                                "tone": "warning",
                                "label": "无视野区",
                            }
                        ],
                    }
                )
            )
            self.assertTrue(route_output["ok"])
            self.assertEqual(route_output["card_type"], "win_condition")

            # 10. present_guided_overlay_playbook
            playbook_output = json.loads(
                await tool_by_name["present_guided_overlay_playbook"].ainvoke(
                    {
                        "title": "开启快捷施法",
                        "steps": [
                            {
                                "instruction": "点击左上角齿轮图标",
                                "advance_when": "打开了设置菜单",
                                "auto_locate_targets": ["设置齿轮图标"],
                            },
                            {
                                "instruction": "点击热键标签页",
                                "advance_when": "进入热键设置页",
                                "auto_locate_targets": ["热键标签"],
                            },
                        ],
                        "abort_when": "玩家关闭设置回到对局",
                        "spoken_summary": "先点左上角齿轮，我一步步指给你。",
                    }
                )
            )
            self.assertTrue(playbook_output["ok"])
            self.assertEqual(playbook_output["current_step"], 1)
            self.assertEqual(playbook_output["total_steps"], 2)
            self.assertIn(
                ("present_guided_overlay_playbook", "locating_targets", "开启快捷施法"),
                runtime.reported_sub_steps,
            )

            from app.agent.router import classify_agent_query_heuristic

            complexity, needs_grounding = classify_agent_query_heuristic(
                "一步步教我怎么打开快捷施法"
            )
            self.assertEqual(complexity, "deep_planning")
            self.assertTrue(needs_grounding)
            _, cursor_grounding = classify_agent_query_heuristic(
                "我鼠标指的这个装备怎么合？"
            )
            self.assertTrue(cursor_grounding)
            self.assertIn(
                ("web_search_game_info", "searching_web", "Dota 2 7.38 BKB"),
                runtime.reported_sub_steps,
            )
            self.assertIn(
                ("web_search_game_info", "verifying_sources", "1"),
                runtime.reported_sub_steps,
            )
            self.assertIn(
                ("build_or_update_game_wiki", "drafting_wiki", "Dota 2"),
                runtime.reported_sub_steps,
            )
            self.assertIn(
                ("build_or_update_game_wiki", "saving_wiki", "dota-2"),
                runtime.reported_sub_steps,
            )
            self.assertIn(
                ("calibrate_game_hud_ocr", "detecting_ocr_boxes", ""),
                runtime.reported_sub_steps,
            )
            self.assertIn(
                ("calibrate_game_hud_ocr", "claiming_hud_regions", "1"),
                runtime.reported_sub_steps,
            )


class TestAgentRouterAndHighResModel(unittest.IsolatedAsyncioTestCase):
    """Step 21f tests: entrance Decision Router, Gemini HIGH media_resolution, and OpenData Wiki prompt."""

    async def test_route_outer_agent_request_switches_light_deep_and_fine_grounding(self) -> None:
        from app.agent import (
            classify_agent_query_heuristic,
            route_outer_agent_request,
        )

        settings = Settings(
            _env_file=None,
            engine="gemini",
            gemini_api_key=SecretStr("AIza-fake"),
            gemini_medium_model="gemini-4-helium",
            gemini_strong_model="gemini-4-neon",
            agent_model="gemini:gemini-4-neon",
            agent_auto_routing=True,
        )

        # 1. Decision API routes translation -> light_execution (Helium).
        async def _fake_light_decide(*, text: str, questions: Any) -> dict[str, Any]:
            self.assertIn("翻译一下", text)
            self.assertIn("agent_complexity", questions)
            self.assertIn("needs_fine_grounding", questions)
            return {
                "answers": {
                    "agent_complexity": {"choice": "light_execution", "confidence": 0.94},
                    "needs_fine_grounding": {"probability": 0.03},
                },
                "latency_seconds": 0.21,
            }

        light_decision = await route_outer_agent_request(
            user_text="赶紧帮我翻译一下聊天框在说什么",
            settings=settings,
            decision_callable=_fake_light_decide,
            active_game_slug="dota-2",
            watch_active=True,
        )
        self.assertEqual(light_decision.complexity, "light_execution")
        self.assertEqual(light_decision.resolved_model, "gemini-4-helium")
        self.assertFalse(light_decision.needs_fine_grounding)
        self.assertTrue(light_decision.used_decision_api)

        # 2. Decision API routes route planning -> deep_planning (Neon).
        async def _fake_deep_decide(*, text: str, questions: Any) -> dict[str, Any]:
            return {
                "answers": {
                    "agent_complexity": {"choice": "deep_planning", "confidence": 0.91},
                    "needs_fine_grounding": {"probability": 0.12},
                },
                "latency_seconds": 0.24,
            }

        deep_decision = await route_outer_agent_request(
            user_text="帮我规划一下这波逆风刷野路线",
            settings=settings,
            decision_callable=_fake_deep_decide,
        )
        self.assertEqual(deep_decision.complexity, "deep_planning")
        self.assertEqual(deep_decision.resolved_model, "gemini-4-neon")
        self.assertFalse(deep_decision.needs_fine_grounding)

        # 3. Fine-grounding request forces Neon + needs_fine_grounding=True.
        async def _fake_grounding_decide(*, text: str, questions: Any) -> dict[str, Any]:
            return {
                "answers": {
                    "agent_complexity": {"choice": "light_execution", "confidence": 0.7},
                    "needs_fine_grounding": {"probability": 0.92},
                },
                "latency_seconds": 0.19,
            }

        grounding_decision = await route_outer_agent_request(
            user_text="帮我高亮一下幻影长矛手在哪",
            settings=settings,
            decision_callable=_fake_grounding_decide,
        )
        self.assertEqual(grounding_decision.complexity, "deep_planning")
        self.assertEqual(grounding_decision.resolved_model, "gemini-4-neon")
        self.assertTrue(grounding_decision.needs_fine_grounding)

        # 4. Failing Decisions API falls back cleanly to bilingual heuristics.
        async def _failing_decide(*, text: str, questions: Any) -> dict[str, Any]:
            raise RuntimeError("network hiccup")

        fallback_light = await route_outer_agent_request(
            user_text="翻译一下他们说了啥",
            settings=settings,
            decision_callable=_failing_decide,
        )
        self.assertFalse(fallback_light.used_decision_api)
        self.assertEqual(fallback_light.resolved_model, "gemini-4-helium")
        self.assertEqual(classify_agent_query_heuristic("highlight Phantom Lancer"), ("deep_planning", True))

        # 5. Disabling agent_auto_routing respects pinned agent_model, or falls back to deep_slot (Neon).
        pinned_settings = settings.model_copy(update={"agent_auto_routing": False})
        pinned_decision = await route_outer_agent_request(
            user_text="翻译一下",
            settings=pinned_settings,
            decision_callable=_fake_light_decide,
        )
        self.assertEqual(pinned_decision.route_reason, "auto_routing_disabled")
        self.assertEqual(pinned_decision.resolved_model, "gemini-4-neon")

        unpinned_deep_settings = settings.model_copy(
            update={"agent_auto_routing": False, "agent_model": None}
        )
        unpinned_deep_decision = await route_outer_agent_request(
            user_text="翻译一下",
            settings=unpinned_deep_settings,
            decision_callable=_fake_light_decide,
        )
        self.assertEqual(unpinned_deep_decision.route_reason, "auto_routing_disabled")
        self.assertEqual(unpinned_deep_decision.resolved_model, "gemini-4-neon")

    def test_gemini_langchain_model_enables_high_media_resolution(self) -> None:
        from google.genai import types as genai_types

        settings = Settings(
            _env_file=None,
            engine="gemini",
            gemini_api_key=SecretStr("AIza-fake-local"),
            gemini_medium_model="gemini-4-helium",
            gemini_strong_model="gemini-4-neon",
            gemini_strong_thinking="low",
        )
        chat_model, model_name = build_langchain_chat_model(
            settings,
            model_override="gemini:gemini-4-neon",
        )
        self.assertEqual(model_name, "gemini-4-neon")
        self.assertEqual(
            chat_model.media_resolution,
            genai_types.MediaResolution.MEDIA_RESOLUTION_HIGH,
        )

    def test_wiki_prompt_includes_opendata_and_spatial_layout_sections(self) -> None:
        from app.agent.wiki import GAME_WIKI_SYSTEM_PROMPT, GAME_WIKI_SYSTEM_PROMPT_EN

        self.assertIn("OpenData", GAME_WIKI_SYSTEM_PROMPT)
        self.assertIn("HUD", GAME_WIKI_SYSTEM_PROMPT)
        self.assertIn("OpenData", GAME_WIKI_SYSTEM_PROMPT_EN)
        self.assertIn("spatial layout", GAME_WIKI_SYSTEM_PROMPT_EN)


if __name__ == "__main__":
    unittest.main()
