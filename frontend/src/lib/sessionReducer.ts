import {
  translateMessage,
  type TranslationKey,
  type TranslationParams,
} from "../i18n";
import type {
  AppSettingsViewPayload,
  AskMode,
  ChatHistoryItem,
  ConnectionState,
  ControllerSnapshotPayload,
  DecisionEventPayload,
  EngineTier,
  MatchStatePayload,
  ModelRoute,
  OverlaySceneEventPayload,
  PacingMode,
  ReplyOrigin,
  ReplyPhaseKind,
  ReplyTokensPayload,
  SessionSnapshotPayload,
  SessionStatus,
  ToolActivityEventPayload,
  ToolActivityItem,
  TTSStatusPayload,
  TurnPayload,
  TypedSSEEnvelope,
  VoiceInputSource,
  VoiceStatusPayload,
} from "../types/events";

export interface UserChatMessageItem {
  itemId: string;
  kind: "user";
  questionId: number;
  text: string;
  tier: AskMode;
  frameSequence: number | null;
  inputSource: VoiceInputSource;
  timestampEpoch: number;
  timestampIso: string | null;
}

export interface AssistantChatMessageItem {
  itemId: string;
  kind: "assistant";
  replyId: number;
  origin: ReplyOrigin;
  questionId: number | null;
  route: ModelRoute;
  tier: EngineTier;
  frameSequence: number;
  text: string;
  status: "streaming" | "completed" | "cancelled";
  activePhase: ReplyPhaseKind | null;
  phaseDetail: string | null;
  model: string | null;
  usedVideoEscalation: boolean;
  sceneToFirstTextSeconds: number | null;
  sceneToDoneSeconds: number | null;
  llmTotalSeconds: number | null;
  tokens: ReplyTokensPayload | null;
  toolActivities: ToolActivityItem[];
  overlayScene: OverlaySceneEventPayload | null;
  timestampEpoch: number;
  timestampIso: string | null;
  completedAtEpoch?: number | null;
}

export type ChatMessageItem = UserChatMessageItem | AssistantChatMessageItem;

export interface SessionErrorNotice {
  stage: string;
  message: string;
  recoverable: boolean;
  timestampIso: string | null;
  eventId: number | null;
}

export interface ActivityPulseDescriptor {
  readonly key: TranslationKey;
  readonly params?: TranslationParams;
}

export interface WatchSessionState {
  connectionState: ConnectionState;
  reconnectAttempt: number;
  hasReceivedSnapshot: boolean;
  lastEventId: number;
  active: boolean;
  status: SessionStatus;
  sessionId: number | null;
  targetLabel: string | null;
  targetHwnd: number | null;
  gameSlug: string | null;
  pacingMode: PacingMode | null;
  engine: string | null;
  agentBackend: string | null;
  models: Record<string, string | null>;
  dryRun: boolean;
  sessionLogPath: string | null;
  subscribersCount: number;
  tts: TTSStatusPayload;
  voice: VoiceStatusPayload;
  sessionSnapshot: SessionSnapshotPayload | null;
  matchState: MatchStatePayload | null;
  notesMarkdown: string;
  lastStateUpdateFrame: number | null;
  lastFrameSequence: number | null;
  lastDecision: DecisionEventPayload | null;
  chatMessages: ChatMessageItem[];
  isReplyStreaming: boolean;
  activeReplyId: number | null;
  activityPulse: string;
  activityPulseDescriptor: ActivityPulseDescriptor;
  lastOverlayDismissEpoch: number | null;
  lastError: SessionErrorNotice | null;
  settingsSnapshot: AppSettingsViewPayload | null;
}

export type WatchSessionAction =
  | {
      type: "connection_state";
      connectionState: ConnectionState;
      reconnectAttempt?: number;
    }
  | {
      type: "sse_event";
      envelope: TypedSSEEnvelope;
    }
  | {
      type: "apply_snapshot";
      payload: ControllerSnapshotPayload;
    }
  | {
      type: "apply_tts_status";
      payload: TTSStatusPayload;
    }
  | {
      type: "apply_voice_status";
      payload: VoiceStatusPayload;
    }
  | {
      type: "set_error";
      error: SessionErrorNotice;
    }
  | {
      type: "dismiss_error";
    }
  | {
      type: "clear_chat";
    };

export const DEFAULT_TTS_STATUS: TTSStatusPayload = {
  enabled: false,
  status_reason: "idle",
  muted: false,
  model: null,
  voice: null,
  speed: null,
  volume: 1.0,
  output_device: null,
  stats: null,
};

export const DEFAULT_VOICE_STATUS: VoiceStatusPayload = {
  state: "idle",
  trigger_mode: "hold",
  input_device: null,
  started_at_epoch: null,
  duration_seconds: null,
  rms_level: null,
  last_transcript: null,
  last_stt_latency_seconds: null,
  last_stt_model: null,
  error_message: null,
};

function makePulse(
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

export function createInitialWatchSessionState(): WatchSessionState {
  return {
    connectionState: "connecting",
    reconnectAttempt: 0,
    hasReceivedSnapshot: false,
    lastEventId: 0,
    active: false,
    status: "idle",
    sessionId: null,
    targetLabel: null,
    targetHwnd: null,
    gameSlug: null,
    pacingMode: null,
    engine: null,
    agentBackend: null,
    models: {},
    dryRun: false,
    sessionLogPath: null,
    subscribersCount: 0,
    tts: { ...DEFAULT_TTS_STATUS },
    voice: { ...DEFAULT_VOICE_STATUS },
    sessionSnapshot: null,
    matchState: null,
    notesMarkdown: "",
    lastStateUpdateFrame: null,
    lastFrameSequence: null,
    lastDecision: null,
    chatMessages: [],
    isReplyStreaming: false,
    activeReplyId: null,
    ...makePulse("pulse.connecting"),
    lastOverlayDismissEpoch: null,
    lastError: null,
    settingsSnapshot: null,
  };
}

function mapChatHistoryItem(item: ChatHistoryItem): ChatMessageItem {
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
    timestampEpoch: item.timestamp_epoch,
    timestampIso: item.timestamp_iso,
  };
}

function mapFallbackRecentTurns(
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

function findStreamingAssistantMessage(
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

function findStreamingReplyId(chatMessages: ChatMessageItem[]): number | null {
  const streamingItem = findStreamingAssistantMessage(chatMessages);
  return streamingItem ? streamingItem.replyId : null;
}

function upsertToolActivity(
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

function describeReplyPhasePulse(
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

function describeToolActivityPulse(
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

function describeSnapshotActivityPulse(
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

function describeStatusActivityPulse(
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

function describeTickSkippedPulse(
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

function describeDecisionPulse(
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

function upsertMessage(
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

function applySnapshotPayload(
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

    case "overlay_dismiss":
      return {
        ...state,
        lastEventId: nextEventId,
        lastOverlayDismissEpoch: envelope.timestamp_epoch,
      };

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
