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
export const COMPACT_TIMER_COLLAPSE_SECONDS = 8;
export const TIMER_READY_HOLD_SECONDS = 5;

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
  readonly isCompactTimer: boolean;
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
    isCompactTimer: false,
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
    !latestReply.overlayDismissed &&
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
        isSpeaking,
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
      isSpeaking,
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

  // 5. Completed reply lingers with policy-aware lifetime (pinned timers, ephemeral, reference_card, scene_bound, or standard 15s).
  if (
    latestReply !== null &&
    latestReply.status === "completed" &&
    !latestReply.overlayDismissed &&
    (latestReply.text.trim().length > 0 || latestReply.overlayScene !== null)
  ) {
    const replyReferenceEpoch = Math.max(
      resolveReplyReferenceEpoch(latestReply),
      typeof latestReply.overlayUpdatedAtEpoch === "number" &&
        Number.isFinite(latestReply.overlayUpdatedAtEpoch)
        ? latestReply.overlayUpdatedAtEpoch
        : 0,
    );
    const speechEndAnchorEpoch =
      typeof state.lastSpeakingEndedAtEpoch === "number" &&
      Number.isFinite(state.lastSpeakingEndedAtEpoch) &&
      state.lastSpeakingEndedAtEpoch >= latestReply.timestampEpoch
        ? state.lastSpeakingEndedAtEpoch
        : 0;
    const fadeAnchorEpoch = Math.max(replyReferenceEpoch, speechEndAnchorEpoch);

    if (!isDismissedAfter(replyReferenceEpoch, state.lastOverlayDismissEpoch)) {
      const overlayScene = latestReply.overlayScene;
      const isPinnedCountdown =
        overlayScene?.persistence_policy === "pinned_countdown" ||
        overlayScene?.card?.card_type === "countdown_timers";
      const effectiveSceneFadeSeconds = Math.max(
        1,
        overlayScene?.auto_fade_seconds ?? autoFadeSeconds,
      );

      if (
        isPinnedCountdown &&
        overlayScene?.card?.card_type === "countdown_timers" &&
        overlayScene.card.timers.length > 0
      ) {
        const latestTimerExpiryEpoch = overlayScene.card.timers.reduce(
          (maxExpiry, timer) =>
            Math.max(maxExpiry, timer.started_at_epoch + timer.duration_seconds),
          0,
        );
        const holdUntilEpoch = latestTimerExpiryEpoch + TIMER_READY_HOLD_SECONDS;
        if (nowEpochSeconds < holdUntilEpoch) {
          const elapsedSinceFadeAnchor = Math.max(
            0,
            nowEpochSeconds - fadeAnchorEpoch,
          );
          const shouldCollapseCompact =
            !isSpeaking && elapsedSinceFadeAnchor >= COMPACT_TIMER_COLLAPSE_SECONDS;
          return {
            ...emptyBase,
            mode: "card",
            isSpeaking,
            isCompactTimer: shouldCollapseCompact,
            reply: latestReply,
            remainingFadeSeconds: Math.max(0, holdUntilEpoch - nowEpochSeconds),
            fadeProgress: null,
          };
        }
      } else {
        if (isSpeaking) {
          return {
            ...emptyBase,
            mode: "card",
            isSpeaking: true,
            reply: latestReply,
            remainingFadeSeconds: effectiveSceneFadeSeconds,
            fadeProgress: 1,
          };
        }
        const elapsedSinceFadeAnchor = Math.max(
          0,
          nowEpochSeconds - fadeAnchorEpoch,
        );
        if (elapsedSinceFadeAnchor < effectiveSceneFadeSeconds) {
          const remainingSeconds = Math.max(
            0,
            effectiveSceneFadeSeconds - elapsedSinceFadeAnchor,
          );
          return {
            ...emptyBase,
            mode: "card",
            reply: latestReply,
            remainingFadeSeconds: remainingSeconds,
            fadeProgress: Math.max(
              0,
              Math.min(1, remainingSeconds / effectiveSceneFadeSeconds),
            ),
          };
        }
      }
    }
  }

  // 6. Default Discord-style subtle presence icon while watching.
  return {
    ...emptyBase,
    mode: "idle",
  };
}
