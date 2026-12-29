import {
  translateMessage,
  type TranslationKey,
  type TranslationParams,
} from "../../i18n";
import type {
  ControllerSnapshotPayload,
  DecisionEventPayload,
  ReplyPhaseKind,
  SessionStatus,
  ToolActivityEventPayload,
} from "../../types/events";
import type { ActivityPulseDescriptor } from "./types";

export function makePulse(
  key: TranslationKey,
  params?: TranslationParams,
): { activityPulse: string; activityPulseDescriptor: ActivityPulseDescriptor } {
  const activityPulseDescriptor: ActivityPulseDescriptor = params
    ? { key, params }
    : { key };
  return {
    activityPulse: translateMessage("en", key, params),
    activityPulseDescriptor,
  };
}

export function describeReplyPhasePulse(
  phase: ReplyPhaseKind,
): ActivityPulseDescriptor {
  switch (phase) {
    case "capturing_frame":
      return { key: "pulse.phaseCapturing" };
    case "escalating_video":
      return { key: "pulse.phaseEscalatingVideo" };
    case "routing":
      return { key: "pulse.phaseRouting" };
    case "reasoning":
      return { key: "pulse.phaseReasoning" };
    case "synthesizing":
      return { key: "pulse.phaseSynthesizing" };
    case "streaming_text":
      return { key: "pulse.replyAgent" };
    case "thinking":
    default:
      return { key: "pulse.phaseThinking" };
  }
}

export function describeToolActivityPulse(
  payload: ToolActivityEventPayload,
): ActivityPulseDescriptor {
  if (payload.status === "started" || payload.status === "progress") {
    return { key: "pulse.toolStarted", params: { tool: payload.tool_name } };
  }
  if (payload.status === "failed") {
    return { key: "pulse.toolFailed", params: { tool: payload.tool_name } };
  }
  return { key: "pulse.toolCompleted", params: { tool: payload.tool_name } };
}

export function describeSnapshotActivityPulse(
  payload: ControllerSnapshotPayload,
): ActivityPulseDescriptor {
  if (!payload.active) {
    return {
      key: payload.status === "stopped" ? "pulse.watchEnded" : "pulse.noWindow",
    };
  }
  if (payload.status === "paused") {
    return { key: "pulse.paused" };
  }
  if (payload.status === "stopping") {
    return { key: "pulse.stopping" };
  }
  const latestFrame = payload.session?.last_frame_sequence;
  if (latestFrame !== null && latestFrame !== undefined) {
    return { key: "pulse.watchingFrame", params: { frame: latestFrame } };
  }
  return { key: "pulse.waitingFrames" };
}

export function describeStatusActivityPulse(
  status: SessionStatus,
  reason: string,
): ActivityPulseDescriptor {
  if (reason === "window_closed") {
    return { key: "pulse.windowClosed" };
  }
  if (reason === "capture_stopped") {
    return { key: "pulse.captureStopped" };
  }
  if (reason === "user_pause") {
    return { key: "pulse.paused" };
  }
  if (reason === "user_resume") {
    return { key: "pulse.resumed" };
  }
  if (reason === "user_stop") {
    return { key: "pulse.userStopped" };
  }
  if (reason === "server_shutdown") {
    return { key: "pulse.serverShutdown" };
  }
  if (status === "running") {
    return {
      key: reason === "started" ? "pulse.waitingFrames" : "pulse.watchingLive",
    };
  }
  if (status === "paused") {
    return { key: "pulse.paused" };
  }
  if (status === "stopping") {
    return { key: "pulse.stopping" };
  }
  if (status === "stopped") {
    return { key: "pulse.watchEnded" };
  }
  return { key: "pulse.noWindow" };
}

export function describeTickSkippedPulse(
  reason: string,
  frameSequence: number | null,
): ActivityPulseDescriptor {
  if (reason === "low_motion") {
    return frameSequence !== null
      ? { key: "pulse.lowMotionFrame", params: { frame: frameSequence } }
      : { key: "pulse.lowMotion" };
  }
  if (reason === "same_frame") {
    return frameSequence !== null
      ? { key: "pulse.sameFrameNum", params: { frame: frameSequence } }
      : { key: "pulse.sameFrame" };
  }
  if (reason === "no_frame" || reason === "no_frame_yet") {
    return { key: "pulse.waitingScreen" };
  }
  return { key: "pulse.tickSkipped", params: { reason } };
}

export function describeDecisionPulse(
  payload: DecisionEventPayload,
): ActivityPulseDescriptor {
  const frame = payload.frame_sequence;
  if (payload.effective_route === "none_silent") {
    return { key: "pulse.decisionSilent", params: { frame } };
  }
  if (payload.effective_route === "fast_companion") {
    return { key: "pulse.decisionFast", params: { frame } };
  }
  if (payload.effective_route === "tactical_advice") {
    return { key: "pulse.decisionTactical", params: { frame } };
  }
  return { key: "pulse.decisionStrong", params: { frame } };
}
