import type { TranslationKey, TranslationParams } from "../../i18n";
import type {
  AppSettingsViewPayload,
  AskMode,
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
  ToolActivityItem,
  TTSStatusPayload,
  TypedSSEEnvelope,
  VoiceInputSource,
  VoiceStatusPayload,
} from "../../types/events";
import { makePulse } from "./pulseDescriptors";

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
  overlayUpdatedAtEpoch?: number | null;
  overlayDismissed?: boolean;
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
  lastSpeakingEndedAtEpoch: number | null;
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
    lastSpeakingEndedAtEpoch: null,
    lastError: null,
    settingsSnapshot: null,
  };
}
