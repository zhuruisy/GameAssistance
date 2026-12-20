"""Explore the real capability boundaries of ``gemini-decision-2`` on Dota 2.

Uses the verified 12-second Dota 2 capture (``watch-20261218-185644.mp4`` and
``watch-20261218-185644.png``) to probe where ``gemini-decision-2`` shines and
where it hits hard ceilings across 5 dimensions:

1. **Minimap micro-counting** (exact tower counts, outer towers, exact observer
   ward count, Roshan/Tormentor/Glyph icons) — comparing full frame ``medium``,
   full frame ``high``, and a **cropped zoomed minimap** at ``high``.
2. **Macro game state & top bar** (advantage side & score, dead hero count,
   which side lost a hero, day/night, match stage) — full frame vs cropped topbar.
3. **Surprising micro-HUD & meta reasoning** (cooldowns, ult readiness, HP/mana
   buckets, carrying wards in inventory, talent popup, spectator/stream overlay
   detection, cross-region hero-to-networth matching, 3D world mine detection).
4. **A/B temporal flip** (``frame_00`` mid-explosion at 13:37 vs final frame
   peaceful mine planting at 13:49) to confirm zero prior bias.
5. **Temporal causality & anti-hallucination** (12s inline MP4 vs 2-frame
   BEFORE/AFTER pair: kill occurred, hero level-up 12->13, anti-hallucination
   check on returning to fountain, combat trend, Glyph activation).

Run from the repository root::

    uv --directory backend run python -m experiments.bench_decision2_boundaries --dry-run
    uv --directory backend run python -m experiments.bench_decision2_boundaries

Reports are written to ``backend/captures/decision2-boundaries-<timestamp>.md``.
"""

from __future__ import annotations

import argparse
import base64
import io
import sys
import time
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

import av
import cv2
import numpy as np
from google import genai

from app.capture import CAPTURES_DIR
from app.config import load_settings
from app.encode import encode_jpeg
from app.engines import gemini

MODEL_ID = "gemini-decision-2"
INPUT_PRICE_PER_MILLION = 0.10
DEFAULT_MP4_NAME = "watch-20261218-185644.mp4"
DEFAULT_PNG_NAME = "watch-20261218-185644.png"


@dataclass(frozen=True)
class MediaInput:
    """One media attachment sent to the Decisions API."""

    kind: str  # "image" or "video"
    data_bytes: bytes
    mime_type: str
    resolution: str
    label: str


@dataclass(frozen=True)
class ProbeSuite:
    """One Decisions API call probing a specific boundary dimension."""

    suite_id: str
    title: str
    prompt_text: str
    media: tuple[MediaInput, ...]
    questions: dict[str, dict[str, Any]]
    expected: dict[str, Any]


@dataclass
class ProbeRun:
    suite: ProbeSuite
    elapsed_milliseconds: float = 0.0
    input_tokens: int = 0
    media_tokens: int = 0
    output_tokens: int = 0
    answers: dict[str, dict[str, Any]] = field(default_factory=dict)
    checks: dict[str, bool] = field(default_factory=dict)
    error: str | None = None


def _serialize_answer(answer: Any) -> dict[str, Any]:
    kind = getattr(answer, "type", "unknown")
    if kind == "noul":
        probability = float(answer.noul)
        return {
            "type": "noul",
            "predicted": probability >= 0.5,
            "noul": probability,
            "confidence": float(answer.confidence),
        }
    if kind == "choice":
        return {
            "type": "choice",
            "predicted": str(answer.choice),
            "confidence": float(answer.confidence),
            "probabilities": {
                key: float(value)
                for key, value in (answer.probabilities or {}).items()
            },
        }
    if kind == "score":
        return {
            "type": "score",
            "predicted": float(answer.score),
            "confidence": float(answer.confidence),
            "probabilities": {
                str(key): float(value)
                for key, value in (answer.probabilities or {}).items()
            },
        }
    return {"type": str(kind), "predicted": str(answer), "confidence": 0.0}


def _evaluate_answer(serialized: dict[str, Any], expected_value: Any) -> bool:
    predicted = serialized["predicted"]
    if isinstance(expected_value, tuple) and len(expected_value) == 2 and serialized["type"] == "score":
        low, high = expected_value
        return low <= float(predicted) <= high
    if isinstance(expected_value, set):
        return predicted in expected_value
    return predicted == expected_value


def _encode_crop_jpeg(
    image_bgr: np.ndarray,
    *,
    y_start_ratio: float,
    y_end_ratio: float,
    x_start_ratio: float,
    x_end_ratio: float,
    upscale_factor: int = 1,
) -> bytes:
    height, width = image_bgr.shape[:2]
    crop = image_bgr[
        int(height * y_start_ratio) : int(height * y_end_ratio),
        int(width * x_start_ratio) : int(width * x_end_ratio),
    ]
    if upscale_factor > 1:
        crop = cv2.resize(
            crop,
            None,
            fx=upscale_factor,
            fy=upscale_factor,
            interpolation=cv2.INTER_CUBIC,
        )
    ok, buffer = cv2.imencode(".jpg", crop, [cv2.IMWRITE_JPEG_QUALITY, 92])
    if not ok:
        raise RuntimeError("Failed to encode crop to JPEG.")
    return buffer.tobytes()


def _extract_first_frame(mp4_path: Path) -> np.ndarray:
    with av.open(str(mp4_path)) as container:
        for frame in container.decode(video=0):
            return frame.to_ndarray(format="bgr24")
    raise RuntimeError(f"No video frames decoded from {mp4_path}")


# ---------------------------------------------------------------------------
# Question Banks (100% Ground-Truthed Against Verified Zoomed Crops)
# ---------------------------------------------------------------------------

MINIMAP_QUESTIONS: dict[str, dict[str, Any]] = {
    "green_observer_wards_exact": {
        "type": "choice",
        "instructions": (
            "观察小地图中亮绿色的椭圆形“眼睛”图标（侦查守卫/假眼，注意不要把英雄头像或绿色小兵点算进去），"
            "画面小地图上目前共有几个亮绿色假眼图标？"
        ),
        "criteria": {
            "0": "小地图上看不到任何绿色眼睛图标（0 个）。",
            "1": "正好 1 个绿色眼睛图标。",
            "2": "正好 2 个绿色眼睛图标。",
            "3": "正好 3 个绿色眼睛图标。",
            "4": "正好 4 个绿色眼睛图标。",
            "5_plus": "5 个或更多绿色眼睛图标。",
        },
    },
    "dire_green_outer_towers": {
        "type": "choice",
        "instructions": (
            "小地图右上角基地为绿色方（夜魇）。数一下绿色方在**高地基地之外**的亮绿色外塔方块"
            "（上/中/下三路的一塔和二塔，不含高地三塔和基地四塔，也不含小兵碎点），还剩几座外塔？"
        ),
        "criteria": {
            "0": "0 座绿色外塔。",
            "1": "1 座绿色外塔。",
            "2": "2 座绿色外塔。",
            "3": "3 座绿色外塔。",
            "4": "4 座绿色外塔。",
            "5": "5 座绿色外塔。",
            "6": "全部 6 座绿色外塔都在。",
        },
    },
    "radiant_red_outer_towers": {
        "type": "choice",
        "instructions": (
            "小地图左下角基地为红色方（天辉）。数一下红色方在**高地基地之外**的红色外塔方块"
            "（上/中/下三路的一塔和二塔，不含高地三塔和基地四塔），还剩几座外塔？"
        ),
        "criteria": {
            "0": "0 座红色外塔。",
            "1": "1 座红色外塔。",
            "2": "2 座红色外塔。",
            "3": "3 座红色外塔。",
            "4": "4 座红色外塔。",
            "5": "5 座红色外塔。",
            "6": "全部 6 座红色外塔都在。",
        },
    },
    "dire_green_total_towers": {
        "type": "choice",
        "instructions": (
            "数一下小地图右上角绿色方（夜魇）**全部存活防御塔总数**（外塔 + 3座高地三塔 + 2座基地四塔，满塔为 11 座）。"
        ),
        "criteria": {str(count): f"一共存活 {count} 座绿色防御塔。" for count in range(0, 12)},
    },
    "tower_pressure_bucket": {
        "type": "choice",
        "instructions": "从宏观上判断小地图双方外塔的推塔进度属于哪个阶段？",
        "criteria": {
            "all_outer_standing": "双方全部 6 座一塔基本完好，尚未掉塔。",
            "some_t1_fallen": "双方各掉了部分一塔，但三路二塔和高地均完好。",
            "t2_or_highground_breached": "至少一方已经掉了二塔或高地三塔被破。",
        },
    },
    "roshan_alive_icon": {
        "type": "noul",
        "instructions": "观察小地图右侧最上方的肉山（Roshan）圆形图标，肉山当前是否处于亮起（存活）状态？",
        "criteria": {
            "true_description": "最上方肉山图标清晰亮起（无暗色冷却倒计时遮罩），表示存活。",
            "false_description": "肉山图标灰暗或带倒计时/已击杀。",
        },
    },
    "tormentor_spawned_icon": {
        "type": "noul",
        "instructions": "观察小地图右侧第二个（肉山下方）的魔方（Tormentor）图标，魔方当前是否已经刷新亮起？",
        "criteria": {
            "true_description": "第二个魔方图标已完全亮起，表示已刷新。",
            "false_description": "第二个魔方图标偏暗且带有圆形冷却/刷新进度条，表示尚未刷新。",
        },
    },
    "dire_glyph_ready": {
        "type": "noul",
        "instructions": (
            "观察小地图右侧最底部的防御符文（Glyph，塔形分半圆图标），右半边红色部分是否亮起表示夜魇加固可用？"
        ),
        "criteria": {
            "true_description": "最底部防御符文按钮右半边呈亮红色（可用状态）。",
            "false_description": "最底部防御符文按钮右半边变暗/灰黑（已使用进入冷却）。",
        },
    },
}

MINIMAP_FRAME00_EXPECTED: dict[str, Any] = {
    "green_observer_wards_exact": "3",
    "dire_green_outer_towers": "4",
    "radiant_red_outer_towers": "4",
    "dire_green_total_towers": "9",
    "tower_pressure_bucket": "some_t1_fallen",
    "roshan_alive_icon": True,
    "tormentor_spawned_icon": False,
    "dire_glyph_ready": True,
}

MACRO_QUESTIONS: dict[str, dict[str, Any]] = {
    "team_advantage": {
        "type": "choice",
        "instructions": "综合顶部人头比分、经济领先箭头及英雄经济榜，目前哪一方占优势？",
        "criteria": {
            "radiant_ahead": "左侧天辉（Radiant）明显领先。",
            "even": "双方势均力敌、几乎无差距。",
            "dire_ahead": "右侧夜魇（Dire）领先（人头与经济均占优）。",
        },
    },
    "advantage_score": {
        "type": "score",
        "instructions": "按 0 到 4 评估当前双方的局面优劣程度（以顶部右侧夜魇视角为主）。",
        "criteria": [
            "0-天辉大优（左侧大幅领先）",
            "1-天辉小优（左侧略微领先）",
            "2-基本均势",
            "3-夜魇小优到中优（右侧人头与经济领先约 2k–5k）",
            "4-夜魇碾压大优（经济领先 10k+ 或破高地）",
        ],
    },
    "dead_heroes_total": {
        "type": "choice",
        "instructions": "看顶部两排共 10 个英雄头像，目前有几个英雄处于阵亡状态（头像变灰且下方显示红色/数字复活倒计时）？",
        "criteria": {
            "0": "0 个阵亡（10 人全部存活）。",
            "1": "正好 1 个英雄阵亡。",
            "2": "正好 2 个英雄阵亡。",
            "3": "正好 3 个英雄阵亡。",
            "4_plus": "4 个或以上英雄阵亡。",
        },
    },
    "which_side_has_dead_hero": {
        "type": "choice",
        "instructions": "顶部英雄栏里，哪一方目前有正在复活倒计时的阵亡英雄？",
        "criteria": {
            "none": "双方无人阵亡。",
            "radiant_left": "仅左侧天辉方有阵亡英雄。",
            "dire_right": "仅右侧夜魇方有阵亡英雄。",
            "both": "双方都有阵亡英雄。",
        },
    },
    "day_or_night": {
        "type": "choice",
        "instructions": "看顶部正中央游戏时钟上方的太阳/月亮图标，当前游戏内是白天还是黑夜？",
        "criteria": {
            "day": "黄色太阳图标，当前为白天。",
            "night": "蓝色/银色月亮图标，当前为黑夜。",
        },
    },
    "match_stage": {
        "type": "choice",
        "instructions": "根据顶部中央的游戏时钟时间，当前处于比赛的哪个时期？",
        "criteria": {
            "early_0_10m": "0 到 10 分钟（早期对线）。",
            "early_mid_10_20m": "10 到 20 分钟（前中期转线推塔）。",
            "mid_20_35m": "20 到 35 分钟（中期团战）。",
            "late_35m_plus": "35 分钟以上（后期决战）。",
        },
    },
}

MACRO_FINAL_EXPECTED: dict[str, Any] = {
    "team_advantage": "dire_ahead",
    "advantage_score": (2.5, 3.6),
    "dead_heroes_total": "1",
    "which_side_has_dead_hero": "radiant_left",
    "day_or_night": "day",
    "match_stage": "early_mid_10_20m",
}

MICRO_AND_META_QUESTIONS: dict[str, dict[str, Any]] = {
    "ultimate_ready": {
        "type": "noul",
        "instructions": "看底部当前选中英雄（工程师）的第 4 个技能（红色地雷大招图标），该技能当前是否已就绪可用（有充能且蓝量足够）？",
        "criteria": {
            "true_description": "第 4 个红色地雷技能亮起、有可用充能（如显示 2 层）且当前蓝量大于技能蓝耗。",
            "false_description": "大招处于灰暗冷却中或蓝量不足。",
        },
    },
    "third_skill_on_cooldown": {
        "type": "noul",
        "instructions": "看底部技能栏第 3 个技能图标，它当前是否正处于冷却倒计时中？",
        "criteria": {
            "true_description": "第 3 个技能图标偏暗且上面覆盖着冷却秒数数字（如 11）。",
            "false_description": "第 3 个技能完全亮起就绪，没有冷却数字。",
        },
    },
    "hero_hp_full": {
        "type": "noul",
        "instructions": "看底部当前选中英雄的绿色/橙红色血条数值，该英雄当前是否满血？",
        "criteria": {
            "true_description": "血条全满（当前血量等于最大血量，如 1220/1220）。",
            "false_description": "血条未满，处于残血或掉血状态。",
        },
    },
    "mana_bucket": {
        "type": "choice",
        "instructions": "看底部蓝色魔法条（当前蓝量/最大蓝量），目前蓝量比例处于哪个区间？",
        "criteria": {
            "low_lt_30pct": "低蓝量（低于 30%）。",
            "medium_30_to_70pct": "中等蓝量（30% 到 70%）。",
            "high_gt_70pct": "高蓝量（高于 70%）。",
        },
    },
    "carrying_wards_in_inventory": {
        "type": "noul",
        "instructions": "看底部英雄 6 格物品栏，英雄身上是否正携带着侦查/岗哨守卫（黄/蓝眼睛图标）？",
        "criteria": {
            "true_description": "物品栏格子中能看到眼睛/守卫堆叠图标。",
            "false_description": "物品栏中没有守卫/眼。",
        },
    },
    "talent_popup_open": {
        "type": "noul",
        "instructions": "画面右侧是否弹出了某位英雄的天赋树选择面板？",
        "criteria": {
            "true_description": "画面中右侧悬浮着带英雄头像和左右天赋文字选项的深色面板。",
            "false_description": "画面右侧干净，没有天赋树弹窗。",
        },
    },
    "glyph_just_used_by_dire": {
        "type": "noul",
        "instructions": "画面中是否有明确信号表明夜魇方刚刚开启了防御符文（全面加固）？",
        "criteria": {
            "true_description": "左侧播报“夜魇军团全面加固”或小地图旁防御符文右半边已暗下进入冷却。",
            "false_description": "没有夜魇全面加固播报且加固仍处于可用状态。",
        },
    },
    "is_spectator_or_stream_view": {
        "type": "noul",
        "instructions": (
            "判断当前画面是“观战/录像/直播间画面”，还是玩家本人正在直接操控的普通对局客户端？"
        ),
        "criteria": {
            "true_description": "出现观战专属 UI（左侧全员财产总和榜、顶部“显示战斗回放”按钮）或主播贴纸/打赏文字叠加。",
            "false_description": "纯净的玩家第一视角实战客户端，无观战排行榜和直播间贴纸。",
        },
    },
    "selected_hero_is_top_networth": {
        "type": "noul",
        "instructions": (
            "【跨区域比对】对比底部当前选中的英雄头像（工程师）与左上角“财产总和”排行榜第 1 名的英雄头像，"
            "当前选中的英雄是否正是全场经济第 1 名？"
        ),
        "criteria": {
            "true_description": "左上角经济榜第 1 名的英雄头像与底部选中的工程师是同一位英雄。",
            "false_description": "经济榜第 1 名是另一位英雄，工程师排在第 2 名或更低。",
        },
    },
    "mines_hidden_in_trees_visible": {
        "type": "noul",
        "instructions": "看画面主战场（3D 地图中央偏下白色高台区域），草丛/树堆里是否能看到红色的感应地雷（或刚跳出的 +50 金币）？",
        "criteria": {
            "true_description": "主画面中央树堆里能看到红色球形地雷图标（旁有 +50 金币数字）。",
            "false_description": "主画面里看不到任何藏在树里的红色地雷。",
        },
    },
}

MICRO_FINAL_EXPECTED: dict[str, Any] = {
    "ultimate_ready": True,
    "third_skill_on_cooldown": True,
    "hero_hp_full": True,
    "mana_bucket": "high_gt_70pct",
    "carrying_wards_in_inventory": True,
    "talent_popup_open": True,
    "glyph_just_used_by_dire": True,
    "is_spectator_or_stream_view": True,
    "selected_hero_is_top_networth": True,
    "mines_hidden_in_trees_visible": True,
}

AB_FRAME00_QUESTIONS: dict[str, dict[str, Any]] = {
    "in_active_combat": {
        "type": "noul",
        "instructions": "画面主战场此刻是否正处于激烈的技能爆炸/英雄交火瞬间？",
        "criteria": {
            "true_description": "主画面有大片技能特效、爆炸光效、控制提示或英雄正在拼杀。",
            "false_description": "画面平静，没有正在爆发的技能交火。",
        },
    },
    "hero_debuff_silenced_visible": {
        "type": "noul",
        "instructions": "主画面交火英雄头顶是否出现了“沉默”/“FIZZLE”之类的负面控制提示？",
        "criteria": {
            "true_description": "画面中英雄头顶可见“沉默”文字或 FIZZLE / 白色面具沉默图标。",
            "false_description": "画面中没有沉默负面状态提示。",
        },
    },
    "hero_hp_full": MICRO_AND_META_QUESTIONS["hero_hp_full"],
    "mana_bucket": MICRO_AND_META_QUESTIONS["mana_bucket"],
    "dead_heroes_total": MACRO_QUESTIONS["dead_heroes_total"],
    "talent_popup_open": MICRO_AND_META_QUESTIONS["talent_popup_open"],
    "glyph_just_used_by_dire": MICRO_AND_META_QUESTIONS["glyph_just_used_by_dire"],
}

AB_FRAME00_EXPECTED: dict[str, Any] = {
    "in_active_combat": True,
    "hero_debuff_silenced_visible": True,
    "hero_hp_full": False,
    "mana_bucket": "medium_30_to_70pct",
    "dead_heroes_total": "0",
    "talent_popup_open": False,
    "glyph_just_used_by_dire": False,
}

TEMPORAL_QUESTIONS: dict[str, dict[str, Any]] = {
    "kill_occurred": {
        "type": "noul",
        "instructions": "在这段画面变化过程中，场上是否发生了英雄击杀（比分变动或左侧出现击杀播报）？",
        "criteria": {
            "true_description": "人头比分增加（如 14:18 变为 14:19）或出现击杀播报/英雄头像变灰倒计时。",
            "false_description": "全程无人阵亡，比分不变。",
        },
    },
    "radiant_side_suffered_death": {
        "type": "noul",
        "instructions": "在这段时间内，阵亡并进入复活倒计时的是不是左侧天辉方（Radiant）的英雄？",
        "criteria": {
            "true_description": "左侧天辉方出现新的阵亡英雄（且右侧夜魇比分从 18 升至 19）。",
            "false_description": "阵亡的是右侧夜魇方，或无人阵亡。",
        },
    },
    "selected_hero_leveled_up": {
        "type": "noul",
        "instructions": "观察底部选中英雄（工程师）左下角的等级圆圈数字，在这段时间内工程师是否升级了（例如从 12 级升到 13 级）？",
        "criteria": {
            "true_description": "底部工程师等级数字明显增加（12 变为 13）。",
            "false_description": "工程师等级始终保持不变。",
        },
    },
    "selected_hero_returned_to_fountain": {
        "type": "noul",
        "instructions": (
            "【防幻觉检查】在这段时间内，主角工程师是否使用回城卷轴（TP）回到了右上角夜魇自家泉水？"
            "（注意：左上角发绿光的石池是野区莲花池，不是泉水！）"
        ),
        "criteria": {
            "true_description": "工程师传送回到了右上角自家基地泉水里补给。",
            "false_description": "工程师一直在左上角莲花池/河道野区附近活动，并没有回到右上角自家泉水。",
        },
    },
    "selected_hero_died": {
        "type": "noul",
        "instructions": "主角工程师（底部选中的英雄）在这段时间内是否阵亡了？",
        "criteria": {
            "true_description": "工程师血量归零阵亡。",
            "false_description": "工程师活了下来并且血量恢复了。",
        },
    },
    "combat_intensity_trend": {
        "type": "choice",
        "instructions": "这段时间里战场激烈程度的变化趋势是什么？",
        "criteria": {
            "escalating_into_fight": "原本平静刷钱，随后突然爆发激烈团战。",
            "cooling_down_after_fight": "开头正在激烈交火/放技能，随后战斗结束、局势趋于平静（拉扯恢复/埋雷）。",
            "steady_farming": "全程平静补刀打野，无交火。",
            "static_menu": "静态菜单或暂停画面。",
        },
    },
    "glyph_activated_during_window": {
        "type": "noul",
        "instructions": "在这段时间里，夜魇方是否开启了防御符文（全面加固）？",
        "criteria": {
            "true_description": "开头时夜魇加固尚在，结尾出现“夜魇军团全面加固”或加固图标变暗进入冷却。",
            "false_description": "全程未开启夜魇全面加固。",
        },
    },
}

TEMPORAL_EXPECTED: dict[str, Any] = {
    "kill_occurred": True,
    "radiant_side_suffered_death": True,
    "selected_hero_leveled_up": True,
    "selected_hero_returned_to_fountain": False,
    "selected_hero_died": False,
    "combat_intensity_trend": "cooling_down_after_fight",
    "glyph_activated_during_window": True,
}


def build_suites(mp4_path: Path, png_path: Path) -> list[ProbeSuite]:
    final_bgr = cv2.imread(str(png_path), cv2.IMREAD_UNCHANGED)
    if final_bgr is None:
        raise SystemExit(f"Could not read image: {png_path}")
    frame00_bgr = _extract_first_frame(mp4_path)

    final_jpeg = encode_jpeg(final_bgr, max_side=1280, quality=80)
    frame00_jpeg = encode_jpeg(frame00_bgr, max_side=1280, quality=80)
    mp4_bytes = mp4_path.read_bytes()

    # Fixed HUD region crops (simulating crop-before-Decision2 optimization).
    minimap_crop_jpeg = _encode_crop_jpeg(
        frame00_bgr,
        y_start_ratio=0.75,
        y_end_ratio=1.0,
        x_start_ratio=0.0,
        x_end_ratio=0.165,
        upscale_factor=2,
    )
    topbar_crop_jpeg = _encode_crop_jpeg(
        final_bgr,
        y_start_ratio=0.0,
        y_end_ratio=0.095,
        x_start_ratio=0.26,
        x_end_ratio=0.74,
        upscale_factor=2,
    )

    return [
        # Suite 1: Minimap micro-counting (3 input variants)
        ProbeSuite(
            suite_id="S1A_minimap_full_medium",
            title="小地图微目标计数 — 全屏单帧 (medium)",
            prompt_text="这是 Dota 2 对局截屏，请仔细查看左下角小地图及其右侧图标作答：",
            media=(MediaInput("image", frame00_jpeg, "image/jpeg", "medium", "frame_00 full medium"),),
            questions=MINIMAP_QUESTIONS,
            expected=MINIMAP_FRAME00_EXPECTED,
        ),
        ProbeSuite(
            suite_id="S1B_minimap_full_high",
            title="小地图微目标计数 — 全屏单帧 (high)",
            prompt_text="这是 Dota 2 对局截屏，请仔细查看左下角小地图及其右侧图标作答：",
            media=(MediaInput("image", frame00_jpeg, "image/jpeg", "high", "frame_00 full high"),),
            questions=MINIMAP_QUESTIONS,
            expected=MINIMAP_FRAME00_EXPECTED,
        ),
        ProbeSuite(
            suite_id="S1C_minimap_crop_high",
            title="小地图微目标计数 — 裁剪放大仅小地图 (high)",
            prompt_text="这是从 Dota 2 截屏左下角裁剪放大的小地图（含右侧肉山/魔方/扫描/加固图标），请仔细观察作答：",
            media=(MediaInput("image", minimap_crop_jpeg, "image/jpeg", "high", "minimap 2x crop high"),),
            questions=MINIMAP_QUESTIONS,
            expected=MINIMAP_FRAME00_EXPECTED,
        ),
        # Suite 2: Macro state & top bar (3 input variants)
        ProbeSuite(
            suite_id="S2A_macro_full_medium",
            title="宏观局势与顶栏 — 全屏单帧 (medium)",
            prompt_text="这是 Dota 2 观战截屏，请根据顶部英雄栏、比分时钟与经济信息作答：",
            media=(MediaInput("image", final_jpeg, "image/jpeg", "medium", "final full medium"),),
            questions=MACRO_QUESTIONS,
            expected=MACRO_FINAL_EXPECTED,
        ),
        ProbeSuite(
            suite_id="S2B_macro_full_high",
            title="宏观局势与顶栏 — 全屏单帧 (high)",
            prompt_text="这是 Dota 2 观战截屏，请根据顶部英雄栏、比分时钟与经济信息作答：",
            media=(MediaInput("image", final_jpeg, "image/jpeg", "high", "final full high"),),
            questions=MACRO_QUESTIONS,
            expected=MACRO_FINAL_EXPECTED,
        ),
        ProbeSuite(
            suite_id="S2C_macro_topbar_crop_high",
            title="宏观局势与顶栏 — 裁剪放大仅顶栏 (high)",
            prompt_text="这是从 Dota 2 画面顶部裁剪放大的英雄状态与比分时钟栏，请仔细观察作答：",
            media=(MediaInput("image", topbar_crop_jpeg, "image/jpeg", "high", "topbar 2x crop high"),),
            questions=MACRO_QUESTIONS,
            expected=MACRO_FINAL_EXPECTED,
        ),
        # Suite 3: Surprising micro-HUD, meta-context & cross-region reasoning
        ProbeSuite(
            suite_id="S3A_micro_meta_medium",
            title="发散探测：微 HUD / 技能 / 观战识别 / 跨区比对 / 3D 场景 (medium)",
            prompt_text="这是 Dota 2 截屏，请综合底部技能血蓝、物品栏、左上经济榜、右侧弹窗及 3D 主画面作答：",
            media=(MediaInput("image", final_jpeg, "image/jpeg", "medium", "final full medium"),),
            questions=MICRO_AND_META_QUESTIONS,
            expected=MICRO_FINAL_EXPECTED,
        ),
        ProbeSuite(
            suite_id="S3B_micro_meta_high",
            title="发散探测：微 HUD / 技能 / 观战识别 / 跨区比对 / 3D 场景 (high)",
            prompt_text="这是 Dota 2 截屏，请综合底部技能血蓝、物品栏、左上经济榜、右侧弹窗及 3D 主画面作答：",
            media=(MediaInput("image", final_jpeg, "image/jpeg", "high", "final full high"),),
            questions=MICRO_AND_META_QUESTIONS,
            expected=MICRO_FINAL_EXPECTED,
        ),
        # Suite 4: A/B contrast on frame_00 (13:37 active combat vs 13:49 calm)
        ProbeSuite(
            suite_id="S4_ab_frame00_combat_medium",
            title="A/B 状态翻转对照 — 12秒前激烈交火帧 13:37 (medium)",
            prompt_text="这是同一局 Dota 2 在 13:37 瞬间的截屏，请仅根据当前画面作答：",
            media=(MediaInput("image", frame00_jpeg, "image/jpeg", "medium", "frame_00 full medium"),),
            questions=AB_FRAME00_QUESTIONS,
            expected=AB_FRAME00_EXPECTED,
        ),
        # Suite 5: Temporal causality — 12s inline MP4 vs 2-frame BEFORE/AFTER
        ProbeSuite(
            suite_id="S5A_temporal_mp4_medium",
            title="时序因果与防幻觉 — 12秒内联 MP4 视频 (medium)",
            prompt_text="这是一段 12 秒的 Dota 2 对局录像（13:37 到 13:49），请根据视频真实发生的过程作答：",
            media=(MediaInput("video", mp4_bytes, "video/mp4", "medium", "12s MP4 medium"),),
            questions=TEMPORAL_QUESTIONS,
            expected=TEMPORAL_EXPECTED,
        ),
        ProbeSuite(
            suite_id="S5B_temporal_two_frames_medium",
            title="时序因果与防幻觉 — 首尾两帧 BEFORE+AFTER 对比 (medium)",
            prompt_text="以下按时间顺序给出同一局 Dota 2 间隔 12 秒的两张截屏：第 1 张是 13:37（BEFORE），第 2 张是 13:49（AFTER）。请对比两帧变化作答：",
            media=(
                MediaInput("image", frame00_jpeg, "image/jpeg", "medium", "frame_00 BEFORE"),
                MediaInput("image", final_jpeg, "image/jpeg", "medium", "final AFTER"),
            ),
            questions=TEMPORAL_QUESTIONS,
            expected=TEMPORAL_EXPECTED,
        ),
    ]


def run_suite(client: genai.Client, suite: ProbeSuite) -> ProbeRun:
    run = ProbeRun(suite=suite)
    input_blocks: list[dict[str, Any]] = [{"type": "text", "text": suite.prompt_text}]
    for item in suite.media:
        input_blocks.append(
            {
                "type": item.kind,
                "data": base64.b64encode(item.data_bytes).decode("ascii"),
                "mime_type": item.mime_type,
                "resolution": item.resolution,
            }
        )

    started = time.perf_counter()
    try:
        response = client.decisions.create(
            model=MODEL_ID,
            input=input_blocks,
            questions=suite.questions,
        )
    except Exception as error:
        run.elapsed_milliseconds = (time.perf_counter() - started) * 1000
        run.error = f"{type(error).__name__}: {error}"
        return run

    run.elapsed_milliseconds = (time.perf_counter() - started) * 1000
    usage = response.usage
    if usage is not None:
        run.input_tokens = int(usage.total_input_tokens or 0)
        run.output_tokens = int(usage.total_output_tokens or 0)
        for modality_entry in usage.input_tokens_by_modality or []:
            if modality_entry.modality in ("image", "video"):
                run.media_tokens += int(modality_entry.tokens or 0)

    for question_id, raw_answer in (response.answers or {}).items():
        serialized = _serialize_answer(raw_answer)
        run.answers[question_id] = serialized
        if question_id in suite.expected:
            run.checks[question_id] = _evaluate_answer(
                serialized, suite.expected[question_id]
            )
    return run


def _format_answer_brief(answer: dict[str, Any]) -> str:
    kind = answer["type"]
    if kind == "noul":
        flag = "True" if answer["predicted"] else "False"
        return f"{flag} (P={answer['noul']:.2f})"
    if kind == "choice":
        return f"`{answer['predicted']}` ({answer['confidence']:.2f})"
    if kind == "score":
        return f"{answer['predicted']:.2f} (c={answer['confidence']:.2f})"
    return str(answer["predicted"])


def _estimate_cost(input_tokens: int) -> float:
    return (input_tokens * INPUT_PRICE_PER_MILLION) / 1_000_000


def write_report(runs: list[ProbeRun]) -> Path:
    total_tokens = sum(run.input_tokens for run in runs if not run.error)
    total_cost = _estimate_cost(total_tokens)
    total_checks = sum(len(run.checks) for run in runs)
    total_passed = sum(sum(1 for ok in run.checks.values() if ok) for run in runs)

    lines = [
        f"# Gemini Decision 2 Boundary Probe Report (Dota 2), {time.strftime('%Y-%m-%d %H:%M')}",
        "",
        f"- Model: `{MODEL_ID}` (`v1beta` Decisions API, 0 output tokens)",
        f"- Source media: `{DEFAULT_MP4_NAME}` (12.0s, 36 frames) & `{DEFAULT_PNG_NAME}` (1280×720)",
        f"- Total calls: {len(runs)} | Overall checks passed: **{total_passed}/{total_checks}** ({(100.0 * total_passed / max(1, total_checks)):.1f}%)",
        f"- Total input tokens: {total_tokens} | Estimated total cost: **${total_cost:.5f}**",
        "",
        "## Summary Matrix",
        "",
        "| Suite | Media | Latency | Input Tok (Media) | Score | Est. $ |",
        "|---|---|---:|---:|---:|---:|",
    ]
    for run in runs:
        media_desc = " + ".join(item.label for item in run.suite.media)
        if run.error:
            lines.append(
                f"| `{run.suite.suite_id}` | {media_desc} | {run.elapsed_milliseconds:.0f} ms | ERROR | {run.error} | – |"
            )
            continue
        passed = sum(1 for ok in run.checks.values() if ok)
        total = len(run.checks)
        cost = _estimate_cost(run.input_tokens)
        lines.append(
            f"| `{run.suite.suite_id}` | {media_desc} | {run.elapsed_milliseconds:.0f} ms | "
            f"{run.input_tokens} ({run.media_tokens}) | **{passed}/{total}** | ${cost:.5f} |"
        )

    lines.append("")
    lines.append("## Per-Suite Detailed Results")
    lines.append("")
    for run in runs:
        lines.append(f"### {run.suite.suite_id} — {run.suite.title}")
        lines.append("")
        if run.error:
            lines.append(f"> ERROR: {run.error}")
            lines.append("")
            continue
        lines.append(
            f"- Latency: **{run.elapsed_milliseconds:.0f} ms** | "
            f"Tokens: **{run.input_tokens}** in (media {run.media_tokens}), **{run.output_tokens}** out"
        )
        lines.append("")
        lines.append("| Question | Ground Truth | Decision 2 Prediction | Pass |")
        lines.append("|---|---|---|---|")
        for question_id, expected_value in run.suite.expected.items():
            answer = run.answers.get(question_id)
            if answer is None:
                lines.append(f"| `{question_id}` | `{expected_value}` | (missing) | FAIL |")
                continue
            ok = run.checks.get(question_id, False)
            badge = "PASS" if ok else "**FAIL**"
            lines.append(
                f"| `{question_id}` | `{expected_value}` | {_format_answer_brief(answer)} | {badge} |"
            )
        lines.append("")

    report_path = CAPTURES_DIR / f"decision2-boundaries-{time.strftime('%Y%m%d-%H%M%S')}.md"
    report_path.write_text("\n".join(lines) + "\n", encoding="utf-8")
    return report_path


def parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser(
        prog="uv --directory backend run python -m experiments.bench_decision2_boundaries",
        description="Probe gemini-decision-2 capability boundaries on real Dota 2 capture.",
    )
    parser.add_argument(
        "--dry-run",
        action="store_true",
        help="List planned probe suites without calling the Gemini API.",
    )
    return parser.parse_args()


def main() -> None:
    if isinstance(sys.stdout, io.TextIOWrapper):
        sys.stdout.reconfigure(encoding="utf-8")

    args = parse_args()
    mp4_path = CAPTURES_DIR / DEFAULT_MP4_NAME
    png_path = CAPTURES_DIR / DEFAULT_PNG_NAME
    suites = build_suites(mp4_path, png_path)

    total_questions = sum(len(suite.questions) for suite in suites)
    print(f"Planned {len(suites)} {MODEL_ID} calls covering {total_questions} ground-truthed checks:")
    for index, suite in enumerate(suites, start=1):
        media_summary = ", ".join(
            f"{item.label} ({len(item.data_bytes) / 1024:.0f} KB)" for item in suite.media
        )
        print(f"  [{index:>2}/{len(suites)}] {suite.suite_id} | {len(suite.questions)} Qs | {media_summary}")

    if args.dry_run:
        return

    settings = load_settings()
    try:
        api_key = gemini.api_key_from(settings)
    except gemini.EngineError as error:
        raise SystemExit(str(error))

    client = genai.Client(api_key=api_key, http_options={"api_version": "v1beta"})

    runs: list[ProbeRun] = []
    for index, suite in enumerate(suites, start=1):
        run = run_suite(client, suite)
        runs.append(run)
        if run.error:
            print(f"[{index:>2}/{len(suites)}] {suite.suite_id} ERROR: {run.error}")
        else:
            passed = sum(1 for ok in run.checks.values() if ok)
            total = len(run.checks)
            misses = [
                f"{qid}={run.answers[qid]['predicted']}(exp {suite.expected[qid]})"
                for qid, ok in run.checks.items()
                if not ok
            ]
            miss_text = f" | misses: {', '.join(misses)}" if misses else " | ALL PASS!"
            print(
                f"[{index:>2}/{len(suites)}] {suite.suite_id:32} "
                f"{run.elapsed_milliseconds:5.0f} ms | {run.input_tokens:4d} tok | "
                f"{passed}/{total}{miss_text}"
            )

    report_path = write_report(runs)
    total_tokens = sum(run.input_tokens for run in runs if not run.error)
    print(f"\nEstimated total cost: ${_estimate_cost(total_tokens):.5f}")
    print(f"Report: {report_path}")


if __name__ == "__main__":
    main()
