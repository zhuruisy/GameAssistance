"""Stateless LangChain v1 ``create_agent`` backend for the Outer Interactive Agent.

Key invariants enforced here:
- **Strictly stateless:** ``create_agent`` is never given a ``checkpointer``,
  and ``LANGSMITH_TRACING`` is never enabled. Multi-turn ``history`` is passed
  in as pure-text ``HumanMessage`` / ``AIMessage`` objects while live
  screenshots are attached only to the current turn's ``HumanMessage``.
- **Single-framework, multi-provider:** one ``BaseChatModel`` abstraction
  cleanly drives Gemini (``ChatGoogleGenerativeAI``), OpenRouter, and OpenAI
  (``ChatOpenAI`` with ``store=False``).
- **Deterministic tool activity & self-healing errors:** every tool invocation
  is wrapped with ``handle_tool_error=True`` and secret redaction so unexpected
  tool exceptions emit ``ToolActivityEvent(status="failed")`` while returning a
  readable ``ToolMessage`` to the model for graceful recovery.
"""

from __future__ import annotations

import asyncio
import base64
import inspect
import json
import time
from collections.abc import AsyncIterator, Mapping, Sequence
from typing import Any

from langchain.agents import create_agent
from langchain_core.language_models.chat_models import BaseChatModel
from langchain_core.messages import AIMessage, HumanMessage, ToolMessage
from langchain_core.runnables import RunnableConfig
from langchain_core.tools import BaseTool, StructuredTool
from langgraph.errors import GraphRecursionError

from app.agent.base import (
    AgentPhaseEvent,
    AgentRunRequest,
    AgentStreamEvent,
    ReplyPhaseKind,
    ToolActivityEvent,
    redact_configured_secrets,
)
from app.config import (
    EngineName,
    Settings,
    is_official_openai_base_url,
    normalize_openai_base_url,
)
from app.engines.base import EngineError, ReplyDone, ReplyResult, TextDelta
from app.engines.routing import parse_model_spec, resolve_effective_model_routes

OPENROUTER_API_BASE_URL = "https://openrouter.ai/api/v1"
_MAX_SUMMARY_CHARS = 160
_TOOL_FAILURE_PREFIX = "[工具执行失败] "
_RECURSION_LIMIT_NOTICE = "（工具连续调用次数已达上限，请把问题拆分得更具体一些再试。）"
_RECURSION_LIMIT_NOTICE_EN = "(Tool call limit reached for this turn. Try breaking the question into a smaller step.)"


def _is_openrouter_slug(model_name: str) -> bool:
    stripped = model_name.strip()
    return "/" in stripped and not stripped.startswith("models/")


def resolve_agent_model(
    settings: Settings,
    *,
    model_override: str | None = None,
) -> tuple[EngineName, str]:
    """Resolve ``(provider, model_name)`` for the LangChain outer agent."""
    raw_override = (
        model_override
        if model_override is not None and model_override.strip()
        else None
    )
    if raw_override is not None:
        return parse_model_spec(raw_override, fallback_provider=settings.engine)

    agent_slot = resolve_effective_model_routes(settings).agent
    if agent_slot.provider is not None and agent_slot.model is not None:
        return agent_slot.provider, agent_slot.model

    if settings.engine == "openrouter":
        return "openrouter", settings.openrouter_medium_model
    if settings.engine == "openai":
        return "openai", settings.openai_medium_model or settings.openai_strong_model
    return "gemini", settings.gemini_medium_model


def build_langchain_chat_model(
    settings: Settings,
    *,
    model_override: str | None = None,
) -> tuple[BaseChatModel, str]:
    """Instantiate a provider-specific LangChain ``BaseChatModel`` from ``settings``."""
    provider, model_name = resolve_agent_model(
        settings,
        model_override=model_override,
    )

    if provider == "gemini":
        if settings.gemini_api_key is None:
            raise EngineError("GEMINI_API_KEY is missing. Add it to .env.")
        from google.genai import types as genai_types
        from langchain_google_genai import ChatGoogleGenerativeAI

        from app.engines.gemini import default_thinking_for

        gemini_kwargs: dict[str, Any] = {
            "model": model_name,
            "google_api_key": settings.gemini_api_key.get_secret_value(),
            "include_thoughts": False,
            "streaming": True,
        }
        if not model_name.startswith("gemma-"):
            gemini_kwargs["media_resolution"] = (
                genai_types.MediaResolution.MEDIA_RESOLUTION_HIGH
            )
            lowered_model_name = model_name.lower()
            is_strong_model = (
                model_name == settings.gemini_strong_model
                or "neon" in lowered_model_name
                or "pro" in lowered_model_name
            )
            gemini_kwargs["thinking_level"] = (
                (settings.gemini_strong_thinking or default_thinking_for(model_name))
                if is_strong_model
                else (settings.gemini_medium_thinking or default_thinking_for(model_name))
            )
        return ChatGoogleGenerativeAI(**gemini_kwargs), model_name

    if provider == "openrouter":
        if settings.openrouter_api_key is None:
            raise EngineError("OPENROUTER_API_KEY is missing. Add it to .env.")
        from langchain_openai import ChatOpenAI

        chat_model = ChatOpenAI(
            model=model_name,
            api_key=settings.openrouter_api_key.get_secret_value(),
            base_url=OPENROUTER_API_BASE_URL,
            streaming=True,
            stream_usage=True,
        )
        return chat_model, model_name

    if provider == "openai":
        if settings.openai_api_key is None:
            raise EngineError("OPENAI_API_KEY is missing. Add it to .env.")
        from langchain_openai import ChatOpenAI

        normalized_base_url = normalize_openai_base_url(settings.openai_base_url)
        openai_kwargs: dict[str, Any] = {
            "model": model_name,
            "api_key": settings.openai_api_key.get_secret_value(),
            "streaming": True,
            "stream_usage": True,
        }
        if normalized_base_url is not None:
            openai_kwargs["base_url"] = normalized_base_url
        if is_official_openai_base_url(normalized_base_url):
            openai_kwargs["store"] = False
        chat_model = ChatOpenAI(**openai_kwargs)
        return chat_model, model_name

    raise EngineError(f"Unsupported agent provider: {provider!r}")


def build_langchain_messages(
    request: AgentRunRequest,
) -> list[HumanMessage | AIMessage]:
    """Convert ``AgentRunRequest`` into stateless LangChain messages.

    Past ``history`` turns stay text-only; live ``images`` are attached solely
    to the current turn's ``HumanMessage`` using LangChain v1's cross-provider
    base64 ``image`` content block format.
    """
    messages: list[HumanMessage | AIMessage] = []
    for turn in request.history:
        if turn.role == "assistant":
            messages.append(AIMessage(content=turn.text))
        else:
            messages.append(HumanMessage(content=turn.text))

    cleaned_dynamic = request.dynamic_context.strip()
    if cleaned_dynamic:
        question_heading = (
            "## Player Request"
            if request.reply_language == "en"
            else "## 玩家本轮提问"
        )
        effective_user_text = (
            f"{cleaned_dynamic}\n\n{question_heading}\n{request.user_text}"
        )
    else:
        effective_user_text = request.user_text

    if request.images:
        content_blocks: list[dict[str, Any]] = []
        for image_bytes in request.images:
            encoded_image = base64.b64encode(image_bytes).decode("ascii")
            content_blocks.append(
                {
                    "type": "image",
                    "base64": encoded_image,
                    "mime_type": request.mime_type,
                }
            )
        content_blocks.append({"type": "text", "text": effective_user_text})
        messages.append(HumanMessage(content=content_blocks))
    else:
        messages.append(HumanMessage(content=effective_user_text))
    return messages


def _truncate_single_line(text: str, *, max_chars: int = _MAX_SUMMARY_CHARS) -> str:
    single_line = " ".join(text.replace("\r", " ").replace("\n", " ").split())
    if len(single_line) <= max_chars:
        return single_line
    return single_line[: max_chars - 3].rstrip() + "..."


def summarize_tool_arguments(
    arguments: Any,
    *,
    settings: Settings | None = None,
) -> str:
    """Render tool input arguments into a compact, secret-redacted single line."""
    if arguments is None:
        return ""
    if isinstance(arguments, Mapping):
        if not arguments:
            return ""
        formatted_pairs: list[str] = []
        for key, value in arguments.items():
            if value == "" or value is None:
                continue
            rendered_value = (
                json.dumps(value, ensure_ascii=False)
                if isinstance(value, (str, dict, list, bool))
                else str(value)
            )
            formatted_pairs.append(f"{key}={rendered_value}")
        raw_text = ", ".join(formatted_pairs)
    else:
        raw_text = str(arguments)
    return _truncate_single_line(redact_configured_secrets(raw_text, settings))


def _extract_tool_output_text(output: Any) -> str:
    if isinstance(output, ToolMessage):
        if isinstance(output.content, str):
            return output.content
        return json.dumps(output.content, ensure_ascii=False)
    if isinstance(output, str):
        return output
    if isinstance(output, Mapping):
        return json.dumps(output, ensure_ascii=False)
    return str(output)


def summarize_tool_result(
    output: Any,
    *,
    settings: Settings | None = None,
) -> str:
    """Render a tool's output payload into a compact, secret-redacted single line."""
    raw_text = _extract_tool_output_text(output)
    if raw_text.startswith(_TOOL_FAILURE_PREFIX):
        raw_text = raw_text[len(_TOOL_FAILURE_PREFIX) :]
    return _truncate_single_line(redact_configured_secrets(raw_text, settings))


def _chunk_has_reasoning_content(chunk: Any) -> bool:
    """Return ``True`` when a streamed ``AIMessageChunk`` carries reasoning/thought tokens."""
    additional_kwargs = getattr(chunk, "additional_kwargs", None)
    if isinstance(additional_kwargs, Mapping):
        for key in ("reasoning_content", "reasoning"):
            raw_reasoning = additional_kwargs.get(key)
            if isinstance(raw_reasoning, str) and raw_reasoning:
                return True
            if isinstance(raw_reasoning, list) and len(raw_reasoning) > 0:
                return True

    content = getattr(chunk, "content", None)
    if isinstance(content, list):
        for block in content:
            if isinstance(block, Mapping):
                block_type = block.get("type")
                if block_type in ("thinking", "reasoning"):
                    return True
    return False


def _extract_visible_chunk_text(chunk: Any) -> str:
    """Extract only visible text deltas from an ``AIMessageChunk`` (skipping thoughts)."""
    direct_text = getattr(chunk, "text", None)
    if isinstance(direct_text, str) and direct_text:
        return direct_text

    content = getattr(chunk, "content", None)
    if isinstance(content, str):
        return content
    if isinstance(content, list):
        pieces: list[str] = []
        for block in content:
            if isinstance(block, str):
                pieces.append(block)
            elif isinstance(block, Mapping):
                block_type = block.get("type")
                if block_type in (None, "text") and isinstance(block.get("text"), str):
                    pieces.append(block["text"])
        return "".join(pieces)
    return ""


def _extract_usage_counts(output: Any) -> tuple[int, int, int, int]:
    """Read ``(input_tokens, output_tokens, reasoning_tokens, cached_tokens)`` if present."""
    usage = getattr(output, "usage_metadata", None)
    if not isinstance(usage, Mapping):
        return 0, 0, 0, 0

    input_tokens = int(usage.get("input_tokens") or 0)
    output_tokens = int(usage.get("output_tokens") or 0)

    output_details = usage.get("output_token_details")
    reasoning_tokens = (
        int(output_details.get("reasoning") or 0)
        if isinstance(output_details, Mapping)
        else 0
    )

    input_details = usage.get("input_token_details")
    cached_tokens = (
        int(input_details.get("cache_read") or 0)
        if isinstance(input_details, Mapping)
        else 0
    )
    return input_tokens, output_tokens, reasoning_tokens, cached_tokens


def _wrap_tool_for_stream(
    raw_tool: Any,
    *,
    settings: Settings | None,
    failed_tool_run_ids: dict[str, str],
) -> BaseTool:
    """Wrap a LangChain tool so runtime failures never crash the agent loop.

    Re-raises ``asyncio.CancelledError`` immediately for responsive preemption,
    but converts other exceptions into a secret-redacted ``ToolMessage`` while
    recording the run ID so ``astream_events`` emits ``status="failed"``.
    """
    if isinstance(raw_tool, BaseTool):
        tool_name = raw_tool.name
        tool_description = raw_tool.description or raw_tool.name
        args_schema = raw_tool.args_schema
        underlying_coroutine = getattr(raw_tool, "coroutine", None)
        underlying_function = getattr(raw_tool, "func", None)

        async def _safe_wrapped_coroutine(
            config: RunnableConfig,
            **tool_arguments: Any,
        ) -> str:
            try:
                if underlying_coroutine is not None:
                    result = await underlying_coroutine(**tool_arguments)
                elif underlying_function is not None:
                    result = await asyncio.to_thread(
                        underlying_function,
                        **tool_arguments,
                    )
                else:
                    result = await raw_tool._arun(**tool_arguments)
            except asyncio.CancelledError:
                raise
            except Exception as error:
                safe_error = redact_configured_secrets(
                    f"{type(error).__name__}: {error}",
                    settings,
                )
                run_id = config.get("run_id")
                if run_id is not None:
                    failed_tool_run_ids[str(run_id)] = safe_error
                return f"{_TOOL_FAILURE_PREFIX}{safe_error}"
            return result if isinstance(result, str) else json.dumps(
                result, ensure_ascii=False
            )

        return StructuredTool(
            name=tool_name,
            description=tool_description,
            args_schema=args_schema,
            coroutine=_safe_wrapped_coroutine,
            handle_tool_error=True,
        )

    if callable(raw_tool):
        callable_name = getattr(raw_tool, "__name__", "custom_tool")
        callable_description = inspect.getdoc(raw_tool) or callable_name
        is_async_callable = inspect.iscoroutinefunction(raw_tool)

        async def _safe_plain_callable(
            config: RunnableConfig,
            **tool_arguments: Any,
        ) -> str:
            try:
                if is_async_callable:
                    result = await raw_tool(**tool_arguments)
                else:
                    result = await asyncio.to_thread(raw_tool, **tool_arguments)
            except asyncio.CancelledError:
                raise
            except Exception as error:
                safe_error = redact_configured_secrets(
                    f"{type(error).__name__}: {error}",
                    settings,
                )
                run_id = config.get("run_id")
                if run_id is not None:
                    failed_tool_run_ids[str(run_id)] = safe_error
                return f"{_TOOL_FAILURE_PREFIX}{safe_error}"
            return result if isinstance(result, str) else json.dumps(
                result, ensure_ascii=False
            )

        return StructuredTool.from_function(
            coroutine=_safe_plain_callable,
            name=callable_name,
            description=callable_description,
            handle_tool_error=True,
        )

    raise TypeError(f"Unsupported tool object for LangChainAgentBackend: {raw_tool!r}")


class LangChainAgentBackend:
    """Stateless LangChain v1 outer agent using ``create_agent`` + ``astream_events``."""

    def __init__(
        self,
        settings: Settings | None = None,
        *,
        default_tools: Sequence[Any] = (),
        chat_model: BaseChatModel | None = None,
        model_name: str | None = None,
        model_override: str | None = None,
    ) -> None:
        if chat_model is None and settings is None:
            raise ValueError(
                "LangChainAgentBackend requires either settings or an injected chat_model."
            )
        self._settings = settings
        self._default_tools = tuple(default_tools)
        self._chat_model = chat_model
        self._model_override = model_override
        self._model_name = model_name or ""

    def _ensure_chat_model(self) -> tuple[BaseChatModel, str]:
        if self._chat_model is not None:
            inferred_name = (
                self._model_name
                or getattr(self._chat_model, "model", None)
                or getattr(self._chat_model, "model_name", None)
                or type(self._chat_model).__name__
            )
            return self._chat_model, str(inferred_name)
        assert self._settings is not None
        chat_model, resolved_name = build_langchain_chat_model(
            self._settings,
            model_override=self._model_override,
        )
        self._chat_model = chat_model
        self._model_name = resolved_name
        return chat_model, resolved_name

    async def stream(
        self,
        request: AgentRunRequest,
    ) -> AsyncIterator[AgentStreamEvent]:
        """Run one stateless ReAct loop and yield ``ToolActivityEvent`` / ``TextDelta`` / ``ReplyDone``."""
        active_chat_model, model_name = self._ensure_chat_model()
        active_raw_tools = (
            request.tools if request.tools else self._default_tools
        )
        failed_tool_run_ids: dict[str, str] = {}
        wrapped_tools = [
            _wrap_tool_for_stream(
                raw_tool,
                settings=self._settings,
                failed_tool_run_ids=failed_tool_run_ids,
            )
            for raw_tool in active_raw_tools
        ]

        # Strictly stateless: never pass checkpointer, never enable LangSmith tracing.
        compiled_agent = create_agent(
            model=active_chat_model,
            tools=wrapped_tools,
            system_prompt=request.instructions.strip() or None,
        )
        messages = build_langchain_messages(request)
        recursion_limit = max(4, request.max_iterations * 2 + 2)

        started_monotonic = time.perf_counter()
        first_token_seconds: float | None = None
        visible_chunks: list[str] = []
        active_tool_runs: dict[str, tuple[str, str, float]] = {}
        completed_tool_calls_count = 0
        last_emitted_phase: ReplyPhaseKind | None = None
        call_has_emitted_visible_text = False
        total_input_tokens = 0
        total_output_tokens = 0
        total_reasoning_tokens = 0
        total_cached_tokens = 0
        resolved_model_name = model_name

        def _make_phase_event(phase: ReplyPhaseKind, detail: str = "") -> AgentPhaseEvent | None:
            nonlocal last_emitted_phase
            if phase == last_emitted_phase:
                return None
            last_emitted_phase = phase
            return AgentPhaseEvent(phase=phase, detail=detail)

        try:
            async for event in compiled_agent.astream_events(
                {"messages": messages},
                version="v2",
                config={"recursion_limit": recursion_limit},
            ):
                event_kind = event.get("event")
                run_id = str(event.get("run_id") or "")
                event_data = event.get("data") or {}
                metadata = event.get("metadata") or {}

                if event_kind == "on_chat_model_start":
                    langgraph_node = metadata.get("langgraph_node")
                    if active_tool_runs or langgraph_node not in (None, "model", "agent"):
                        continue
                    call_has_emitted_visible_text = False
                    target_phase: ReplyPhaseKind = (
                        "synthesizing"
                        if completed_tool_calls_count > 0
                        else "thinking"
                    )
                    phase_event = _make_phase_event(target_phase)
                    if phase_event is not None:
                        yield phase_event
                    continue

                if event_kind == "on_tool_start":
                    tool_name = str(event.get("name") or "tool")
                    arguments_summary = summarize_tool_arguments(
                        event_data.get("input"),
                        settings=self._settings,
                    )
                    call_id = run_id or f"tool-{len(active_tool_runs) + 1}"
                    active_tool_runs[call_id] = (
                        tool_name,
                        arguments_summary,
                        time.perf_counter(),
                    )
                    yield ToolActivityEvent(
                        call_id=call_id,
                        tool_name=tool_name,
                        status="started",
                        arguments_summary=arguments_summary,
                    )
                    continue

                if event_kind == "on_tool_end":
                    completed_tool_calls_count += 1
                    call_id = run_id or "tool"
                    recorded = active_tool_runs.pop(call_id, None)
                    tool_name = (
                        recorded[0]
                        if recorded is not None
                        else str(event.get("name") or "tool")
                    )
                    arguments_summary = recorded[1] if recorded is not None else ""
                    latency_seconds = (
                        round(max(0.0, time.perf_counter() - recorded[2]), 3)
                        if recorded is not None
                        else None
                    )
                    raw_output = event_data.get("output")
                    output_text = _extract_tool_output_text(raw_output)
                    failed_message = failed_tool_run_ids.pop(call_id, None)
                    is_failed = failed_message is not None or output_text.startswith(
                        _TOOL_FAILURE_PREFIX
                    )
                    yield ToolActivityEvent(
                        call_id=call_id,
                        tool_name=tool_name,
                        status="failed" if is_failed else "completed",
                        arguments_summary=arguments_summary,
                        result_summary=(
                            _truncate_single_line(failed_message)
                            if failed_message is not None
                            else summarize_tool_result(
                                raw_output, settings=self._settings
                            )
                        ),
                        latency_seconds=latency_seconds,
                    )
                    continue

                if event_kind == "on_tool_error":
                    completed_tool_calls_count += 1
                    call_id = run_id or "tool"
                    recorded = active_tool_runs.pop(call_id, None)
                    tool_name = (
                        recorded[0]
                        if recorded is not None
                        else str(event.get("name") or "tool")
                    )
                    arguments_summary = recorded[1] if recorded is not None else ""
                    latency_seconds = (
                        round(max(0.0, time.perf_counter() - recorded[2]), 3)
                        if recorded is not None
                        else None
                    )
                    raw_error = event_data.get("error")
                    safe_error = _truncate_single_line(
                        redact_configured_secrets(str(raw_error or "tool error"), self._settings)
                    )
                    yield ToolActivityEvent(
                        call_id=call_id,
                        tool_name=tool_name,
                        status="failed",
                        arguments_summary=arguments_summary,
                        result_summary=safe_error,
                        latency_seconds=latency_seconds,
                    )
                    continue

                if event_kind == "on_chat_model_stream":
                    langgraph_node = metadata.get("langgraph_node")
                    if active_tool_runs or langgraph_node not in (None, "model", "agent"):
                        continue
                    chunk = event_data.get("chunk")
                    if (
                        not call_has_emitted_visible_text
                        and _chunk_has_reasoning_content(chunk)
                    ):
                        reasoning_event = _make_phase_event("reasoning")
                        if reasoning_event is not None:
                            yield reasoning_event
                    visible_text = _extract_visible_chunk_text(chunk)
                    if visible_text:
                        if not call_has_emitted_visible_text:
                            call_has_emitted_visible_text = True
                            streaming_event = _make_phase_event("streaming_text")
                            if streaming_event is not None:
                                yield streaming_event
                        if first_token_seconds is None:
                            first_token_seconds = time.perf_counter() - started_monotonic
                        visible_chunks.append(visible_text)
                        yield TextDelta(text=visible_text)
                    continue

                if event_kind == "on_chat_model_end":
                    langgraph_node = metadata.get("langgraph_node")
                    if langgraph_node not in (None, "model", "agent"):
                        continue
                    output = event_data.get("output")
                    (
                        step_input_tokens,
                        step_output_tokens,
                        step_reasoning_tokens,
                        step_cached_tokens,
                    ) = _extract_usage_counts(output)
                    total_input_tokens += step_input_tokens
                    total_output_tokens += step_output_tokens
                    total_reasoning_tokens += step_reasoning_tokens
                    total_cached_tokens += step_cached_tokens
                    response_metadata = getattr(output, "response_metadata", None)
                    if isinstance(response_metadata, Mapping):
                        candidate_model = response_metadata.get("model_name") or response_metadata.get("model")
                        if isinstance(candidate_model, str) and candidate_model.strip():
                            resolved_model_name = candidate_model.strip()

        except GraphRecursionError:
            if not visible_chunks:
                if first_token_seconds is None:
                    first_token_seconds = time.perf_counter() - started_monotonic
                notice = (
                    _RECURSION_LIMIT_NOTICE_EN
                    if request.reply_language == "en"
                    else _RECURSION_LIMIT_NOTICE
                )
                visible_chunks.append(notice)
                yield TextDelta(text=notice)
        except asyncio.CancelledError:
            raise
        except EngineError:
            raise
        except Exception as error:
            safe_message = redact_configured_secrets(str(error), self._settings)
            raise EngineError(
                f"LangChain outer agent failed ({type(error).__name__}): {safe_message}"
            ) from None

        total_seconds = max(0.0, time.perf_counter() - started_monotonic)
        yield ReplyDone(
            result=ReplyResult(
                text="".join(visible_chunks),
                model=resolved_model_name,
                ttft_s=first_token_seconds,
                total_s=total_seconds,
                input_tokens=total_input_tokens,
                output_tokens=total_output_tokens,
                reasoning_tokens=total_reasoning_tokens,
                cached_tokens=total_cached_tokens,
            )
        )

    async def aclose(self) -> None:
        """Close the underlying chat model's async HTTP client if exposed."""
        chat_model = self._chat_model
        if chat_model is None:
            return
        async_client = getattr(chat_model, "async_client", None)
        close_method = getattr(async_client, "close", None) or getattr(
            async_client, "aclose", None
        )
        if callable(close_method):
            maybe_awaitable = close_method()
            if inspect.isawaitable(maybe_awaitable):
                await maybe_awaitable


__all__ = [
    "LangChainAgentBackend",
    "OPENROUTER_API_BASE_URL",
    "build_langchain_chat_model",
    "build_langchain_messages",
    "resolve_agent_model",
    "summarize_tool_arguments",
    "summarize_tool_result",
]
