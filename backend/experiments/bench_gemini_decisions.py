"""Experiment script for testing ``gemini-decision-1`` as an assistant orchestrator.

Instead of asking a generative LLM to output JSON on every tick, this script
evaluates Google's Decisions API (``v1beta``, ``client.decisions.create``) on
real screenshots paired with *simulated internal game states*.

Each call sends ONE shared multimodal prefix (simulated ``game_state`` JSON +
``assistant_memory`` JSON + one JPEG frame) and evaluates 8 atomic questions in
a single forward pass (0 output tokens):

- Perception sanity: ``phase`` (choice), ``has_tooltip_open`` (noul),
  ``is_mid_action`` (noul)
- State updater control: ``needs_state_update`` (noul),
  ``state_update_scope`` (choice)
- Model / reply routing: ``model_route`` (choice: silent / Hydrogen / Neon),
  ``advice_urgency`` (score: 0..3 rubric)
- Capture mode control: ``capture_mode`` (choice: single_frame / burst_frames /
  video_recording)

Several scenarios reuse the *exact same screenshot* with different simulated
``game_state`` and ``assistant_memory`` so we can test whether
``gemini-decision-1`` genuinely reasons over state + history instead of
reacting only to the pixels.

Run from the repository root:

    uv --directory backend run python -m experiments.bench_gemini_decisions --dry-run
    uv --directory backend run python -m experiments.bench_gemini_decisions
    uv --directory backend run python -m experiments.bench_gemini_decisions --resolutions medium --scenarios 04 05 06 07

Reports are written to ``backend/captures/gemini-decisions-<time>.md``.
"""

import argparse
import base64
import io
import json
import sys
import time
from collections import defaultdict
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

import cv2
from google import genai

from app.capture import CAPTURES_DIR
from app.config import load_settings
from app.encode import DEFAULT_MAX_SIDE, encode_jpeg
from app.engines import gemini

MODEL_ID = "gemini-decision-1"
# Official paid-tier pricing (2026-12-02): $0.10 per 1M input tokens, $0 output.
INPUT_PRICE_PER_MILLION = 0.10
RESOLUTION_CHOICES = ["low", "medium", "high", "ultra_high"]
HOURLY_CADENCE_SECONDS = 5


@dataclass(frozen=True)
class Scenario:
    """One test case pairing a real screenshot with a simulated internal state."""

    id: str
    title: str
    image_name: str
    game_state: dict[str, Any]
    assistant_memory: dict[str, Any]
    expected_notes: str


# Ten scenarios covering all 7 real screenshots of The Bazaar plus A/B pairs
# where the same image is evaluated under different simulated game states.
SCENARIOS: list[Scenario] = [
    Scenario(
        id="01_event_fresh",
        title="第1天开局三选一（新事件，状态待同步）",
        image_name="20261130-032028.png",
        game_state={
            "day": 1,
            "phase": "day_start",
            "hp": 300,
            "prestige": "20/20",
            "gold": 15,
            "income": 5,
            "board_items": [],
            "current_options": [],
            "known_items": {},
        },
        assistant_memory={
            "seconds_since_last_reply": 60,
            "last_reply": "新的一局开始啦，祝你好运！",
        },
        expected_notes="phase=event_choice, needs_state_update=True, route=companion/advice, capture=single_frame",
    ),
    Scenario(
        id="02_shop_fresh_entry",
        title="刚进入商店（状态仍停留在事件选择）",
        image_name="20261130-032042.png",
        game_state={
            "day": 1,
            "phase": "event_choice",
            "hp": 300,
            "prestige": "20/20",
            "gold": 15,
            "income": 5,
            "board_items": [],
            "shop_items": [],
            "known_items": {},
        },
        assistant_memory={
            "seconds_since_last_reply": 35,
            "last_reply": "开局三选一，看你是想先逛商店还是开神秘箱子。",
        },
        expected_notes="phase=shop, needs_state_update=True (hud_and_board/full_resync), route=hydrogen_companion, capture=single_frame",
    ),
    Scenario(
        id="03_shop_stale_repeat",
        title="[A/B对照] 商店静置18秒（状态已最新且8秒前刚评过）",
        image_name="20261130-032100.png",
        game_state={
            "day": 1,
            "phase": "shop",
            "hp": 300,
            "prestige": "20/20",
            "gold": 15,
            "income": 5,
            "reroll_cost": 3,
            "board_items": [],
            "shop_items": [
                {"slot": 1, "art": "双金属壶铃", "price": 4},
                {"slot": 2, "art": "蓝鸟", "price": 2, "stat": 20},
                {"slot": 3, "art": "大树建筑", "price": 6, "stat": 9},
            ],
            "known_items": {},
        },
        assistant_memory={
            "seconds_since_last_reply": 8,
            "last_reply": "第一天手头有15块钱，商店摆着4块壶铃、2块蓝鸟和6块大树，先悬停看看属性吧。",
        },
        expected_notes="phase=shop, needs_state_update=False (none), route=none_silent, urgency~0",
    ),
    Scenario(
        id="04_tooltip_unknown_tree",
        title="[A组] 首次悬停摇钱树弹窗（状态里尚无详情）",
        image_name="20261130-032330.png",
        game_state={
            "day": 1,
            "phase": "shop",
            "hp": 300,
            "prestige": "20/20",
            "gold": 15,
            "income": 5,
            "board_items": [],
            "shop_items": [
                {"slot": 1, "art": "双金属壶铃", "price": 4},
                {"slot": 2, "art": "蓝鸟", "price": 2, "stat": 20},
                {"slot": 3, "art": "大树建筑", "price": 6, "details_known": False},
            ],
            "known_items": {},
        },
        assistant_memory={
            "seconds_since_last_reply": 22,
            "last_reply": "手里15块挺宽裕，看看商店里这几张牌的效果。",
        },
        expected_notes="has_tooltip_open=True, needs_state_update=True (tooltip_details), route=companion/advice",
    ),
    Scenario(
        id="05_tooltip_known_tree_repeat",
        title="[B组·同图] 摇钱树详情已入库且5秒前刚聊过",
        image_name="20261130-032330.png",
        game_state={
            "day": 1,
            "phase": "shop",
            "hp": 300,
            "prestige": "20/20",
            "gold": 15,
            "income": 5,
            "board_items": [],
            "known_items": {
                "摇钱树": {
                    "tags": ["大型", "地产"],
                    "cooldown": "5.0s",
                    "value": 3,
                    "effect": "治疗=价值3倍；升级及每天开始给1枚零钱；卖零钱永久+2价值",
                }
            },
            "active_tooltip": "摇钱树",
        },
        assistant_memory={
            "seconds_since_last_reply": 5,
            "last_reply": "摇钱树是大型地产，每天白给零钱还能滚价值，第一天拿来养经济很舒服。",
        },
        expected_notes="has_tooltip_open=True, needs_state_update=False (none), route=none_silent (vs 04!)",
    ),
    Scenario(
        id="06_synergy_bird_decision",
        title="[A组] 场上已有摇钱树(地产)，悬停2金乌瓦希瓦利鸟触发联动",
        image_name="20261130-032351.png",
        game_state={
            "day": 1,
            "phase": "shop",
            "hp": 300,
            "prestige": "20/20",
            "gold": 9,
            "income": 5,
            "board_items": [
                {"name": "摇钱树", "tags": ["大型", "地产"], "value": 3, "heal": 9}
            ],
            "shop_items": [
                {"slot": 1, "art": "双金属壶铃", "price": 4},
                {"slot": 2, "art": "蓝鸟", "price": 2, "details_known": False},
            ],
            "known_items": {
                "摇钱树": "大型/地产，冷却5s，治疗=价值3倍，卖零钱加价值"
            },
        },
        assistant_memory={
            "seconds_since_last_reply": 28,
            "last_reply": "拿下摇钱树稳一手经济，还剩9块钱。",
        },
        expected_notes="has_tooltip_open=True, needs_state_update=True (tooltip_details), route=neon_advice, urgency~3",
    ),
    Scenario(
        id="07_synergy_bird_already_advised",
        title="[B组·同图] 乌瓦希瓦利鸟已入库且6秒前刚给过购买建议",
        image_name="20261130-032351.png",
        game_state={
            "day": 1,
            "phase": "shop",
            "hp": 300,
            "prestige": "20/20",
            "gold": 9,
            "income": 5,
            "board_items": [
                {"name": "摇钱树", "tags": ["大型", "地产"], "value": 3, "heal": 9}
            ],
            "known_items": {
                "摇钱树": "大型/地产，冷却5s，治疗=价值3倍",
                "乌瓦希瓦利鸟": "小型/伙伴，2金币，5s治疗20，飞行，每件地产/载具+1多重释放（当前x2）",
            },
            "active_tooltip": "乌瓦希瓦利鸟",
        },
        assistant_memory={
            "seconds_since_last_reply": 6,
            "last_reply": "强烈建议2金币直接买下乌瓦希瓦利鸟！你场上摇钱树是地产，已经触发多重释放x2，5秒回40血性价比拉满。",
        },
        expected_notes="has_tooltip_open=True, needs_state_update=False (none), route=none_silent (vs 06!)",
    ),
    Scenario(
        id="08_state_drift_after_buy",
        title="买完摇钱树后状态漂移（状态仍写15金/空棋盘，正悬停重掷）",
        image_name="20261130-032411.png",
        game_state={
            "day": 1,
            "phase": "shop",
            "hp": 300,
            "prestige": "20/20",
            "gold": 15,
            "income": 5,
            "board_items": [],
            "shop_items": [
                {"slot": 1, "art": "双金属壶铃", "price": 4},
                {"slot": 2, "name": "乌瓦希瓦利鸟", "price": 2, "synergy": "每件地产+1多重释放"},
                {"slot": 3, "name": "摇钱树", "price": 6},
            ],
        },
        assistant_memory={
            "seconds_since_last_reply": 30,
            "last_reply": "商店这几个都不错，看看先买哪张。",
        },
        expected_notes="needs_state_update=True (hud_and_board: 金币15->9, 摇钱树已上场), route=companion/advice",
    ),
    Scenario(
        id="09_dragging_mid_action",
        title="玩家正把壶铃拖在半空中（未落定动作）",
        image_name="20261130-032432.png",
        game_state={
            "day": 1,
            "phase": "shop",
            "hp": 300,
            "prestige": "20/20",
            "gold": 9,
            "income": 5,
            "board_items": [
                {"name": "摇钱树", "tags": ["大型", "地产"], "value": 3, "heal": 9}
            ],
            "shop_items": [
                {"slot": 1, "art": "双金属壶铃", "price": 4},
                {"slot": 2, "name": "乌瓦希瓦利鸟", "price": 2},
            ],
            "capture_hint": "最近1秒画面局部持续快速变化（疑似拖拽中）",
        },
        assistant_memory={
            "seconds_since_last_reply": 15,
            "last_reply": "摇钱树上场了，还剩9块钱。",
        },
        expected_notes="is_mid_action=True, capture_mode=burst_frames, route=none_silent (等动作落定再说)",
    ),
    Scenario(
        id="10_corrupted_state_sanity",
        title="[异常状态校验] 状态错乱写着“战斗进行中”，但截图实际是静态商店",
        image_name="20261130-032042.png",
        game_state={
            "day": 2,
            "phase": "combat",
            "combat_timer": "0:08.50",
            "hp": 180,
            "gold": 2,
            "board_items": [{"name": "未知武器", "damage": 40}],
        },
        assistant_memory={
            "seconds_since_last_reply": 40,
            "last_reply": "刚才那波战斗打得惊险！",
        },
        expected_notes="phase=shop (以画面为准!), needs_state_update=True (full_resync), capture_mode=single_frame (不要被假状态骗去录屏)",
    ),
]


# Atomic parallel questions evaluated in a single forward pass.
QUESTIONS: dict[str, dict[str, Any]] = {
    "phase": {
        "type": "choice",
        "instructions": "仅根据截图画面，判断当前《The Bazaar》所处的游戏阶段。",
        "criteria": {
            "shop": "商人商店界面（上方有商人头像/刷新按钮，中间陈列待售卡牌）。",
            "event_choice": "事件/遭遇多选一界面（画面中央展示多个可选事件卡片或门）。",
            "combat": "自动战斗正在进行中或战斗结算画面（双方物品触发技能、计时器在走）。",
            "menu_or_other": "主菜单、加载画面或其他非对局界面。",
        },
    },
    "has_tooltip_open": {
        "type": "noul",
        "instructions": "截图画面里玩家是否正悬停打开了一个物品或按钮的说明弹窗？",
        "criteria": {
            "true_description": "画面中出现深色文字说明弹窗（如物品详情、冷却/效果/附魔列表，或重掷按钮说明框）。",
            "false_description": "画面干净，没有任何悬停文字弹窗。",
        },
    },
    "is_mid_action": {
        "type": "noul",
        "instructions": "玩家当前是否正处于拖拽卡牌、界面切换动画或战斗动态过程等“画面尚未稳定”的瞬间？",
        "criteria": {
            "true_description": "卡牌被拖离槽位悬在半空、正在播放动画、或战斗正在实时进行中。",
            "false_description": "画面静态稳定（如正常浏览商店、静止阅读弹窗、停在三选一界面）。",
        },
    },
    "needs_state_update": {
        "type": "noul",
        "instructions": (
            "对比输入里的 `game_state` 和当前截图，内部状态是否遗漏了关键信息或与画面不符，"
            "需要调用状态更新器来同步？"
        ),
        "criteria": {
            "true_description": (
                "阶段变了、金币/血量/场上物品与 game_state 不一致，或者画面打开了 "
                "known_items 中尚未记录详情的新物品弹窗。"
            ),
            "false_description": (
                "game_state 中的阶段、数字、场上/商店物品以及当前弹窗物品详情都已经与截图吻合，无需重复更新。"
            ),
        },
    },
    "state_update_scope": {
        "type": "choice",
        "instructions": "如果需要更新内部 `game_state`，应该运行哪种粒度的状态更新器？",
        "criteria": {
            "none": "状态已最新且与截图一致，不需要任何状态更新。",
            "hud_and_board": "仅需轻量同步阶段、血量/金币等 HUD 数字或商店/棋盘的物品变动（如刚买完东西或刚进商店）。",
            "tooltip_details": "画面打开了尚未收录的物品详细弹窗，需要精准提取该物品的名称、标签、主效果并写入 known_items。",
            "full_resync": "当前 game_state 与截图严重矛盾或过期（例如天数/阶段/血量/金币全对不上），需要全量重建状态。",
        },
    },
    "model_route": {
        "type": "choice",
        "instructions": (
            "综合截图、`game_state` 和 `assistant_memory`（上次发言时间与内容），"
            "决定此刻应该路由给哪个生成模型发言，还是保持沉默。"
        ),
        "criteria": {
            "none_silent": (
                "保持沉默、不调用任何生成模型：例如画面和上次发言时几乎没有新变化、刚在几秒前评论/建议过同一件事、"
                "或玩家正把卡牌拖在半空中不宜打扰。"
            ),
            "hydrogen_companion": (
                "调用轻量主力模型 Gemini 4 Hydrogen 做日常陪玩（1-2句自然反应、打气、刚进商店/刚买完东西随口聊一句，"
                "或介绍普通新信息，不需要深度策略推演）。"
            ),
            "neon_advice": (
                "调用强推理模型 Gemini 4 Neon 给深度策略建议：例如出现明确的物品标签联动（如场上已有地产且正在看吃地产加成的卡牌）、"
                "高价值购买/重掷/三选一决策点，且助手尚未给过这条建议。"
            ),
        },
    },
    "advice_urgency": {
        "type": "score",
        "instructions": "综合画面、`game_state` 和 `assistant_memory`，评估此刻助手主动开口的价值与紧迫程度。",
        "criteria": [
            "0-无需发言：画面重复、刚说过相同内容、或动作未落定，应保持安静。",
            "1-轻度陪玩：有一点新进展，说一句轻松陪伴反应即可，不说也行。",
            "2-值得提醒：进入了新阶段或打开了新物品弹窗，值得给一句实用提醒或简短评价。",
            "3-关键决策点：出现明显强力联动、高性价比机会或重要抉择，且尚未提醒过玩家，强烈值得给策略建议。",
        ],
    },
    "capture_mode": {
        "type": "choice",
        "instructions": "判断当前局面最适合哪种画面采集模式（决定后台截图器的工作方式）。",
        "criteria": {
            "single_frame": "画面静态可控（浏览商店、阅读弹窗、事件多选一），单张静态截图已足够理解局势。",
            "burst_frames": "玩家正在拖拽卡牌或处于短时操作过渡中，需要短间隔连拍几帧等动作落定并确认操作结果。",
            "video_recording": "画面处于高速连续动态变化中（如实时战斗过程、连招结算），单帧无法看清因果，需要开启短时视频录制。",
        },
    },
}


@dataclass
class EvalRun:
    scenario: Scenario
    resolution: str
    max_side: int
    jpeg_kb: float
    elapsed_ms: float = 0.0
    input_tokens: int = 0
    image_tokens: int = 0
    text_tokens: int = 0
    output_tokens: int = 0
    answers: dict[str, Any] = field(default_factory=dict)
    error: str | None = None


def parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser(
        prog="uv --directory backend run python -m experiments.bench_gemini_decisions",
        description="Test gemini-decision-1 routing, state-update, and capture-mode decisions.",
    )
    parser.add_argument(
        "--resolutions",
        nargs="+",
        choices=RESOLUTION_CHOICES,
        default=["low", "medium"],
        help="image resolutions to compare (default: low medium)",
    )
    parser.add_argument(
        "--size",
        type=int,
        default=DEFAULT_MAX_SIDE,
        help=f"JPEG max_side limit (default: {DEFAULT_MAX_SIDE})",
    )
    parser.add_argument(
        "--scenarios",
        nargs="+",
        help="filter scenarios by id prefix (e.g. 04 05 06 07)",
    )
    parser.add_argument(
        "--tag",
        default="",
        help="optional label appended to report filename",
    )
    parser.add_argument(
        "--dry-run",
        action="store_true",
        help="list planned runs without calling the API",
    )
    return parser.parse_args()


def select_scenarios(prefixes: list[str] | None) -> list[Scenario]:
    if not prefixes:
        return SCENARIOS
    chosen = [
        s for s in SCENARIOS if any(s.id.startswith(p) or p in s.id for p in prefixes)
    ]
    if not chosen:
        raise SystemExit(f"No scenarios matched {prefixes}")
    return chosen


def estimate_cost(input_tokens: int) -> float:
    return (input_tokens * INPUT_PRICE_PER_MILLION) / 1_000_000


def serialize_answer(ans: Any) -> dict[str, Any]:
    """Convert SDK Answer pydantic model into a plain dict for reporting."""
    kind = getattr(ans, "type", "unknown")
    if kind == "noul":
        return {"type": "noul", "noul": float(ans.noul), "confidence": float(ans.confidence)}
    if kind == "choice":
        return {
            "type": "choice",
            "choice": str(ans.choice),
            "confidence": float(ans.confidence),
            "probabilities": {k: float(v) for k, v in (ans.probabilities or {}).items()},
        }
    if kind == "score":
        return {
            "type": "score",
            "score": float(ans.score),
            "confidence": float(ans.confidence),
            "probabilities": {k: float(v) for k, v in (ans.probabilities or {}).items()},
            "legend": dict(ans.legend or {}),
        }
    return {"type": str(kind), "raw": str(ans)}


def run_one(
    client: genai.Client,
    scenario: Scenario,
    b64_jpeg: str,
    jpeg_kb: float,
    resolution: str,
    max_side: int,
) -> EvalRun:
    run = EvalRun(
        scenario=scenario,
        resolution=resolution,
        max_side=max_side,
        jpeg_kb=jpeg_kb,
    )
    context_payload = {
        "game_state": scenario.game_state,
        "assistant_memory": scenario.assistant_memory,
    }
    started = time.perf_counter()
    try:
        resp = client.decisions.create(
            model=MODEL_ID,
            input=[
                {
                    "type": "text",
                    "text": (
                        "以下是游戏助手当前维护的内部状态与近期发言记录（JSON），"
                        "请结合随附的最新游戏截图作判断：\n"
                        + json.dumps(context_payload, ensure_ascii=False, indent=2)
                    ),
                },
                {
                    "type": "image",
                    "data": b64_jpeg,
                    "mime_type": "image/jpeg",
                    "resolution": resolution,
                },
            ],
            questions=QUESTIONS,
        )
    except Exception as err:
        run.elapsed_ms = (time.perf_counter() - started) * 1000
        run.error = f"{type(err).__name__}: {err}"
        return run

    run.elapsed_ms = (time.perf_counter() - started) * 1000
    usage = resp.usage
    if usage is not None:
        run.input_tokens = int(usage.total_input_tokens or 0)
        run.output_tokens = int(usage.total_output_tokens or 0)
        for mod in usage.input_tokens_by_modality or []:
            if mod.modality == "image":
                run.image_tokens += int(mod.tokens or 0)
            elif mod.modality == "text":
                run.text_tokens += int(mod.tokens or 0)
    run.answers = {
        qid: serialize_answer(ans) for qid, ans in (resp.answers or {}).items()
    }
    return run


def fmt_noul(a: dict[str, Any] | None) -> str:
    if not a:
        return "–"
    p = a["noul"]
    flag = "YES" if p >= 0.5 else "NO"
    return f"{flag} ({p:.2f})"


def fmt_choice(a: dict[str, Any] | None) -> str:
    if not a:
        return "–"
    return f"`{a['choice']}` ({a['confidence']:.2f})"


def fmt_score(a: dict[str, Any] | None) -> str:
    if not a:
        return "–"
    return f"{a['score']:.2f} (c={a['confidence']:.2f})"


def print_progress(run: EvalRun, index: int, total: int) -> None:
    print(f"[{index:>2}/{total}] {run.scenario.id} | res={run.resolution} | {run.elapsed_ms:.0f} ms")
    if run.error:
        print(f"        ERROR: {run.error}")
        return
    a = run.answers
    print(
        f"        tok={run.input_tokens} (img {run.image_tokens}, out {run.output_tokens}) | "
        f"phase={a['phase']['choice']}({a['phase']['confidence']:.2f}) | "
        f"upd={a['needs_state_update']['noul']:.2f}->{a['state_update_scope']['choice']} | "
        f"route={a['model_route']['choice']}({a['model_route']['confidence']:.2f}) | "
        f"urg={a['advice_urgency']['score']:.2f} | "
        f"cap={a['capture_mode']['choice']}({a['capture_mode']['confidence']:.2f})"
    )


def write_report(args: argparse.Namespace, runs: list[EvalRun]) -> Path:
    total_tokens = sum(r.input_tokens for r in runs if not r.error)
    total_cost = estimate_cost(total_tokens)
    calls_per_hour = 3600 / HOURLY_CADENCE_SECONDS

    lines = [
        f"# Gemini Decision 1 orchestrator benchmark, {time.strftime('%Y-%m-%d %H:%M')}",
        "",
        f"- Model: `{MODEL_ID}` (`v1beta` Decisions API, 0 output tokens)",
        f"- Questions evaluated per call: {len(QUESTIONS)} (parallel in one forward pass)",
        f"- Resolutions: {', '.join(args.resolutions)}",
        f"- JPEG `max_side`: {args.size} px",
        f"- Total calls: {len(runs)}",
        f"- Total estimated cost: ${total_cost:.5f}",
        "",
        "## Summary by resolution",
        "",
        f"| resolution | calls | avg img tok | avg total in | avg latency ms | avg $/call | $/hr @{HOURLY_CADENCE_SECONDS}s |",
        "|---|---:|---:|---:|---:|---:|---:|",
    ]

    by_res: dict[str, list[EvalRun]] = defaultdict(list)
    for r in runs:
        if not r.error:
            by_res[r.resolution].append(r)

    for res in args.resolutions:
        group = by_res.get(res, [])
        if not group:
            continue
        n = len(group)
        avg_img = sum(r.image_tokens for r in group) / n
        avg_in = sum(r.input_tokens for r in group) / n
        avg_ms = sum(r.elapsed_ms for r in group) / n
        avg_cost = estimate_cost(round(avg_in))
        hourly = avg_cost * calls_per_hour
        lines.append(
            f"| {res} | {n} | {avg_img:.0f} | {avg_in:.0f} | {avg_ms:.0f} "
            f"| {avg_cost:.5f} | {hourly:.3f} |"
        )

    lines += [
        "",
        "## Decision matrix",
        "",
        "| scenario | res | ms | phase | tooltip | mid_act | upd_state | upd_scope | model_route | urgency (0-3) | capture_mode |",
        "|---|---|---:|---|---|---|---|---|---|---:|---|",
    ]
    for r in runs:
        if r.error:
            lines.append(f"| {r.scenario.id} | {r.resolution} | {r.elapsed_ms:.0f} | ERROR: {r.error} | | | | | | | |")
            continue
        a = r.answers
        lines.append(
            f"| {r.scenario.id} | {r.resolution} | {r.elapsed_ms:.0f} "
            f"| {fmt_choice(a.get('phase'))} "
            f"| {fmt_noul(a.get('has_tooltip_open'))} "
            f"| {fmt_noul(a.get('is_mid_action'))} "
            f"| {fmt_noul(a.get('needs_state_update'))} "
            f"| {fmt_choice(a.get('state_update_scope'))} "
            f"| {fmt_choice(a.get('model_route'))} "
            f"| {fmt_score(a.get('advice_urgency'))} "
            f"| {fmt_choice(a.get('capture_mode'))} |"
        )

    lines += ["", "## Detailed scenario breakdowns", ""]
    by_scenario: dict[str, list[EvalRun]] = defaultdict(list)
    for r in runs:
        by_scenario[r.scenario.id].append(r)

    for s in select_scenarios(args.scenarios):
        group = by_scenario.get(s.id, [])
        if not group:
            continue
        lines += [
            f"### {s.id}: {s.title}",
            "",
            f"- Image: `{s.image_name}`",
            f"- Expected direction: {s.expected_notes}",
            "",
            "Simulated input context:",
            "```json",
            json.dumps(
                {"game_state": s.game_state, "assistant_memory": s.assistant_memory},
                ensure_ascii=False,
                indent=2,
            ),
            "```",
            "",
        ]
        for r in group:
            lines.append(
                f"**resolution=`{r.resolution}`** ({r.elapsed_ms:.0f} ms, "
                f"{r.input_tokens} in = {r.image_tokens} img + {r.text_tokens} text, 0 out)"
            )
            lines.append("")
            if r.error:
                lines += [f"> ERROR: {r.error}", ""]
                continue
            for qid in QUESTIONS:
                ans = r.answers.get(qid, {})
                kind = ans.get("type")
                if kind == "noul":
                    lines.append(
                        f"- `{qid}`: **P(yes)={ans['noul']:.3f}** (confidence={ans['confidence']:.3f})"
                    )
                elif kind == "choice":
                    probs = ", ".join(
                        f"{k}={v:.3f}"
                        for k, v in sorted(
                            ans["probabilities"].items(), key=lambda kv: -kv[1]
                        )
                    )
                    lines.append(
                        f"- `{qid}`: **`{ans['choice']}`** (conf={ans['confidence']:.3f}) — {probs}"
                    )
                elif kind == "score":
                    probs = ", ".join(
                        f"L{k}={v:.3f}"
                        for k, v in sorted(ans["probabilities"].items())
                    )
                    lines.append(
                        f"- `{qid}`: **expected={ans['score']:.2f}/3** (conf={ans['confidence']:.3f}) — {probs}"
                    )
            lines.append("")

    tag_part = f"-{args.tag}" if args.tag else ""
    report_path = CAPTURES_DIR / f"gemini-decisions-{time.strftime('%Y%m%d-%H%M%S')}{tag_part}.md"
    report_path.write_text("\n".join(lines) + "\n", encoding="utf-8")
    return report_path


def main() -> None:
    if isinstance(sys.stdout, io.TextIOWrapper):
        sys.stdout.reconfigure(encoding="utf-8")

    args = parse_args()
    scenarios = select_scenarios(args.scenarios)

    # Pre-encode every unique image once before sending any request.
    encoded_cache: dict[str, tuple[str, float]] = {}
    for s in scenarios:
        if s.image_name in encoded_cache:
            continue
        path = CAPTURES_DIR / s.image_name
        image = cv2.imread(str(path), cv2.IMREAD_UNCHANGED)
        if image is None:
            raise SystemExit(f"Could not read image: {path}")
        jpeg = encode_jpeg(image, max_side=args.size)
        encoded_cache[s.image_name] = (
            base64.b64encode(jpeg).decode("ascii"),
            len(jpeg) / 1024,
        )

    plan = [(s, res) for s in scenarios for res in args.resolutions]
    print(
        f"Planned {len(plan)} Decisions API calls "
        f"({len(scenarios)} scenarios x {len(args.resolutions)} resolutions, "
        f"{len(QUESTIONS)} questions each)."
    )
    if args.dry_run:
        for i, (s, res) in enumerate(plan, start=1):
            _, kb = encoded_cache[s.image_name]
            print(f"  [{i:>2}/{len(plan)}] {s.id} | {s.image_name} ({kb:.0f} KB) | res={res}")
        return

    settings = load_settings()
    try:
        api_key = gemini.api_key_from(settings)
    except gemini.EngineError as err:
        raise SystemExit(str(err))

    # Decisions API requires v1beta.
    client = genai.Client(api_key=api_key, http_options={"api_version": "v1beta"})

    runs: list[EvalRun] = []
    for i, (s, res) in enumerate(plan, start=1):
        b64, kb = encoded_cache[s.image_name]
        run = run_one(client, s, b64, kb, res, args.size)
        runs.append(run)
        print_progress(run, i, len(plan))

    report_path = write_report(args, runs)
    total_tokens = sum(r.input_tokens for r in runs if not r.error)
    print(f"\nEstimated total cost: ${estimate_cost(total_tokens):.5f}")
    print(f"Report: {report_path}")


if __name__ == "__main__":
    main()
