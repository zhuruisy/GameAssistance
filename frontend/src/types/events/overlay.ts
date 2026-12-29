/**
 * Smart Overlay cards, spatial annotations, paths, zones, and scene payloads.
 */

export type SemanticAssetCategory =
  | "weapon"
  | "armor"
  | "magic"
  | "consumable"
  | "utility"
  | "economy"
  | "reroll"
  | "defense"
  | "quest";

export type ItemRecommendationStatus =
  | "owned"
  | "buy_now"
  | "next"
  | "situational";

export type SpatialAnnotationStyle =
  | "pulse_ring"
  | "pointer_arrow"
  | "avoid_cross";

export type SpatialAnnotationTone = "recommend" | "warning" | "info";
export type AffixDiffAction = "keep" | "reroll" | "upgrade";
export type AssetResolutionSource =
  | "screen_crop"
  | "catalog_cache"
  | "semantic_badge";

/** Normalized [ymin, xmin, ymax, xmax] bounding box within [0, 1000]. */
export type NormalizedBox2DTuple = readonly [number, number, number, number];

export interface SpatialAnnotationPayload {
  annotation_id: string;
  box_2d: NormalizedBox2DTuple;
  label: string;
  style: SpatialAnnotationStyle;
  tone: SpatialAnnotationTone;
  step_number: number | null;
}

export interface RecommendedItemEntryPayload {
  name: string;
  subtitle: string | null;
  icon_src: string | null;
  asset_source: AssetResolutionSource;
  category: SemanticAssetCategory;
  status: ItemRecommendationStatus;
  reason_tag: string | null;
  crop_box_2d: NormalizedBox2DTuple | null;
}

export interface ItemRecommendationCardPayload {
  card_type: "item_recommendation";
  title: string;
  items: RecommendedItemEntryPayload[];
  why_tags: string[];
  source_label: string | null;
}

export interface AffixDiffRowPayload {
  action: AffixDiffAction;
  current_text: string;
  target_text: string | null;
  note: string | null;
}

export interface AffixDiffCardPayload {
  card_type: "affix_diff";
  item_name: string;
  verdict_badge: string | null;
  icon_src: string | null;
  category: SemanticAssetCategory;
  rows: AffixDiffRowPayload[];
  source_label: string | null;
}

export interface TacticalQuickBulletPayload {
  text: string;
  tone: SpatialAnnotationTone;
}

export interface TacticalQuickCardPayload {
  card_type: "tactical_quick";
  headline: string;
  bullets: TacticalQuickBulletPayload[];
  source_label: string | null;
}

export type PathInterpolation = "straight" | "curve";
export type PathLineStyle = "solid" | "dashed" | "animated_flow";
export type TextOverlayPlacement = "cover" | "beside";
export type TranslatedTextTone = "neutral" | "ally" | "enemy" | "highlight";
export type ZoneOverlayShape = "rect" | "ellipse";
export type WinConditionVerdict =
  | "fight"
  | "poke"
  | "farm_avoid"
  | "retreat"
  | "smoke_gank";
export type ThreatPriority = "kill_first" | "interrupt" | "kite_avoid";

/** Normalized [y, x] point tuple within [0, 1000]. */
export type NormalizedPoint2DTuple = readonly [number, number];

export interface SpatialPathAnnotationPayload {
  path_id: string;
  points: NormalizedPoint2DTuple[];
  interpolation: PathInterpolation;
  line_style: PathLineStyle;
  tone: SpatialAnnotationTone;
  label: string | null;
  show_waypoints: boolean;
}

export interface TranslatedTextLinePayload {
  speaker: string | null;
  text: string;
  tone: TranslatedTextTone;
}

export interface SpatialTextOverlayPayload {
  overlay_id: string;
  box_2d: NormalizedBox2DTuple;
  placement: TextOverlayPlacement;
  title: string | null;
  lines: TranslatedTextLinePayload[];
}

export interface SpatialZoneOverlayPayload {
  zone_id: string;
  box_2d: NormalizedBox2DTuple;
  shape: ZoneOverlayShape;
  tone: SpatialAnnotationTone;
  label: string;
}

export interface WinConditionCardPayload {
  card_type: "win_condition";
  verdict: WinConditionVerdict;
  headline: string;
  advantage_score: number;
  ally_edge_tags: string[];
  enemy_risk_tags: string[];
  source_label: string | null;
}

export interface ComboSequenceStepPayload {
  key_label: string;
  action_label: string;
  timing_note: string | null;
  icon_src: string | null;
  category: SemanticAssetCategory;
}

export interface ComboSequenceCardPayload {
  card_type: "combo_sequence";
  title: string;
  steps: ComboSequenceStepPayload[];
  summary_badge: string | null;
  tip: string | null;
  source_label: string | null;
}

export interface ThreatTargetEntryPayload {
  target_name: string;
  priority: ThreatPriority;
  action_hint: string;
  danger_tags: string[];
}

export interface ThreatTargetCardPayload {
  card_type: "threat_target";
  title: string;
  targets: ThreatTargetEntryPayload[];
  source_label: string | null;
}

export interface RecipeComponentEntryPayload {
  name: string;
  cost_label: string | null;
  owned: boolean;
  icon_src: string | null;
  category: SemanticAssetCategory;
}

export interface CraftingRecipeCardPayload {
  card_type: "crafting_recipe";
  target_item_name: string;
  target_icon_src: string | null;
  target_category: SemanticAssetCategory;
  total_cost_label: string | null;
  deficit_label: string | null;
  progress_percent: number | null;
  components: RecipeComponentEntryPayload[];
  source_label: string | null;
}

export interface CountdownTimerEntryPayload {
  timer_id: string;
  label: string;
  duration_seconds: number;
  started_at_epoch: number;
  tone: SpatialAnnotationTone;
}

export interface CountdownTimersCardPayload {
  card_type: "countdown_timers";
  title: string;
  timers: CountdownTimerEntryPayload[];
  source_label: string | null;
}

export type SmartVisualCardPayload =
  | ItemRecommendationCardPayload
  | AffixDiffCardPayload
  | TacticalQuickCardPayload
  | WinConditionCardPayload
  | ComboSequenceCardPayload
  | ThreatTargetCardPayload
  | CraftingRecipeCardPayload
  | CountdownTimersCardPayload;

export type OverlayPersistencePolicy =
  | "standard"
  | "ephemeral"
  | "reference_card"
  | "scene_bound"
  | "pinned_countdown";

export interface OverlayPlaybookStepProgressPayload {
  playbook_id: string;
  title: string;
  step_index: number;
  total_steps: number;
  instruction: string;
  next_step_preview: string | null;
}

export interface OverlaySceneEventPayload {
  reply_id: number;
  question_id: number | null;
  game_slug: string | null;
  spoken_summary: string | null;
  card: SmartVisualCardPayload | null;
  annotations: SpatialAnnotationPayload[];
  paths?: SpatialPathAnnotationPayload[];
  text_overlays?: SpatialTextOverlayPayload[];
  zones?: SpatialZoneOverlayPayload[];
  persistence_policy?: OverlayPersistencePolicy;
  auto_fade_seconds?: number | null;
  playbook_step?: OverlayPlaybookStepProgressPayload | null;
  preview_thumbnail_src: string | null;
}

export interface OverlayDismissEventPayload {
  reason: string;
}
