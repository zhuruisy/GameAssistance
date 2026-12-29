"""Pydantic v2 argument schemas for the Outer Agent LangChain tools."""

from __future__ import annotations

from typing import Literal

from pydantic import BaseModel, Field

_MIN_CLIP_DURATION_SECONDS = 2.0
_MAX_CLIP_DURATION_SECONDS = 15.0


class WebSearchGameInfoInput(BaseModel):
    query: str = Field(
        description="要实时联网检索的游戏问题，例如版本补丁、英雄技能、装备改动或通关机制。"
    )


class BuildOrUpdateGameWikiInput(BaseModel):
    game_name: str = Field(description="游戏名称，例如 Dota 2、The Bazaar 或 Counter-Strike 2。")
    focus_topic: str = Field(
        default="",
        description="可选的重点关注方向，例如特定英雄、赛季机制或界面 HUD 解读。",
    )


class ReadGameKnowledgeInput(BaseModel):
    game_name: str = Field(
        default="",
        description="要读取本地档案的游戏名称或 slug；留空则读取当前正在观战的游戏并列出本地已有档案。",
    )


class GetWatchStatusAndStateInput(BaseModel):
    include_recent_session_log: bool = Field(
        default=True,
        description="是否同时附带最近一局的会话日志摘要，用于赛后复盘。",
    )


class InspectLiveGameMediaInput(BaseModel):
    mode: Literal["single_frame", "recent_mp4"] = Field(
        default="single_frame",
        description="single_frame 看当前高清单帧细节；recent_mp4 回看最近几秒动作与团战因果。",
    )
    duration_seconds: float = Field(
        default=8.0,
        ge=_MIN_CLIP_DURATION_SECONDS,
        le=_MAX_CLIP_DURATION_SECONDS,
        description="当 mode 为 recent_mp4 时回看的视频秒数（2.0 到 15.0 秒）。",
    )
    question: str = Field(
        default="",
        description="希望重点观察或分析的具体问题，例如刚才谁先手开了团、我装备栏里有什么。",
    )


class EmptyToolInput(BaseModel):
    """Schema for zero-argument tools."""


class PresentOverlayItemInput(BaseModel):
    name: str = Field(description="装备、卡牌或目标名称（如 Black King Bar / 黑皇杖）。")
    subtitle: str = Field(default="", description="可选短副标题（如价格或类型）。")
    status: Literal["owned", "buy_now", "next", "situational"] = Field(
        default="buy_now",
        description="状态标记：buy_now（立刻买）/ next（下件）/ owned（已有）/ situational（可选）。",
    )
    category: Literal[
        "weapon",
        "armor",
        "magic",
        "consumable",
        "utility",
        "economy",
        "reroll",
        "defense",
        "quest",
    ] = Field(default="utility", description="图标兜底语义类别。")
    reason_tag: str = Field(default="", description="极短理由标签（例如 反控保命）。")
    crop_box_2d: list[int] | None = Field(
        default=None,
        description="可选画面裁剪框 [ymin, xmin, ymax, xmax]（0 到 1000 整数）。",
    )


class PresentOverlayAffixRowInput(BaseModel):
    action: Literal["keep", "reroll", "upgrade"] = Field(
        description="词条处理建议：keep（保留）/ reroll（重铸）/ upgrade（强化）。"
    )
    current_text: str = Field(description="当前词条文本。")
    target_text: str = Field(default="", description="建议替换或升级到的目标词条。")
    note: str = Field(default="", description="可选短备注。")


class PresentOverlayBulletInput(BaseModel):
    text: str = Field(description="极短行动要点（最多 72 字）。")
    tone: Literal["recommend", "warning", "info"] = Field(
        default="info",
        description="视觉语气：recommend / warning / info。",
    )


class PresentOverlayAnnotationInput(BaseModel):
    annotation_id: str = Field(default="mark-1", description="唯一标注 ID。")
    box_2d: list[int] = Field(description="画面位置框 [ymin, xmin, ymax, xmax]（0..1000 整数）。")
    label: str = Field(description="短箭头标签（最多 24 字）。")
    style: Literal["pulse_ring", "pointer_arrow", "avoid_cross"] = Field(
        default="pointer_arrow",
        description="标注样式：pulse_ring / pointer_arrow / avoid_cross。",
    )
    tone: Literal["recommend", "warning", "info"] = Field(
        default="recommend",
        description="颜色语气：recommend / warning / info。",
    )
    step_number: int | None = Field(default=None, ge=1, le=9, description="可选步骤序号 1..9。")


class PresentOverlayPathInput(BaseModel):
    path_id: str = Field(default="path-1", description="唯一路线 ID。")
    points: list[list[int]] = Field(
        default_factory=list,
        description="可选 2..10 个 [y, x]（0..1000 整数）坐标点；当提供 region_hint / waypoint_targets 时可留空或给粗略点，由后端裁剪放大该区域后精确定位。",
    )
    region_hint: str = Field(
        default="",
        description="可选路线所在的局部画面区域（例如 '左下角小地图' / '右上角雷达图'），填入后后端会先把该区域放大至高清图再精标航点，精度提升 5~7 倍。",
    )
    waypoint_targets: list[str] = Field(
        default_factory=list,
        description="可选按行进顺序排列的 2..8 个语义航点目标（例如 ['天辉中路一塔', '夜魇中路一塔', '左侧肉山坑']），由后端在局部放大图中精准落点。",
    )
    interpolation: Literal["straight", "curve"] = Field(
        default="curve",
        description="连线方式：curve（平滑贝塞尔曲线）或 straight（折线/直线）。",
    )
    line_style: Literal["solid", "dashed", "animated_flow"] = Field(
        default="animated_flow",
        description="线型：animated_flow（流动箭头虚线）/ dashed / solid。",
    )
    tone: Literal["recommend", "warning", "info"] = Field(
        default="recommend",
        description="颜色语气：recommend / warning / info。",
    )
    label: str = Field(default="", description="路线终点短标签（最多 32 字，例如 推荐刷野路线）。")
    show_waypoints: bool = Field(
        default=True,
        description="是否在每个途经点显示数字序号圆点。",
    )


class PresentOverlayTranslatedLineInput(BaseModel):
    speaker: str = Field(default="", description="可选说话人或角色名。")
    text: str = Field(description="翻译后的简洁文本。")
    tone: Literal["neutral", "ally", "enemy", "highlight"] = Field(
        default="neutral",
        description="说话人语气：neutral / ally / enemy / highlight。",
    )


class PresentOverlayTextOverlayInput(BaseModel):
    overlay_id: str = Field(default="text-1", description="唯一译文叠加层 ID。")
    box_2d: list[int] = Field(description="原外语文字/聊天框区域 [ymin, xmin, ymax, xmax]（0..1000）。")
    placement: Literal["cover", "beside"] = Field(
        default="beside",
        description="cover 直接半透明遮盖替换原文字；beside 在对话框旁边生成译文气泡。",
    )
    title: str = Field(default="", description="可选标题（如 聊天译文）。")
    lines: list[PresentOverlayTranslatedLineInput] = Field(
        description="1..6 行翻译文字。"
    )


class PresentOverlayZoneInput(BaseModel):
    zone_id: str = Field(default="zone-1", description="唯一区域 ID。")
    box_2d: list[int] = Field(description="区域包围框 [ymin, xmin, ymax, xmax]（0..1000）。")
    shape: Literal["rect", "ellipse"] = Field(
        default="ellipse",
        description="区域形状：ellipse（椭圆）/ rect（圆角矩形）。",
    )
    tone: Literal["recommend", "warning", "info"] = Field(
        default="warning",
        description="区域语气：warning（危险/无视野）/ recommend（安全发育）/ info。",
    )
    label: str = Field(description="短区域标签（如 无视野慎入 / 安全发育区）。")


class PresentOverlayComboStepInput(BaseModel):
    key_label: str = Field(description="按键标签（如 Blink / Q / W / R / BKB）。")
    action_label: str = Field(description="技能或装备短名称。")
    timing_note: str = Field(default="", description="可选衔接提示（如 瞬接 / 0.5s后）。")
    category: Literal[
        "weapon",
        "armor",
        "magic",
        "consumable",
        "utility",
        "economy",
        "reroll",
        "defense",
        "quest",
    ] = Field(default="magic", description="图标兜底语义类别。")


class PresentOverlayThreatTargetInput(BaseModel):
    target_name: str = Field(description="敌方英雄或威胁单位名称。")
    priority: Literal["kill_first", "interrupt", "kite_avoid"] = Field(
        default="kill_first",
        description="优先级：kill_first（先秒）/ interrupt（留断）/ kite_avoid（拉扯避开）。",
    )
    action_hint: str = Field(description="一句话应对动作。")
    danger_tags: list[str] = Field(default_factory=list, description="最多 3 个危险技能/装备标签。")


class PresentOverlayRecipeComponentInput(BaseModel):
    name: str = Field(description="配件或前置卡牌名称。")
    cost_label: str = Field(default="", description="可选价格或条件标签（如 1600g）。")
    owned: bool = Field(default=False, description="玩家是否已经拥有该配件。")
    category: Literal[
        "weapon",
        "armor",
        "magic",
        "consumable",
        "utility",
        "economy",
        "reroll",
        "defense",
        "quest",
    ] = Field(default="utility", description="图标兜底语义类别。")


class PresentOverlayTimerInput(BaseModel):
    timer_id: str = Field(default="timer-1", description="唯一倒计时 ID。")
    label: str = Field(description="倒计时名称（如 肉山刷新 / 敌方潮汐大招）。")
    duration_seconds: int = Field(ge=3, le=1200, description="剩余秒数（3..1200）。")
    tone: Literal["recommend", "warning", "info"] = Field(
        default="warning",
        description="颜色语气：warning / recommend / info。",
    )


class PresentSmartOverlayInput(BaseModel):
    card_type: Literal[
        "item_recommendation",
        "affix_diff",
        "tactical_quick",
        "win_condition",
        "combo_sequence",
        "threat_target",
        "crafting_recipe",
        "countdown_timers",
    ] | None = Field(
        default="item_recommendation",
        description="卡片类型（8 选 1）；仅做画线/翻译/框选时可填 null。",
    )
    title: str = Field(default="", description="卡片标题、装备名或目标大件名。")
    verdict_badge: str = Field(default="", description="affix_diff 或 combo_sequence 使用的短结论徽章。")
    why_tags: list[str] = Field(default_factory=list, description="可选短理由标签（item_recommendation）。")
    source_label: str = Field(default="", description="来源标签（如 Dota 2 Catalog / 实时画面）。")
    items: list[PresentOverlayItemInput] = Field(
        default_factory=list,
        description="item_recommendation 卡片的 1..4 件装备/卡牌。",
    )
    affix_rows: list[PresentOverlayAffixRowInput] = Field(
        default_factory=list,
        description="affix_diff 卡片的 1..6 行词条对比。",
    )
    bullets: list[PresentOverlayBulletInput] = Field(
        default_factory=list,
        description="tactical_quick 卡片的 1..4 条短行动建议。",
    )
    win_verdict: Literal["fight", "poke", "farm_avoid", "retreat", "smoke_gank"] = Field(
        default="fight",
        description="win_condition 卡片的团战结论印章。",
    )
    advantage_score: int = Field(
        default=0,
        ge=-100,
        le=100,
        description="win_condition 卡片的局势优势分（-100 劣势 ~ +100 优势）。",
    )
    ally_edge_tags: list[str] = Field(
        default_factory=list,
        description="win_condition 卡片的己方优势点（最多 3 个）。",
    )
    enemy_risk_tags: list[str] = Field(
        default_factory=list,
        description="win_condition 卡片的敌方威胁点（最多 3 个）。",
    )
    combo_steps: list[PresentOverlayComboStepInput] = Field(
        default_factory=list,
        description="combo_sequence 卡片的 2..6 步连招顺序。",
    )
    combo_tip: str = Field(default="", description="combo_sequence 卡片的一句关键衔接提示。")
    threat_targets: list[PresentOverlayThreatTargetInput] = Field(
        default_factory=list,
        description="threat_target 卡片的 1..4 个威胁目标。",
    )
    recipe_components: list[PresentOverlayRecipeComponentInput] = Field(
        default_factory=list,
        description="crafting_recipe 卡片的 1..5 个配件清单。",
    )
    target_category: Literal[
        "weapon",
        "armor",
        "magic",
        "consumable",
        "utility",
        "economy",
        "reroll",
        "defense",
        "quest",
    ] = Field(default="defense", description="crafting_recipe 目标大件语义类别。")
    total_cost_label: str = Field(default="", description="crafting_recipe 总价文本（如 4050g）。")
    deficit_label: str = Field(default="", description="crafting_recipe 还差金币/条件（如 差 820g）。")
    progress_percent: int | None = Field(
        default=None,
        ge=0,
        le=100,
        description="crafting_recipe 合成进度百分比（0..100）。",
    )
    timers: list[PresentOverlayTimerInput] = Field(
        default_factory=list,
        description="countdown_timers 卡片的 1..4 条实时倒计时。",
    )
    annotations: list[PresentOverlayAnnotationInput] = Field(
        default_factory=list,
        description="仅在已确切知道大区域坐标时直接提供 [0..1000] 标注框；定位英雄头像/装备图标/小按钮请优先使用 auto_locate_targets。",
    )
    paths: list[PresentOverlayPathInput] = Field(
        default_factory=list,
        description="小地图打钱/绕后路线或卡牌联动曲线（最多 4 条）。",
    )
    text_overlays: list[PresentOverlayTextOverlayInput] = Field(
        default_factory=list,
        description="聊天/界面外语翻译遮盖（cover）或旁注气泡（beside）（最多 4 个）。",
    )
    zones: list[PresentOverlayZoneInput] = Field(
        default_factory=list,
        description="危险无视野区或安全发育区半透明标记（最多 4 个）。",
    )
    auto_locate_targets: list[str] = Field(
        default_factory=list,
        description="【定位首选】填入要在屏幕中查找/高亮的英雄、装备图标、卡牌或按钮名称（如 ['幻影长矛手 (Phantom Lancer)']），后端会自动执行 1920px 二阶段局部裁剪放大精定位。",
    )
    spoken_summary: str = Field(
        default="",
        description="可选的一句话口语摘要。",
    )


class GuidedOverlayStepInput(BaseModel):
    instruction: str = Field(
        min_length=1,
        max_length=96,
        description="该步要告诉玩家的简短动作指引（例如 '点击左上角齿轮打开设置'）。",
    )
    advance_when: str = Field(
        min_length=1,
        max_length=160,
        description="供后端决策模型判断进入下一步的清晰视觉条件（例如 '设置弹窗已打开且顶部可见热键标签'）。",
    )
    auto_locate_targets: list[str] = Field(
        default_factory=list,
        description="该步页面中要自动高亮的按钮/标签/图标名称（最多 3 个）。后续步骤无需预先知道坐标。",
    )
    annotations: list[PresentOverlayAnnotationInput] = Field(
        default_factory=list,
        description="可选的已知大区域 [0..1000] 标注框（最多 4 个）；小图标/按钮优先用 auto_locate_targets。",
    )
    tone: Literal["recommend", "warning", "info"] = Field(
        default="recommend",
        description="高亮箭头色调：recommend / warning / info。",
    )


class PresentGuidedOverlayPlaybookInput(BaseModel):
    title: str = Field(
        min_length=1,
        max_length=56,
        description="分步引导总标题（例如 '开启快捷施法'）。",
    )
    steps: list[GuidedOverlayStepInput] = Field(
        min_length=2,
        max_length=6,
        description="按操作顺序排列的 2..6 个跨页面引导步骤。",
    )
    abort_when: str = Field(
        default="",
        description="可选的中止条件（例如 '玩家关闭所有菜单返回对局战斗'）。",
    )
    spoken_summary: str = Field(
        default="",
        description="可选的一句话开场口语摘要。",
    )


class ControlWatchSessionInput(BaseModel):
    action: Literal["start", "stop", "pause", "resume", "mute", "unmute"] = Field(
        description="要执行的观战控制动作：start / stop / pause / resume / mute / unmute。"
    )
    window_name: str = Field(
        default="",
        description="仅在 action='start' 时必填，必须是玩家明确提供的游戏窗口标题关键字。",
    )
    game_name: str = Field(
        default="",
        description="可选游戏名称，用于匹配 games/<slug>/ 档案；留空则沿用 window_name。",
    )
    pacing: Literal["auto", "fast", "balanced", "strategy"] = Field(
        default="auto",
        description="游戏节奏档位：auto（自动推断）、fast、balanced 或 strategy。",
    )
