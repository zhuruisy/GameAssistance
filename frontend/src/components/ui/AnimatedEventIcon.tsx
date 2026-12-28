import { Component, type CSSProperties, type ErrorInfo, type ReactNode } from "react";
import UseAnimations, { type Animation } from "react-useanimations";
import activity from "react-useanimations/lib/activity";
import alertCircle from "react-useanimations/lib/alertCircle";
import alertTriangle from "react-useanimations/lib/alertTriangle";
import aperture from "react-useanimations/lib/aperture";
import bookOpen from "react-useanimations/lib/bookOpen";
import bookmark from "react-useanimations/lib/bookmark";
import checkmark from "react-useanimations/lib/checkmark";
import crosshair from "react-useanimations/lib/crosshair";
import edit from "react-useanimations/lib/edit";
import explore from "react-useanimations/lib/explore";
import fileText from "react-useanimations/lib/fileText";
import globe from "react-useanimations/lib/globe";
import infinity from "react-useanimations/lib/infinity";
import layers from "react-useanimations/lib/layers";
import loading2 from "react-useanimations/lib/loading2";
import loading3 from "react-useanimations/lib/loading3";
import lock from "react-useanimations/lib/lock";
import maximize2 from "react-useanimations/lib/maximize2";
import microphone2 from "react-useanimations/lib/microphone2";
import playPauseCircle from "react-useanimations/lib/playPauseCircle";
import radio from "react-useanimations/lib/radio";
import refresh2 from "react-useanimations/lib/refresh2";
import searchToX from "react-useanimations/lib/searchToX";
import settings from "react-useanimations/lib/settings";
import settings2 from "react-useanimations/lib/settings2";
import target from "react-useanimations/lib/target";
import video from "react-useanimations/lib/video";
import video2 from "react-useanimations/lib/video2";
import visibility from "react-useanimations/lib/visibility";
import visibility2 from "react-useanimations/lib/visibility2";
import volume from "react-useanimations/lib/volume";
import zap from "react-useanimations/lib/zap";
import zoomIn from "react-useanimations/lib/zoomIn";
import { cn } from "../../lib/cn";
import type { EventIconVariant } from "../../lib/eventIconMap";

interface EventIconConfig {
  readonly animation: Animation;
  readonly loop: boolean;
  readonly autoplay: boolean;
  readonly speed: number;
}

const EVENT_ICON_CONFIGS: Record<EventIconVariant, EventIconConfig> = {
  // Session & Companion
  watching_live: { animation: radio, loop: true, autoplay: true, speed: 0.72 },
  watching_low_motion: { animation: visibility2, loop: false, autoplay: false, speed: 1.0 },
  watching_paused: { animation: playPauseCircle, loop: false, autoplay: false, speed: 1.0 },
  watching_idle: { animation: explore, loop: false, autoplay: false, speed: 1.0 },
  connecting: { animation: loading3, loop: true, autoplay: true, speed: 0.9 },
  decision_evaluating: { animation: target, loop: true, autoplay: true, speed: 0.95 },
  state_updating: { animation: refresh2, loop: true, autoplay: true, speed: 1.0 },
  error_alert: { animation: alertTriangle, loop: false, autoplay: true, speed: 1.0 },
  // Voice & TTS
  voice_recording: { animation: microphone2, loop: true, autoplay: true, speed: 1.15 },
  voice_transcribing: { animation: activity, loop: true, autoplay: true, speed: 1.15 },
  tts_speaking: { animation: volume, loop: true, autoplay: true, speed: 1.05 },
  // Reply Phases
  phase_capturing: { animation: aperture, loop: true, autoplay: true, speed: 1.1 },
  phase_video: { animation: video2, loop: true, autoplay: true, speed: 1.0 },
  phase_routing: { animation: explore, loop: true, autoplay: true, speed: 1.1 },
  phase_thinking: { animation: loading2, loop: true, autoplay: true, speed: 0.95 },
  phase_reasoning: { animation: infinity, loop: true, autoplay: true, speed: 0.9 },
  phase_synthesizing: { animation: layers, loop: true, autoplay: true, speed: 1.0 },
  phase_streaming: { animation: zap, loop: true, autoplay: true, speed: 1.05 },
  // Tool & Sub-Steps
  tool_web_search: { animation: globe, loop: true, autoplay: true, speed: 1.0 },
  tool_verify_sources: { animation: bookmark, loop: true, autoplay: true, speed: 1.0 },
  tool_wiki_draft: { animation: edit, loop: true, autoplay: true, speed: 1.05 },
  tool_wiki_files: { animation: bookOpen, loop: true, autoplay: true, speed: 1.0 },
  tool_state_log: { animation: fileText, loop: true, autoplay: true, speed: 1.0 },
  tool_inspect_frame: { animation: visibility, loop: true, autoplay: true, speed: 1.0 },
  tool_inspect_video: { animation: video, loop: true, autoplay: true, speed: 1.0 },
  tool_bootstrap_roster: { animation: lock, loop: true, autoplay: true, speed: 1.0 },
  tool_ocr_scan: { animation: searchToX, loop: true, autoplay: true, speed: 1.0 },
  tool_ocr_calibrate: { animation: settings2, loop: true, autoplay: true, speed: 1.0 },
  tool_overlay_locate: { animation: crosshair, loop: true, autoplay: true, speed: 1.05 },
  tool_overlay_zoom: { animation: zoomIn, loop: true, autoplay: true, speed: 1.1 },
  tool_overlay_present: { animation: maximize2, loop: true, autoplay: true, speed: 1.0 },
  tool_session_control: { animation: settings, loop: true, autoplay: true, speed: 1.0 },
  tool_completed: { animation: checkmark, loop: false, autoplay: true, speed: 1.1 },
  tool_failed: { animation: alertCircle, loop: false, autoplay: true, speed: 1.0 },
};

interface IconErrorBoundaryState {
  hasError: boolean;
}

class IconErrorBoundary extends Component<
  { size: number; className?: string; children: ReactNode },
  IconErrorBoundaryState
> {
  state: IconErrorBoundaryState = { hasError: false };

  static getDerivedStateFromError(): IconErrorBoundaryState {
    return { hasError: true };
  }

  componentDidCatch(_error: Error, _info: ErrorInfo): void {
    // Gracefully fall back to a static indicator dot so UI never breaks.
  }

  render() {
    if (this.state.hasError) {
      return (
        <span
          aria-hidden="true"
          className={cn(
            "inline-block rounded-full bg-current opacity-70",
            this.props.className,
          )}
          style={{ width: this.props.size * 0.5, height: this.props.size * 0.5 }}
        />
      );
    }
    return this.props.children;
  }
}

export interface AnimatedEventIconProps {
  variant: EventIconVariant;
  size?: number;
  animating?: boolean;
  speed?: number;
  className?: string;
  strokeColor?: string;
  fillColor?: string;
  ariaLabel?: string;
}

export function AnimatedEventIcon({
  variant,
  size = 16,
  animating,
  speed,
  className,
  strokeColor = "currentColor",
  fillColor = "currentColor",
  ariaLabel,
}: AnimatedEventIconProps) {
  const config = EVENT_ICON_CONFIGS[variant];
  const isAnimating = animating ?? config.autoplay;
  const shouldLoop = isAnimating && config.loop;
  const resolvedSpeed = speed ?? config.speed;

  return (
    <span
      data-event-icon={variant}
      data-animating={isAnimating ? "true" : "false"}
      aria-label={ariaLabel}
      aria-hidden={ariaLabel ? undefined : true}
      role={ariaLabel ? "img" : undefined}
      className={cn("inline-flex shrink-0 items-center justify-center", className)}
      style={
        {
          width: size,
          height: size,
          "--ua-knockout": "var(--card, #0b0d12)",
        } as CSSProperties
      }
    >
      <IconErrorBoundary size={size}>
        <UseAnimations
          key={`${variant}-${isAnimating ? "play" : "rest"}`}
          animation={config.animation}
          interaction="loop"
          loop={shouldLoop}
          autoplay={isAnimating}
          speed={resolvedSpeed}
          size={size}
          strokeColor={strokeColor}
          fillColor={fillColor}
          aria-hidden="true"
        />
      </IconErrorBoundary>
    </span>
  );
}
