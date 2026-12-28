import { ArrowDown, ArrowUp, Languages, X } from "lucide-react";
import { cn } from "../../lib/cn";
import type {
  NormalizedPoint2DTuple,
  SpatialAnnotationPayload,
  SpatialAnnotationTone,
  SpatialPathAnnotationPayload,
  SpatialTextOverlayPayload,
  SpatialZoneOverlayPayload,
  TranslatedTextTone,
} from "../../types/events";

export interface SpatialAnnotationCanvasProps {
  annotations: SpatialAnnotationPayload[];
  paths?: SpatialPathAnnotationPayload[];
  textOverlays?: SpatialTextOverlayPayload[];
  zones?: SpatialZoneOverlayPayload[];
}

function getToneClasses(tone: SpatialAnnotationTone): {
  border: string;
  pill: string;
  icon: string;
  ring: string;
  strokeHex: string;
  zoneBg: string;
} {
  switch (tone) {
    case "warning":
      return {
        border: "border-rose-400",
        pill: "border-rose-300/70 bg-rose-950/90 text-rose-100",
        icon: "text-rose-300",
        ring: "shadow-[0_0_18px_rgba(251,113,133,0.45)]",
        strokeHex: "#fb7185",
        zoneBg: "bg-rose-500/16 border-rose-400/75",
      };
    case "info":
      return {
        border: "border-sky-400",
        pill: "border-sky-300/70 bg-sky-950/90 text-sky-100",
        icon: "text-sky-300",
        ring: "shadow-[0_0_18px_rgba(56,189,248,0.45)]",
        strokeHex: "#38bdf8",
        zoneBg: "bg-sky-500/16 border-sky-400/75",
      };
    default:
      return {
        border: "border-emerald-400",
        pill: "border-emerald-300/70 bg-emerald-950/90 text-emerald-100",
        icon: "text-emerald-300",
        ring: "shadow-[0_0_18px_rgba(52,211,153,0.5)]",
        strokeHex: "#34d399",
        zoneBg: "bg-emerald-500/16 border-emerald-400/75",
      };
  }
}

function getSpeakerToneClass(tone: TranslatedTextTone): string {
  switch (tone) {
    case "ally":
      return "text-emerald-300";
    case "enemy":
      return "text-rose-300";
    case "highlight":
      return "text-amber-300";
    default:
      return "text-sky-300";
  }
}

/**
 * Convert `[y, x]` points in [0..1000] into an SVG `d` string.
 * Uses Catmull-Rom -> cubic Bezier smoothing when `interpolation === "curve"`
 * so minimap farming routes and synergy links flow naturally.
 */
export function buildSvgPathData(
  points: readonly NormalizedPoint2DTuple[],
  interpolation: "straight" | "curve",
): string {
  if (points.length === 0) {
    return "";
  }
  const [firstY, firstX] = points[0];
  if (points.length === 1) {
    return `M ${firstX} ${firstY}`;
  }
  if (interpolation === "straight" || points.length === 2) {
    const segments = points
      .slice(1)
      .map(([pointY, pointX]) => `L ${pointX} ${pointY}`)
      .join(" ");
    return `M ${firstX} ${firstY} ${segments}`;
  }

  // Catmull-Rom spline converted to cubic Bezier segments with clamping to 0..1000.
  const clamp = (value: number) => Math.max(0, Math.min(1000, value));
  let pathCommand = `M ${firstX} ${firstY}`;
  for (let index = 0; index < points.length - 1; index += 1) {
    const p0 = points[Math.max(0, index - 1)];
    const p1 = points[index];
    const p2 = points[index + 1];
    const p3 = points[Math.min(points.length - 1, index + 2)];

    const control1X = clamp(p1[1] + (p2[1] - p0[1]) / 6);
    const control1Y = clamp(p1[0] + (p2[0] - p0[0]) / 6);
    const control2X = clamp(p2[1] - (p3[1] - p1[1]) / 6);
    const control2Y = clamp(p2[0] - (p3[0] - p1[0]) / 6);

    pathCommand += ` C ${control1X.toFixed(1)} ${control1Y.toFixed(1)}, ${control2X.toFixed(1)} ${control2Y.toFixed(1)}, ${p2[1]} ${p2[0]}`;
  }
  return pathCommand;
}

/**
 * Compute where a floating `beside` translation callout should sit relative to
 * its source chat/UI box so it never clips off screen edges.
 */
function resolveBesideBubblePosition(
  box: readonly [number, number, number, number],
): { style: React.CSSProperties; side: "right" | "left" | "above" | "below" } {
  const [ymin, xmin, ymax, xmax] = box;
  // Prefer placing beside on the right when space allows.
  if (xmax <= 680) {
    return {
      side: "right",
      style: {
        left: `${Math.min(96, xmax / 10 + 1.2)}%`,
        top: `${Math.max(2, Math.min(82, ymin / 10))}%`,
        maxWidth: `${Math.max(18, Math.min(34, 98 - xmax / 10))}%`,
      },
    };
  }
  // Otherwise place on the left if room exists.
  if (xmin >= 300) {
    return {
      side: "left",
      style: {
        right: `${Math.max(2, 100 - xmin / 10 + 1.2)}%`,
        top: `${Math.max(2, Math.min(82, ymin / 10))}%`,
        maxWidth: `${Math.max(18, Math.min(34, xmin / 10 - 2))}%`,
      },
    };
  }
  // Wide bottom box (e.g. horizontal chat panel): float directly above.
  if (ymin >= 220) {
    return {
      side: "above",
      style: {
        left: `${Math.max(2, Math.min(62, xmin / 10))}%`,
        bottom: `${Math.max(2, 100 - ymin / 10 + 1.2)}%`,
        maxWidth: "min(380px, 44vw)",
      },
    };
  }
  // Wide top banner: float directly below.
  return {
    side: "below",
    style: {
      left: `${Math.max(2, Math.min(62, xmin / 10))}%`,
      top: `${Math.min(86, ymax / 10 + 1.2)}%`,
      maxWidth: "min(380px, 44vw)",
    },
  };
}

/**
 * Full-screen distortion-free [0..1000] overlay canvas rendering:
 *   1. Translucent danger/safe area `zones`
 *   2. Non-scaling SVG route `paths` (minimap farming/gank curves + waypoint dots)
 *   3. Highlight `annotations` (`pulse_ring`, `pointer_arrow`, `avoid_cross`)
 *   4. In-place `cover` masks & floating `beside` bubbles for `textOverlays`
 */
export function SpatialAnnotationCanvas({
  annotations,
  paths = [],
  textOverlays = [],
  zones = [],
}: SpatialAnnotationCanvasProps) {
  if (
    annotations.length === 0 &&
    paths.length === 0 &&
    textOverlays.length === 0 &&
    zones.length === 0
  ) {
    return null;
  }

  return (
    <div
      data-testid="spatial-annotation-canvas"
      className="pointer-events-none fixed inset-0 overflow-hidden"
      aria-hidden="true"
    >
      {/* Layer 1: Shaded danger / safe / fog zones */}
      {zones.map((zone) => {
        const [ymin, xmin, ymax, xmax] = zone.box_2d;
        const toneClasses = getToneClasses(zone.tone);
        return (
          <div
            key={zone.zone_id}
            data-testid={`spatial-zone-${zone.zone_id}`}
            style={{
              top: `${ymin / 10}%`,
              left: `${xmin / 10}%`,
              width: `${Math.max(1, (xmax - xmin) / 10)}%`,
              height: `${Math.max(1, (ymax - ymin) / 10)}%`,
            }}
            className={cn(
              "absolute border-2 border-dashed backdrop-blur-[1px]",
              zone.shape === "ellipse" ? "rounded-full" : "rounded-xl",
              toneClasses.zoneBg,
            )}
          >
            <span
              className={cn(
                "absolute left-2 top-2 inline-block whitespace-nowrap rounded-full border px-2 py-0.5 text-[10.5px] font-semibold shadow-md",
                toneClasses.pill,
              )}
            >
              {zone.label}
            </span>
          </div>
        );
      })}

      {/* Layer 2: Distortion-free SVG route lines & smooth curves */}
      {paths.length > 0 ? (
        <svg
          data-testid="spatial-paths-svg"
          viewBox="0 0 1000 1000"
          preserveAspectRatio="none"
          className="pointer-events-none absolute inset-0 h-full w-full"
        >
          <defs>
            {(["recommend", "warning", "info"] as const).map((toneKey) => {
              const color = getToneClasses(toneKey).strokeHex;
              return (
                <marker
                  key={`arrow-${toneKey}`}
                  id={`overlay-route-arrow-${toneKey}`}
                  viewBox="0 0 10 10"
                  refX="8"
                  refY="5"
                  markerWidth="6"
                  markerHeight="6"
                  orient="auto-start-reverse"
                >
                  <path d="M 0 1 L 10 5 L 0 9 z" fill={color} />
                </marker>
              );
            })}
          </defs>

          {paths.map((route) => {
            const pathData = buildSvgPathData(route.points, route.interpolation);
            if (!pathData) {
              return null;
            }
            const toneClasses = getToneClasses(route.tone);
            const isFlowing = route.line_style === "animated_flow";
            const isDashed = route.line_style === "dashed";

            return (
              <g
                key={route.path_id}
                data-testid={`spatial-path-${route.path_id}`}
                data-interpolation={route.interpolation}
                data-line-style={route.line_style}
              >
                {/* Dark backing halo for high contrast over bright map terrain */}
                <path
                  d={pathData}
                  fill="none"
                  stroke="rgba(0,0,0,0.68)"
                  strokeWidth={6}
                  strokeLinecap="round"
                  strokeLinejoin="round"
                  vectorEffect="non-scaling-stroke"
                />
                {/* Main colored route stroke */}
                <path
                  d={pathData}
                  fill="none"
                  stroke={toneClasses.strokeHex}
                  strokeWidth={3}
                  strokeLinecap="round"
                  strokeLinejoin="round"
                  strokeDasharray={
                    isFlowing ? "10 7" : isDashed ? "8 6" : undefined
                  }
                  className={isFlowing ? "overlay-flow-path" : undefined}
                  markerEnd={`url(#overlay-route-arrow-${route.tone})`}
                  vectorEffect="non-scaling-stroke"
                />
              </g>
            );
          })}
        </svg>
      ) : null}

      {/* Distortion-free CSS waypoints & endpoint labels for paths */}
      {paths.map((route) => {
        const toneClasses = getToneClasses(route.tone);
        const lastPoint = route.points[route.points.length - 1];
        const endAlignRight = lastPoint ? lastPoint[1] > 800 : false;
        const endPlaceBelow = lastPoint ? lastPoint[0] < 90 : false;

        return (
          <div key={`path-meta-${route.path_id}`}>
            {route.show_waypoints
              ? route.points.map(([pointY, pointX], waypointIndex) => (
                  <span
                    key={`${route.path_id}-wp-${waypointIndex}`}
                    style={{
                      top: `${pointY / 10}%`,
                      left: `${pointX / 10}%`,
                    }}
                    className={cn(
                      "absolute flex h-5 w-5 -translate-x-1/2 -translate-y-1/2 items-center justify-center rounded-full border text-[10px] font-bold shadow-md",
                      toneClasses.pill,
                    )}
                  >
                    {waypointIndex + 1}
                  </span>
                ))
              : null}
            {route.label && lastPoint ? (
              <div
                style={{
                  top: `${lastPoint[0] / 10}%`,
                  left: `${lastPoint[1] / 10}%`,
                }}
                className={cn(
                  "absolute -translate-y-1/2 whitespace-nowrap",
                  endAlignRight
                    ? "-translate-x-full -ml-3"
                    : "ml-3",
                  endPlaceBelow && "mt-4",
                )}
              >
                <span
                  className={cn(
                    "rounded-full border px-2 py-0.5 text-[11px] font-semibold shadow-lg backdrop-blur-sm",
                    toneClasses.pill,
                  )}
                >
                  {route.label}
                </span>
              </div>
            ) : null}
          </div>
        );
      })}

      {/* Layer 3: Bounding highlight annotations */}
      {annotations.map((annotation) => {
        const [ymin, xmin, ymax, xmax] = annotation.box_2d;
        const widthPercent = Math.max(0.4, (xmax - xmin) / 10);
        const heightPercent = Math.max(0.4, (ymax - ymin) / 10);
        const placeLabelBelow = ymin < 90;
        const alignRight = xmax > 860;
        const toneClasses = getToneClasses(annotation.tone);

        return (
          <div
            key={annotation.annotation_id}
            data-testid={`spatial-annotation-${annotation.annotation_id}`}
            data-annotation-style={annotation.style}
            style={{
              top: `${ymin / 10}%`,
              left: `${xmin / 10}%`,
              width: `${widthPercent}%`,
              height: `${heightPercent}%`,
            }}
            className="absolute"
          >
            <div
              className={cn(
                "relative h-full w-full rounded-lg border-2",
                toneClasses.border,
                toneClasses.ring,
                annotation.style === "pulse_ring" && "animate-pulse",
              )}
            >
              {annotation.style === "avoid_cross" ? (
                <div className="flex h-full w-full items-center justify-center bg-rose-500/15">
                  <X
                    className="h-6 w-6 stroke-[2.5] text-rose-300"
                    aria-hidden="true"
                  />
                </div>
              ) : null}

              {annotation.step_number !== null ? (
                <span
                  className={cn(
                    "absolute -left-2.5 -top-2.5 flex h-5 w-5 items-center justify-center rounded-full border text-[10px] font-bold shadow",
                    toneClasses.pill,
                  )}
                >
                  {annotation.step_number}
                </span>
              ) : null}
            </div>

            <div
              data-label-placement={placeLabelBelow ? "below" : "above"}
              className={cn(
                "absolute flex items-center gap-1 whitespace-nowrap",
                placeLabelBelow ? "top-full mt-1.5" : "bottom-full mb-1.5",
                alignRight ? "right-0" : "left-0",
              )}
            >
              {annotation.style === "pointer_arrow" ? (
                placeLabelBelow ? (
                  <ArrowUp
                    className={cn("h-3.5 w-3.5 shrink-0", toneClasses.icon)}
                    aria-hidden="true"
                  />
                ) : (
                  <ArrowDown
                    className={cn("h-3.5 w-3.5 shrink-0", toneClasses.icon)}
                    aria-hidden="true"
                  />
                )
              ) : null}
              <span
                className={cn(
                  "rounded-full border px-2 py-0.5 text-[11px] font-semibold shadow-lg backdrop-blur-sm",
                  toneClasses.pill,
                )}
              >
                {annotation.label}
              </span>
            </div>
          </div>
        );
      })}

      {/* Layer 4: Translated text masks (`cover`) & floating side bubbles (`beside`) */}
      {textOverlays.map((overlay) => {
        const [ymin, xmin, ymax, xmax] = overlay.box_2d;
        const widthPercent = Math.max(2, (xmax - xmin) / 10);
        const heightPercent = Math.max(2, (ymax - ymin) / 10);

        if (overlay.placement === "cover") {
          return (
            <div
              key={overlay.overlay_id}
              data-testid={`spatial-text-${overlay.overlay_id}`}
              data-text-placement="cover"
              style={{
                top: `${ymin / 10}%`,
                left: `${xmin / 10}%`,
                width: `${widthPercent}%`,
                minHeight: `${heightPercent}%`,
              }}
              className="absolute flex flex-col justify-center gap-0.5 rounded-lg border border-white/25 bg-zinc-950/94 px-2.5 py-1.5 text-white shadow-2xl backdrop-blur-md"
            >
              {overlay.title ? (
                <div className="flex items-center gap-1 text-[10px] font-semibold text-white/70">
                  <Languages className="h-3 w-3 shrink-0 text-primary" aria-hidden="true" />
                  <span>{overlay.title}</span>
                </div>
              ) : null}
              {overlay.lines.map((line, lineIndex) => (
                <p
                  key={`${overlay.overlay_id}-line-${lineIndex}`}
                  className="text-[12px] leading-snug text-white/95"
                >
                  {line.speaker ? (
                    <span
                      className={cn(
                        "mr-1 font-semibold",
                        getSpeakerToneClass(line.tone),
                      )}
                    >
                      {line.speaker}:
                    </span>
                  ) : null}
                  <span>{line.text}</span>
                </p>
              ))}
            </div>
          );
        }

        const besidePosition = resolveBesideBubblePosition(overlay.box_2d);
        return (
          <div key={overlay.overlay_id}>
            {/* Subtle dashed frame highlighting the original text box */}
            <div
              style={{
                top: `${ymin / 10}%`,
                left: `${xmin / 10}%`,
                width: `${widthPercent}%`,
                height: `${heightPercent}%`,
              }}
              className="absolute rounded-md border border-dashed border-sky-400/75 bg-sky-500/8"
            />
            {/* Floating translated bubble beside the box */}
            <div
              data-testid={`spatial-text-${overlay.overlay_id}`}
              data-text-placement="beside"
              data-bubble-side={besidePosition.side}
              style={besidePosition.style}
              className="absolute space-y-0.5 rounded-lg border border-sky-400/55 bg-zinc-950/90 px-2.5 py-2 text-white shadow-2xl backdrop-blur-md"
            >
              {overlay.title ? (
                <div className="flex items-center gap-1 text-[10px] font-semibold text-sky-300">
                  <Languages className="h-3 w-3 shrink-0" aria-hidden="true" />
                  <span>{overlay.title}</span>
                </div>
              ) : null}
              {overlay.lines.map((line, lineIndex) => (
                <p
                  key={`${overlay.overlay_id}-line-${lineIndex}`}
                  className="text-[12px] leading-snug text-white/95"
                >
                  {line.speaker ? (
                    <span
                      className={cn(
                        "mr-1 font-semibold",
                        getSpeakerToneClass(line.tone),
                      )}
                    >
                      {line.speaker}:
                    </span>
                  ) : null}
                  <span>{line.text}</span>
                </p>
              ))}
            </div>
          </div>
        );
      })}
    </div>
  );
}
