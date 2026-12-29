import type { TranslateFn } from "../i18n";
import type {
  AssistantChatMessageItem,
  WatchSessionState,
} from "./sessionReducer";
import type { DerivedOverlayHudState } from "../overlay/overlayState";
import type {
  ReplyPhaseKind,
  ToolActivityItem,
} from "../types/events";

export type EventIconVariant =
  // Session & Companion states
  | "watching_live"
  | "watching_low_motion"
  | "watching_paused"
  | "watching_idle"
  | "connecting"
  | "decision_evaluating"
  | "state_updating"
  | "error_alert"
  // Voice & TTS states
  | "voice_recording"
  | "voice_transcribing"
  | "tts_speaking"
  // Reply lifecycle phases (reply_phase SSE)
  | "phase_capturing"
  | "phase_video"
  | "phase_routing"
  | "phase_thinking"
  | "phase_reasoning"
  | "phase_synthesizing"
  | "phase_streaming"
  // Tool & sub-step activities (tool_activity SSE)
  | "tool_web_search"
  | "tool_verify_sources"
  | "tool_wiki_draft"
  | "tool_wiki_files"
  | "tool_state_log"
  | "tool_inspect_frame"
  | "tool_inspect_video"
  | "tool_bootstrap_roster"
  | "tool_ocr_scan"
  | "tool_ocr_calibrate"
  | "tool_overlay_locate"
  | "tool_overlay_zoom"
  | "tool_overlay_present"
  | "tool_session_control"
  | "tool_completed"
  | "tool_failed";

export function isRunningToolStatus(status: ToolActivityItem["status"]): boolean {
  return status === "started" || status === "progress";
}

export function getLocalizedToolLabel(
  toolName: string,
  t: TranslateFn,
): string | null {
  switch (toolName) {
    case "web_search_game_info":
      return t("chat.tool.web_search_game_info");
    case "build_or_update_game_wiki":
      return t("chat.tool.build_or_update_game_wiki");
    case "read_game_knowledge":
      return t("chat.tool.read_game_knowledge");
    case "get_watch_status_and_state":
      return t("chat.tool.get_watch_status_and_state");
    case "inspect_live_game_media":
      return t("chat.tool.inspect_live_game_media");
    case "bootstrap_match_roster_and_state":
      return t("chat.tool.bootstrap_match_roster_and_state");
    case "calibrate_game_hud_ocr":
      return t("chat.tool.calibrate_game_hud_ocr");
    case "control_watch_session":
      return t("chat.tool.control_watch_session");
    case "present_smart_overlay":
      return t("chat.tool.present_smart_overlay");
    case "present_guided_overlay_playbook":
      return t("chat.tool.present_guided_overlay_playbook");
    default:
      return null;
  }
}

export function getLocalizedToolSubStepLabel(
  subStep: string | null | undefined,
  t: TranslateFn,
): string | null {
  switch (subStep) {
    case "searching_web":
      return t("chat.toolStep.searching_web");
    case "verifying_sources":
      return t("chat.toolStep.verifying_sources");
    case "drafting_wiki":
      return t("chat.toolStep.drafting_wiki");
    case "saving_wiki":
      return t("chat.toolStep.saving_wiki");
    case "reading_wiki":
      return t("chat.toolStep.reading_wiki");
    case "reading_state":
      return t("chat.toolStep.reading_state");
    case "capturing_frame":
      return t("chat.toolStep.capturing_frame");
    case "analyzing_frame":
      return t("chat.toolStep.analyzing_frame");
    case "exporting_clip":
      return t("chat.toolStep.exporting_clip");
    case "analyzing_clip":
      return t("chat.toolStep.analyzing_clip");
    case "locking_roster":
      return t("chat.toolStep.locking_roster");
    case "detecting_ocr_boxes":
      return t("chat.toolStep.detecting_ocr_boxes");
    case "claiming_hud_regions":
      return t("chat.toolStep.claiming_hud_regions");
    case "locating_targets":
      return t("chat.toolStep.locating_targets");
    case "zoom_refining":
      return t("chat.toolStep.zoom_refining");
    case "hydrating_overlay":
      return t("chat.toolStep.hydrating_overlay");
    case "controlling_session":
      return t("chat.toolStep.controlling_session");
    default:
      return null;
  }
}

export function getLocalizedPhaseLabel(
  phase: ReplyPhaseKind | null | undefined,
  t: TranslateFn,
): string {
  switch (phase) {
    case "capturing_frame":
      return t("phase.capturing_frame");
    case "escalating_video":
      return t("phase.escalating_video");
    case "routing":
      return t("phase.routing");
    case "reasoning":
      return t("phase.reasoning");
    case "synthesizing":
      return t("phase.synthesizing");
    case "streaming_text":
      return t("phase.streaming_text");
    case "thinking":
    default:
      return t("phase.thinking");
  }
}

export function resolvePhaseIconVariant(
  phase: ReplyPhaseKind | null | undefined,
): EventIconVariant {
  switch (phase) {
    case "capturing_frame":
      return "phase_capturing";
    case "escalating_video":
      return "phase_video";
    case "routing":
      return "phase_routing";
    case "reasoning":
      return "phase_reasoning";
    case "synthesizing":
      return "phase_synthesizing";
    case "streaming_text":
      return "phase_streaming";
    case "thinking":
    default:
      return "phase_thinking";
  }
}

export function resolveToolActivityIconVariant(
  activity: Pick<ToolActivityItem, "tool_name" | "status" | "sub_step">,
): EventIconVariant {
  if (activity.status === "completed") {
    return "tool_completed";
  }
  if (activity.status === "failed") {
    return "tool_failed";
  }

  switch (activity.sub_step) {
    case "searching_web":
      return "tool_web_search";
    case "verifying_sources":
      return "tool_verify_sources";
    case "drafting_wiki":
      return "tool_wiki_draft";
    case "saving_wiki":
    case "reading_wiki":
      return "tool_wiki_files";
    case "reading_state":
      return "tool_state_log";
    case "capturing_frame":
      return "phase_capturing";
    case "analyzing_frame":
      return "tool_inspect_frame";
    case "exporting_clip":
    case "analyzing_clip":
      return "tool_inspect_video";
    case "locking_roster":
      return "tool_bootstrap_roster";
    case "detecting_ocr_boxes":
      return "tool_ocr_scan";
    case "claiming_hud_regions":
      return "tool_ocr_calibrate";
    case "locating_targets":
      return "tool_overlay_locate";
    case "zoom_refining":
      return "tool_overlay_zoom";
    case "hydrating_overlay":
      return "tool_overlay_present";
    case "controlling_session":
      return "tool_session_control";
    default:
      break;
  }

  switch (activity.tool_name) {
    case "web_search_game_info":
      return "tool_web_search";
    case "build_or_update_game_wiki":
      return "tool_wiki_draft";
    case "read_game_knowledge":
      return "tool_wiki_files";
    case "get_watch_status_and_state":
      return "tool_state_log";
    case "inspect_live_game_media":
      return "tool_inspect_frame";
    case "bootstrap_match_roster_and_state":
      return "tool_bootstrap_roster";
    case "calibrate_game_hud_ocr":
      return "tool_ocr_scan";
    case "control_watch_session":
      return "tool_session_control";
    case "present_smart_overlay":
    case "present_guided_overlay_playbook":
      return "tool_overlay_present";
    default:
      return "phase_thinking";
  }
}

export function resolveAssistantPhaseIconVariant(
  reply: Pick<
    AssistantChatMessageItem,
    "status" | "activePhase" | "toolActivities"
  >,
): EventIconVariant {
  if (reply.status === "cancelled") {
    return "tool_failed";
  }
  if (reply.status !== "streaming") {
    return "tool_completed";
  }
  for (let index = reply.toolActivities.length - 1; index >= 0; index -= 1) {
    const candidate = reply.toolActivities[index];
    if (isRunningToolStatus(candidate.status)) {
      return resolveToolActivityIconVariant(candidate);
    }
  }
  return resolvePhaseIconVariant(reply.activePhase);
}

export function resolveOverlayThinkingPresentation(
  state: WatchSessionState,
  hud: DerivedOverlayHudState,
  t: TranslateFn,
): { variant: EventIconVariant; label: string } {
  if (state.voice.state === "transcribing") {
    return {
      variant: "voice_transcribing",
      label: t("overlay.transcribing"),
    };
  }
  if (hud.activeTool && isRunningToolStatus(hud.activeTool.status)) {
    const toolLabel =
      getLocalizedToolLabel(hud.activeTool.tool_name, t) ??
      t("overlay.toolFallback", { tool: hud.activeTool.tool_name });
    const subStepLabel = getLocalizedToolSubStepLabel(hud.activeTool.sub_step, t);
    return {
      variant: resolveToolActivityIconVariant(hud.activeTool),
      label: subStepLabel ? `${toolLabel} · ${subStepLabel}` : toolLabel,
    };
  }
  const activePhase = hud.activePhase ?? hud.reply?.activePhase ?? "thinking";
  return {
    variant: resolvePhaseIconVariant(activePhase),
    label: getLocalizedPhaseLabel(activePhase, t),
  };
}

export function resolveActivityPulseIconVariant(
  state: WatchSessionState,
): { variant: EventIconVariant; animating: boolean } {
  const pulseKey = state.activityPulseDescriptor.key;

  if (
    state.connectionState === "connecting" ||
    state.connectionState === "reconnecting" ||
    pulseKey === "pulse.connecting" ||
    pulseKey === "pulse.reconnecting"
  ) {
    return { variant: "connecting", animating: true };
  }

  switch (pulseKey) {
    case "pulse.voiceRecording":
      return { variant: "voice_recording", animating: true };
    case "pulse.voiceTranscribing":
      return { variant: "voice_transcribing", animating: true };
    case "pulse.voiceError":
    case "pulse.fatalError":
    case "pulse.toolFailed":
      return { variant: "error_alert", animating: false };
    case "pulse.phaseCapturing":
      return { variant: "phase_capturing", animating: true };
    case "pulse.phaseEscalatingVideo":
      return { variant: "phase_video", animating: true };
    case "pulse.phaseRouting":
      return { variant: "phase_routing", animating: true };
    case "pulse.phaseReasoning":
      return { variant: "phase_reasoning", animating: true };
    case "pulse.phaseSynthesizing":
      return { variant: "phase_synthesizing", animating: true };
    case "pulse.phaseThinking":
    case "pulse.userAskAgentActive":
    case "pulse.userAskAgentIdle":
    case "pulse.userAskScreen":
      return { variant: "phase_thinking", animating: true };
    case "pulse.toolStarted": {
      const toolName = String(state.activityPulseDescriptor.params?.tool ?? "");
      return {
        variant: resolveToolActivityIconVariant({
          tool_name: toolName,
          status: "started",
          sub_step: null,
        }),
        animating: true,
      };
    }
    case "pulse.toolCompleted":
      return { variant: "tool_completed", animating: false };
    case "pulse.replyCompanion":
    case "pulse.replyAgent":
    case "pulse.replyUserAsk":
    case "pulse.replyCoach":
    case "pulse.replyTactical":
      return { variant: "phase_streaming", animating: true };
    case "pulse.decisionFast":
    case "pulse.decisionTactical":
    case "pulse.decisionStrong":
      return { variant: "decision_evaluating", animating: true };
    case "pulse.stateUpdated":
      return { variant: "state_updating", animating: false };
    case "pulse.lowMotion":
    case "pulse.lowMotionFrame":
    case "pulse.sameFrame":
    case "pulse.sameFrameNum":
      return { variant: "watching_low_motion", animating: false };
    case "pulse.paused":
      return { variant: "watching_paused", animating: false };
    default:
      break;
  }

  if (!state.active) {
    return { variant: "watching_idle", animating: false };
  }
  if (state.status === "paused") {
    return { variant: "watching_paused", animating: false };
  }
  return { variant: "watching_live", animating: true };
}
