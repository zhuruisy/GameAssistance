"""Three-tier icon asset resolver for Smart Overlay (cross-game safe).

Resolution hierarchy:
    1. ``screen_crop``: When an item carries ``crop_box_2d`` (or matches a live
       ``SpatialAnnotation`` label) and a BGR frame is available, crop directly
       into an inline JPEG data URL (< 2 ms, works on every game).
    2. ``catalog_cache``: Local disk-cached icon fetched from built-in bilingual
       Dota 2 Valve Steam CDN aliases or ``games/<game_slug>/item_icons.json``.
       Only verified HTTP 200 ``image/png|jpeg|webp`` payloads within
       ``[64, 524_288]`` bytes are cached and returned as inline data URLs.
    3. ``semantic_badge``: Guaranteed clean offline fallback returning
       ``icon_src=None`` and an inferred semantic category icon key.
"""

from __future__ import annotations

import asyncio
import base64
import json
import re
from collections.abc import Awaitable, Callable
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from app.config import REPO_ROOT, resolve_data_directory
from app.overlay.schemas import (
    AssetResolutionSource,
    OverlayScenePayload,
    SemanticAssetCategory,
    validate_inline_image_data_url,
)
from app.overlay.vision import (
    encode_annotated_preview_data_url,
    encode_crop_data_url,
)
from app.state import slugify_game_name

MAX_CACHED_IMAGE_BYTES = 524_288
MIN_CACHED_IMAGE_BYTES = 64
DEFAULT_ASSET_FETCH_TIMEOUT_SECONDS = 2.0
_ALLOWED_IMAGE_CONTENT_TYPES = {
    "image/png": "image/png",
    "image/jpeg": "image/jpeg",
    "image/jpg": "image/jpeg",
    "image/webp": "image/webp",
}

DOTA2_STEAM_ITEM_CDN_TEMPLATE = (
    "https://cdn.cloudflare.steamstatic.com/apps/dota2/images/dota_react/items/{slug}.png"
)

# Normalized alias (lowercase, alphanumeric/CJK) -> Valve Dota 2 item image slug.
DOTA2_ITEM_SLUG_ALIASES: dict[str, str] = {
    # Defense & utility staples
    "bkb": "bkb",
    "blackkingbar": "bkb",
    "黑皇杖": "bkb",
    "linkens": "sphere",
    "linkenssphere": "sphere",
    "林肯": "sphere",
    "林肯法球": "sphere",
    "lotus": "lotus_orb",
    "lotusorb": "lotus_orb",
    "莲花": "lotus_orb",
    "清莲宝珠": "lotus_orb",
    "aeondisk": "aeon_disk",
    "盘子": "aeon_disk",
    "永恒之盘": "aeon_disk",
    "pipe": "pipe",
    "pipeofinsight": "pipe",
    "笛子": "pipe",
    "洞察烟斗": "pipe",
    "shiva": "shivas_guard",
    "shivasguard": "shivas_guard",
    "希瓦": "shivas_guard",
    "冰甲": "shivas_guard",
    "blademail": "blade_mail",
    "刃甲": "blade_mail",
    "glimmer": "glimmer_cape",
    "glimmercape": "glimmer_cape",
    "微光": "glimmer_cape",
    "微光披风": "glimmer_cape",
    "forcestaff": "force_staff",
    "推推": "force_staff",
    "推推棒": "force_staff",
    "原力法杖": "force_staff",
    "hurricanepike": "hurricane_pike",
    "大推推": "hurricane_pike",
    "飓风长戟": "hurricane_pike",
    "euls": "cyclone",
    "eulsscepter": "cyclone",
    "吹风": "cyclone",
    "windwaker": "wind_waker",
    "大吹风": "wind_waker",
    "风之杖": "wind_waker",
    "blink": "blink",
    "blinkdagger": "blink",
    "跳刀": "blink",
    "闪烁匕首": "blink",
    "swiftblink": "swift_blink",
    "敏捷跳刀": "swift_blink",
    "overwhelmingblink": "overwhelming_blink",
    "力量跳刀": "overwhelming_blink",
    "arcaneblink": "arcane_blink",
    "智力跳刀": "arcane_blink",
    "crimson": "crimson_guard",
    "crimsonguard": "crimson_guard",
    "赤红甲": "crimson_guard",
    "ghost": "ghost",
    "ghostscepter": "ghost",
    "绿杖": "ghost",
    "magicwand": "magic_wand",
    "大魔棒": "magic_wand",
    "spiritvessel": "spirit_vessel",
    "大骨灰": "spirit_vessel",
    "魂之灵瓮": "spirit_vessel",
    "aegis": "aegis",
    "不朽盾": "aegis",
    "refresher": "refresher",
    "refresherorb": "refresher",
    "刷新": "refresher",
    "刷新球": "refresher",
    # Boots
    "powertreads": "power_treads",
    "假腿": "power_treads",
    "phaseboots": "phase_boots",
    "相位鞋": "phase_boots",
    "相位": "phase_boots",
    "arcaneboots": "arcane_boots",
    "秘法鞋": "arcane_boots",
    "秘法": "arcane_boots",
    "bootsoftravel": "travel_boots",
    "飞鞋": "travel_boots",
    "远行鞋": "travel_boots",
    # Core carry / damage items
    "manta": "manta",
    "mantastyle": "manta",
    "分身斧": "manta",
    "分身": "manta",
    "radiance": "radiance",
    "辉耀": "radiance",
    "battlefury": "bfury",
    "bfury": "bfury",
    "狂战斧": "bfury",
    "狂战": "bfury",
    "desolator": "desolator",
    "黯灭": "desolator",
    "mkb": "monkey_king_bar",
    "monkeykingbar": "monkey_king_bar",
    "金箍棒": "monkey_king_bar",
    "daedalus": "greater_crit",
    "大炮": "greater_crit",
    "代达罗斯之殇": "greater_crit",
    "butterfly": "butterfly",
    "蝴蝶": "butterfly",
    "satanic": "satanic",
    "撒旦": "satanic",
    "撒旦之邪力": "satanic",
    "skadi": "skadi",
    "eyeofskadi": "skadi",
    "冰眼": "skadi",
    "heart": "heart",
    "heartoftarrasque": "heart",
    "龙心": "heart",
    "assault": "assault",
    "assaultcuirass": "assault",
    "强袭": "assault",
    "强袭装甲": "assault",
    "maelstrom": "maelstrom",
    "电锤": "maelstrom",
    "mjollnir": "mjollnir",
    "大电锤": "mjollnir",
    "雷神之锤": "mjollnir",
    "gleipnir": "gungir",
    "缚灵索": "gungir",
    "diffusal": "diffusal_blade",
    "diffusalblade": "diffusal_blade",
    "散失": "diffusal_blade",
    "disperser": "disperser",
    "散魂剑": "disperser",
    "sangeandyasha": "sange_and_yasha",
    "sny": "sange_and_yasha",
    "双刀": "sange_and_yasha",
    "对剑": "sange_and_yasha",
    "shadowblade": "invis_sword",
    "隐刀": "invis_sword",
    "silveredge": "silver_edge",
    "大隐刀": "silver_edge",
    "basher": "basher",
    "skullbasher": "basher",
    "晕锤": "basher",
    "abyssal": "abyssal_blade",
    "abyssalblade": "abyssal_blade",
    "大晕锤": "abyssal_blade",
    "深渊之刃": "abyssal_blade",
    "nullifier": "nullifier",
    "否决": "nullifier",
    "否决坠饰": "nullifier",
    "midas": "hand_of_midas",
    "handofmidas": "hand_of_midas",
    "点金": "hand_of_midas",
    "点金手": "hand_of_midas",
    # Magic & disable items
    "sheepstick": "sheepstick",
    "scytheofvyse": "sheepstick",
    "hex": "sheepstick",
    "羊刀": "sheepstick",
    "orchid": "orchid",
    "紫怨": "orchid",
    "bloodthorn": "bloodthorn",
    "血棘": "bloodthorn",
    "scepter": "ultimate_scepter",
    "aghanimscepter": "ultimate_scepter",
    "aghanimsscepter": "ultimate_scepter",
    "a杖": "ultimate_scepter",
    "神杖": "ultimate_scepter",
    "shard": "aghanims_shard",
    "aghanimsshard": "aghanims_shard",
    "魔晶": "aghanims_shard",
    "octarine": "octarine_core",
    "octarinecore": "octarine_core",
    "玲珑心": "octarine_core",
    "kayaandsange": "kaya_and_sange",
    "kns": "kaya_and_sange",
    "散慧对剑": "kaya_and_sange",
}

# Canonical display names used by the zero-LLM direct-ask matcher.
DOTA2_CANONICAL_ITEM_LABELS: dict[str, tuple[str, str, SemanticAssetCategory]] = {
    "bkb": ("黑皇杖", "Black King Bar", "defense"),
    "blink": ("跳刀", "Blink Dagger", "utility"),
    "manta": ("分身斧", "Manta Style", "weapon"),
    "ultimate_scepter": ("神杖", "Aghanim's Scepter", "magic"),
    "aghanims_shard": ("魔晶", "Aghanim's Shard", "magic"),
    "force_staff": ("推推棒", "Force Staff", "utility"),
    "glimmer_cape": ("微光披风", "Glimmer Cape", "defense"),
    "sheepstick": ("羊刀", "Scythe of Vyse", "magic"),
    "orchid": ("紫怨", "Orchid Malevolence", "magic"),
    "bloodthorn": ("血棘", "Bloodthorn", "weapon"),
    "nullifier": ("否决坠饰", "Nullifier", "weapon"),
    "sphere": ("林肯法球", "Linken's Sphere", "defense"),
    "lotus_orb": ("清莲宝珠", "Lotus Orb", "defense"),
    "radiance": ("辉耀", "Radiance", "weapon"),
    "bfury": ("狂战斧", "Battle Fury", "weapon"),
    "desolator": ("黯灭", "Desolator", "weapon"),
    "monkey_king_bar": ("金箍棒", "Monkey King Bar", "weapon"),
    "greater_crit": ("大炮", "Daedalus", "weapon"),
    "butterfly": ("蝴蝶", "Butterfly", "weapon"),
    "satanic": ("撒旦之邪力", "Satanic", "defense"),
    "skadi": ("冰眼", "Eye of Skadi", "armor"),
    "heart": ("龙心", "Heart of Tarrasque", "armor"),
    "assault": ("强袭装甲", "Assault Cuirass", "armor"),
    "shivas_guard": ("希瓦的守护", "Shiva's Guard", "armor"),
    "pipe": ("洞察烟斗", "Pipe of Insight", "defense"),
    "blade_mail": ("刃甲", "Blade Mail", "armor"),
    "cyclone": ("吹风", "Eul's Scepter", "magic"),
    "wind_waker": ("风之杖", "Wind Waker", "utility"),
    "travel_boots": ("飞鞋", "Boots of Travel", "utility"),
    "power_treads": ("假腿", "Power Treads", "utility"),
    "phase_boots": ("相位鞋", "Phase Boots", "utility"),
    "arcane_boots": ("秘法鞋", "Arcane Boots", "magic"),
    "hand_of_midas": ("点金手", "Hand of Midas", "economy"),
    "maelstrom": ("电锤", "Maelstrom", "weapon"),
    "mjollnir": ("大电锤", "Mjollnir", "weapon"),
    "gungir": ("缚灵索", "Gleipnir", "magic"),
    "diffusal_blade": ("散失之刃", "Diffusal Blade", "weapon"),
    "disperser": ("散魂剑", "Disperser", "weapon"),
    "sange_and_yasha": ("双刀", "Sange and Yasha", "weapon"),
    "silver_edge": ("大隐刀", "Silver Edge", "weapon"),
    "invis_sword": ("隐刀", "Shadow Blade", "weapon"),
    "abyssal_blade": ("大晕锤", "Abyssal Blade", "weapon"),
    "basher": ("晕锤", "Skull Basher", "weapon"),
    "refresher": ("刷新球", "Refresher Orb", "magic"),
    "aeon_disk": ("永恒之盘", "Aeon Disk", "defense"),
    "hurricane_pike": ("大推推", "Hurricane Pike", "utility"),
    "spirit_vessel": ("大骨灰", "Spirit Vessel", "consumable"),
    "crimson_guard": ("赤红甲", "Crimson Guard", "armor"),
    "magic_wand": ("大魔棒", "Magic Wand", "consumable"),
    "aegis": ("不朽盾", "Aegis", "defense"),
}


def normalize_asset_alias(raw_name: str) -> str:
    """Fold case, spaces, punctuation, and apostrophes for reliable item matching."""
    return re.sub(r"[^a-z0-9\u4e00-\u9fff]+", "", str(raw_name).lower())


def infer_semantic_category(
    item_name: str,
    reason_tag: str | None = None,
    fallback: SemanticAssetCategory = "utility",
) -> SemanticAssetCategory:
    """Infer a sensible semantic badge category from item name or reason keywords."""
    combined = f"{item_name} {reason_tag or ''}".lower()
    if any(token in combined for token in ("bkb", "免疫", "抗", "保命", "魔免", "防御", "shield", "resist", "immune")):
        return "defense"
    if any(token in combined for token in ("护甲", "血量", "肉", "armor", "heart", "tank", "cuirass", "mail")):
        return "armor"
    if any(token in combined for token in ("法", "蓝", "技能", "沉默", "控制", "神杖", "魔晶", "magic", "spell", "mana", "hex")):
        return "magic"
    if any(token in combined for token in ("药", "魔棒", "恢复", "bone", "wand", "potion", "flask", "heal")):
        return "consumable"
    if any(token in combined for token in ("金币", "经济", "点金", "卖", "gold", "econ", "midas", "farm")):
        return "economy"
    if any(token in combined for token in ("刷新", "重铸", "reroll", "refresh", "re-roll")):
        return "reroll"
    if any(token in combined for token in ("任务", "推塔", "控盾", "quest", "roshan", "objective")):
        return "quest"
    if any(token in combined for token in ("剑", "刀", "斧", "枪", "弓", "暴击", "输出", "攻击", "sword", "blade", "axe", "dps", "crit", "weapon")):
        return "weapon"
    return fallback


def default_asset_cache_directory() -> Path:
    """Return the persistent local icon cache directory."""
    data_directory = resolve_data_directory()
    if data_directory is not None:
        return data_directory / "assets"
    return REPO_ROOT / "games" / ".cache" / "assets"


@dataclass(frozen=True)
class ResolvedAsset:
    """Result produced by ``IconAssetResolver.resolve_item_icon()``."""

    icon_src: str | None
    asset_source: AssetResolutionSource
    category: SemanticAssetCategory


HttpImageFetcher = Callable[[str, float], Awaitable[tuple[int, str, bytes] | None]]


async def _default_http_image_fetcher(
    url: str,
    timeout_seconds: float,
) -> tuple[int, str, bytes] | None:
    """Fetch one candidate icon URL using ``httpx2`` with strict timeout bounds."""
    import httpx2

    timeout = httpx2.Timeout(timeout_seconds)
    try:
        async with httpx2.AsyncClient(timeout=timeout, follow_redirects=True) as client:
            response = await client.get(url)
            content_type = response.headers.get("content-type", "")
            return response.status_code, content_type, response.content
    except Exception:
        return None


def _sanitize_cache_key(raw_key: str) -> str:
    safe = re.sub(r"[^a-zA-Z0-9_-]+", "_", raw_key.strip().lower()).strip("_")
    return safe[:80] or "asset"


class IconAssetResolver:
    """Cross-game 3-tier asset resolver returning strictly inline data URLs."""

    def __init__(
        self,
        *,
        cache_directory: Path | None = None,
        games_directory: Path | None = None,
        http_fetcher: HttpImageFetcher | None = None,
        timeout_seconds: float = DEFAULT_ASSET_FETCH_TIMEOUT_SECONDS,
    ) -> None:
        self._cache_directory = (
            Path(cache_directory)
            if cache_directory is not None
            else default_asset_cache_directory()
        )
        self._games_directory = (
            Path(games_directory)
            if games_directory is not None
            else REPO_ROOT / "games"
        )
        self._http_fetcher = http_fetcher or _default_http_image_fetcher
        self._timeout_seconds = max(0.2, float(timeout_seconds))

    def _load_custom_icon_map(self, game_slug: str) -> dict[str, str]:
        normalized_slug = slugify_game_name(game_slug)
        map_path = self._games_directory / normalized_slug / "item_icons.json"
        if not map_path.is_file():
            return {}
        try:
            payload = json.loads(map_path.read_text(encoding="utf-8"))
        except (OSError, json.JSONDecodeError, UnicodeDecodeError):
            return {}
        if not isinstance(payload, dict):
            return {}
        result: dict[str, str] = {}
        for key, value in payload.items():
            if isinstance(key, str) and isinstance(value, str) and value.strip():
                result[normalize_asset_alias(key)] = value.strip()
        return result

    def lookup_candidate_url(
        self,
        item_name: str,
        game_slug: str | None,
    ) -> tuple[str | None, str]:
        """Return ``(candidate_url, cache_key)`` from custom maps or Dota 2 catalog."""
        normalized_alias = normalize_asset_alias(item_name)
        resolved_slug = slugify_game_name(game_slug or "default")

        if resolved_slug != "default":
            custom_map = self._load_custom_icon_map(resolved_slug)
            custom_url = custom_map.get(normalized_alias)
            if custom_url:
                return custom_url, _sanitize_cache_key(normalized_alias)

        if resolved_slug in ("dota-2", "dota2"):
            dota_slug = DOTA2_ITEM_SLUG_ALIASES.get(normalized_alias)
            if dota_slug:
                return DOTA2_STEAM_ITEM_CDN_TEMPLATE.format(slug=dota_slug), dota_slug

        return None, _sanitize_cache_key(normalized_alias)

    def _read_cached_data_url(self, game_slug: str, cache_key: str) -> str | None:
        safe_game = slugify_game_name(game_slug or "default")
        game_cache_dir = self._cache_directory / safe_game
        data_path = game_cache_dir / f"{cache_key}.bin"
        meta_path = game_cache_dir / f"{cache_key}.meta.json"
        if not data_path.is_file() or not meta_path.is_file():
            return None
        try:
            meta = json.loads(meta_path.read_text(encoding="utf-8"))
            mime_type = str(meta.get("mime_type") or "")
            if mime_type not in _ALLOWED_IMAGE_CONTENT_TYPES.values():
                return None
            raw_bytes = data_path.read_bytes()
            if not (MIN_CACHED_IMAGE_BYTES <= len(raw_bytes) <= MAX_CACHED_IMAGE_BYTES):
                return None
            encoded = base64.b64encode(raw_bytes).decode("ascii")
            return validate_inline_image_data_url(f"data:{mime_type};base64,{encoded}")
        except (OSError, json.JSONDecodeError, UnicodeDecodeError):
            return None

    def _write_cached_image(
        self,
        game_slug: str,
        cache_key: str,
        *,
        mime_type: str,
        raw_bytes: bytes,
    ) -> None:
        safe_game = slugify_game_name(game_slug or "default")
        game_cache_dir = self._cache_directory / safe_game
        try:
            game_cache_dir.mkdir(parents=True, exist_ok=True)
            (game_cache_dir / f"{cache_key}.bin").write_bytes(raw_bytes)
            (game_cache_dir / f"{cache_key}.meta.json").write_text(
                json.dumps({"mime_type": mime_type}),
                encoding="utf-8",
            )
        except OSError:
            pass

    async def resolve_item_icon(
        self,
        *,
        name: str,
        game_slug: str | None = None,
        category: SemanticAssetCategory = "utility",
        reason_tag: str | None = None,
        crop_box_2d: tuple[int, int, int, int] | None = None,
        live_frame_bgr: Any | None = None,
        existing_icon_src: str | None = None,
        allow_network: bool = True,
    ) -> ResolvedAsset:
        """Resolve one item icon across Tier 1 (crop) -> Tier 2 (cache) -> Tier 3 (badge)."""
        resolved_category = infer_semantic_category(name, reason_tag, category)

        # Preserve already-validated inline data URLs.
        validated_existing = validate_inline_image_data_url(existing_icon_src)
        if validated_existing is not None:
            return ResolvedAsset(
                icon_src=validated_existing,
                asset_source="screen_crop",
                category=resolved_category,
            )

        # Tier 1: Zero-network live screen crop.
        if crop_box_2d is not None and live_frame_bgr is not None:
            cropped_data_url = encode_crop_data_url(live_frame_bgr, crop_box_2d)
            if cropped_data_url is not None:
                return ResolvedAsset(
                    icon_src=cropped_data_url,
                    asset_source="screen_crop",
                    category=resolved_category,
                )

        # Tier 2: Local disk cache + verified HTTP fetch.
        resolved_slug = slugify_game_name(game_slug or "default")
        candidate_url, cache_key = self.lookup_candidate_url(name, resolved_slug)

        cached_data_url = self._read_cached_data_url(resolved_slug, cache_key)
        if cached_data_url is not None:
            return ResolvedAsset(
                icon_src=cached_data_url,
                asset_source="catalog_cache",
                category=resolved_category,
            )

        if allow_network and candidate_url and candidate_url.startswith("https://"):
            fetch_result = await self._http_fetcher(candidate_url, self._timeout_seconds)
            if fetch_result is not None:
                status_code, raw_content_type, raw_bytes = fetch_result
                mime_base = raw_content_type.split(";", 1)[0].strip().lower()
                normalized_mime = _ALLOWED_IMAGE_CONTENT_TYPES.get(mime_base)
                if (
                    status_code == 200
                    and normalized_mime is not None
                    and MIN_CACHED_IMAGE_BYTES <= len(raw_bytes) <= MAX_CACHED_IMAGE_BYTES
                ):
                    encoded = base64.b64encode(raw_bytes).decode("ascii")
                    data_url = validate_inline_image_data_url(
                        f"data:{normalized_mime};base64,{encoded}"
                    )
                    if data_url is not None:
                        self._write_cached_image(
                            resolved_slug,
                            cache_key,
                            mime_type=normalized_mime,
                            raw_bytes=raw_bytes,
                        )
                        return ResolvedAsset(
                            icon_src=data_url,
                            asset_source="catalog_cache",
                            category=resolved_category,
                        )

        # Tier 3: Clean semantic category badge fallback.
        return ResolvedAsset(
            icon_src=None,
            asset_source="semantic_badge",
            category=resolved_category,
        )

    async def hydrate_overlay_scene(
        self,
        scene: OverlayScenePayload,
        *,
        live_frame_bgr: Any | None = None,
        game_slug: str | None = None,
        allow_network: bool = True,
    ) -> OverlayScenePayload:
        """Populate item/affix icons and chat annotation thumbnail on ``scene``."""
        effective_slug = game_slug or scene.game_slug
        updates: dict[str, Any] = {}

        if scene.card is not None and scene.card.card_type == "item_recommendation":
            annotation_box_by_label = {
                normalize_asset_alias(annotation.label): annotation.box_2d
                for annotation in scene.annotations
            }

            async def _hydrate_item(entry: Any) -> Any:
                matched_box = entry.crop_box_2d
                if matched_box is None:
                    matched_box = annotation_box_by_label.get(
                        normalize_asset_alias(entry.name)
                    )
                resolved = await self.resolve_item_icon(
                    name=entry.name,
                    game_slug=effective_slug,
                    category=entry.category,
                    reason_tag=entry.reason_tag,
                    crop_box_2d=matched_box,
                    live_frame_bgr=live_frame_bgr,
                    existing_icon_src=entry.icon_src,
                    allow_network=allow_network,
                )
                return entry.model_copy(
                    update={
                        "icon_src": resolved.icon_src,
                        "asset_source": resolved.asset_source,
                        "category": resolved.category,
                        "crop_box_2d": matched_box,
                    }
                )

            hydrated_items = await asyncio.gather(
                *(_hydrate_item(entry) for entry in scene.card.items)
            )
            updates["card"] = scene.card.model_copy(
                update={"items": tuple(hydrated_items)}
            )
        elif scene.card is not None and scene.card.card_type == "affix_diff":
            resolved_affix_icon = await self.resolve_item_icon(
                name=scene.card.item_name,
                game_slug=effective_slug,
                category=scene.card.category,
                live_frame_bgr=live_frame_bgr,
                existing_icon_src=scene.card.icon_src,
                allow_network=allow_network,
            )
            updates["card"] = scene.card.model_copy(
                update={
                    "icon_src": resolved_affix_icon.icon_src,
                    "category": resolved_affix_icon.category,
                }
            )
        elif scene.card is not None and scene.card.card_type == "combo_sequence":
            async def _hydrate_step(step: Any) -> Any:
                resolved_step = await self.resolve_item_icon(
                    name=step.action_label,
                    game_slug=effective_slug,
                    category=step.category,
                    reason_tag=step.timing_note,
                    live_frame_bgr=live_frame_bgr,
                    existing_icon_src=step.icon_src,
                    allow_network=allow_network,
                )
                return step.model_copy(
                    update={
                        "icon_src": resolved_step.icon_src,
                        "category": resolved_step.category,
                    }
                )

            hydrated_steps = await asyncio.gather(
                *(_hydrate_step(step) for step in scene.card.steps)
            )
            updates["card"] = scene.card.model_copy(
                update={"steps": tuple(hydrated_steps)}
            )
        elif scene.card is not None and scene.card.card_type == "crafting_recipe":
            async def _hydrate_component(component: Any) -> Any:
                resolved_component = await self.resolve_item_icon(
                    name=component.name,
                    game_slug=effective_slug,
                    category=component.category,
                    live_frame_bgr=live_frame_bgr,
                    existing_icon_src=component.icon_src,
                    allow_network=allow_network,
                )
                return component.model_copy(
                    update={
                        "icon_src": resolved_component.icon_src,
                        "category": resolved_component.category,
                    }
                )

            target_resolved, hydrated_components = await asyncio.gather(
                self.resolve_item_icon(
                    name=scene.card.target_item_name,
                    game_slug=effective_slug,
                    category=scene.card.target_category,
                    live_frame_bgr=live_frame_bgr,
                    existing_icon_src=scene.card.target_icon_src,
                    allow_network=allow_network,
                ),
                asyncio.gather(
                    *(_hydrate_component(component) for component in scene.card.components)
                ),
            )
            updates["card"] = scene.card.model_copy(
                update={
                    "target_icon_src": target_resolved.icon_src,
                    "target_category": target_resolved.category,
                    "components": tuple(hydrated_components),
                }
            )

        has_spatial_layers = bool(
            scene.annotations or scene.paths or scene.text_overlays or scene.zones
        )
        if (
            scene.preview_thumbnail_src is None
            and has_spatial_layers
            and live_frame_bgr is not None
        ):
            thumbnail = encode_annotated_preview_data_url(live_frame_bgr)
            if thumbnail is not None:
                updates["preview_thumbnail_src"] = thumbnail

        if effective_slug and not scene.game_slug:
            updates["game_slug"] = slugify_game_name(effective_slug)

        return scene.model_copy(update=updates) if updates else scene


__all__ = [
    "DOTA2_CANONICAL_ITEM_LABELS",
    "DOTA2_ITEM_SLUG_ALIASES",
    "DOTA2_STEAM_ITEM_CDN_TEMPLATE",
    "IconAssetResolver",
    "MAX_CACHED_IMAGE_BYTES",
    "MIN_CACHED_IMAGE_BYTES",
    "ResolvedAsset",
    "infer_semantic_category",
    "normalize_asset_alias",
]
