import type {
  AssistantChatMessageItem,
  UserChatMessageItem,
  WatchSessionState,
} from "../lib/sessionReducer";
import type { ReplyPhaseKind, ToolActivityItem } from "../types/events";

/**
 * Temporary placeholder auto-fade duration (seconds) after an assistant reply
 * completes and TTS finishes speaking. Flagged in tasks/021-smart-overlay.md
 * to be revisited and refined in later overlay interaction iterations.
 */
export const DEFAULT_OVERLAY_AUTO_FADE_SECONDS = 15;

export type OverlayHudMode =
  | "hidden"
  | "idle"
  | "recording"
  | "thinking"
  | "card";

export interface DerivedOverlayHudState {
  readonly mode: OverlayHudMode;
  readonly isPaused: boolean;
  readonly isMuted: boolean;
  readonly isSpeaking: boolean;
  readonly isStreaming: boolean;
  readonly recordingElapsedSeconds: number;
  readonly questionText: string | null;
  readonly activeTool: ToolActivityItem | null;
  readonly activePhase: ReplyPhaseKind | null;
  readonly reply: AssistantChatMessageItem | null;
  readonly remainingFadeSeconds: number | null;
  readonly fadeProgress: number | null;
}

export interface DeriveOverlayOptions {
  readonly nowEpochSeconds: number;
  readonly autoFadeSeconds?: number;
}

function findLatestUserMessage(
  state: WatchSessionState,
): UserChatMessageItem | null {
  for (let index = state.chatMessages.length - 1; index >= 0; index -= 1) {
    const entry = state.chatMessages[index];
    if (entry.kind === "user") {
      return entry;
    }
  }
  return null;
}

function findLatestAssistantMessage(
  state: WatchSessionState,
): AssistantChatMessageItem | null {
  for (let index = state.chatMessages.length - 1; index >= 0; index -= 1) {
    const entry = state.chatMessages[index];
    if (entry.kind === "assistant") {
      return entry;
    }
  }
  return null;
}

function findActiveToolActivity(
  reply: AssistantChatMessageItem | null,
): ToolActivityItem | null {
  if (!reply || reply.toolActivities.length === 0) {
    return null;
  }
  for (let index = reply.toolActivities.length - 1; index >= 0; index -= 1) {
    const activity = reply.toolActivities[index];
    if (activity.status === "started" || activity.status === "progress") {
      return activity;
    }
  }
  return reply.toolActivities[reply.toolActivities.length - 1] ?? null;
}

function resolveReplyReferenceEpoch(
  reply: AssistantChatMessageItem,
): number {
  if (
    typeof reply.completedAtEpoch === "number" &&
    Number.isFinite(reply.completedAtEpoch)
  ) {
    return reply.completedAtEpoch;
  }
  if (reply.timestampIso) {
    const parsedMilliseconds = Date.parse(reply.timestampIso);
    if (Number.isFinite(parsedMilliseconds)) {
      return parsedMilliseconds / 1000;
    }
  }
  return reply.timestampEpoch;
}

function isDismissedAfter(
  referenceEpoch: number | null,
  lastOverlayDismissEpoch: number | null,
): boolean {
  if (lastOverlayDismissEpoch === null) {
    return false;
  }
  if (referenceEpoch === null) {
    return true;
  }
  return lastOverlayDismissEpoch >= referenceEpoch;
}

export function deriveOverlayHudState(
  state: WatchSessionState,
  options: DeriveOverlayOptions,
): DerivedOverlayHudState {
  const autoFadeSeconds = Math.max(
    1,
    options.autoFadeSeconds ?? DEFAULT_OVERLAY_AUTO_FADE_SECONDS,
  );
  const nowEpochSeconds = options.nowEpochSeconds;
  const isPaused = state.status === "paused";
  const isMuted = state.tts.muted;
  const isSpeaking = Boolean(state.tts.stats?.is_speaking);

  const emptyBase: DerivedOverlayHudState = {
    mode: "hidden",
    isPaused,
    isMuted,
    isSpeaking,
    isStreaming: false,
    recordingElapsedSeconds: 0,
    questionText: null,
    activeTool: null,
    activePhase: null,
    reply: null,
    remainingFadeSeconds: null,
    fadeProgress: null,
  };

  if (!state.active) {
    return emptyBase;
  }

  // 1. Live microphone capture always takes highest visual priority.
  if (state.voice.state === "recording") {
    const startedEpoch = state.voice.started_at_epoch;
    const elapsedSeconds =
      startedEpoch !== null
        ? Math.max(0, nowEpochSeconds - startedEpoch)
        : Math.max(0, state.voice.duration_seconds ?? 0);
    return {
      ...emptyBase,
      mode: "recording",
      recordingElapsedSeconds: elapsedSeconds,
    };
  }

  const latestUser = findLatestUserMessage(state);
  const latestReply = findLatestAssistantMessage(state);
  const activeTool = findActiveToolActivity(latestReply);

  // 2. Speech transcription immediately transitions to "thinking" so perceived latency drops.
  if (state.voice.state === "transcribing") {
    return {
      ...emptyBase,
      mode: "thinking",
      questionText: state.voice.last_transcript ?? latestUser?.text ?? null,
    };
  }

  // 3. A user question was sent, waiting for the assistant reply to emit its first visible token.
  const waitingForReplyToLatestQuestion =
    latestUser !== null &&
    !isDismissedAfter(latestUser.timestampEpoch, state.lastOverlayDismissEpoch) &&
    (latestReply === null ||
      (latestReply.questionId !== latestUser.questionId &&
        latestReply.timestampEpoch < latestUser.timestampEpoch));

  if (waitingForReplyToLatestQuestion) {
    return {
      ...emptyBase,
      mode: "thinking",
      questionText: latestUser.text,
      activeTool,
    };
  }

  // 4. Streaming reply waiting for first text or running tools stays in "thinking".
  if (
    latestReply !== null &&
    latestReply.status === "streaming" &&
    !isDismissedAfter(
      resolveReplyReferenceEpoch(latestReply),
      state.lastOverlayDismissEpoch,
    )
  ) {
    const hasVisibleContent =
      latestReply.text.trim().length > 0 || latestReply.overlayScene !== null;
    if (!hasVisibleContent) {
      return {
        ...emptyBase,
        mode: "thinking",
        isStreaming: true,
        questionText:
          latestUser && latestReply.questionId === latestUser.questionId
            ? latestUser.text
            : null,
        activeTool,
        activePhase: latestReply.activePhase ?? "thinking",
        reply: latestReply,
      };
    }
    return {
      ...emptyBase,
      mode: "card",
      isStreaming: true,
      questionText:
        latestUser && latestReply.questionId === latestUser.questionId
          ? latestUser.text
          : null,
      activeTool,
      activePhase: latestReply.activePhase ?? "streaming_text",
      reply: latestReply,
      remainingFadeSeconds: autoFadeSeconds,
      fadeProgress: 1,
    };
  }

  // 5. Completed reply lingers while TTS speaks, then auto-fades after 15 seconds (temporary placeholder UX).
  if (
    latestReply !== null &&
    latestReply.status === "completed" &&
    (latestReply.text.trim().length > 0 || latestReply.overlayScene !== null)
  ) {
    const replyReferenceEpoch = resolveReplyReferenceEpoch(latestReply);
    if (!isDismissedAfter(replyReferenceEpoch, state.lastOverlayDismissEpoch)) {
      if (isSpeaking) {
        return {
          ...emptyBase,
          mode: "card",
          isSpeaking: true,
          reply: latestReply,
          remainingFadeSeconds: autoFadeSeconds,
          fadeProgress: 1,
        };
      }
      const elapsedSinceReply = Math.max(0, nowEpochSeconds - replyReferenceEpoch);
      if (elapsedSinceReply < autoFadeSeconds) {
        const remainingSeconds = Math.max(0, autoFadeSeconds - elapsedSinceReply);
        return {
          ...emptyBase,
          mode: "card",
          reply: latestReply,
          remainingFadeSeconds: remainingSeconds,
          fadeProgress: Math.max(0, Math.min(1, remainingSeconds / autoFadeSeconds)),
        };
      }
    }
  }

  // 6. Default Discord-style subtle presence icon while watching.
  return {
    ...emptyBase,
    mode: "idle",
  };
}
