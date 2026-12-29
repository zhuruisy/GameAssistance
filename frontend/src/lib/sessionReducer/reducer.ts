import type { TranslationKey } from "../../i18n";
import type { MatchStatePayload, ToolActivityItem } from "../../types/events";
import {
  applySnapshotPayload,
  findStreamingAssistantMessage,
  findStreamingReplyId,
  resolveNextSpeakingEndedEpoch,
  upsertMessage,
  upsertToolActivity,
} from "./mappers";
import {
  describeDecisionPulse,
  describeReplyPhasePulse,
  describeStatusActivityPulse,
  describeTickSkippedPulse,
  describeToolActivityPulse,
  makePulse,
} from "./pulseDescriptors";
import type {
  ActivityPulseDescriptor,
  AssistantChatMessageItem,
  UserChatMessageItem,
  WatchSessionAction,
  WatchSessionState,
} from "./types";

export function watchSessionReducer(
  state: WatchSessionState,
  action: WatchSessionAction,
): WatchSessionState {
  if (action.type === "connection_state") {
    const nextAttempt = action.reconnectAttempt ?? state.reconnectAttempt;
    let nextDescriptor = state.activityPulseDescriptor;
    if (action.connectionState === "reconnecting") {
      nextDescriptor = {
        key: "pulse.reconnecting",
        params: { attempt: Math.max(1, nextAttempt) },
      };
    } else if (
      action.connectionState === "connecting" &&
      !state.hasReceivedSnapshot
    ) {
      nextDescriptor = { key: "pulse.connecting" };
    }
    return {
      ...state,
      connectionState: action.connectionState,
      reconnectAttempt: nextAttempt,
      ...makePulse(nextDescriptor.key, nextDescriptor.params),
    };
  }

  if (action.type === "dismiss_error") {
    return {
      ...state,
      lastError: null,
    };
  }

  if (action.type === "clear_chat") {
    const nextDescriptor: ActivityPulseDescriptor = state.active
      ? state.activityPulseDescriptor
      : { key: "pulse.chatCleared" };
    return {
      ...state,
      chatMessages: [],
      isReplyStreaming: false,
      activeReplyId: null,
      ...makePulse(nextDescriptor.key, nextDescriptor.params),
    };
  }

  if (action.type === "set_error") {
    return {
      ...state,
      lastError: action.error,
    };
  }

  if (action.type === "apply_snapshot") {
    return applySnapshotPayload(state, action.payload, state.lastEventId);
  }

  if (action.type === "apply_tts_status") {
    return {
      ...state,
      tts: action.payload,
      lastSpeakingEndedAtEpoch: resolveNextSpeakingEndedEpoch(
        state.tts,
        action.payload,
        state.lastSpeakingEndedAtEpoch,
        Date.now() / 1000,
      ),
    };
  }

  if (action.type === "apply_voice_status") {
    return {
      ...state,
      voice: action.payload,
    };
  }

  const envelope = action.envelope;
  const nextEventId = Math.max(state.lastEventId, envelope.event_id);

  switch (envelope.event_type) {
    case "snapshot":
      return applySnapshotPayload(state, envelope.payload, nextEventId);

    case "session_status": {
      const { status, reason } = envelope.payload;
      const isActiveStatus =
        status === "running" || status === "paused" || status === "stopping";
      const isFreshSessionStart = status === "running" && reason === "started";
      const streamingAssistant = findStreamingAssistantMessage(
        state.chatMessages,
      );
      const keepAgentStream =
        streamingAssistant !== null &&
        streamingAssistant.origin === "agent_chat";
      const shouldResetStreamingState =
        (status === "stopped" || status === "idle" || isFreshSessionStart) &&
        !keepAgentStream;

      const statusPulse = describeStatusActivityPulse(status, reason);
      return {
        ...state,
        lastEventId: nextEventId,
        active: isActiveStatus,
        status,
        ...makePulse(statusPulse.key, statusPulse.params),
        chatMessages: state.chatMessages,
        matchState: isFreshSessionStart ? null : state.matchState,
        notesMarkdown: isFreshSessionStart ? "" : state.notesMarkdown,
        lastStateUpdateFrame: isFreshSessionStart
          ? null
          : state.lastStateUpdateFrame,
        lastFrameSequence: isFreshSessionStart ? null : state.lastFrameSequence,
        lastDecision: isFreshSessionStart ? null : state.lastDecision,
        lastError: isFreshSessionStart ? null : state.lastError,
        isReplyStreaming: shouldResetStreamingState
          ? false
          : state.isReplyStreaming,
        activeReplyId: shouldResetStreamingState ? null : state.activeReplyId,
      };
    }

    case "tick_skipped": {
      const { reason, frame_sequence } = envelope.payload;
      const skippedPulse = describeTickSkippedPulse(reason, frame_sequence);
      return {
        ...state,
        lastEventId: nextEventId,
        lastFrameSequence:
          frame_sequence !== null ? frame_sequence : state.lastFrameSequence,
        ...makePulse(skippedPulse.key, skippedPulse.params),
      };
    }

    case "decision": {
      const payload = envelope.payload;
      const decisionPulse = describeDecisionPulse(payload);
      return {
        ...state,
        lastEventId: nextEventId,
        lastDecision: payload,
        lastFrameSequence: payload.frame_sequence,
        ...makePulse(decisionPulse.key, decisionPulse.params),
      };
    }

    case "user_message": {
      const payload = envelope.payload;
      const userMessage: UserChatMessageItem = {
        itemId: `q-${payload.question_id}`,
        kind: "user",
        questionId: payload.question_id,
        text: payload.text,
        tier: payload.tier,
        frameSequence: payload.frame_sequence,
        inputSource: payload.input_source === "voice" ? "voice" : "text",
        timestampEpoch: envelope.timestamp_epoch,
        timestampIso: envelope.timestamp_iso,
      };
      const userAskPulseKey: TranslationKey =
        payload.tier === "agent"
          ? state.active
            ? "pulse.userAskAgentActive"
            : "pulse.userAskAgentIdle"
          : "pulse.userAskScreen";
      return {
        ...state,
        lastEventId: nextEventId,
        lastFrameSequence:
          payload.frame_sequence !== null && payload.frame_sequence > 0
            ? payload.frame_sequence
            : state.lastFrameSequence,
        chatMessages: upsertMessage(state.chatMessages, userMessage),
        lastOverlayDismissEpoch: null,
        lastSpeakingEndedAtEpoch: null,
        ...makePulse(userAskPulseKey),
      };
    }

    case "tool_activity": {
      const payload = envelope.payload;
      const targetItemId = `r-${payload.reply_id}`;
      const targetIndex = state.chatMessages.findIndex(
        (entry) => entry.itemId === targetItemId,
      );
      let nextMessages = state.chatMessages;
      if (targetIndex !== -1) {
        const targetItem = state.chatMessages[targetIndex];
        if (targetItem.kind === "assistant") {
          const activityItem: ToolActivityItem = {
            call_id: payload.call_id,
            tool_name: payload.tool_name,
            status: payload.status,
            sub_step: payload.sub_step ?? null,
            arguments_summary: payload.arguments_summary,
            result_summary: payload.result_summary,
            latency_seconds: payload.latency_seconds,
          };
          nextMessages = state.chatMessages.slice();
          nextMessages[targetIndex] = {
            ...targetItem,
            toolActivities: upsertToolActivity(
              targetItem.toolActivities,
              activityItem,
            ),
          };
        }
      }
      const toolPulse = describeToolActivityPulse(payload);
      return {
        ...state,
        lastEventId: nextEventId,
        chatMessages: nextMessages,
        ...makePulse(toolPulse.key, toolPulse.params),
      };
    }

    case "reply_started": {
      const payload = envelope.payload;
      const targetItemId = `r-${payload.reply_id}`;
      const existing = state.chatMessages.find(
        (entry) => entry.itemId === targetItemId,
      );
      const existingAssistant =
        existing && existing.kind === "assistant" ? existing : null;
      const assistantMessage: AssistantChatMessageItem = {
        itemId: targetItemId,
        kind: "assistant",
        replyId: payload.reply_id,
        origin: payload.origin,
        questionId: payload.question_id,
        route: payload.route,
        tier: payload.tier,
        frameSequence: payload.frame_sequence,
        text: existingAssistant ? existingAssistant.text : "",
        status: "streaming",
        activePhase: existingAssistant?.activePhase ?? "thinking",
        phaseDetail: existingAssistant?.phaseDetail ?? null,
        model: null,
        usedVideoEscalation: payload.used_video_escalation,
        sceneToFirstTextSeconds: null,
        sceneToDoneSeconds: null,
        llmTotalSeconds: null,
        tokens: null,
        toolActivities: existingAssistant
          ? existingAssistant.toolActivities
          : [],
        overlayScene: existingAssistant
          ? existingAssistant.overlayScene
          : null,
        overlayUpdatedAtEpoch: existingAssistant?.overlayUpdatedAtEpoch ?? null,
        overlayDismissed: existingAssistant?.overlayDismissed ?? false,
        timestampEpoch: envelope.timestamp_epoch,
        timestampIso: envelope.timestamp_iso,
      };
      let replyStartKey: TranslationKey = "pulse.replyCompanion";
      if (payload.origin === "agent_chat") {
        replyStartKey = "pulse.replyAgent";
      } else if (payload.origin === "user_ask") {
        replyStartKey = "pulse.replyUserAsk";
      } else if (payload.route === "strong_advice") {
        replyStartKey = "pulse.replyCoach";
      } else if (payload.route === "tactical_advice") {
        replyStartKey = "pulse.replyTactical";
      }
      return {
        ...state,
        lastEventId: nextEventId,
        lastFrameSequence:
          payload.frame_sequence > 0
            ? payload.frame_sequence
            : state.lastFrameSequence,
        chatMessages: upsertMessage(state.chatMessages, assistantMessage),
        isReplyStreaming: true,
        activeReplyId: payload.reply_id,
        lastOverlayDismissEpoch: null,
        lastSpeakingEndedAtEpoch: null,
        ...makePulse(replyStartKey),
      };
    }

    case "reply_phase": {
      const payload = envelope.payload;
      const targetItemId = `r-${payload.reply_id}`;
      const targetIndex = state.chatMessages.findIndex(
        (entry) => entry.itemId === targetItemId,
      );
      let nextMessages = state.chatMessages;
      if (targetIndex !== -1) {
        const targetItem = state.chatMessages[targetIndex];
        if (targetItem.kind === "assistant" && targetItem.status === "streaming") {
          nextMessages = state.chatMessages.slice();
          nextMessages[targetIndex] = {
            ...targetItem,
            activePhase: payload.phase,
            phaseDetail: payload.detail || null,
          };
        }
      }
      const phasePulse = describeReplyPhasePulse(payload.phase);
      return {
        ...state,
        lastEventId: nextEventId,
        chatMessages: nextMessages,
        ...makePulse(phasePulse.key, phasePulse.params),
      };
    }

    case "reply_delta": {
      const payload = envelope.payload;
      const targetItemId = `r-${payload.reply_id}`;
      const targetIndex = state.chatMessages.findIndex(
        (entry) => entry.itemId === targetItemId,
      );
      if (targetIndex === -1) {
        return {
          ...state,
          lastEventId: nextEventId,
        };
      }
      const targetItem = state.chatMessages[targetIndex];
      if (targetItem.kind !== "assistant") {
        return {
          ...state,
          lastEventId: nextEventId,
        };
      }
      const nextMessages = state.chatMessages.slice();
      nextMessages[targetIndex] = {
        ...targetItem,
        activePhase: "streaming_text",
        text: `${targetItem.text}${payload.text}`,
      };
      return {
        ...state,
        lastEventId: nextEventId,
        chatMessages: nextMessages,
        isReplyStreaming: true,
        activeReplyId: payload.reply_id,
      };
    }

    case "reply_completed": {
      const payload = envelope.payload;
      const targetItemId = `r-${payload.reply_id}`;
      const existing = state.chatMessages.find(
        (entry) => entry.itemId === targetItemId,
      );
      const existingAssistant =
        existing && existing.kind === "assistant" ? existing : null;
      const completedItem: AssistantChatMessageItem = {
        itemId: targetItemId,
        kind: "assistant",
        replyId: payload.reply_id,
        origin: payload.origin,
        questionId: payload.question_id,
        route: payload.route,
        tier: payload.tier,
        frameSequence: payload.frame_sequence,
        text: payload.text,
        status: "completed",
        activePhase: null,
        phaseDetail: null,
        model: payload.model,
        usedVideoEscalation: payload.used_video_escalation,
        sceneToFirstTextSeconds: payload.scene_to_first_text_seconds,
        sceneToDoneSeconds: payload.scene_to_done_seconds,
        llmTotalSeconds: payload.llm_total_seconds,
        tokens: payload.tokens,
        toolActivities: existingAssistant
          ? existingAssistant.toolActivities
          : [],
        overlayScene: existingAssistant
          ? existingAssistant.overlayScene
          : null,
        overlayUpdatedAtEpoch: existingAssistant?.overlayUpdatedAtEpoch ?? null,
        overlayDismissed: existingAssistant?.overlayDismissed ?? false,
        timestampEpoch:
          existing?.timestampEpoch ?? envelope.timestamp_epoch,
        timestampIso: existing?.timestampIso ?? envelope.timestamp_iso,
        completedAtEpoch: envelope.timestamp_epoch,
      };
      const nextMessages = upsertMessage(state.chatMessages, completedItem);
      const remainingStreamingId = findStreamingReplyId(nextMessages);
      let completedPulse: ActivityPulseDescriptor;
      if (payload.origin === "agent_chat") {
        completedPulse =
          state.active && payload.frame_sequence > 0
            ? {
                key: "pulse.replyAgentDoneFrame",
                params: { frame: payload.frame_sequence },
              }
            : { key: "pulse.replyAgentDone" };
      } else if (payload.origin === "user_ask") {
        completedPulse = {
          key: "pulse.replyAskDone",
          params: { frame: payload.frame_sequence },
        };
      } else {
        completedPulse = {
          key: "pulse.watchingFrame",
          params: { frame: payload.frame_sequence },
        };
      }
      return {
        ...state,
        lastEventId: nextEventId,
        lastFrameSequence:
          payload.frame_sequence > 0
            ? payload.frame_sequence
            : state.lastFrameSequence,
        chatMessages: nextMessages,
        isReplyStreaming: remainingStreamingId !== null,
        activeReplyId: remainingStreamingId,
        ...makePulse(completedPulse.key, completedPulse.params),
      };
    }

    case "reply_cancelled": {
      const payload = envelope.payload;
      const targetItemId = `r-${payload.reply_id}`;
      const targetIndex = state.chatMessages.findIndex(
        (entry) => entry.itemId === targetItemId,
      );
      let nextMessages = state.chatMessages;
      if (targetIndex !== -1) {
        const targetItem = state.chatMessages[targetIndex];
        if (targetItem.kind === "assistant") {
          nextMessages = state.chatMessages.slice();
          nextMessages[targetIndex] = {
            ...targetItem,
            status: "cancelled",
            activePhase: null,
            phaseDetail: null,
            overlayDismissed: true,
            text: payload.partial_text,
          };
        }
      }
      const remainingStreamingId = findStreamingReplyId(nextMessages);
      return {
        ...state,
        lastEventId: nextEventId,
        chatMessages: nextMessages,
        isReplyStreaming: remainingStreamingId !== null,
        activeReplyId: remainingStreamingId,
        lastOverlayDismissEpoch: envelope.timestamp_epoch,
        ...makePulse("pulse.replyCancelled"),
      };
    }

    case "state_updated": {
      const payload = envelope.payload;
      const baseMatchState = payload.match_state ?? state.matchState;
      const nextMatchState: MatchStatePayload = baseMatchState
        ? {
            ...baseMatchState,
            notes: {
              ...baseMatchState.notes,
              markdown: payload.notes_markdown,
              frame_sequence: payload.frame_sequence,
              updated_at_epoch:
                baseMatchState.notes.updated_at_epoch ??
                envelope.timestamp_epoch,
              updated_at_iso:
                baseMatchState.notes.updated_at_iso ?? envelope.timestamp_iso,
              age_seconds: baseMatchState.notes.age_seconds ?? 0,
            },
          }
        : {
            game_slug: state.gameSlug ?? "unknown",
            max_notes_chars: 320,
            structured_fields: {},
            notes: {
              markdown: payload.notes_markdown,
              frame_sequence: payload.frame_sequence,
              updated_at_epoch: envelope.timestamp_epoch,
              updated_at_iso: envelope.timestamp_iso,
              age_seconds: 0,
            },
          };
      return {
        ...state,
        lastEventId: nextEventId,
        matchState: nextMatchState,
        notesMarkdown: payload.notes_markdown,
        lastStateUpdateFrame: payload.frame_sequence,
        lastFrameSequence:
          payload.frame_sequence > 0
            ? payload.frame_sequence
            : state.lastFrameSequence,
        ...makePulse("pulse.stateUpdated", { frame: payload.frame_sequence }),
      };
    }

    case "tts_status":
      return {
        ...state,
        lastEventId: nextEventId,
        tts: envelope.payload,
        lastSpeakingEndedAtEpoch: resolveNextSpeakingEndedEpoch(
          state.tts,
          envelope.payload,
          state.lastSpeakingEndedAtEpoch,
          envelope.timestamp_epoch,
        ),
      };

    case "voice_status": {
      const payload = envelope.payload;
      let nextDescriptor = state.activityPulseDescriptor;
      if (payload.state === "recording") {
        nextDescriptor = { key: "pulse.voiceRecording" };
      } else if (payload.state === "transcribing") {
        nextDescriptor = { key: "pulse.voiceTranscribing" };
      } else if (payload.state === "error" && payload.error_message) {
        nextDescriptor = {
          key: "pulse.voiceError",
          params: { message: payload.error_message },
        };
      }
      return {
        ...state,
        lastEventId: nextEventId,
        voice: payload,
        lastOverlayDismissEpoch:
          payload.state === "recording"
            ? null
            : state.lastOverlayDismissEpoch,
        ...makePulse(nextDescriptor.key, nextDescriptor.params),
      };
    }

    case "settings_updated":
      return {
        ...state,
        lastEventId: nextEventId,
        settingsSnapshot: envelope.payload,
      };

    case "overlay_scene": {
      const payload = envelope.payload;
      const targetItemId = `r-${payload.reply_id}`;
      const targetIndex = state.chatMessages.findIndex(
        (entry) => entry.itemId === targetItemId,
      );
      let nextMessages = state.chatMessages;
      let shouldClearDismiss = false;
      if (targetIndex !== -1) {
        const targetItem = state.chatMessages[targetIndex];
        if (targetItem.kind === "assistant" && targetItem.status !== "cancelled") {
          nextMessages = state.chatMessages.slice();
          nextMessages[targetIndex] = {
            ...targetItem,
            overlayScene: payload,
            overlayUpdatedAtEpoch: envelope.timestamp_epoch,
            overlayDismissed: false,
          };
          shouldClearDismiss = true;
        }
      }
      return {
        ...state,
        lastEventId: nextEventId,
        chatMessages: nextMessages,
        lastOverlayDismissEpoch: shouldClearDismiss
          ? null
          : state.lastOverlayDismissEpoch,
      };
    }

    case "overlay_dismiss": {
      let nextMessages = state.chatMessages;
      for (let index = state.chatMessages.length - 1; index >= 0; index -= 1) {
        const entry = state.chatMessages[index];
        if (entry.kind === "assistant" && entry.status !== "cancelled") {
          nextMessages = state.chatMessages.slice();
          nextMessages[index] = {
            ...entry,
            overlayDismissed: true,
          };
          break;
        }
      }
      return {
        ...state,
        lastEventId: nextEventId,
        chatMessages: nextMessages,
        lastOverlayDismissEpoch: envelope.timestamp_epoch,
      };
    }

    case "session_error": {
      const payload = envelope.payload;
      const nextDescriptor: ActivityPulseDescriptor = payload.recoverable
        ? state.activityPulseDescriptor
        : { key: "pulse.fatalError", params: { message: payload.message } };
      return {
        ...state,
        lastEventId: nextEventId,
        lastError: {
          stage: payload.stage,
          message: payload.message,
          recoverable: payload.recoverable,
          timestampIso: envelope.timestamp_iso,
          eventId: envelope.event_id,
        },
        ...makePulse(nextDescriptor.key, nextDescriptor.params),
      };
    }

    default:
      return state;
  }
}
