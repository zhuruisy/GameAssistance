import { Crosshair, Languages, ListChecks, Route } from "lucide-react";
import { useI18n } from "../../i18n";
import { cn } from "../../lib/cn";
import type { OverlaySceneEventPayload } from "../../types/events";
import { AffixDiffCard } from "./AffixDiffCard";
import { ComboSequenceCard } from "./ComboSequenceCard";
import { CountdownTimersCard } from "./CountdownTimersCard";
import { CraftingRecipeCard } from "./CraftingRecipeCard";
import { ItemRecommendationCard } from "./ItemRecommendationCard";
import { buildSvgPathData } from "./SpatialAnnotationCanvas";
import { TacticalQuickCard } from "./TacticalQuickCard";
import { ThreatTargetCard } from "./ThreatTargetCard";
import { WinConditionCard } from "./WinConditionCard";

export interface SmartVisualCardViewProps {
  scene: OverlaySceneEventPayload;
  surface: "overlay" | "chat";
  nowEpochSeconds?: number;
}

export function SmartVisualCardView({
  scene,
  surface,
  nowEpochSeconds,
}: SmartVisualCardViewProps) {
  const { t } = useI18n();
  const isOverlay = surface === "overlay";
  const paths = scene.paths ?? [];
  const textOverlays = scene.text_overlays ?? [];
  const zones = scene.zones ?? [];
  const hasAnySpatial =
    scene.annotations.length > 0 ||
    paths.length > 0 ||
    textOverlays.length > 0 ||
    zones.length > 0;
  const hasThumbnail =
    !isOverlay &&
    typeof scene.preview_thumbnail_src === "string" &&
    scene.preview_thumbnail_src.startsWith("data:image/");

  return (
    <div
      data-testid={`smart-visual-scene-${surface}`}
      className={cn("space-y-2", isOverlay ? "mt-1.5" : "mt-2")}
    >
      {scene.playbook_step ? (
        <section
          data-testid="smart-playbook-step-banner"
          className={cn(
            "rounded-lg border px-2.5 py-2 space-y-1.5",
            isOverlay
              ? "border-primary/50 bg-primary/14 text-white"
              : "border-primary/40 bg-primary/10 text-foreground",
          )}
        >
          <div className="flex items-center justify-between gap-2 text-[11px]">
            <div className="flex min-w-0 items-center gap-1.5">
              <ListChecks
                className="h-3.5 w-3.5 shrink-0 text-primary"
                aria-hidden="true"
              />
              <span className="truncate font-semibold">
                {scene.playbook_step.title}
              </span>
            </div>
            <span
              data-testid="smart-playbook-step-badge"
              className={cn(
                "shrink-0 rounded-full border px-2 py-0.5 font-mono text-[10px] font-semibold tabular-nums",
                isOverlay
                  ? "border-primary/60 bg-black/35 text-primary"
                  : "border-primary/45 bg-background/70 text-primary",
              )}
            >
              {t("smart.playbookStepBadge", {
                current: scene.playbook_step.step_index,
                total: scene.playbook_step.total_steps,
              })}
            </span>
          </div>
          <div className="flex items-center gap-1" aria-hidden="true">
            {Array.from({ length: scene.playbook_step.total_steps }).map(
              (_, dotIndex) => {
                const stepNumber = dotIndex + 1;
                const isDoneOrCurrent =
                  stepNumber <= (scene.playbook_step?.step_index ?? 0);
                return (
                  <span
                    key={`pb-dot-${stepNumber}`}
                    className={cn(
                      "h-1 flex-1 rounded-full transition-colors",
                      isDoneOrCurrent
                        ? "bg-primary"
                        : isOverlay
                          ? "bg-white/20"
                          : "bg-muted",
                    )}
                  />
                );
              },
            )}
          </div>
          <p className="text-[12px] font-semibold leading-snug">
            {scene.playbook_step.instruction}
          </p>
          {scene.playbook_step.next_step_preview ? (
            <p
              className={cn(
                "text-[10.5px] leading-snug",
                isOverlay ? "text-white/65" : "text-muted-foreground",
              )}
            >
              {t("smart.playbookNextStep", {
                next: scene.playbook_step.next_step_preview,
              })}
            </p>
          ) : null}
        </section>
      ) : null}

      {scene.card?.card_type === "item_recommendation" ? (
        <ItemRecommendationCard card={scene.card} surface={surface} />
      ) : null}
      {scene.card?.card_type === "affix_diff" ? (
        <AffixDiffCard card={scene.card} surface={surface} />
      ) : null}
      {scene.card?.card_type === "tactical_quick" ? (
        <TacticalQuickCard card={scene.card} surface={surface} />
      ) : null}
      {scene.card?.card_type === "win_condition" ? (
        <WinConditionCard card={scene.card} surface={surface} />
      ) : null}
      {scene.card?.card_type === "combo_sequence" ? (
        <ComboSequenceCard card={scene.card} surface={surface} />
      ) : null}
      {scene.card?.card_type === "threat_target" ? (
        <ThreatTargetCard card={scene.card} surface={surface} />
      ) : null}
      {scene.card?.card_type === "crafting_recipe" ? (
        <CraftingRecipeCard card={scene.card} surface={surface} />
      ) : null}
      {scene.card?.card_type === "countdown_timers" ? (
        <CountdownTimersCard
          card={scene.card}
          surface={surface}
          nowEpochSeconds={nowEpochSeconds}
        />
      ) : null}

      {!isOverlay && hasAnySpatial ? (
        <div
          data-testid="smart-scene-annotation-summary"
          className="space-y-2 rounded-lg border border-border/75 bg-background/50 p-2"
        >
          {scene.annotations.length > 0 || zones.length > 0 ? (
            <div className="flex flex-wrap items-center gap-1.5 text-[11px] text-muted-foreground">
              <Crosshair
                className="h-3.5 w-3.5 shrink-0 text-primary"
                aria-hidden="true"
              />
              <span className="font-medium text-foreground/90">
                {t("smart.annotationsLabel", {
                  count: scene.annotations.length + zones.length,
                })}
              </span>
              {scene.annotations.map((annotation) => (
                <span
                  key={annotation.annotation_id}
                  className={cn(
                    "rounded-full border px-2 py-0.5 text-[10.5px] font-medium",
                    annotation.tone === "warning"
                      ? "border-rose-500/40 bg-rose-500/10 text-rose-300"
                      : annotation.tone === "info"
                        ? "border-sky-500/40 bg-sky-500/10 text-sky-300"
                        : "border-emerald-500/40 bg-emerald-500/10 text-emerald-300",
                  )}
                >
                  {annotation.step_number !== null
                    ? `${annotation.step_number}. `
                    : ""}
                  {annotation.label}
                </span>
              ))}
              {zones.map((zone) => (
                <span
                  key={zone.zone_id}
                  className={cn(
                    "rounded-full border border-dashed px-2 py-0.5 text-[10.5px] font-medium",
                    zone.tone === "warning"
                      ? "border-rose-500/50 bg-rose-500/10 text-rose-300"
                      : zone.tone === "info"
                        ? "border-sky-500/50 bg-sky-500/10 text-sky-300"
                        : "border-emerald-500/50 bg-emerald-500/10 text-emerald-300",
                  )}
                >
                  {zone.label}
                </span>
              ))}
            </div>
          ) : null}

          {paths.length > 0 ? (
            <div className="flex flex-wrap items-center gap-1.5 text-[11px] text-muted-foreground">
              <Route className="h-3.5 w-3.5 shrink-0 text-emerald-400" aria-hidden="true" />
              <span className="font-medium text-foreground/90">
                {t("smart.pathsLabel", { count: paths.length })}
              </span>
              {paths.map((route) => (
                <span
                  key={route.path_id}
                  className="rounded-full border border-emerald-500/40 bg-emerald-500/10 px-2 py-0.5 text-[10.5px] text-emerald-300"
                >
                  {route.label || `${route.points.length} pts`}
                </span>
              ))}
            </div>
          ) : null}

          {textOverlays.length > 0 ? (
            <div className="space-y-1 text-[11px]">
              <div className="flex items-center gap-1.5 text-muted-foreground">
                <Languages
                  className="h-3.5 w-3.5 shrink-0 text-sky-400"
                  aria-hidden="true"
                />
                <span className="font-medium text-foreground/90">
                  {t("smart.translationsLabel", { count: textOverlays.length })}
                </span>
              </div>
              {textOverlays.map((overlay) => (
                <div
                  key={overlay.overlay_id}
                  className="rounded border border-sky-500/30 bg-sky-500/8 px-2 py-1 space-y-0.5"
                >
                  {overlay.lines.map((line, lineIndex) => (
                    <p key={`${overlay.overlay_id}-${lineIndex}`} className="text-[11px] leading-snug">
                      {line.speaker ? (
                        <strong className="mr-1 text-sky-300">{line.speaker}:</strong>
                      ) : null}
                      <span className="text-foreground/90">{line.text}</span>
                    </p>
                  ))}
                </div>
              ))}
            </div>
          ) : null}

          {hasThumbnail ? (
            <div className="relative overflow-hidden rounded-md border border-border/80 bg-black/50">
              <img
                src={scene.preview_thumbnail_src ?? ""}
                alt={t("smart.annotatedPreviewAlt")}
                className="block max-h-44 w-full object-contain"
              />
              {zones.map((zone) => {
                const [ymin, xmin, ymax, xmax] = zone.box_2d;
                return (
                  <div
                    key={`thumb-zone-${zone.zone_id}`}
                    style={{
                      top: `${ymin / 10}%`,
                      left: `${xmin / 10}%`,
                      width: `${Math.max(1, (xmax - xmin) / 10)}%`,
                      height: `${Math.max(1, (ymax - ymin) / 10)}%`,
                    }}
                    className={cn(
                      "pointer-events-none absolute border border-dashed",
                      zone.shape === "ellipse" ? "rounded-full" : "rounded",
                      zone.tone === "warning"
                        ? "border-rose-400 bg-rose-500/15"
                        : zone.tone === "info"
                          ? "border-sky-400 bg-sky-500/15"
                          : "border-emerald-400 bg-emerald-500/15",
                    )}
                    aria-hidden="true"
                  />
                );
              })}
              {paths.length > 0 ? (
                <svg
                  viewBox="0 0 1000 1000"
                  preserveAspectRatio="none"
                  className="pointer-events-none absolute inset-0 h-full w-full"
                  aria-hidden="true"
                >
                  {paths.map((route) => {
                    const pathData = buildSvgPathData(
                      route.points,
                      route.interpolation,
                    );
                    const strokeColor =
                      route.tone === "warning"
                        ? "#fb7185"
                        : route.tone === "info"
                          ? "#38bdf8"
                          : "#34d399";
                    return (
                      <path
                        key={`thumb-path-${route.path_id}`}
                        d={pathData}
                        fill="none"
                        stroke={strokeColor}
                        strokeWidth={3}
                        strokeLinecap="round"
                        vectorEffect="non-scaling-stroke"
                      />
                    );
                  })}
                </svg>
              ) : null}
              {scene.annotations.map((annotation) => {
                const [ymin, xmin, ymax, xmax] = annotation.box_2d;
                return (
                  <div
                    key={`thumb-${annotation.annotation_id}`}
                    style={{
                      top: `${ymin / 10}%`,
                      left: `${xmin / 10}%`,
                      width: `${Math.max(1, (xmax - xmin) / 10)}%`,
                      height: `${Math.max(1, (ymax - ymin) / 10)}%`,
                    }}
                    className={cn(
                      "pointer-events-none absolute rounded border-2",
                      annotation.tone === "warning"
                        ? "border-rose-400"
                        : annotation.tone === "info"
                          ? "border-sky-400"
                          : "border-emerald-400",
                    )}
                    aria-hidden="true"
                  />
                );
              })}
            </div>
          ) : null}
        </div>
      ) : null}
    </div>
  );
}
