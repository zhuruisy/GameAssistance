"""Unit tests for ThinkingDelta, ReplyPhaseEvent, and AgentPhaseEvent transitions."""

from __future__ import annotations

import json
import unittest
from collections.abc import AsyncIterator
from types import SimpleNamespace
from typing import Any

import httpx2
from langchain_core.callbacks import (
    AsyncCallbackManagerForLLMRun,
    CallbackManagerForLLMRun,
)
from langchain_core.language_models.chat_models import BaseChatModel
from langchain_core.messages import AIMessage, AIMessageChunk, BaseMessage
from langchain_core.outputs import ChatGeneration, ChatGenerationChunk, ChatResult
from langchain_core.tools import tool
from pydantic import PrivateAttr

from app.agent import (
    AgentPhaseEvent,
    AgentRunRequest,
    LangChainAgentBackend,
    ToolActivityEvent,
)
from app.engines.base import (
    EngineEvent,
    EngineRequest,
    ReplyDone,
    ReplyResult,
    TextDelta,
    ThinkingDelta,
    collect_stream,
)
from app.engines.gemini import GeminiEngine
from app.engines.openai_responses import OpenAIResponsesEngine
from app.engines.openrouter import OpenRouterEngine
from app.session.types import ReplyPhaseEvent


class _FakeGeminiStream:
    def __init__(self, chunks: list[Any]) -> None:
        self._chunks = chunks

    def __aiter__(self) -> AsyncIterator[Any]:
        return self._iterate()

    async def _iterate(self) -> AsyncIterator[Any]:
        for chunk in self._chunks:
            yield chunk


class _FakeOpenAIStream:
    def __init__(self, events: list[Any]) -> None:
        self._events = events

    async def __aenter__(self) -> _FakeOpenAIStream:
        return self

    async def __aexit__(self, *args: Any) -> None:
        return None

    def __aiter__(self) -> AsyncIterator[Any]:
        return self._iterate()

    async def _iterate(self) -> AsyncIterator[Any]:
        for event in self._events:
            yield event


class _ReasoningThenToolChatModel(BaseChatModel):
    model_name: str = "fake-reasoning-model"
    _call_index: int = PrivateAttr(default=0)

    @property
    def _llm_type(self) -> str:
        return "fake-reasoning-chat-model"

    def bind_tools(self, tools: Any, **kwargs: Any) -> _ReasoningThenToolChatModel:
        return self

    def _generate(
        self,
        messages: list[BaseMessage],
        stop: list[str] | None = None,
        run_manager: CallbackManagerForLLMRun | None = None,
        **kwargs: Any,
    ) -> ChatResult:
        return ChatResult(generations=[ChatGeneration(message=AIMessage(content="ok"))])

    async def _astream(
        self,
        messages: list[BaseMessage],
        stop: list[str] | None = None,
        run_manager: AsyncCallbackManagerForLLMRun | None = None,
        **kwargs: Any,
    ) -> AsyncIterator[ChatGenerationChunk]:
        step = self._call_index
        self._call_index += 1
        if step == 0:
            yield ChatGenerationChunk(
                message=AIMessageChunk(
                    content="",
                    additional_kwargs={"reasoning_content": "先查一下资料"},
                )
            )
            yield ChatGenerationChunk(
                message=AIMessageChunk(
                    content="",
                    tool_calls=[
                        {"name": "fake_lookup", "args": {"query": "bkb"}, "id": "tc-1"}
                    ],
                )
            )
            return

        yield ChatGenerationChunk(
            message=AIMessageChunk(
                content="",
                additional_kwargs={"reasoning": "整理答案"},
            )
        )
        yield ChatGenerationChunk(message=AIMessageChunk(content="先做 BKB"))


class TestReplyPhasesAndThinkingDeltas(unittest.IsolatedAsyncioTestCase):
    async def test_collect_stream_ignores_thinking_deltas(self) -> None:
        async def _sample_stream() -> AsyncIterator[EngineEvent]:
            yield ThinkingDelta(text="internal reasoning")
            yield TextDelta(text="visible ")
            yield ThinkingDelta(text="more thought")
            yield TextDelta(text="answer")
            yield ReplyDone(
                result=ReplyResult(
                    text="visible answer",
                    model="fake",
                    ttft_s=0.1,
                    total_s=0.2,
                    input_tokens=10,
                    output_tokens=5,
                    reasoning_tokens=3,
                )
            )

        collected_text: list[str] = []
        result = await collect_stream(
            _sample_stream(), on_text_delta=collected_text.append
        )
        self.assertEqual("".join(collected_text), "visible answer")
        self.assertEqual(result.text, "visible answer")

    async def test_gemini_stream_enables_include_thoughts_for_thinking_tiers_and_yields_thinking_delta(
        self,
    ) -> None:
        captured_configs: list[Any] = []

        async def _fake_generate_content_stream(*, model: str, contents: Any, config: Any):
            del model, contents
            captured_configs.append(config)
            thought_part = SimpleNamespace(thought=True, text="analyzing hero")
            thought_chunk = SimpleNamespace(
                prompt_feedback=None,
                candidates=[SimpleNamespace(content=SimpleNamespace(parts=[thought_part]), finish_reason=None)],
                text="",
                usage_metadata=None,
                model_version="gemini-4-helium-001",
            )
            answer_part = SimpleNamespace(thought=False, text="Buy BKB.")
            answer_chunk = SimpleNamespace(
                prompt_feedback=None,
                candidates=[SimpleNamespace(content=SimpleNamespace(parts=[answer_part]), finish_reason="STOP")],
                text="Buy BKB.",
                usage_metadata=None,
                model_version="gemini-4-helium-001",
            )
            return _FakeGeminiStream([thought_chunk, answer_chunk])

        engine = GeminiEngine(api_key="fake-key", medium_model="gemini-4-helium", medium_thinking="low")
        engine._client = SimpleNamespace(
            aio=SimpleNamespace(
                models=SimpleNamespace(
                    generate_content_stream=_fake_generate_content_stream
                )
            )
        )
        events = [
            event
            async for event in engine.stream(
                EngineRequest(instructions="sys", text="hi", tier="medium")
            )
        ]
        self.assertTrue(captured_configs[0].thinking_config.include_thoughts)
        self.assertEqual(
            [type(event) for event in events],
            [ThinkingDelta, TextDelta, ReplyDone],
        )
        self.assertEqual(events[0].text, "analyzing hero")
        self.assertEqual(events[1].text, "Buy BKB.")

    async def test_openrouter_and_openai_engines_yield_thinking_deltas(self) -> None:
        sse_lines = [
            f"data: {json.dumps({'model': 'qwen/test', 'choices': [{'delta': {'reasoning': 'think step'}}]})}",
            f"data: {json.dumps({'model': 'qwen/test', 'choices': [{'delta': {'content': 'Go mid'}}]})}",
            "data: [DONE]",
        ]

        def _handler(_request: httpx2.Request) -> httpx2.Response:
            return httpx2.Response(
                200,
                headers={"Content-Type": "text/event-stream"},
                content=("\n".join(sse_lines) + "\n").encode("utf-8"),
            )

        async with httpx2.AsyncClient(
            transport=httpx2.MockTransport(_handler)
        ) as mock_client:
            openrouter_engine = OpenRouterEngine(
                api_key="sk-or-fake",
                fast_model="qwen/test",
                http_client=mock_client,
            )
            openrouter_events = [
                event
                async for event in openrouter_engine.stream(
                    EngineRequest(instructions="sys", text="hi", tier="fast")
                )
            ]
        self.assertEqual(
            [type(event) for event in openrouter_events],
            [ThinkingDelta, TextDelta, ReplyDone],
        )
        self.assertEqual(openrouter_events[0].text, "think step")

        final_response = SimpleNamespace(
            model="gpt-test",
            output_text="Go mid",
            usage=None,
        )

        async def _fake_create(**_kwargs: Any) -> _FakeOpenAIStream:
            return _FakeOpenAIStream(
                [
                    SimpleNamespace(type="response.reasoning_summary_text.delta", delta="checking map"),
                    SimpleNamespace(type="response.output_text.delta", delta="Go mid"),
                    SimpleNamespace(type="response.completed", response=final_response),
                ]
            )

        openai_engine = OpenAIResponsesEngine(api_key="sk-fake", fast_model="gpt-test")
        openai_engine._client = SimpleNamespace(
            responses=SimpleNamespace(create=_fake_create)
        )
        openai_events = [
            event
            async for event in openai_engine.stream(
                EngineRequest(instructions="sys", text="hi", tier="fast")
            )
        ]
        self.assertEqual(
            [type(event) for event in openai_events],
            [ThinkingDelta, TextDelta, ReplyDone],
        )
        self.assertEqual(openai_events[0].text, "checking map")

    async def test_langchain_backend_emits_thinking_reasoning_synthesizing_and_streaming_phases(
        self,
    ) -> None:
        @tool("fake_lookup")
        def fake_lookup(query: str) -> str:
            """Lookup game fact."""
            return f"result for {query}"

        backend = LangChainAgentBackend(
            chat_model=_ReasoningThenToolChatModel(),
            default_tools=(fake_lookup,),
        )
        events = [
            event
            async for event in backend.stream(
                AgentRunRequest(instructions="sys", user_text="出啥")
            )
        ]
        phases = [
            event.phase for event in events if isinstance(event, AgentPhaseEvent)
        ]
        self.assertEqual(
            phases,
            ["thinking", "reasoning", "synthesizing", "reasoning", "streaming_text"],
        )
        tool_events = [
            (event.tool_name, event.status)
            for event in events
            if isinstance(event, ToolActivityEvent)
        ]
        self.assertEqual(
            tool_events,
            [("fake_lookup", "started"), ("fake_lookup", "completed")],
        )

    def test_reply_phase_event_validation(self) -> None:
        event = ReplyPhaseEvent(
            reply_id=1,
            phase="synthesizing",
            timestamp_epoch=100.0,
            question_id=2,
            detail="tool_done",
        )
        self.assertEqual(event.phase, "synthesizing")
        with self.assertRaises(ValueError):
            ReplyPhaseEvent(reply_id=0, phase="thinking", timestamp_epoch=1.0)
        with self.assertRaises(ValueError):
            ReplyPhaseEvent(reply_id=1, phase="invalid", timestamp_epoch=1.0)  # type: ignore[arg-type]


if __name__ == "__main__":
    unittest.main()
