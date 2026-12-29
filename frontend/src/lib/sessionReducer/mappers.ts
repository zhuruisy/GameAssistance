import type {
  ChatHistoryItem,
  ControllerSnapshotPayload,
  ToolActivityItem,
  TTSStatusPayload,
  TurnPayload,
} from "../../types/events";
import { describeSnapshotActivityPulse, makePulse } from "./pulseDescriptors";
import {
  DEFAULT_TTS_STATUS,
  DEFAULT_VOICE_STATUS,
  type AssistantChatMessageItem,
  type ChatMessageItem,
  type WatchSessionState,
} from "./types";

export function resolveNextSpeakingEndedEpoch(
  previousTts: TTSStatusPayload,
  incomingTts: TTSStatusPayload,
  previousEndedEpoch: number | null,
  eventEpoch: number,
): number | null {
  const wasSpeaking = Boolean(previousTts.stats?.is_speaking);
  const isNowSpeaking = Boolean(incomingTts.stats?.is_speaking);
  if (wasSpeaking && !isNowSpeaking) {
    return eventEpoch;
  }
  return previousEndedEpoch;
}

export function mapChatHistoryItem(item: ChatHistoryItem): ChatMessageItem {
  if (item.kind === "user") {
    return {
      itemId: item.item_id,
      kind: "user",
      questionId: item.question_id,
      text: item.text,
      tier: item.tier,
      frameSequence: item.frame_sequence,
      inputSource: item.input_source === "voice" ? "voice" : "text",
      timestampEpoch: item.timestamp_epoch,
      timestampIso: item.timestamp_iso,
    };
  }
  return {
    itemId: item.item_id,
    kind: "assistant",
    replyId: item.reply_id,
    origin: item.origin,
    questionId: item.question_id,
    route: item.route,
    tier: item.tier,
    frameSequence: item.frame_sequence,
    text: item.text,
    status: item.status,
    activePhase: null,
    phaseDetail: null,
    model: item.model,
    usedVideoEscalation: item.used_video_escalation,
    sceneToFirstTextSeconds: item.scene_to_first_text_seconds,
    sceneToDoneSeconds: null,
    llmTotalSeconds: item.llm_total_seconds,
    tokens: null,
    toolActivities: item.tool_activities
      ? item.tool_activities.map((activity) => ({ ...activity }))
      : [],
    overlayScene: item.overlay_scene ?? null,
    overlayUpdatedAtEpoch: item.overlay_scene ? item.timestamp_epoch : null,
    timestampEpoch: item.timestamp_epoch,
    timestampIso: item.timestamp_iso,
  };
}

export function mapFallbackRecentTurns(
  turns: TurnPayload[],
  startedAtEpoch: number | null,
): ChatMessageItem[] {
  const baseEpoch = startedAtEpoch ?? 0;
  return turns.map((turn, turnIndex) => {
    if (turn.role === "user") {
      return {
        itemId: `turn-u-${turnIndex + 1}`,
        kind: "user",
        questionId: turnIndex + 1,
        text: turn.text,
        tier: "medium",
        frameSequence: null,
        inputSource: "text",
        timestampEpoch: baseEpoch,
        timestampIso: null,
      };
    }
    return {
      itemId: `turn-a-${turnIndex + 1}`,
      kind: "assistant",
      replyId: turnIndex + 1,
      origin: "proactive",
      questionId: null,
      route: "fast_companion",
      tier: "fast",
      frameSequence: 0,
      text: turn.text,
      status: "completed",
      activePhase: null,
      phaseDetail: null,
      model: null,
      usedVideoEscalation: false,
      sceneToFirstTextSeconds: null,
      sceneToDoneSeconds: null,
      llmTotalSeconds: null,
      tokens: null,
      toolActivities: [],
      overlayScene: null,
      timestampEpoch: baseEpoch,
      timestampIso: null,
    };
  });
}

export function findStreamingAssistantMessage(
  chatMessages: ChatMessageItem[],
): AssistantChatMessageItem | null {
  for (let index = chatMessages.length - 1; index >= 0; index -= 1) {
    const item = chatMessages[index];
    if (item.kind === "assistant" && item.status === "streaming") {
      return item;
    }
  }
  return null;
}

export function findStreamingReplyId(
  chatMessages: ChatMessageItem[],
): number | null {
  const streamingItem = findStreamingAssistantMessage(chatMessages);
  return streamingItem ? streamingItem.replyId : null;
}

export function upsertToolActivity(
  activities: ToolActivityItem[],
  incoming: ToolActivityItem,
): ToolActivityItem[] {
  const existingIndex = activities.findIndex(
    (entry) => entry.call_id === incoming.call_id,
  );
  if (existingIndex === -1) {
    return [...activities, incoming];
  }
  const updated = activities.slice();
  updated[existingIndex] = incoming;
  return updated;
}

export function upsertMessage(
  messages: ChatMessageItem[],
  incoming: ChatMessageItem,
): ChatMessageItem[] {
  const existingIndex = messages.findIndex(
    (entry) => entry.itemId === incoming.itemId,
  );
  if (existingIndex === -1) {
    return [...messages, incoming];
  }
  const updated = messages.slice();
  updated[existingIndex] = incoming;
  return updated;
}

export function applySnapshotPayload(
  state: WatchSessionState,
  payload: ControllerSnapshotPayload,
  nextEventId: number,
): WatchSessionState {
  const sessionChanged =
    payload.session_id !== null &&
    state.sessionId !== null &&
    payload.session_id !== state.sessionId;

  let nextMessages: ChatMessageItem[];
  if (payload.chat_history && payload.chat_history.length > 0) {
    nextMessages = payload.chat_history.map(mapChatHistoryItem);
  } else if (
    payload.session &&
    payload.session.recent_turns &&
    payload.session.recent_turns.length > 0
  ) {
    nextMessages = mapFallbackRecentTurns(
      payload.session.recent_turns,
      payload.session.started_at_epoch,
    );
  } else if (Array.isArray(payload.chat_history)) {
    nextMessages = [];
  } else {
    nextMessages = state.chatMessages;
  }

  const streamingReplyId = findStreamingReplyId(nextMessages);
  const matchState = payload.session?.match_state ?? null;
  const notesMarkdown = matchState?.notes.markdown ?? "";
  const lastStateUpdateFrame = matchState?.notes.frame_sequence ?? null;
  const lastFrameSequence = payload.session?.last_frame_sequence ?? null;

  let nextLastDecision = state.lastDecision;
  if (!payload.active || sessionChanged || payload.session === null) {
    nextLastDecision = null;
  } else if (
    payload.session.last_decision &&
    nextLastDecision === null &&
    payload.session.last_frame_sequence !== null
  ) {
    nextLastDecision = {
      frame_sequence: payload.session.last_frame_sequence,
      effective_route: payload.session.last_decision.requested_route,
      route_reason: "",
      frame_age_at_decision_seconds: null,
      context_notes_markdown: notesMarkdown,
      outcome: payload.session.last_decision,
    };
  }

  return {
    ...state,
    hasReceivedSnapshot: true,
    lastEventId: Math.max(state.lastEventId, payload.last_event_id, nextEventId),
    active: payload.active,
    status: payload.status,
    sessionId: payload.session_id,
    targetLabel: payload.target_label,
    targetHwnd: payload.target_hwnd ?? null,
    gameSlug: payload.game_slug,
    pacingMode: payload.pacing_mode,
    engine: payload.engine,
    agentBackend: payload.agent_backend ?? state.agentBackend,
    models: payload.models ?? {},
    dryRun: payload.dry_run,
    sessionLogPath: payload.session_log_path,
    subscribersCount: payload.subscribers_count,
    tts: payload.tts ?? { ...DEFAULT_TTS_STATUS },
    voice: payload.voice ?? state.voice ?? { ...DEFAULT_VOICE_STATUS },
    sessionSnapshot: payload.session,
    matchState,
    notesMarkdown,
    lastStateUpdateFrame,
    lastFrameSequence,
    lastDecision: nextLastDecision,
    chatMessages: nextMessages,
    isReplyStreaming: streamingReplyId !== null,
    activeReplyId: streamingReplyId,
    ...makePulse(
      describeSnapshotActivityPulse(payload).key,
      describeSnapshotActivityPulse(payload).params,
    ),
    lastOverlayDismissEpoch:
      !payload.active || sessionChanged
        ? null
        : state.lastOverlayDismissEpoch,
    lastError: sessionChanged ? null : state.lastError,
  };
}
