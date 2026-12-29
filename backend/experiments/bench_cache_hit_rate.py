"""Live multi-turn A/B benchmark measuring Gemini implicit prefix cache hit rate.

Compares:
- Arm A (`legacy_dynamic_in_system`): Voice hint + Runtime context + MatchState
  (with ticking `Updated Xs ago` and changing notes) placed inside `system_instruction`
  with NO static `wiki.md`, matching the pre-optimization prompt layout.
- Arm B (`optimized_static_prefix`): Static prompt + static `games/dota-2/wiki.md`
  locked inside `system_instruction`; volatile Voice hint + Runtime context +
  MatchState moved into `AgentRunRequest.dynamic_context` (tail `HumanMessage`).

Uses all 10 real tools from `build_agent_tools`, real `games/dota-2/wiki.md`,
and 5 real Dota 2 gameplay frames extracted from
`backend/captures/test_cases/01_dota-2/recording.mp4`. Never prints API keys.

Usage:
    uv --directory backend run python -m experiments.bench_cache_hit_rate
"""

from __future__ import annotations

import asyncio
import json
import sys
import time
from datetime import datetime
from pathlib import Path
from typing import Any

import cv2
from langchain.agents import create_agent

from app.agent.base import AgentRunRequest
from app.agent.langchain_backend import (
    _extract_usage_counts,
    _wrap_tool_for_stream,
    build_langchain_chat_model,
    build_langchain_messages,
)
from app.agent.tools import build_agent_tools, get_outer_agent_system_prompt
from app.capture import CAPTURES_DIR
from app.config import load_settings
from app.encode import encode_jpeg
from app.engines.base import Turn
from app.state import MatchState, StateSource, load_game_profile
from experiments.bench_fast_companion import extract_clean_gameplay_bgr

DOTA_RECORDING_PATH = CAPTURES_DIR / "test_cases" / "01_dota-2" / "recording.mp4"
MODEL_OVERRIDE = "gemini:gemini-4-helium"
FRAME_TIMESTAMPS_SECONDS: tuple[float, ...] = (15.0, 30.0, 45.0, 60.0, 75.0)
TEST_TURNS: tuple[tuple[str, bool], ...] = (
    ("黑皇杖有什么核心作用和开启时机？", True),
    ("给我推荐一下当前英雄下一件装备并弹出装备建议卡。", False),
    ("对面这套物理爆发我先补护甲还是撑血量？", True),
    ("帮我记一个 5 分钟肉山刷新倒计时卡。", False),
    ("如果这波团战打起来我们该优先集火谁？", True),
)


class _StubRuntimePort:
    """Lightweight AgentRuntimePort avoiding nested sub-model calls during cache measurement."""

    def __init__(self, games_directory: Path, match_state: MatchState) -> None:
        self._games_directory = games_directory
        self._match_state = match_state

    @property
    def games_directory(self) -> Path:
        return self._games_directory

    @property
    def model_engine(self) -> Any:
        return None

    def get_status_and_state(self) -> dict[str, Any]:
        return {
            "session": {
                "status": "running",
                "game_slug": "dota-2",
                "target_label": "Dota 2",
            },
            "match_state": self._match_state.to_dict(),
        }

    def read_latest_session_log_summary(self, *, max_replies: int = 8) -> dict[str, Any]:
        del max_replies
        return {"ok": False, "reason": "stub"}

    def get_latest_frame_jpeg(self) -> bytes | None:
        return None

    def export_recent_clip_mp4(self, *, duration_seconds: float) -> bytes | None:
        del duration_seconds
        return None

    def reload_active_profile(self, *, game_slug: str | None = None) -> dict[str, Any]:
        del game_slug
        return {"reloaded": False}

    def start_watch_session(self, **_kwargs: Any) -> dict[str, Any]:
        return {"ok": False, "reason": "stub"}

    def control_watch_session(self, **_kwargs: Any) -> dict[str, Any]:
        return {"ok": False, "reason": "stub"}

    async def bootstrap_match_state(self, **_kwargs: Any) -> dict[str, Any]:
        return {"ok": False, "reason": "stub"}

    async def calibrate_hud_ocr(self, **_kwargs: Any) -> dict[str, Any]:
        return {"ok": False, "reason": "stub"}

    def report_tool_sub_step(
        self, *, tool_name: str, sub_step: str, detail: str = ""
    ) -> None:
        del tool_name, sub_step, detail

    async def present_overlay_scene(self, scene_input: Any) -> dict[str, Any]:
        raw = dict(scene_input) if isinstance(scene_input, dict) else {}
        card = raw.get("card") or {}
        return {
            "ok": True,
            "card_type": card.get("card_type"),
            "persistence_policy": "reference_card",
            "annotations_count": len(raw.get("annotations") or []),
            "paths_count": len(raw.get("paths") or []),
        }

    async def present_overlay_playbook(self, playbook_input: Any) -> dict[str, Any]:
        del playbook_input
        return {"ok": True}


def _load_gameplay_jpegs(video_path: Path) -> list[bytes]:
    capture = cv2.VideoCapture(str(video_path))
    if not capture.isOpened():
        raise RuntimeError(f"Could not open recording: {video_path}")
    try:
        fps = capture.get(cv2.CAP_PROP_FPS) or 30.0
        jpegs: list[bytes] = []
        for offset_seconds in FRAME_TIMESTAMPS_SECONDS:
            capture.set(cv2.CAP_PROP_POS_FRAMES, int(fps * offset_seconds))
            ok, frame_bgr = capture.read()
            if not ok or frame_bgr is None:
                capture.set(cv2.CAP_PROP_POS_FRAMES, 0)
                ok, frame_bgr = capture.read()
            if not ok or frame_bgr is None:
                raise RuntimeError(f"Failed reading frame at {offset_seconds}s")
            clean_bgr = extract_clean_gameplay_bgr(frame_bgr, crop_browser_chrome=True)
            jpegs.append(encode_jpeg(clean_bgr, max_side=1920, quality=85))
        return jpegs
    finally:
        capture.release()


def _build_dynamic_block(
    *,
    match_state: MatchState,
    now_monotonic: float,
    speak_tts: bool,
) -> str:
    sections: list[str] = []
    if speak_tts:
        sections.append(
            "## 语音播报风格提示\n"
            "本条回复会同步进行实时中文语音朗读：像真实开黑语音一样简短直给（默认 1–2 句直说结论与理由），"
            "不要铺垫套话，也不要念路径扩展名（.md/.json）、下划线标识符、表格竖线或裸代码符号。"
        )
    context_md = match_state.render_context_markdown(now_monotonic=now_monotonic).strip()
    sections.append(
        "## 当前运行时上下文\n"
        "- 观战状态：`running`（窗口：`Dota 2`，游戏：`dota-2`）\n"
        "- 开局阵容锚点锁死：`已完成`\n"
        "- 实时画面帧已随本轮消息附上（如有需要可再调用 `inspect_live_game_media` 看最新单帧或回看最近录屏）。\n\n"
        f"{context_md}"
    )
    return "\n\n".join(sections)


def _create_initial_match_state(start_monotonic: float) -> MatchState:
    state = MatchState(game_slug="dota-2")
    state.set_field(
        "radiant_heroes",
        ["Phantom Lancer", "Mars", "Lion", "Rubick", "Queen of Pain"],
        label="天辉阵容",
        source=StateSource.BOOTSTRAP,
        frame_sequence=10,
        confidence=0.98,
        updated_at=start_monotonic,
    )
    state.set_field(
        "dire_heroes",
        ["Spectre", "Axe", "Zeus", "Oracle", "Slardar"],
        label="夜魇阵容",
        source=StateSource.BOOTSTRAP,
        frame_sequence=10,
        confidence=0.98,
        updated_at=start_monotonic,
    )
    state.update_notes(
        "- 阶段与定位：玩家天辉一号位幻影长矛手，中期发育阶段。\n"
        "- 己方装备与状态：假腿、散失之刃、魔棒；正在憋幻影斧。\n"
        "- 敌方核心威胁：斧王已做跳刀，幽鬼逼近辉耀。",
        frame_sequence=12,
        updated_at=start_monotonic,
    )
    return state


async def _run_arm(
    *,
    arm_name: str,
    static_prefix_mode: bool,
    settings: Any,
    wiki_text: str,
    frames_jpeg: list[bytes],
) -> dict[str, Any]:
    start_monotonic = 100.0
    match_state = _create_initial_match_state(start_monotonic)
    base_prompt = get_outer_agent_system_prompt("zh-CN")
    runtime = _StubRuntimePort(Path("games"), match_state)
    raw_tools = build_agent_tools(runtime, settings=settings, reply_language="zh-CN")  # type: ignore[arg-type]
    chat_model, model_name = build_langchain_chat_model(
        settings,
        model_override=MODEL_OVERRIDE,
    )
    history: list[Turn] = []
    turn_reports: list[dict[str, Any]] = []

    try:
        for turn_index, (question_text, speak_tts) in enumerate(TEST_TURNS, start=1):
            now_monotonic = start_monotonic + turn_index * 25.0
            if turn_index == 3:
                match_state.update_notes(
                    "- 阶段与定位：玩家天辉一号位幻影长矛手，准备接中路外塔团。\n"
                    "- 己方装备与状态：假腿、散失之刃、幻影斧已合出。\n"
                    "- 敌方核心威胁：斧王跳刀+刃甲，大鱼人已出跳刀，幽鬼做出辉耀。",
                    frame_sequence=40,
                    updated_at=now_monotonic - 4.0,
                )
            elif turn_index == 5:
                match_state.update_notes(
                    "- 阶段与定位：天辉控下中路视野，肉山刷新倒计时逼近。\n"
                    "- 己方装备与状态：假腿、散失、幻影斧、龙心散件。\n"
                    "- 敌方核心威胁：神谕者保人强，斧王与大鱼人双先手威胁大。",
                    frame_sequence=75,
                    updated_at=now_monotonic - 3.0,
                )

            dynamic_block = _build_dynamic_block(
                match_state=match_state,
                now_monotonic=now_monotonic,
                speak_tts=speak_tts,
            )
            if static_prefix_mode:
                instructions = f"{base_prompt}\n\n## 游戏背景知识（dota-2）\n{wiki_text}"
                dynamic_context = dynamic_block
            else:
                instructions = f"{base_prompt}\n\n{dynamic_block}"
                dynamic_context = ""

            failed_ids: dict[str, str] = {}
            wrapped_tools = [
                _wrap_tool_for_stream(t, settings=settings, failed_tool_run_ids=failed_ids)
                for t in raw_tools
            ]
            compiled_agent = create_agent(
                model=chat_model,
                tools=wrapped_tools,
                system_prompt=instructions,
            )
            request = AgentRunRequest(
                instructions=instructions,
                user_text=question_text,
                dynamic_context=dynamic_context,
                history=tuple(history),
                images=(frames_jpeg[turn_index - 1],),
                mime_type="image/jpeg",
                tools=raw_tools,
                reply_language="zh-CN",
            )
            messages = build_langchain_messages(request)
            steps: list[dict[str, Any]] = []
            reply_chunks: list[str] = []
            started = time.perf_counter()

            async for event in compiled_agent.astream_events(
                {"messages": messages},
                version="v2",
                config={"recursion_limit": 14},
            ):
                event_kind = event.get("event")
                metadata = event.get("metadata") or {}
                if event_kind == "on_chat_model_stream":
                    if metadata.get("langgraph_node") not in (None, "model", "agent"):
                        continue
                    chunk = (event.get("data") or {}).get("chunk")
                    text = getattr(chunk, "text", None)
                    if isinstance(text, str) and text:
                        reply_chunks.append(text)
                elif event_kind == "on_chat_model_end":
                    if metadata.get("langgraph_node") not in (None, "model", "agent"):
                        continue
                    output = (event.get("data") or {}).get("output")
                    in_tok, out_tok, reason_tok, cache_tok = _extract_usage_counts(output)
                    steps.append(
                        {
                            "step_index": len(steps) + 1,
                            "input_tokens": in_tok,
                            "cached_tokens": cache_tok,
                            "output_tokens": out_tok,
                            "reasoning_tokens": reason_tok,
                            "hit_rate": round(cache_tok / in_tok, 4) if in_tok else 0.0,
                        }
                    )

            elapsed = round(time.perf_counter() - started, 3)
            turn_input = sum(s["input_tokens"] for s in steps)
            turn_cached = sum(s["cached_tokens"] for s in steps)
            turn_output = sum(s["output_tokens"] for s in steps)
            reply_text = "".join(reply_chunks).strip() or "收到。"
            history.append(Turn(role="user", text=question_text))
            history.append(Turn(role="assistant", text=reply_text))

            turn_reports.append(
                {
                    "turn": turn_index,
                    "speak_tts": speak_tts,
                    "question": question_text,
                    "latency_seconds": elapsed,
                    "steps": steps,
                    "input_tokens": turn_input,
                    "cached_tokens": turn_cached,
                    "output_tokens": turn_output,
                    "hit_rate": round(turn_cached / turn_input, 4) if turn_input else 0.0,
                    "step1_input_tokens": steps[0]["input_tokens"] if steps else 0,
                    "step1_cached_tokens": steps[0]["cached_tokens"] if steps else 0,
                    "step1_hit_rate": steps[0]["hit_rate"] if steps else 0.0,
                }
            )
            # Small pause matching realistic back-to-back player chat pace.
            await asyncio.sleep(1.5)
    finally:
        async_client = getattr(chat_model, "async_client", None)
        close_method = getattr(async_client, "close", None) or getattr(async_client, "aclose", None)
        if callable(close_method):
            maybe = close_method()
            if asyncio.iscoroutine(maybe):
                await maybe

    total_input = sum(t["input_tokens"] for t in turn_reports)
    total_cached = sum(t["cached_tokens"] for t in turn_reports)
    total_output = sum(t["output_tokens"] for t in turn_reports)
    warm_turns = turn_reports[1:]
    warm_input = sum(t["input_tokens"] for t in warm_turns)
    warm_cached = sum(t["cached_tokens"] for t in warm_turns)
    step1_warm_input = sum(t["step1_input_tokens"] for t in warm_turns)
    step1_warm_cached = sum(t["step1_cached_tokens"] for t in warm_turns)
    effective_billed_input = (total_input - total_cached) + 0.25 * total_cached
    # gemini-4-helium rates: $1.50/1M in, $0.375/1M cached, $7.50/1M out.
    total_cost_usd = (
        (total_input - total_cached) * 1.50
        + total_cached * 0.375
        + total_output * 7.50
    ) / 1_000_000.0

    return {
        "arm": arm_name,
        "model": model_name,
        "static_prefix_mode": static_prefix_mode,
        "total_input_tokens": total_input,
        "total_cached_tokens": total_cached,
        "total_output_tokens": total_output,
        "overall_hit_rate": round(total_cached / total_input, 4) if total_input else 0.0,
        "turns_2_to_5_hit_rate": round(warm_cached / warm_input, 4) if warm_input else 0.0,
        "step1_cross_turn_hit_rate": (
            round(step1_warm_cached / step1_warm_input, 4) if step1_warm_input else 0.0
        ),
        "effective_billed_input_tokens": round(effective_billed_input, 1),
        "total_cost_usd": round(total_cost_usd, 6),
        "turns": turn_reports,
    }


async def main() -> None:
    settings = load_settings()
    if settings.gemini_api_key is None:
        raise RuntimeError("GEMINI_API_KEY is missing in .env.")

    profile = load_game_profile("Dota 2")
    wiki_text = (profile.wiki_markdown or "").strip()
    if not wiki_text:
        raise RuntimeError("games/dota-2/wiki.md is missing or empty.")

    frames_jpeg = _load_gameplay_jpegs(DOTA_RECORDING_PATH)
    arm_legacy = await _run_arm(
        arm_name="legacy_dynamic_in_system",
        static_prefix_mode=False,
        settings=settings,
        wiki_text=wiki_text,
        frames_jpeg=frames_jpeg,
    )
    arm_optimized = await _run_arm(
        arm_name="optimized_static_prefix",
        static_prefix_mode=True,
        settings=settings,
        wiki_text=wiki_text,
        frames_jpeg=frames_jpeg,
    )

    report = {
        "generated_at": datetime.now().isoformat(timespec="seconds"),
        "model": MODEL_OVERRIDE,
        "wiki_chars": len(wiki_text),
        "arm_legacy": arm_legacy,
        "arm_optimized": arm_optimized,
    }
    output_path = CAPTURES_DIR / f"cache-hit-benchmark-{datetime.now().strftime('%Y%m%d-%H%M%S')}.json"
    output_path.write_text(json.dumps(report, ensure_ascii=False, indent=2), encoding="utf-8")
    print(json.dumps(report, ensure_ascii=False, indent=2))
    print(f"\nSaved report: {output_path}")


if __name__ == "__main__":
    if sys.platform == "win32":
        asyncio.set_event_loop_policy(asyncio.WindowsSelectorEventLoopPolicy())
    asyncio.run(main())
