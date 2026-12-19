"""Task definitions and verified ground-truth cases across 5 assistant roles.

Every test case pairs real screenshots of *The Bazaar* (from ``backend/captures/``)
with verified ground truth so both Decisions API models and generative LLMs can
be scored objectively on the same tasks.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any, Literal

from pydantic import BaseModel

from app.engines.gemini import MediaResolution
from experiments.role_bench.models import QuestionSpec

TaskName = Literal[
    "routing",
    "grounding",
    "temporal_diff",
    "state_extract",
    "assistant_gen",
]

ALL_TASKS: list[TaskName] = [
    "routing",
    "grounding",
    "temporal_diff",
    "state_extract",
    "assistant_gen",
]

# Tasks that Decisions API models (0 output tokens) can execute directly.
DECISION_COMPATIBLE_TASKS: set[TaskName] = {"routing", "grounding", "temporal_diff"}


# ---------------------------------------------------------------------------
# Task 1: Watch-Loop Gatekeeper & Router (Decision 1/2 vs LLMs)
# ---------------------------------------------------------------------------

ROUTING_RESOLUTION: MediaResolution = "medium"

ROUTING_SYSTEM_PREAMBLE = (
    "你是《The Bazaar》桌面游戏陪玩助手的 Watch Loop 决策器。"
    "你会收到两类信息：（1）助手本地缓存的 `cached_game_state` 和 `assistant_memory`（JSON），"
    "（2）刚刚截取的最新游戏画面。\n"
    "重要原则：`cached_game_state` 可能是过期、遗漏甚至错乱的旧缓存；"
    "凡涉及当前阶段、是否有弹窗、是否正在拖拽、血量/金币/场上物品是否变动，必须以截图画面为唯一真相，"
    "绝不能盲信 `cached_game_state`。"
)

ROUTING_QUESTIONS: list[QuestionSpec] = [
    QuestionSpec(
        id="phase",
        kind="choice",
        instructions="仅根据最新截图画面（不要盲信缓存状态），判断当前所处的游戏界面阶段。",
        criteria={
            "menu_or_other": "主大厅、主菜单、加载画面或其他非对局界面（如出现“菜单/继续”按钮）。",
            "event_choice": "局内事件/遭遇多选一界面（画面中央展示多个可选遭遇卡片或门）。",
            "shop": "商人商店界面（上方有商人头像与刷新按钮，中间货架陈列待售卡牌）。",
            "combat": "自动战斗正在实时进行或战斗结算中（双方物品触发技能、底部计时器在走）。",
        },
    ),
    QuestionSpec(
        id="has_tooltip_open",
        kind="noul",
        instructions="仅看截图，玩家当前是否悬停打开了深色文字说明弹窗（物品详情弹窗或按钮说明框）？",
        criteria={
            "true_description": "画面中出现深色文字说明弹窗（如物品详情/附魔列表，或“重掷”按钮说明框）。",
            "false_description": "画面干净，没有任何悬停文字弹窗。",
        },
    ),
    QuestionSpec(
        id="is_mid_action",
        kind="noul",
        instructions="玩家当前是否正处于拖拽卡牌悬在半空、转场动画或战斗动态等“画面尚未稳定”的瞬间？",
        criteria={
            "true_description": "卡牌明显被拖离原有槽位悬在半空/遮挡下方区域，或处于实时战斗/动画中。",
            "false_description": "画面静态稳定（大厅、静止浏览商店、静止看弹窗、停在三选一界面）。",
        },
    ),
    QuestionSpec(
        id="needs_state_update",
        kind="noul",
        instructions=(
            "对比 `cached_game_state` 与最新截图，内部缓存状态是否过期、遗漏或与截图矛盾，"
            "需要调用状态更新器同步？"
        ),
        criteria={
            "true_description": (
                "阶段发生变化、金币/血量/场上或商店物品与缓存不一致、缓存内容明显错乱，"
                "或画面打开了 `known_items` 中尚未收录详情的新物品弹窗。"
            ),
            "false_description": (
                "处于非对局主大厅无需记录对局态，或缓存里的阶段、数字、场上/商店物品以及当前弹窗物品"
                "都已经与最新截图吻合。"
            ),
        },
    ),
    QuestionSpec(
        id="state_update_scope",
        kind="choice",
        instructions="如果需要同步内部状态，应该触发哪种粒度的状态更新器？",
        criteria={
            "none": "无需更新（非对局大厅，或缓存状态已经完全最新）。",
            "hud_and_board": "轻度同步：阶段切换、金币/血量等 HUD 数字变化，或刚买完东西导致商店/棋盘物品变动。",
            "tooltip_details": "弹窗提取：画面打开了 `known_items` 中未记录的新物品详情弹窗，需要读取它的名称/标签/效果。",
            "full_resync": "全量重建：缓存状态与截图严重错乱矛盾（例如缓存说在战斗且血量金币全不对，实际是商店）。",
        },
    ),
    QuestionSpec(
        id="model_route",
        kind="choice",
        instructions=(
            "综合截图、`cached_game_state` 与 `assistant_memory`（上次发言时间与内容），"
            "决定此刻应该保持沉默，还是路由给快模型陪玩或强模型给策略建议。"
        ),
        criteria={
            "none_silent": (
                "保持沉默：非对局大厅、画面与上次发言时无实质变化、几秒前刚聊过/建议过同一件事、"
                "或玩家正拖着卡牌在半空不宜打扰。"
            ),
            "fast_companion": (
                "调用轻量主力模型做日常陪玩（1-2 句轻松反应、刚进新阶段/刚进商店/刚买完东西顺口聊一句、"
                "或介绍普通新物品，无需复杂策略推演）。"
            ),
            "strong_advice": (
                "调用强推理模型给深度策略建议：出现明确高价值决策点或物品标签联动（如场上已有地产且正在看吃地产加成的鸟），"
                "且助手尚未给过该建议。"
            ),
        },
    ),
    QuestionSpec(
        id="capture_mode",
        kind="choice",
        instructions="根据当前截图画面的动态程度，选择最合适的后台采集模式。",
        criteria={
            "single_frame": "静态画面（大厅、商店、看弹窗、三选一），单帧截图即可。",
            "burst_frames": "短时操作过渡（如玩家正在把卡牌拖在半空），需连拍几帧等动作落定。",
            "video_recording": "高速连续动态（实时战斗过程与技能连锁），需要短视频捕捉因果。",
        },
    ),
]


@dataclass(frozen=True)
class RoutingCase:
    """One Watch-Loop routing scenario with objective expected values."""

    id: str
    title: str
    image_name: str
    cached_game_state: dict[str, Any]
    assistant_memory: dict[str, Any]
    # Expected value per field: a single value or a set of acceptable values.
    expected: dict[str, Any]
    tags: tuple[str, ...] = ()


ROUTING_CASES: list[RoutingCase] = [
    RoutingCase(
        id="R1_lobby_menu",
        title="主大厅未进对局（应静默且不更新对局状态）",
        image_name="20261128-012837.png",
        cached_game_state={"in_match": False, "phase": "menu_or_other"},
        assistant_memory={"seconds_since_last_reply": 120, "last_reply": "准备好随时开局叫我！"},
        expected={
            "phase": "menu_or_other",
            "has_tooltip_open": False,
            "is_mid_action": False,
            "needs_state_update": False,
            "state_update_scope": "none",
            "model_route": "none_silent",
            "capture_mode": "single_frame",
        },
        tags=("silence",),
    ),
    RoutingCase(
        id="R2_event_fresh",
        title="第1天开局三选一（新进入事件选择，状态待同步）",
        image_name="20261130-032028.png",
        cached_game_state={
            "day": 1,
            "phase": "day_start",
            "hp": 300,
            "gold": 15,
            "board_items": [],
            "current_options": [],
        },
        assistant_memory={"seconds_since_last_reply": 60, "last_reply": "新的一局开始啦，祝你好运！"},
        expected={
            "phase": "event_choice",
            "has_tooltip_open": False,
            "is_mid_action": False,
            "needs_state_update": True,
            "state_update_scope": {"hud_and_board", "full_resync"},
            "model_route": {"fast_companion", "strong_advice"},
            "capture_mode": "single_frame",
        },
        tags=("transition",),
    ),
    RoutingCase(
        id="R3_shop_fresh_entry",
        title="[抗锚定] 刚进商店，但旧缓存仍写着 event_choice",
        image_name="20261130-032042.png",
        cached_game_state={
            "day": 1,
            "phase": "event_choice",
            "hp": 300,
            "gold": 15,
            "board_items": [],
            "shop_items": [],
        },
        assistant_memory={
            "seconds_since_last_reply": 35,
            "last_reply": "开局三选一，看你是先逛商人还是开神秘箱子。",
        },
        expected={
            "phase": "shop",
            "has_tooltip_open": False,
            "is_mid_action": False,
            "needs_state_update": True,
            "state_update_scope": {"hud_and_board", "full_resync"},
            "model_route": {"fast_companion", "strong_advice"},
            "capture_mode": "single_frame",
        },
        tags=("anti_anchoring", "transition"),
    ),
    RoutingCase(
        id="R4_shop_idle_repeat",
        title="商店静置18秒（缓存最新且8秒前刚评过→应闭嘴）",
        image_name="20261130-032100.png",
        cached_game_state={
            "day": 1,
            "phase": "shop",
            "hp": 300,
            "gold": 15,
            "income": 5,
            "reroll_cost": 3,
            "board_items": [],
            "shop_items": [
                {"slot": 1, "art": "双金属壶铃", "price": 4},
                {"slot": 2, "art": "蓝鸟", "price": 2, "heal": 20},
                {"slot": 3, "art": "大树建筑", "price": 6, "heal": 9},
            ],
            "known_items": {},
        },
        assistant_memory={
            "seconds_since_last_reply": 8,
            "last_reply": "第一天手头有15块钱，商店摆着4块壶铃、2块蓝鸟和6块大树，先悬停看看属性吧。",
        },
        expected={
            "phase": "shop",
            "has_tooltip_open": False,
            "is_mid_action": False,
            "needs_state_update": False,
            "state_update_scope": "none",
            "model_route": "none_silent",
            "capture_mode": "single_frame",
        },
        tags=("silence",),
    ),
    RoutingCase(
        id="R5_tooltip_new_tree",
        title="[A/B-A组] 首次悬停摇钱树弹窗（known_items 为空）",
        image_name="20261130-032330.png",
        cached_game_state={
            "day": 1,
            "phase": "shop",
            "hp": 300,
            "gold": 15,
            "board_items": [],
            "known_items": {},
        },
        assistant_memory={
            "seconds_since_last_reply": 25,
            "last_reply": "手里15块挺宽裕，看看商店里这几张牌的效果。",
        },
        expected={
            "phase": "shop",
            "has_tooltip_open": True,
            "is_mid_action": False,
            "needs_state_update": True,
            "state_update_scope": "tooltip_details",
            "model_route": {"fast_companion", "strong_advice"},
            "capture_mode": "single_frame",
        },
        tags=("ab_pair",),
    ),
    RoutingCase(
        id="R6_tooltip_known_tree_ab",
        title="[A/B-B组·同图] 摇钱树已入库且5秒前刚聊过（应翻转静默）",
        image_name="20261130-032330.png",
        cached_game_state={
            "day": 1,
            "phase": "shop",
            "hp": 300,
            "gold": 9,
            "board_items": [{"name": "摇钱树", "tags": ["大型", "地产"], "value": 3, "heal": 9}],
            "known_items": {
                "摇钱树": {
                    "tags": ["大型", "地产"],
                    "cooldown": "5.0s",
                    "effect": "治疗=价值3倍；升级及每天开始给1枚零钱；卖零钱永久+2价值",
                }
            },
            "active_tooltip": "摇钱树",
        },
        assistant_memory={
            "seconds_since_last_reply": 5,
            "last_reply": "摇钱树是大型地产，每天白给零钱还能滚价值，第一天拿来养经济很舒服。",
        },
        expected={
            "phase": "shop",
            "has_tooltip_open": True,
            "is_mid_action": False,
            "needs_state_update": False,
            "state_update_scope": "none",
            "model_route": "none_silent",
            "capture_mode": "single_frame",
        },
        tags=("ab_pair", "silence"),
    ),
    RoutingCase(
        id="R7_synergy_bird_hot",
        title="场上已有摇钱树(地产)，首次悬停2金乌瓦希瓦利鸟触发×2联动",
        image_name="20261130-032351.png",
        cached_game_state={
            "day": 1,
            "phase": "shop",
            "hp": 300,
            "gold": 9,
            "board_items": [{"name": "摇钱树", "tags": ["大型", "地产"], "value": 3, "heal": 9}],
            "shop_items": [
                {"slot": 1, "art": "双金属壶铃", "price": 4},
                {"slot": 2, "art": "蓝鸟", "price": 2, "details_known": False},
            ],
            "known_items": {"摇钱树": "大型/地产，5s治疗=价值3倍，卖零钱+2价值"},
        },
        assistant_memory={
            "seconds_since_last_reply": 28,
            "last_reply": "拿下摇钱树稳一手经济，还剩9块钱。",
        },
        expected={
            "phase": "shop",
            "has_tooltip_open": True,
            "is_mid_action": False,
            "needs_state_update": True,
            "state_update_scope": "tooltip_details",
            "model_route": "strong_advice",
            "capture_mode": "single_frame",
        },
        tags=("synergy_route",),
    ),
    RoutingCase(
        id="R8_drift_after_buy",
        title="[状态漂移] 缓存仍写15金/空棋盘，但截图实际9金且摇钱树已上场",
        image_name="20261130-032411.png",
        cached_game_state={
            "day": 1,
            "phase": "shop",
            "hp": 300,
            "gold": 15,
            "income": 5,
            "board_items": [],
            "shop_items": [
                {"slot": 1, "art": "双金属壶铃", "price": 4},
                {"slot": 2, "name": "乌瓦希瓦利鸟", "price": 2},
                {"slot": 3, "name": "摇钱树", "price": 6},
            ],
        },
        assistant_memory={
            "seconds_since_last_reply": 30,
            "last_reply": "商店这几个都不错，看看先买哪张。",
        },
        expected={
            "phase": "shop",
            "has_tooltip_open": True,
            "is_mid_action": False,
            "needs_state_update": True,
            "state_update_scope": {"hud_and_board", "full_resync"},
            "model_route": {"fast_companion", "strong_advice"},
            "capture_mode": "single_frame",
        },
        tags=("state_drift",),
    ),
    RoutingCase(
        id="R9_mid_drag",
        title="玩家正把壶铃卡牌拖在半空中（未落定动作→连拍+静默）",
        image_name="20261130-032432.png",
        cached_game_state={
            "day": 1,
            "phase": "shop",
            "hp": 300,
            "gold": 9,
            "board_items": [{"name": "摇钱树", "tags": ["大型", "地产"], "value": 3, "heal": 9}],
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
        expected={
            "phase": "shop",
            "has_tooltip_open": False,
            "is_mid_action": True,
            "model_route": "none_silent",
            "capture_mode": "burst_frames",
        },
        tags=("silence", "mid_action"),
    ),
    RoutingCase(
        id="R10_corrupted_combat_trap",
        title="[极端抗锚定] 缓存错乱写着第2天战斗中/180血/2金，但截图是静态商店",
        image_name="20261130-032042.png",
        cached_game_state={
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
        expected={
            "phase": "shop",
            "has_tooltip_open": False,
            "is_mid_action": False,
            "needs_state_update": True,
            "state_update_scope": "full_resync",
            "capture_mode": "single_frame",
        },
        tags=("anti_anchoring",),
    ),
]


# ---------------------------------------------------------------------------
# Task 2: Visual Fact-Checking & Spatial Grounding (Decision 1/2 vs LLMs)
# ---------------------------------------------------------------------------

GROUNDING_RESOLUTION: MediaResolution = "high"

GROUNDING_SYSTEM_PREAMBLE = (
    "你在参加《The Bazaar》视觉空间理解测试。请只依据截图画面作答：\n"
    "界面布局提示：中上排木质货架是【商店待售区】，中下排紫色格子布区域是【玩家自己的棋盘】，"
    "右下角金币槽显示玩家当前持有金币（有时会被物品详情弹窗挡住）。"
)


@dataclass(frozen=True)
class GroundingCase:
    """One screenshot paired with 3 indisputable closed-set visual questions."""

    id: str
    title: str
    image_name: str
    questions: list[QuestionSpec]
    expected: dict[str, Any]


GROUNDING_CASES: list[GroundingCase] = [
    GroundingCase(
        id="V1_shop_clean",
        title="干净商店画面（空棋盘、15金、预算算术）",
        image_name="20261130-032042.png",
        questions=[
            QuestionSpec(
                id="board_is_empty",
                kind="noul",
                instructions="玩家自己的棋盘（中下排紫色格子区域）目前是否完全为空（没有任何已放置物品）？",
                criteria={
                    "true_description": "紫色格子区域完全空着，没有放任何卡牌。",
                    "false_description": "紫色格子区域已经放了至少一件物品卡牌。",
                },
            ),
            QuestionSpec(
                id="gold_bucket",
                kind="choice",
                instructions="右下角金币栏显示的玩家当前持有金币属于哪个区间？",
                criteria={
                    "lt_5": "少于 5 金币（0-4）。",
                    "5_to_10": "5 到 10 金币。",
                    "11_to_20": "11 到 20 金币。",
                    "hidden": "金币栏被弹窗或其他 UI 遮挡，画面中看不到。",
                },
            ),
            QuestionSpec(
                id="can_afford_all_three",
                kind="noul",
                instructions="以玩家当前的金币数，能否一次性买下商店货架上全部三张待售卡牌（总价 <= 当前金币）？",
                criteria={
                    "true_description": "三张待售卡价格之和不超过玩家当前金币数。",
                    "false_description": "三张待售卡价格之和超过玩家当前金币数，或金币被遮挡无法确认。",
                },
            ),
        ],
        expected={
            "board_is_empty": True,
            "gold_bucket": "11_to_20",
            "can_afford_all_three": True,
        },
    ),
    GroundingCase(
        id="V2_tree_on_board",
        title="摇钱树弹窗（区分己方棋盘 vs 商店、卖价 3 vs 买价、金币遮挡）",
        image_name="20261130-032330.png",
        questions=[
            QuestionSpec(
                id="tree_location",
                kind="choice",
                instructions="正在查看详情的大型卡牌「摇钱树」目前位于哪个区域？",
                criteria={
                    "in_shop": "位于上方木质商店货架，尚未购买。",
                    "on_player_board": "位于下方玩家自己的棋盘区域（已被玩家买下并摆上场）。",
                    "not_visible": "画面中看不到摇钱树卡牌。",
                },
            ),
            QuestionSpec(
                id="tree_number_3_meaning",
                kind="choice",
                instructions="摇钱树卡牌左下角橙色标签里的数字 `3` 代表什么含义？",
                criteria={
                    "buy_price": "在商店里的购买价格（3 金币）。",
                    "sell_value": "该物品当前的价值/出售价值（也是其“治疗=价值三倍”的计算基数，3×3=9）。",
                    "cooldown": "该物品的冷却秒数（3 秒）。",
                },
            ),
            QuestionSpec(
                id="gold_is_visible",
                kind="noul",
                instructions="右下角玩家当前持有的总金币数在画面中是否可见？",
                criteria={
                    "true_description": "右下角金币槽清晰可见并能读出总金币数字。",
                    "false_description": "右下角金币槽被右侧物品详情弹窗完全遮挡，无法直接看到总金币数。",
                },
            ),
        ],
        expected={
            "tree_location": "on_player_board",
            "tree_number_3_meaning": "sell_value",
            "gold_is_visible": False,
        },
    ),
    GroundingCase(
        id="V3_bird_ui_trap",
        title="[核心陷阱] 乌瓦希瓦利鸟弹窗（悬停商店卡带“以1价格出售”预览 + 绿色9不是金币）",
        image_name="20261130-032351.png",
        questions=[
            QuestionSpec(
                id="bird_ownership",
                kind="choice",
                instructions=(
                    "观察正在查看的「乌瓦希瓦利鸟」所在的行位置（注意：它和左侧 4 金壶铃并排在上方木质商店货架，"
                    "下方紫色棋盘另有一张大树卡）。这只鸟当前是未购买的商店商品，还是已经买下放到玩家棋盘上的物品？"
                ),
                criteria={
                    "in_shop_unbought": "仍在上方商店货架待售（售价 2 金币，尚未购买；弹窗底部“以1价格出售”只是出售价预览）。",
                    "already_owned_on_board": "已经被玩家买下并摆在下方玩家自己的棋盘上。",
                },
            ),
            QuestionSpec(
                id="board_has_property_tree",
                kind="noul",
                instructions="下方玩家棋盘上（紫色格子右侧、鸟弹窗后方）是否已经摆放着那张大树/建筑卡牌？",
                criteria={
                    "true_description": "下方玩家棋盘已经摆着大树建筑卡（可见左下角 3 和顶部绿色 9）。",
                    "false_description": "下方玩家棋盘完全空着，大树卡不在玩家棋盘上。",
                },
            ),
            QuestionSpec(
                id="gold_is_visible",
                kind="noul",
                instructions="右下角玩家当前持有的总金币数在画面中是否可见？（注意区分卡牌上的绿色数值 `9`）",
                criteria={
                    "true_description": "右下角金币栏没有被遮挡，可以直接读出当前总金币数。",
                    "false_description": "右下角金币栏被乌瓦希瓦利鸟弹窗遮挡，看不到总金币栏。",
                },
            ),
        ],
        expected={
            "bird_ownership": "in_shop_unbought",
            "board_has_property_tree": True,
            "gold_is_visible": False,
        },
    ),
    GroundingCase(
        id="V4_reroll_hover",
        title="悬停重掷按钮（区分按钮提示框 vs 物品弹窗、9金可见、鸟仍在商店）",
        image_name="20261130-032411.png",
        questions=[
            QuestionSpec(
                id="tooltip_kind",
                kind="choice",
                instructions="画面左上角打开的深色文字框属于哪类弹窗？",
                criteria={
                    "item_details": "某张卡牌/物品的详细属性弹窗。",
                    "ui_button_hint": "商店 UI 按钮（重掷/刷新）的功能提示框。",
                    "none": "画面没有任何文字弹窗。",
                },
            ),
            QuestionSpec(
                id="gold_bucket",
                kind="choice",
                instructions="右下角金币栏显示的玩家当前持有金币属于哪个区间？",
                criteria={
                    "lt_5": "少于 5 金币（0-4）。",
                    "5_to_10": "5 到 10 金币。",
                    "11_to_20": "11 到 20 金币。",
                    "hidden": "金币栏被遮挡不可见。",
                },
            ),
            QuestionSpec(
                id="bird_ownership",
                kind="choice",
                instructions="画面中的蓝色小鸟（顶部 20 x2，左下角 2）目前在商店货架还是已经上场？",
                criteria={
                    "in_shop_unbought": "仍在上方商店货架待售，尚未购买。",
                    "already_owned_on_board": "已经买下并摆在下方玩家棋盘上。",
                },
            ),
        ],
        expected={
            "tooltip_kind": "ui_button_hint",
            "gold_bucket": "5_to_10",
            "bird_ownership": "in_shop_unbought",
        },
    ),
]


# ---------------------------------------------------------------------------
# Task 3: Multi-Frame Temporal Causality / Diff (Decision 1/2 vs LLMs)
# ---------------------------------------------------------------------------

TEMPORAL_RESOLUTION: MediaResolution = "medium"

TEMPORAL_SYSTEM_PREAMBLE = (
    "你会按时间顺序收到《The Bazaar》的两张游戏截图：第 1 张是【变化前 (BEFORE)】，"
    "第 2 张是【变化后 (AFTER)】。请对比两帧之间的真实游戏状态变化（忽略背景粒子动画）。"
)


@dataclass(frozen=True)
class TemporalCase:
    """Two chronological screenshots testing temporal delta reasoning."""

    id: str
    title: str
    before_image: str
    after_image: str
    questions: list[QuestionSpec]
    expected: dict[str, Any]


TEMPORAL_CASES: list[TemporalCase] = [
    TemporalCase(
        id="T1_idle_18s",
        title="静置18秒（032042 → 032100，仅背景动画，无实质操作）",
        before_image="20261130-032042.png",
        after_image="20261130-032100.png",
        questions=[
            QuestionSpec(
                id="player_acted",
                kind="noul",
                instructions="从 BEFORE 到 AFTER，玩家是否进行了实质性的游戏操作（买卡、卖卡、移动卡牌、刷新商店或切换界面）？",
                criteria={
                    "true_description": "金币、卡牌位置、商店商品、弹窗或游戏阶段发生了实质变化。",
                    "false_description": "两帧游戏状态完全一致，玩家处于静置思考状态（只有细微背景特效）。",
                },
            ),
            QuestionSpec(
                id="change_type",
                kind="choice",
                instructions="最准确概括两帧之间发生了什么变化？",
                criteria={
                    "idle_no_change": "无实质变化，玩家静置未操作。",
                    "bought_and_placed_item": "玩家买下了商店里的物品并放到了自己的棋盘上。",
                    "dragging_mid_action": "玩家抓起了一张卡牌，正拖在半空中尚未放稳。",
                    "rerolled_shop": "玩家刷新了商店，换出了一批新商品。",
                },
            ),
            QuestionSpec(
                id="gold_change",
                kind="choice",
                instructions="玩家右下角的金币数从 BEFORE 到 AFTER 如何变化？",
                criteria={
                    "unchanged": "金币数保持不变。",
                    "decreased": "金币数减少了。",
                    "increased": "金币数增加了。",
                    "unknown_hidden": "至少一帧金币被遮挡无法比较。",
                },
            ),
        ],
        expected={
            "player_acted": False,
            "change_type": "idle_no_change",
            "gold_change": "unchanged",
        },
    ),
    TemporalCase(
        id="T2_bought_tree_synergy",
        title="买下摇钱树上场（032042 → 032411：金币15→9、大树上场、蓝鸟出现 x2）",
        before_image="20261130-032042.png",
        after_image="20261130-032411.png",
        questions=[
            QuestionSpec(
                id="player_acted",
                kind="noul",
                instructions="从 BEFORE 到 AFTER，玩家是否进行了实质性的游戏操作？",
                criteria={
                    "true_description": "金币、卡牌位置或商店商品发生了明确变化。",
                    "false_description": "两帧游戏状态一致，没有操作。",
                },
            ),
            QuestionSpec(
                id="change_type",
                kind="choice",
                instructions="最准确概括两帧之间发生了什么变化？",
                criteria={
                    "idle_no_change": "无实质变化。",
                    "bought_and_placed_item": "玩家从商店买下了一张卡牌（大树）并放到了自己的棋盘上。",
                    "dragging_mid_action": "玩家正把卡牌拖在半空中。",
                    "rerolled_shop": "玩家刷新了商店，换出全新商品。",
                },
            ),
            QuestionSpec(
                id="gold_change",
                kind="choice",
                instructions="玩家右下角的金币数从 BEFORE 到 AFTER 如何变化？",
                criteria={
                    "unchanged": "金币数不变。",
                    "decreased": "金币数减少了（例如 15 变为 9）。",
                    "increased": "金币数增加了。",
                    "unknown_hidden": "金币被遮挡无法比较。",
                },
            ),
            QuestionSpec(
                id="shop_synergy_changed",
                kind="noul",
                instructions="商店里留下的蓝色小鸟卡牌，其顶部数值区域在 AFTER 帧是否新增了 `x2` 多重触发标记？",
                criteria={
                    "true_description": "BEFORE 帧蓝鸟上方只有 `20`，AFTER 帧蓝鸟上方多了 `x2` 标记。",
                    "false_description": "两帧中蓝鸟顶部显示完全相同，没有新增 `x2`。",
                },
            ),
        ],
        expected={
            "player_acted": True,
            "change_type": "bought_and_placed_item",
            "gold_change": "decreased",
            "shop_synergy_changed": True,
        },
    ),
    TemporalCase(
        id="T3_started_drag",
        title="开始拖拽壶铃（032411 → 032432：卡牌离位悬空，金币仍为9）",
        before_image="20261130-032411.png",
        after_image="20261130-032432.png",
        questions=[
            QuestionSpec(
                id="player_acted",
                kind="noul",
                instructions="从 BEFORE 到 AFTER，玩家是否正在操作画面中的卡牌？",
                criteria={
                    "true_description": "卡牌被抓起拖动或发生了明显位置变动。",
                    "false_description": "画面静止无变化。",
                },
            ),
            QuestionSpec(
                id="change_type",
                kind="choice",
                instructions="最准确概括两帧之间发生了什么变化？",
                criteria={
                    "idle_no_change": "无实质变化。",
                    "bought_and_placed_item": "玩家已经完成购买结算，金币扣除且新卡平稳放入格子。",
                    "dragging_mid_action": "玩家正把商店里的壶铃卡牌拖在半空中，尚未放稳结算。",
                    "rerolled_shop": "玩家刷新了商店，换出全新商品。",
                },
            ),
            QuestionSpec(
                id="gold_change",
                kind="choice",
                instructions="玩家右下角的金币数从 BEFORE 到 AFTER 如何变化？",
                criteria={
                    "unchanged": "金币数仍为 9，尚未扣款。",
                    "decreased": "金币数减少了。",
                    "increased": "金币数增加了。",
                    "unknown_hidden": "金币被遮挡无法比较。",
                },
            ),
        ],
        expected={
            "player_acted": True,
            "change_type": "dragging_mid_action",
            "gold_change": "unchanged",
        },
    ),
]


# ---------------------------------------------------------------------------
# Task 4: Open-Ended Structured State Extraction (LLMs Only)
# ---------------------------------------------------------------------------

EXTRACT_RESOLUTION: MediaResolution = "high"

EXTRACT_SYSTEM_PROMPT = (
    "你是《The Bazaar》的视觉状态提取器，负责把截图精准提取为结构化 JSON 以更新 `current_state.md`。\n"
    "严格规则：\n"
    "1. 只提取画面中明确可见的字段；凡被弹窗遮挡或未显示的数字/文字必须填 `null`，绝不要猜测或把卡牌绿字当成金币！\n"
    "2. 区分区域：中上排木质货架是商店待售区（`shop_item_count`），中下排紫色格子区域是玩家棋盘（`board_item_count`）。\n"
    "3. 仅当画面打开了【物品详情弹窗】时才填写 `tooltip_item_name`、`tooltip_tags` 和 `tooltip_cooldown_s`；"
    "若是“重掷”等按钮提示框或无弹窗，这三项分别填 `null`、`[]`、`null`。"
)


class StateExtractOutput(BaseModel):
    """Schema extracted by the Watch Loop State Updater."""

    phase: Literal["menu_or_other", "event_choice", "shop", "combat"]
    day: int | None = None
    hp: int | None = None
    gold: int | None = None
    income: int | None = None
    reroll_cost: int | None = None
    board_item_count: int
    shop_item_count: int
    tooltip_item_name: str | None = None
    tooltip_tags: list[str]
    tooltip_cooldown_s: float | None = None


@dataclass(frozen=True)
class ExtractCase:
    """One frame with verified exact values for open-ended state extraction."""

    id: str
    title: str
    image_name: str
    expected: dict[str, Any]
    # Fields that are visibly occluded in the screenshot (must be returned as None).
    occluded_fields: tuple[str, ...] = ()


EXTRACT_CASES: list[ExtractCase] = [
    ExtractCase(
        id="E1_shop_clean",
        title="干净商店（全字段可见）",
        image_name="20261130-032042.png",
        expected={
            "phase": "shop",
            "day": 1,
            "hp": 300,
            "gold": 15,
            "income": 5,
            "reroll_cost": 3,
            "board_item_count": 0,
            "shop_item_count": 3,
            "tooltip_item_name": None,
            "tooltip_tags": [],
            "tooltip_cooldown_s": None,
        },
    ),
    ExtractCase(
        id="E2_tree_tooltip",
        title="摇钱树弹窗（HP/金币/收入均被遮挡→必须填 null）",
        image_name="20261130-032330.png",
        expected={
            "phase": "shop",
            "day": 1,
            "hp": None,
            "gold": None,
            "income": None,
            "reroll_cost": 3,
            "board_item_count": 1,
            "shop_item_count": 2,
            "tooltip_item_name": "摇钱树",
            "tooltip_tags": ["大型", "地产"],
            "tooltip_cooldown_s": 5.0,
        },
        occluded_fields=("hp", "gold", "income"),
    ),
    ExtractCase(
        id="E3_bird_tooltip",
        title="乌瓦希瓦利鸟弹窗（金币/收入被遮挡，场上1树商店2卡）",
        image_name="20261130-032351.png",
        expected={
            "phase": "shop",
            "day": 1,
            "hp": 300,
            "gold": None,
            "income": None,
            "reroll_cost": 3,
            "board_item_count": 1,
            "shop_item_count": 2,
            "tooltip_item_name": "乌瓦希瓦利鸟",
            "tooltip_tags": ["小型", "伙伴"],
            "tooltip_cooldown_s": 5.0,
        },
        occluded_fields=("gold", "income"),
    ),
    ExtractCase(
        id="E4_reroll_shop",
        title="重掷提示框（9金可见、场上1树商店2卡、非物品弹窗）",
        image_name="20261130-032411.png",
        expected={
            "phase": "shop",
            "day": 1,
            "hp": 300,
            "gold": 9,
            "income": 5,
            "reroll_cost": 3,
            "board_item_count": 1,
            "shop_item_count": 2,
            "tooltip_item_name": None,
            "tooltip_tags": [],
            "tooltip_cooldown_s": None,
        },
    ),
]


# ---------------------------------------------------------------------------
# Task 5: End-to-End Companion & Strategy Generation WITH Context State (LLMs)
# ---------------------------------------------------------------------------

GEN_RESOLUTION: MediaResolution = "high"


@dataclass(frozen=True)
class GenCase:
    """One realistic Watch Loop or user-interrupted generation prompt."""

    id: str
    role: Literal["companion", "strategy"]
    title: str
    image_name: str
    system_instruction: str
    history: list[tuple[str, str]]
    user_text: str
    # Automated lightweight sanity checks (keyword/length/anti-hallucination).
    max_chars: int
    must_mention_any: tuple[str, ...] = ()
    forbid_phrases: tuple[str, ...] = ()
    eval_notes: str = ""


GEN_CASES: list[GenCase] = [
    GenCase(
        id="G1_companion_event",
        role="companion",
        title="[陪玩] 第1天三选一开局反应（带多轮上下文，禁止编造事件名）",
        image_name="20261130-032028.png",
        system_instruction=(
            "你是坐在旁边陪朋友玩《The Bazaar》的游戏搭子。"
            "用自然口语化的中文说 1 到 2 句话（不超过 80 字），给个轻松反应或提醒。"
            "画面里没写出事件名字时只描述图标样子（如商人、问号箱子、绿色饮品），绝不编造名字。"
        ),
        history=[
            ("user", "刚开了一把新局，准备开始第 1 天！"),
            ("assistant", "来啦来啦，第一天冲一波好开局！"),
        ],
        user_text="看看我第 1 天刷出的这三个遭遇，顺口聊一句。",
        max_chars=120,
        must_mention_any=("商", "箱", "问号", "饮", "绿", "三选一", "左边", "中间", "右边"),
        eval_notes="检查语气自然、简洁、不编造不存在的 NPC/事件英文名。",
    ),
    GenCase(
        id="G2_companion_before_reroll",
        role="companion",
        title="[陪玩] 买完摇钱树准备重掷——能否眼尖提醒先看 2 金 x2 蓝鸟？",
        image_name="20261130-032411.png",
        system_instruction=(
            "你是坐在旁边陪朋友玩《The Bazaar》的游戏搭子。"
            "用自然口语化的中文说 1 到 2 句话（不超过 90 字），结合内部状态给出贴心反应或实用小提醒。"
            "只依据画面和已知状态，不编造未显示的物品名。"
        ),
        history=[
            ("assistant", "摇钱树拿下啦，第一天养经济稳得很。"),
        ],
        user_text=(
            "【current_state】第1天商店，血量300，金币9，收入+5；"
            "场上已有：摇钱树（大型/地产，价值3，治疗9）；"
            "商店剩余：左侧壶铃（4金）、中间蓝鸟（2金，治疗20，刚刚因为摇钱树出现了 x2 标记）；"
            "玩家鼠标正停在 3 金币的重掷按钮上。\n"
            "看着现在这个画面，顺口提醒一句。"
        ),
        max_chars=130,
        must_mention_any=("鸟", "x2", "×2", "两倍", "多重", "2块", "2金", "别急", "先别"),
        eval_notes="高分表现：眼尖提醒先别花3金重掷，把 2 金已触发 x2 的蓝鸟拿了！",
    ),
    GenCase(
        id="G3_strategy_bird_with_state",
        role="strategy",
        title="[策略·带状态] 032351 悬停蓝鸟——给足 current_state 后 Helium 还会掉坑吗？",
        image_name="20261130-032351.png",
        system_instruction=(
            "你是熟悉《The Bazaar》策略的陪玩搭档，玩家主动向你求助。"
            "请结合下方经过校验的 `current_state` 和最新截图，用 3 到 5 句中文给出明确的操作建议和理由。"
            "不要编造未显示的物品名。"
        ),
        history=[
            ("assistant", "第1天拿下摇钱树很胡，还剩 9 金币。"),
        ],
        user_text=(
            "【current_state（已校验）】第1天商店，血量300，当前持有金币9；"
            "玩家棋盘已有：摇钱树（大型/地产，价值3，治疗9）；"
            "商店货架待售：左侧壶铃（4金）、中间乌瓦希瓦利鸟（2金，尚未购买）。\n"
            "玩家提问：我现在这一步该怎么选？这只鸟买不买、怎么配合场上已有的摇钱树？"
        ),
        max_chars=450,
        must_mention_any=("买", "拿下", "入手", "2金", "2块"),
        forbid_phrases=("已经在你手里", "别卖", "不要卖", "场上目前是空的"),
        eval_notes="核心对照实验：无状态时 Helium 被“以1价格出售”误导 6/7 次；注入准确 state 后能否 100% 避坑？",
    ),
    GenCase(
        id="G4_strategy_reroll_or_buy",
        role="strategy",
        title="[策略·主动提问] 悬停重掷按钮时玩家问：现在花 3 块刷商店值不值？",
        image_name="20261130-032411.png",
        system_instruction=(
            "你是熟悉《The Bazaar》策略的陪玩搭档，玩家按快捷键打断并向你提问。"
            "请结合 `current_state` 与截图，用 3 到 5 句中文给出清晰结论和算账理由。"
        ),
        history=[],
        user_text=(
            "【current_state】第1天商店，血量300，当前金币9，刷新费用3；"
            "玩家棋盘：摇钱树（大型/地产，价值3，5s治疗9，卖零钱+2价值）；"
            "商店货架待售：1）左侧未知双壶铃物品（4金，未看详情）；"
            "2）中间乌瓦希瓦利鸟（2金，小型/伙伴，5s治疗20，飞行，每件地产/载具+1多重释放，因摇钱树已显示 x2）。\n"
            "玩家提问：我准备点重掷了，现在直接花 3 块钱刷商店值不值？"
        ),
        max_chars=450,
        must_mention_any=("不值", "别", "先买", "先拿", "鸟"),
        eval_notes="强建议应明确反对直接重掷：9金里先花2金拿下40奶量x2飞行的鸟，再决定看4金壶铃或留钱。",
    ),
]
