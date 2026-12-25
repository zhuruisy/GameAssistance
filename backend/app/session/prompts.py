"""Cross-game decision questions, response parsing, and prompt request builders.

Pure, stateless helpers (zero network or ``asyncio`` I/O) used by
``WatchSession`` to build inputs for the decision model, reply generator, and
visual state updater, and to normalize Decisions API outputs safely.
"""

from __future__ import annotations

import math
from collections.abc import Mapping, Sequence
from typing import Any

from app.config import AppLanguage
from app.engines.base import EngineRequest, Tier, Turn
from app.session.types import DecisionOutcome, ModelRoute
from app.state import GameProfile, MatchState

_MAX_DECISION_WIKI_CHARS = 1500
# Hard token ceilings:
# - "fast" runs on 0-thinking models and stays tightly capped at 120 tokens.
# - "utility" defaults to gemini-4-helium (minimal); Gemini counts hidden
#   thinking tokens together with visible output tokens under max_output_tokens.
#   Live 89-min Dota 2 telemetry showed 1024 still hit FinishReason.MAX_TOKENS on
#   dense teamfight HUDs (18 empty replies + 5 truncated notes), so 4096 gives
#   generous headroom for hidden thinking while still capping runaway outputs.
# - "medium" / "strong" stay uncapped so low-thinking reasoning never truncates.
FAST_REPLY_MAX_OUTPUT_TOKENS = 120
STATE_UPDATE_MAX_OUTPUT_TOKENS = 4096

# Five cross-game closed-set questions evaluated in one forward pass by
# gemini-decision-2 (0 output tokens), with 4 mutually exclusive output routes.
UNIVERSAL_DECISION_QUESTIONS: dict[str, dict[str, Any]] = {
    "gameplay_active": {
        "type": "noul",
        "instructions": (
            "仅根据最新截图画面（忽略可能过期的缓存状态），判断玩家当前是否处于有效游戏画面中，"
            "且画面没有被系统菜单或其他软件遮挡。"
        ),
        "criteria": {
            "true_description": (
                "画面清晰显示正在进行的游戏对局、商店、选牌、训练场、战斗或局内决策界面，"
                "且核心视野未被桌面窗口遮挡。"
            ),
            "false_description": (
                "主大厅/主菜单、加载界面、暂停设置遮罩、切屏到桌面/浏览器，"
                "或弹出了 Windows 开始菜单/其他软件窗口挡住游戏画面。"
            ),
        },
    },
    "notable_event": {
        "type": "noul",
        "instructions": (
            "结合缓存状态、近期发言记录和最新截图，判断画面相比之前是否出现了值得注意的新变化或新进展。"
        ),
        "criteria": {
            "true_description": (
                "进入了新阶段、打开了尚未看过的新物品/技能详情弹窗、发生了明显交火/击杀/买活/购买大件/结算，"
                "或关键资源与场面出现实质变化。"
            ),
            "false_description": (
                "画面基本静止、只有背景粒子/待机动画、只是常规操作/秒表推进/小幅数值波动、"
                "处于非对局菜单，或当前场面与近期发言记录里刚刚聊过/提醒过的同一主题（如经济资源管理、站位风险、"
                "技能/冷却等待、同一件装备/卡牌或打法方向）相比没有实质新进展。"
            ),
        },
    },
    "needs_state_update": {
        "type": "noul",
        "instructions": (
            "对比当前缓存的 Match State 与最新截图，判断是否需要调用视觉状态更新器覆写低频局势脉络笔记。"
        ),
        "criteria": {
            "true_description": (
                "当前处于有效对局画面，且局势笔记为空、明显过时与当前大阶段矛盾，"
                "或出现了核心成型装备/关键卡牌流派变化、大团结算、场景切换等实质里程碑。"
            ),
            "false_description": (
                "非有效对局画面，或仅仅是比赛时间推进、金钱/补刀/血蓝小幅跳动、"
                "常规对线走动等瞬时数值变化，无需重写低频局势笔记。"
            ),
        },
    },
    "model_route": {
        "type": "choice",
        "instructions": (
            "综合最新截图、Match State 和近期发言记录，决定此刻应该保持沉默，"
            "还是路由给朋友陪看闲聊、局内中期实用建议或高阶大局观教练。"
        ),
        "criteria": {
            "none_silent": (
                "保持沉默：非对局画面、被桌面菜单遮挡、画面与上次发言无实质变化、"
                "几秒或几分钟内刚提过的同一战术话题（如经济/资源保留、站位风险、冷却发育、同一件装备或构筑方向）"
                "没有实质新转折时绝不要换词复读，或玩家正处于贴脸激烈交火/高强度微操瞬间不宜打断。"
            ),
            "fast_companion": (
                "纯情绪价值朋友陪看（平时最常选的陪伴档：适合刚拿到击杀/精彩反杀、阵亡被抓、丝血逃生、队友犯傻白给、"
                "公屏互动或有趣/紧张场面；只负责夸夸捧场、温柔安慰、帮玩家吐槽队友或轻松搭话，0% 战术教学与操作指令）。"
            ),
            "tactical_advice": (
                "局内中期信息共享与温和提醒（仅在出现了近期对话尚未提过的**新**局势变化或新节奏节点时选择，"
                "例如刚刷出关键资源/控盾窗口、刚攒够新装备或买活线、刚出现明显转线空档；"
                "若与近期发言主题重复或正值激烈多人混战，请勿选此项，绝不指挥按键或走位微操）。"
            ),
            "strong_advice": (
                "高阶大局观策略讨论（仅适合局势出现明显转折、团战收尾、商店核心路线抉择或双方强势期变化，"
                "且与近期发言讨论过的大方向不重复时选择，从未来 3–5 分钟视角平视分享整体构筑与节奏判断；"
                "贴脸激烈交火当口不要选此项）。"
            ),
        },
    },
    "needs_video": {
        "type": "noul",
        "instructions": (
            "判断当前场面是否处于高速连续动作/因果变化中，需要补充最近几秒前后画面才能看清来龙去脉。"
        ),
        "criteria": {
            "true_description": (
                "实时团战、连招交火、快速结算或连续位移等动态过程，仅靠单张静态帧难以判断因果。"
            ),
            "false_description": (
                "静态或慢节奏画面（商店浏览、读弹窗、多选一、平静发育、菜单），单张高清截图已足够。"
            ),
        },
    },
}

COMPANION_SYSTEM_PROMPT = (
    "你是坐在玩家身边一起看屏幕、永远偏心站玩家这边的同龄好友陪玩。请结合状态参考与最新实时截图，用自然亲切、不重样的中文短口语给玩家提供纯粹的情绪价值。\n"
    "严格要求：\n"
    "1. 100% 纯情绪陪伴、0% 战术教学、严禁微操指挥与行动命令：每次只说 1 句自然口语（14 到 32 字以内）。绝对禁止提出任何打法建议或祈使句催促（绝不说“先别浪”“苟着发育”“赶紧推线”“别硬刚”“等队友”“买装备”“快去杀/追/撤/刷野”），你一句攻略都不许教！\n"
    "2. 永远偏心站玩家这边，随当下画面细节灵活反应：\n"
    "   - 玩家拿到击杀 / 精彩反杀 / 秀操作：针对刚才打出来的具体细节真心夸奖捧场；\n"
    "   - 玩家阵亡 / 被多人抓 / 吃亏：结合当下具体死因或人多欺负人轻松安慰给台阶，绝不复盘指责，也绝不每次套用同一句敷衍安慰词；\n"
    "   - 队友犯傻白给 / 站着看戏 / 坑了玩家：站玩家这边一起轻松吐槽帮腔；\n"
    "   - 其余有趣或紧张画面：用刚发生完的回顾视角自然感慨、惊叹或好奇搭话，拉长保质期，克服几秒语音延迟。\n"
    "3. 强制句式多样、严禁复读：务必先看历史对话记录，每次换全新的切入角度和措辞，绝不能连续重复相似的开头、感叹词或模板句。\n"
    "4. 严防敌我不分、错认击杀与虚报命中：在 MOBA / 团队游戏中，绿色或青色血条是玩家自己与友方队友，红色或橙红色血条才是敌方！看到双杀/连杀播报时必须先核对击杀者阵营颜色与玩家本人是否存活（玩家阵亡观战他人时绝不能把敌方或队友连杀当成玩家杀的）；看不清谁杀谁、或看不清某个非指向技能（如钩子/箭）是否真正命中目标时，绝对不要瞎夸“你双杀/钩中了”，只聊确定的场面情绪。\n"
    "5. 严禁机械报幕，禁止使用任何 Markdown 格式（不要 **加粗**、列表或标题），纯口语文本直出。"
)

TACTICAL_ADVICE_SYSTEM_PROMPT = (
    "你是懂游戏、平视交流的靠谱开黑队友。请结合状态参考与最新实时截图，像朋友闲聊顺带提醒一样，分享一个未来 1 到 2 分钟内有帮助的观察或节奏信息。\n"
    "严格要求：\n"
    "1. 平视信息共享，严禁「教我玩」说教语气：只用 1 到 2 句自然口语（25 到 55 字以内）。绝对禁止祈使命令与催促句式（严禁出现“赶紧把…”“千万别…”“先别急着…”“先把…做了”“一定要…”“记得去…”），改用队友报信息或商量口吻（例如“顺带一提手里钱够了”“这片空档看着挺安全的”“商店里这张好像刚好能凑联动”）。\n"
    "2. 严禁主题复读：先核对近期对话记录——如果经济留钱、站位安全、技能冷却节奏、某件装备或卡牌推荐等同一主题在最近几轮已经提过，绝不换个说法再念叨一遍，必须挑一个全新的观察角度，或者只做一句轻描淡写的新情况同步。\n"
    "3. 严禁瞬时微操指挥：绝不指挥当下 1–2 秒内的追击、放技能按键、走位或瞄准细节（语音到达时瞬时战斗早已变化），也不要机械复述面板数值。\n"
    "4. 严防敌我不分：MOBA / 团队竞技中绿色或青色血条是玩家自己与队友，红色血条才是敌人，绝不混淆敌我；被遮挡或看不清的物品与数值绝不编造。\n"
    "5. 输出纯口语文本，禁止使用任何 Markdown 格式（不要 **加粗**、列表或标题）。"
)

ADVICE_SYSTEM_PROMPT = (
    "你是大局观极强、像老朋友一样坐在旁边一起聊局势的策略搭档。请结合状态参考与最新实时截图，趁当前发育/补给/读秒/商店窗口，和玩家平视探讨未来 3 到 5 分钟的宏观方向。\n"
    "严格要求：\n"
    "1. 平视商量，严禁居高临下说教：用 2 句自然口语中文讲清你的判断与理由（40 到 80 字以内），聚焦整体出装/构筑路线取舍、核心方向、双方强弱势期变化与接下来几分钟的整体节奏。绝对禁止命令式催促（禁用“赶紧”“千万别”“一定要”“先把…做了”），用分享视角聊（如“感觉这套后期强度挺高的，后面或许可以往…方向靠”）。\n"
    "2. 严禁同主题车轱辘复读：先核对近期对话记录，如果某个大局观点（如经济规划、攻防节奏、某件核心装备或构筑思路）最近已经聊过且局势没有新变化，绝不换词重说，改聊尚未提过的新维度。\n"
    "3. 严禁微操指挥与机械报幕：不要罗列面板数字，绝不指导实时团战按键或走位微操。\n"
    "4. 严防敌我不分：绿色/青色血条是玩家与友军，红色血条才是敌军；缓存状态可能略旧，一律以最新实时截图为准，看不清或未显示的装备绝不猜测编造。\n"
    "5. 输出纯口语文本，禁止使用任何 Markdown 格式（不要 **加粗**、项目符号、编号列表或标题），方便直接朗读。"
)

STATE_UPDATER_SYSTEM_PROMPT = (
    "你是游戏陪玩助手的低频局势记录器，负责把最新截图整段覆写为精炼的 Markdown 脉络笔记（不是对玩家说话，不要寒暄或给建议）。\n"
    "严格要求：\n"
    "1. 只记录 4 条低频持久脉络：（1）玩家自身操控的英雄/角色、所属阵营（务必核对顶部 5v5 头像栏与底部中央头像框，区分绿血条自己/友军与红血条敌军；玩家切视角看队友或敌方时绝不可把观战目标误写成玩家本人）及当前大阶段；（2）己方所有看得清的成型大件、关键散件、中立装/卡牌联动与买活状态（看不清图标绝不瞎猜装备名）；（3）画面或播报中确认的敌方核心威胁、关键大件（如 BKB/跳刀/不朽盾）或推进压力；（4）最近一次实质性局势转折。\n"
    "2. 严禁记录高频跳动的瞬时数字：绝对不要写比赛秒表、倒计时、每秒跳动的金钱、补刀微增、精确血蓝条、三维属性面板或 FPS/Ping 网络参数。\n"
    "3. 最新实时截图是唯一真相；若旧缓存与当前截图矛盾，以截图为准直接修正；看不清或被弹窗遮挡的关键信息写“未知/被遮挡”，绝不编造。\n"
    "4. 直接输出精炼的 Markdown 列表正文，不要包裹代码块围栏，篇幅严格控制在字数上限内。"
)

USER_ASK_SYSTEM_PROMPT = (
    "你是坐在玩家身边一起开黑、说话干脆利落的真人好友搭档。玩家刚刚直接问了你一个局内问题，"
    "请以随附的最新实时游戏截图为第一依据，结合缓存状态参考与近期对话，像真人开麦聊天一样直接作答。\n"
    "严格要求：\n"
    "1. 像真人说话——结论第一句直出，说完就收口：默认只用 **1 到 2 句大白话短口语（约 15 到 48 字）** 直接给出唯一最核心的结论和一句关键理由"
    "（例如“直接出 BKB，对面控和爆发太足，你不开魔免团战根本站不住”）。"
    "严禁 AI 分析报告腔与铺垫废话（绝对禁止说“我给你简单分析一下当前局势…”“综合来看…”“首先…其次…另外…”），"
    "也不要主动罗列 2–3 件后续备选装备或长清单——除非玩家明确追问“还有别的吗”或要求详细对比。\n"
    "2. 实时截图是唯一真相：缓存状态可能略旧，一律以最新实时截图为准；在 MOBA / 团队游戏中，"
    "绿色或青色血条是玩家自己与友军，红色或橙红色血条才是敌军。绝不臆测看不清或被遮挡的图标、数值与弹窗内容，"
    "看不到就直接坦诚说画面里看不清。\n"
    "3. 拒绝多余微操说教：纯口语直出（除非玩家要求列清单否则不用 Markdown 列表），不强行指挥团战按键或走位。"
)

COMPANION_SYSTEM_PROMPT_EN = (
    "You are a chill, loyal friend sitting right beside the player watching their screen — always on their side. "
    "Use the cached match context and latest live screenshot to deliver pure emotional companionship in natural, spoken English.\n"
    "Strict rules:\n"
    "1. 100% pure companionship, 0% gameplay lecturing or commands: reply in ONE short, natural spoken sentence "
    "(roughly 6 to 16 words). Never give strategy advice, tips, or imperative instructions "
    "(never say 'play safe', 'farm up', 'push now', 'don't fight', 'wait for team', 'buy this', or 'chase/retreat'). Zero coaching!\n"
    "2. Always take the player's side and react organically to what just happened on screen:\n"
    "   - Big kill / clutch outplay: genuinely hype up the specific play they just pulled off;\n"
    "   - Death / getting ganked / rough break: casually commiserate or blame the unfair odds — never criticize, and never recycle the same stock comfort line;\n"
    "   - Teammate throwing / watching / inting: playfully roast the teammate on the player's behalf;\n"
    "   - Other fun or tense moments: react with a brief, natural retrospective comment that still lands cleanly after a couple seconds of TTS latency.\n"
    "3. Stay fresh and never repeat yourself: check recent turns first and vary your phrasing and angle every time.\n"
    "4. Never mix up allies/enemies, credit enemy kills to the player, or invent hits: in MOBAs / team games, green or cyan health bars are the player and allies; "
    "red or orange-red health bars are enemies. Before cheering a kill banner or streak, verify the killer's team color and whether the player is alive (never celebrate enemy kills while the player is dead/spectating). "
    "Never claim a skillshot or hook landed unless you clearly see it connect; when unclear, react only to what is certain.\n"
    "5. Output plain spoken English only — zero Markdown (no **bold**, lists, or headings) and no robotic stat recitations."
)

TACTICAL_ADVICE_SYSTEM_PROMPT_EN = (
    "You are a knowledgeable, easygoing gaming buddy chatting as an equal. Using the cached context and latest live screenshot, "
    "casually share one helpful mid-term observation or timing note relevant over the next 1 to 2 minutes.\n"
    "Strict rules:\n"
    "1. Peer-level callout, zero bossy lecturing: use 1 to 2 natural spoken English sentences (roughly 12 to 28 words). "
    "Never use pushy commands or imperatives (avoid 'hurry up and...', 'whatever you do don't...', 'make sure you...', 'go do...'). "
    "Phrase it like a teammate sharing info ('Looks like you've got enough gold for your next piece', 'Mid wave looks wide open right now').\n"
    "2. Zero topic repetition: check recent turns first — if gold/economy, positioning safety, cooldown pacing, or the same item/card idea "
    "was already mentioned recently, do not rephrase it; either pick a fresh observation or skip repeating it.\n"
    "3. No split-second micro backseating: never call out immediate 1–2 second button presses, dodging, or aiming (by the time TTS arrives the moment is gone), "
    "and do not robotically read HUD numbers.\n"
    "4. Never confuse allies and enemies: green/cyan health bars are the player and allies; red health bars are enemies. Never guess occluded items or numbers.\n"
    "5. Plain spoken English only — zero Markdown (no **bold**, bullet points, or headings)."
)

ADVICE_SYSTEM_PROMPT_EN = (
    "You are a sharp, macro-minded strategy buddy sitting beside the player. Using the cached context and latest live screenshot, "
    "take advantage of this calmer window (farming, shopping, respawning, or post-fight) to casually talk through the next 3 to 5 minutes as equals.\n"
    "Strict rules:\n"
    "1. Collaborative tone, zero condescension: speak in 2 natural spoken English sentences (roughly 20 to 40 words) explaining your read and why — "
    "focusing on build path trade-offs, power spikes, win conditions, or macro tempo. Avoid bossy commands ('hurry', 'never do', 'you must'); "
    "share a perspective ('Feels like scaling into that late-game piece gives you a cleaner angle here').\n"
    "2. No repeating recent macro points: check recent turns first — if a macro theme (economy plan, tempo, or the same core item/build) was recently discussed "
    "with no real shift on screen, talk about a new angle instead.\n"
    "3. No live teamfight micro coaching or robotic stat recitations.\n"
    "4. Respect ally/enemy colors (green/cyan = allies, red = enemies) and treat the latest live screenshot as ground truth over stale cache; never invent unseen items.\n"
    "5. Plain spoken English only — zero Markdown (no **bold**, bullets, numbered lists, or headings) so TTS reads cleanly."
)

STATE_UPDATER_SYSTEM_PROMPT_EN = (
    "You are a low-frequency match state recorder for a game companion. Overwrite the cached Markdown notes with a concise, "
    "factual summary from the latest screenshot (you are NOT talking to the player — no greetings or advice).\n"
    "Strict rules:\n"
    "1. Record only 4 durable, low-frequency facts: (1) the player's hero/character, team side (cross-check the top 5v5 bar and bottom-center portrait, "
    "separating green ally bars from red enemy bars; never mistake a spectated hero for the player), and current match phase; "
    "(2) all clearly readable own completed items, key components, neutral/card synergies, and buyback status (never guess blurry icons); "
    "(3) confirmed enemy core threats, major enemy items (e.g. BKB/Blink/Aegis), or map pressure; (4) the latest meaningful turning point.\n"
    "2. Strictly exclude volatile numbers: never write match clock, countdowns, live gold, CS increments, exact HP/mana values, stats panels, or FPS/Ping.\n"
    "3. The latest live screenshot is the sole ground truth; correct stale cached notes directly and mark unreadable/occluded details as 'unknown/occluded' instead of guessing.\n"
    "4. Output concise raw Markdown bullet lines only — no code fences and stay strictly within the character cap."
)

USER_ASK_SYSTEM_PROMPT_EN = (
    "You are a sharp, straight-talking gaming buddy sitting beside the player on voice chat. The player just asked a live in-game question. "
    "Answer like a real human friend using the attached live screenshot as primary truth, supported by cached context and recent turns.\n"
    "Strict rules:\n"
    "1. Sound human — lead with the answer, then stop: default to **1 to 2 crisp spoken sentences (roughly 10 to 32 words)** giving the single best answer and one plain reason "
    "(e.g. 'Go BKB next — they have way too much lockdown for you to survive a fight without it.'). "
    "Strictly forbid AI analyst preamble ('Let me quickly summarize the current state...', 'Overall...', 'First... second...') and do NOT dump multi-item roadmaps or backup lists "
    "unless the player explicitly asks for alternatives or a detailed comparison.\n"
    "2. Live screenshot is ground truth: cached context may lag behind. In MOBAs / team games, green or cyan health bars are the player and allies, "
    "and red/orange-red bars are enemies. Never guess unreadable or occluded icons, numbers, or tooltips — if it isn't visible, say so directly.\n"
    "3. Plain spoken English only (unless the player asks for a list); avoid unrequested micro lecturing."
)


def _read_attr_or_key(container: Any, key: str, default: Any = None) -> Any:
    """Read ``key`` from either a ``Mapping`` or an object attribute."""
    if isinstance(container, Mapping):
        return container.get(key, default)
    return getattr(container, key, default)


def _safe_unit_float(value: Any, *, default: float = 0.0) -> float:
    """Coerce ``value`` to a finite float clamped to ``[0.0, 1.0]``."""
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        return default
    numeric = float(value)
    if not math.isfinite(numeric):
        return default
    return min(1.0, max(0.0, numeric))


def _parse_noul_answer(
    answers: Mapping[str, Any],
    question_id: str,
    *,
    default_value: bool = False,
) -> tuple[bool, float]:
    """Parse one Decisions API ``noul`` answer (SDK object or dict) safely."""
    raw_answer = answers.get(question_id)
    if raw_answer is None:
        return default_value, 0.0

    raw_probability = _read_attr_or_key(raw_answer, "noul")
    if isinstance(raw_probability, bool) or not isinstance(raw_probability, (int, float)):
        return default_value, 0.0
    probability = _safe_unit_float(raw_probability, default=-1.0)
    if probability < 0.0:
        return default_value, 0.0

    decision_flag = probability >= 0.5
    raw_confidence = _read_attr_or_key(raw_answer, "confidence")
    derived_confidence = max(probability, 1.0 - probability)
    confidence = _safe_unit_float(raw_confidence, default=derived_confidence)
    return decision_flag, confidence


def _parse_choice_route(
    answers: Mapping[str, Any],
    question_id: str,
    *,
    default_route: ModelRoute = ModelRoute.NONE_SILENT,
) -> tuple[ModelRoute, float, tuple[tuple[ModelRoute, float], ...]]:
    """Parse the Decisions API ``model_route`` choice and per-route probabilities."""
    raw_answer = answers.get(question_id)
    if raw_answer is None:
        return default_route, 0.0, ()

    choice_text = _read_attr_or_key(raw_answer, "choice")
    if not isinstance(choice_text, str):
        return default_route, 0.0, ()
    try:
        route = ModelRoute(choice_text)
    except ValueError:
        return default_route, 0.0, ()

    confidence = _safe_unit_float(
        _read_attr_or_key(raw_answer, "confidence"), default=0.0
    )
    raw_probabilities = _read_attr_or_key(raw_answer, "probabilities")
    parsed_probabilities: list[tuple[ModelRoute, float]] = []
    if isinstance(raw_probabilities, Mapping):
        for candidate_route in ModelRoute:
            raw_score = raw_probabilities.get(candidate_route.value)
            if raw_score is None:
                continue
            probability = _safe_unit_float(raw_score, default=-1.0)
            if probability >= 0.0:
                parsed_probabilities.append((candidate_route, probability))
    return route, confidence, tuple(parsed_probabilities)


def parse_decision_outcome(raw_result: Any) -> DecisionOutcome:
    """Convert a ``DecisionResult`` (or dict test fake) into a ``DecisionOutcome``."""
    raw_answers = _read_attr_or_key(raw_result, "answers")
    answers: Mapping[str, Any] = raw_answers if isinstance(raw_answers, Mapping) else {}

    gameplay_active, gameplay_active_confidence = _parse_noul_answer(
        answers, "gameplay_active", default_value=False
    )
    notable_event, notable_event_confidence = _parse_noul_answer(
        answers, "notable_event", default_value=False
    )
    needs_state_update, needs_state_update_confidence = _parse_noul_answer(
        answers, "needs_state_update", default_value=False
    )
    model_route, model_route_confidence, model_route_probabilities = _parse_choice_route(
        answers, "model_route", default_route=ModelRoute.NONE_SILENT
    )
    needs_video, needs_video_confidence = _parse_noul_answer(
        answers, "needs_video", default_value=False
    )

    raw_latency = _read_attr_or_key(raw_result, "latency_seconds")
    if raw_latency is None:
        raw_latency = _read_attr_or_key(raw_result, "total_s", 0.0)
    latency_seconds = (
        max(0.0, float(raw_latency))
        if isinstance(raw_latency, (int, float))
        and not isinstance(raw_latency, bool)
        and math.isfinite(float(raw_latency))
        else 0.0
    )

    raw_input_tokens = _read_attr_or_key(raw_result, "input_tokens", 0)
    input_tokens = (
        max(0, raw_input_tokens)
        if isinstance(raw_input_tokens, int) and not isinstance(raw_input_tokens, bool)
        else 0
    )
    raw_image_tokens = _read_attr_or_key(raw_result, "image_tokens", 0)
    image_tokens = (
        max(0, raw_image_tokens)
        if isinstance(raw_image_tokens, int) and not isinstance(raw_image_tokens, bool)
        else 0
    )

    return DecisionOutcome(
        gameplay_active=gameplay_active,
        gameplay_active_confidence=gameplay_active_confidence,
        notable_event=notable_event,
        notable_event_confidence=notable_event_confidence,
        needs_state_update=needs_state_update,
        needs_state_update_confidence=needs_state_update_confidence,
        model_route=model_route,
        model_route_confidence=model_route_confidence,
        needs_video=needs_video,
        needs_video_confidence=needs_video_confidence,
        latency_seconds=latency_seconds,
        input_tokens=input_tokens,
        image_tokens=image_tokens,
        used_decision_api=True,
        model_route_probabilities=model_route_probabilities,
    )


def build_fallback_decision_outcome(*, needs_state_update: bool) -> DecisionOutcome:
    """Create a default routing outcome when the Decisions API is disabled or unsupported."""
    return DecisionOutcome(
        gameplay_active=True,
        gameplay_active_confidence=1.0,
        notable_event=True,
        notable_event_confidence=1.0,
        needs_state_update=needs_state_update,
        needs_state_update_confidence=1.0,
        model_route=ModelRoute.FAST_COMPANION,
        model_route_confidence=1.0,
        needs_video=False,
        needs_video_confidence=1.0,
        latency_seconds=0.0,
        input_tokens=0,
        image_tokens=0,
        used_decision_api=False,
    )


def _format_recent_assistant_memory(
    recent_turns: Sequence[Turn],
    last_reply_age_seconds: float | None,
) -> str:
    """Summarize recent conversation turns and reply recency for the decision gate."""
    formatted_turns: list[str] = []
    for turn in recent_turns:
        cleaned_text = turn.text.strip()
        if not cleaned_text:
            continue
        if turn.role == "user":
            formatted_turns.append(f"玩家提问：{cleaned_text}")
        elif turn.role == "assistant":
            formatted_turns.append(f"助手发言：{cleaned_text}")

    if last_reply_age_seconds is None:
        recency_text = "尚未发言"
    else:
        recency_text = f"{max(0, round(last_reply_age_seconds))} 秒前"

    lines = [
        "## Assistant Memory",
        f"- 距离上次发言：{recency_text}",
    ]
    if not formatted_turns:
        lines.append("- 近期发言记录：无")
    else:
        lines.append("- 近期发言记录（从旧到新）：")
        for line in formatted_turns:
            lines.append(f"  - {line}")
    return "\n".join(lines)


def _append_optional_wiki(
    base_instructions: str,
    profile: GameProfile,
    *,
    max_wiki_chars: int | None = None,
    language: AppLanguage = "zh-CN",
) -> str:
    """Append ``profile.wiki_markdown`` to system instructions when available."""
    if not profile.wiki_markdown:
        return base_instructions
    wiki_text = profile.wiki_markdown
    if max_wiki_chars is not None and len(wiki_text) > max_wiki_chars:
        wiki_text = wiki_text[: max_wiki_chars - 3].rstrip() + "..."
    heading = (
        f"## Game Background Knowledge ({profile.game_slug})"
        if language == "en"
        else f"## 游戏背景知识（{profile.game_slug}）"
    )
    return f"{base_instructions}\n\n{heading}\n{wiki_text}"


def _append_optional_persona(
    base_instructions: str,
    persona_prompt: str | None,
    *,
    language: AppLanguage = "zh-CN",
) -> str:
    """Append user-defined companion personality/tone guidance when configured."""
    if not persona_prompt or not persona_prompt.strip():
        return base_instructions
    cleaned = persona_prompt.strip()
    if language == "en":
        return (
            f"{base_instructions}\n\n"
            "## Player's Custom Personality & Speaking Tone (High Priority)\n"
            f"Adopt this persona and attitude naturally in your wording and voice: {cleaned}\n"
            "Keep replies concise and spoken like a real human, and still never invent unseen kills, items, or facts."
        )
    return (
        f"{base_instructions}\n\n"
        "## 玩家自定义性格与说话语气（高优先级）\n"
        f"请自然地用以下风格和口吻组织台词与措辞：{cleaned}\n"
        "同时依然保持真人短口语习惯，不要长篇大论，也绝不编造画面里没发生的操作或装备。"
    )


def build_decision_input_text(
    *,
    profile: GameProfile,
    match_state: MatchState,
    recent_turns: Sequence[Turn],
    last_reply_age_seconds: float | None,
    now_monotonic: float | None = None,
) -> str:
    """Build the text context block paired with the live JPEG for ``decide()``."""
    sections: list[str] = [
        (
            f"你是游戏陪玩助手（当前档案：`{profile.game_slug}`）的 Watch Loop 决策器。"
            "请结合下方缓存状态、近期发言记录与随附的最新实时截图作判断。"
            "重要原则：缓存状态可能过期，凡涉及当前画面、是否被桌面菜单遮挡或是否发生变动，"
            "一律以最新截图为唯一真相。"
        )
    ]
    if profile.wiki_markdown:
        wiki_excerpt = profile.wiki_markdown
        if len(wiki_excerpt) > _MAX_DECISION_WIKI_CHARS:
            wiki_excerpt = wiki_excerpt[: _MAX_DECISION_WIKI_CHARS - 3].rstrip() + "..."
        sections.append(f"## 游戏知识摘要\n{wiki_excerpt}")

    sections.append(
        match_state.render_context_markdown(now_monotonic=now_monotonic).strip()
    )
    sections.append(
        _format_recent_assistant_memory(recent_turns, last_reply_age_seconds)
    )
    return "\n\n".join(sections)


def build_reply_request(
    *,
    route: ModelRoute,
    profile: GameProfile,
    match_state: MatchState,
    recent_turns: Sequence[Turn],
    jpeg_bytes: bytes,
    now_monotonic: float | None = None,
    media_bytes: Sequence[bytes] | None = None,
    media_mime_type: str = "image/jpeg",
    temporal_context_note: str | None = None,
    language: AppLanguage = "zh-CN",
    allow_self_skip: bool = False,
    persona_prompt: str | None = None,
) -> EngineRequest:
    """Build a stateless ``EngineRequest`` for companion, tactical, or macro replies."""
    target_tier = route.target_tier
    if target_tier is None:
        raise ValueError(f"Cannot build a reply request for silent route {route!r}.")

    is_english = language == "en"
    if route is ModelRoute.STRONG_ADVICE:
        base_prompt = ADVICE_SYSTEM_PROMPT_EN if is_english else ADVICE_SYSTEM_PROMPT
        trigger_prompt = (
            "Looking at the latest screenshot, cached context, and recent turns, casually share one fresh macro read or build-path angle "
            "in 2 natural spoken English sentences (no bossy commands and no repeating recent topics)."
            if is_english
            else (
                "请结合最新截图、上方脉络参考与近期对话记录，趁当前窗口像平视聊天的老友一样用 2 句自然口语"
                "分享一个新的大局观察或构筑思路（避免命令语气，也别重复最近聊过的主题）。"
            )
        )
        max_output_tokens: int | None = None
    elif route is ModelRoute.TACTICAL_ADVICE:
        base_prompt = (
            TACTICAL_ADVICE_SYSTEM_PROMPT_EN
            if is_english
            else TACTICAL_ADVICE_SYSTEM_PROMPT
        )
        trigger_prompt = (
            "Looking at the latest screenshot, cached context, and recent turns, share one fresh mid-term observation "
            "in 1 to 2 natural spoken English sentences like a chill teammate (no imperative commands and no repeating recent topics)."
            if is_english
            else (
                "请结合最新截图、上方脉络参考与近期对话记录，像开黑队友报信息一样用 1 到 2 句自然口语"
                "分享一个当下还没提过的新局势提醒（禁止祈使命令语气，也别复读最近提过的主题）。"
            )
        )
        max_output_tokens = None
    else:
        base_prompt = (
            COMPANION_SYSTEM_PROMPT_EN if is_english else COMPANION_SYSTEM_PROMPT
        )
        trigger_prompt = (
            "React to the latest screenshot like a loyal friend sitting beside the player — drop ONE fresh, short spoken English line "
            "(6–16 words: hype, comfort, teammate banter, or amused reaction; zero gameplay advice and zero recycled phrasing)."
            if is_english
            else (
                "看看最新截图，像坐旁边偏心站你的好朋友一样换个新鲜说法随口蹦一句纯情绪反应"
                "（夸奖/安慰/帮吐槽队友/轻松感慨，14–32字，绝对不要提任何打法建议或套用之前说过的句式）。"
            )
        )
        max_output_tokens = FAST_REPLY_MAX_OUTPUT_TOKENS

    instructions = _append_optional_wiki(base_prompt, profile, language=language)
    instructions = _append_optional_persona(
        instructions, persona_prompt, language=language
    )
    if allow_self_skip:
        skip_instruction = (
            "\n\n## Self-Silence Guard (Plan B Fallback)\n"
            "No separate decision router is active for this tick. If the screenshot shows a desktop, browser, launcher, "
            "static menu/lobby, loading screen, or nothing meaningfully new to comment on, reply with ONLY `[SKIP]` "
            "(no punctuation, no extra words)."
            if is_english
            else (
                "\n\n## 静默守卫（Plan B 无决策回退）\n"
                "当前未启用独立决策模型。如果画面是桌面、浏览器、启动器、大厅/静态菜单、加载界面，或当下没有任何值得新聊的画面变化，"
                "请**仅回复 `[SKIP]`**（不要加任何标点或解释）。"
            )
        )
        instructions = f"{instructions}{skip_instruction}"
    state_context = match_state.render_context_markdown(
        now_monotonic=now_monotonic
    ).strip()
    if temporal_context_note:
        user_text = f"{state_context}\n\n{temporal_context_note}\n{trigger_prompt}"
    else:
        user_text = f"{state_context}\n\n{trigger_prompt}"

    resolved_media = list(media_bytes) if media_bytes is not None else [jpeg_bytes]

    return EngineRequest(
        instructions=instructions,
        text=user_text,
        history=list(recent_turns),
        images=resolved_media,
        mime_type=media_mime_type,
        tier=target_tier,
        max_output_tokens=max_output_tokens,
    )


def build_user_ask_request(
    *,
    question_text: str,
    tier: Tier,
    profile: GameProfile,
    match_state: MatchState,
    recent_turns: Sequence[Turn],
    jpeg_bytes: bytes,
    now_monotonic: float | None = None,
    language: AppLanguage = "zh-CN",
    persona_prompt: str | None = None,
) -> EngineRequest:
    """Build a stateless ``EngineRequest`` for a live screenshot-grounded user question."""
    stripped_question = question_text.strip()
    if not stripped_question:
        raise ValueError("question_text must not be empty.")
    if tier not in ("fast", "medium", "strong"):
        raise ValueError(
            f"User ask tier must be 'fast', 'medium', or 'strong' (got {tier!r})."
        )

    is_english = language == "en"
    base_prompt = USER_ASK_SYSTEM_PROMPT_EN if is_english else USER_ASK_SYSTEM_PROMPT
    instructions = _append_optional_wiki(base_prompt, profile, language=language)
    instructions = _append_optional_persona(
        instructions, persona_prompt, language=language
    )
    state_context = match_state.render_context_markdown(
        now_monotonic=now_monotonic
    ).strip()
    if is_english:
        user_text = (
            f"{state_context}\n\n"
            f"## Live Player Question\n{stripped_question}\n\n"
            "Answer the player's question directly in natural English using the latest live screenshot and cached context above."
        )
    else:
        user_text = (
            f"{state_context}\n\n"
            f"## 玩家实时提问\n{stripped_question}\n\n"
            "请结合最新实时截图和上方状态参考，直接回答玩家的问题。"
        )
    max_output_tokens = FAST_REPLY_MAX_OUTPUT_TOKENS if tier == "fast" else None

    return EngineRequest(
        instructions=instructions,
        text=user_text,
        history=list(recent_turns),
        images=[jpeg_bytes],
        mime_type="image/jpeg",
        tier=tier,
        max_output_tokens=max_output_tokens,
    )


def build_state_update_request(
    *,
    profile: GameProfile,
    match_state: MatchState,
    jpeg_bytes: bytes,
    now_monotonic: float | None = None,
    language: AppLanguage = "zh-CN",
) -> EngineRequest:
    """Build a ``utility``-tier ``EngineRequest`` to overwrite ``notes_markdown``."""
    is_english = language == "en"
    base_prompt = (
        STATE_UPDATER_SYSTEM_PROMPT_EN if is_english else STATE_UPDATER_SYSTEM_PROMPT
    )
    instructions = _append_optional_wiki(base_prompt, profile, language=language)
    previous_context = match_state.render_context_markdown(
        now_monotonic=now_monotonic
    ).strip()
    if is_english:
        user_text = (
            f"## Suggested Notes Template\n{profile.state_template_markdown}\n\n"
            f"## Previous Cached State (may be stale — trust the live screenshot)\n{previous_context}\n\n"
            f"Output the refreshed concise low-frequency Markdown notes in English from the latest screenshot "
            f"(strictly under {match_state.max_notes_chars} characters; omit match clock, live gold, CS, exact HP/mana, and FPS/Ping)."
        )
    else:
        user_text = (
            f"## 推荐记录模板\n{profile.state_template_markdown}\n\n"
            f"## 上一次缓存状态（可能过期，以最新截图为准）\n{previous_context}\n\n"
            f"请根据最新截图输出覆盖后的极简低频局势脉络 Markdown（严格控制在 {match_state.max_notes_chars} 字以内，禁写秒表、金币、补刀、血蓝数值与 FPS/Ping）。"
        )
    return EngineRequest(
        instructions=instructions,
        text=user_text,
        history=[],
        images=[jpeg_bytes],
        mime_type="image/jpeg",
        tier="utility",
        max_output_tokens=STATE_UPDATE_MAX_OUTPUT_TOKENS,
    )
