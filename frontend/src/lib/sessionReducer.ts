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
  PacingMode,
  ReplyOrigin,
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
  model: string | null;
  usedVideoEscalation: boolean;
  sceneToFirstTextSeconds: number | null;
  sceneToDoneSeconds: number | null;
  llmTotalSeconds: number | null;
  tokens: ReplyTokensPayload | null;
  toolActivities: ToolActivityItem[];
  timestampEpoch: number;
  timestampIso: string | null;
}

export type ChatMessageItem = UserChatMessageItem | AssistantChatMessageItem;

export interface SessionErrorNotice {
  stage: string;
  message: string;
  recoverable: boolean;
  timestampIso: string | null;
  eventId: number | null;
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
    activityPulse: "正在连接本地服务...",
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
    model: item.model,
    usedVideoEscalation: item.used_video_escalation,
    sceneToFirstTextSeconds: item.scene_to_first_text_seconds,
    sceneToDoneSeconds: null,
    llmTotalSeconds: item.llm_total_seconds,
    tokens: null,
    toolActivities: item.tool_activities
      ? item.tool_activities.map((activity) => ({ ...activity }))
      : [],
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
      model: null,
      usedVideoEscalation: false,
      sceneToFirstTextSeconds: null,
      sceneToDoneSeconds: null,
      llmTotalSeconds: null,
      tokens: null,
      toolActivities: [],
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

function describeToolActivityPulse(payload: ToolActivityEventPayload): string {
  if (payload.status === "started") {
    return `正在调用工具：${payload.tool_name}...`;
  }
  if (payload.status === "failed") {
    return `工具调用失败：${payload.tool_name}`;
  }
  return `工具已完成：${payload.tool_name}`;
}

function describeSnapshotActivityPulse(payload: ControllerSnapshotPayload): string {
  if (!payload.active) {
    return payload.status === "stopped" ? "观战已结束" : "尚未连接游戏窗口";
  }
  if (payload.status === "paused") {
    return "已暂停自动观战（仍可看图提问）";
  }
  if (payload.status === "stopping") {
    return "正在结束观战...";
  }
  const latestFrame = payload.session?.last_frame_sequence;
  if (latestFrame !== null && latestFrame !== undefined) {
    return `监听中 (#${latestFrame})`;
  }
  return "已连接，等待游戏画面...";
}

function describeStatusActivityPulse(
  status: SessionStatus,
  reason: string,
): string {
  if (reason === "window_closed") {
    return "游戏窗口已关闭，观战已自动结束";
  }
  if (reason === "capture_stopped") {
    return "采集进程已停止，观战已结束";
  }
  if (reason === "user_pause") {
    return "已暂停自动观战（仍可看图提问）";
  }
  if (reason === "user_resume") {
    return "已恢复实时观战";
  }
  if (reason === "user_stop") {
    return "观战已手动停止";
  }
  if (reason === "server_shutdown") {
    return "后端服务已关闭";
  }
  if (status === "running") {
    return reason === "started" ? "已连接，等待游戏画面..." : "实时观战中...";
  }
  if (status === "paused") {
    return "已暂停自动观战（仍可看图提问）";
  }
  if (status === "stopping") {
    return "正在结束观战...";
  }
  if (status === "stopped") {
    return "观战已结束";
  }
  return "尚未连接游戏窗口";
}

function describeTickSkippedPulse(
  reason: string,
  frameSequence: number | null,
): string {
  if (reason === "low_motion") {
    return frameSequence !== null
      ? `画面静止 (L0 跳过 #${frameSequence})`
      : "画面静止 (L0 跳过)";
  }
  if (reason === "same_frame") {
    return frameSequence !== null ? `无新帧 (#${frameSequence})` : "无新帧";
  }
  if (reason === "no_frame" || reason === "no_frame_yet") {
    return "等待游戏画面...";
  }
  return `已跳过本拍 (${reason})`;
}

function describeDecisionPulse(payload: DecisionEventPayload): string {
  const frameTag = `#${payload.frame_sequence}`;
  if (payload.effective_route === "none_silent") {
    return `监听中 · 本拍保持安静 (${frameTag})`;
  }
  if (payload.effective_route === "fast_companion") {
    return `准备发言 (${frameTag})...`;
  }
  if (payload.effective_route === "tactical_advice") {
    return `准备给战术建议 (${frameTag})...`;
  }
  return `教练分析局势中 (${frameTag})...`;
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
    activityPulse: describeSnapshotActivityPulse(payload),
    lastError: sessionChanged ? null : state.lastError,
  };
}

export function watchSessionReducer(
  state: WatchSessionState,
  action: WatchSessionAction,
): WatchSessionState {
  if (action.type === "connection_state") {
    const nextAttempt = action.reconnectAttempt ?? state.reconnectAttempt;
    let nextPulse = state.activityPulse;
    if (action.connectionState === "reconnecting") {
      nextPulse = `连接已断开，正在重连 (第 ${Math.max(1, nextAttempt)} 次)...`;
    } else if (
      action.connectionState === "connecting" &&
      !state.hasReceivedSnapshot
    ) {
      nextPulse = "正在连接本地服务...";
    }
    return {
      ...state,
      connectionState: action.connectionState,
      reconnectAttempt: nextAttempt,
      activityPulse: nextPulse,
    };
  }

  if (action.type === "dismiss_error") {
    return {
      ...state,
      lastError: null,
    };
  }

  if (action.type === "clear_chat") {
    return {
      ...state,
      chatMessages: [],
      isReplyStreaming: false,
      activeReplyId: null,
      activityPulse: state.active ? state.activityPulse : "对话已清空",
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

      return {
        ...state,
        lastEventId: nextEventId,
        active: isActiveStatus,
        status,
        activityPulse: describeStatusActivityPulse(status, reason),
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
      return {
        ...state,
        lastEventId: nextEventId,
        lastFrameSequence:
          frame_sequence !== null ? frame_sequence : state.lastFrameSequence,
        activityPulse: describeTickSkippedPulse(reason, frame_sequence),
      };
    }

    case "decision": {
      const payload = envelope.payload;
      return {
        ...state,
        lastEventId: nextEventId,
        lastDecision: payload,
        lastFrameSequence: payload.frame_sequence,
        activityPulse: describeDecisionPulse(payload),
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
      const nextPulse =
        payload.tier === "agent"
          ? state.active
            ? "Agent 正在结合画面思考..."
            : "助手正在思考..."
          : "正在看图思考你的问题...";
      return {
        ...state,
        lastEventId: nextEventId,
        lastFrameSequence:
          payload.frame_sequence !== null && payload.frame_sequence > 0
            ? payload.frame_sequence
            : state.lastFrameSequence,
        chatMessages: upsertMessage(state.chatMessages, userMessage),
        activityPulse: nextPulse,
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
      return {
        ...state,
        lastEventId: nextEventId,
        chatMessages: nextMessages,
        activityPulse: describeToolActivityPulse(payload),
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
        model: null,
        usedVideoEscalation: payload.used_video_escalation,
        sceneToFirstTextSeconds: null,
        sceneToDoneSeconds: null,
        llmTotalSeconds: null,
        tokens: null,
        toolActivities: existingAssistant
          ? existingAssistant.toolActivities
          : [],
        timestampEpoch: envelope.timestamp_epoch,
        timestampIso: envelope.timestamp_iso,
      };
      let nextPulse = "陪玩正在发言...";
      if (payload.origin === "agent_chat") {
        nextPulse = "助手正在回复...";
      } else if (payload.origin === "user_ask") {
        nextPulse = "正在回答你的问题...";
      } else if (payload.route === "strong_advice") {
        nextPulse = "教练正在发言...";
      } else if (payload.route === "tactical_advice") {
        nextPulse = "正在给局内建议...";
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
        activityPulse: nextPulse,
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
        model: payload.model,
        usedVideoEscalation: payload.used_video_escalation,
        sceneToFirstTextSeconds: payload.scene_to_first_text_seconds,
        sceneToDoneSeconds: payload.scene_to_done_seconds,
        llmTotalSeconds: payload.llm_total_seconds,
        tokens: payload.tokens,
        toolActivities: existingAssistant
          ? existingAssistant.toolActivities
          : [],
        timestampEpoch:
          existing?.timestampEpoch ?? envelope.timestamp_epoch,
        timestampIso: existing?.timestampIso ?? envelope.timestamp_iso,
      };
      const nextMessages = upsertMessage(state.chatMessages, completedItem);
      const remainingStreamingId = findStreamingReplyId(nextMessages);
      let nextPulse: string;
      if (payload.origin === "agent_chat") {
        nextPulse =
          state.active && payload.frame_sequence > 0
            ? `助手已回复 (#${payload.frame_sequence})`
            : "助手已回复";
      } else if (payload.origin === "user_ask") {
        nextPulse = `已回答提问 (#${payload.frame_sequence})`;
      } else {
        nextPulse = `监听中 (#${payload.frame_sequence})`;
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
        activityPulse: nextPulse,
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
        activityPulse: "已打断当前发言",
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
        activityPulse: `已刷新局势记忆 (#${payload.frame_sequence})`,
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
      let nextPulse = state.activityPulse;
      if (payload.state === "recording") {
        nextPulse = "正在聆听语音提问...";
      } else if (payload.state === "transcribing") {
        nextPulse = "正在转写语音...";
      } else if (payload.state === "error" && payload.error_message) {
        nextPulse = `语音提示：${payload.error_message}`;
      }
      return {
        ...state,
        lastEventId: nextEventId,
        voice: payload,
        activityPulse: nextPulse,
      };
    }

    case "settings_updated":
      return {
        ...state,
        lastEventId: nextEventId,
        settingsSnapshot: envelope.payload,
      };

    case "session_error": {
      const payload = envelope.payload;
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
        activityPulse: payload.recoverable
          ? state.activityPulse
          : `错误：${payload.message}`,
      };
    }

    default:
      return state;
  }
}
