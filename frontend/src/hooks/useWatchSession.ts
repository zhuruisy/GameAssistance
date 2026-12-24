import { useCallback, useEffect, useMemo, useReducer, useRef } from "react";
import {
  askQuestion as askQuestionRequest,
  cancelReply as cancelReplyRequest,
  cancelVoicePtt as cancelVoicePttRequest,
  clearChat as clearChatRequest,
  pauseSession as pauseSessionRequest,
  resolveApiUrl,
  resumeSession as resumeSessionRequest,
  sendChat as sendChatRequest,
  setMute as setMuteRequest,
  startSession as startSessionRequest,
  startVoicePtt as startVoicePttRequest,
  stopSession as stopSessionRequest,
  stopVoicePtt as stopVoicePttRequest,
  toggleVoicePtt as toggleVoicePttRequest,
} from "../lib/apiClient";
import {
  createInitialWatchSessionState,
  watchSessionReducer,
  type WatchSessionState,
} from "../lib/sessionReducer";
import {
  ALL_SSE_EVENT_TYPES,
  type CancelResponsePayload,
  type ChatRequestPayload,
  type ChatResponsePayload,
  type ClearChatResponsePayload,
  type ControllerSnapshotPayload,
  type MuteRequestPayload,
  type SessionAskRequestPayload,
  type SessionAskResponsePayload,
  type SessionStartRequestPayload,
  type SSEEventType,
  type TTSStatusPayload,
  type TypedSSEEnvelope,
  type VoicePttCancelResponsePayload,
  type VoicePttStartRequestPayload,
  type VoicePttStartResponsePayload,
  type VoicePttStopResponsePayload,
  type VoicePttToggleResponsePayload,
} from "../types/events";

export interface EventSourceLike {
  onopen: ((event: Event) => void) | null;
  onerror: ((event: Event) => void) | null;
  addEventListener(
    type: string,
    listener: (event: MessageEvent<string>) => void,
  ): void;
  removeEventListener(
    type: string,
    listener: (event: MessageEvent<string>) => void,
  ): void;
  close(): void;
}

export interface UseWatchSessionOptions {
  apiBaseUrl?: string;
  eventSourceFactory?: (url: string) => EventSourceLike;
  fetchImplementation?: typeof fetch;
  initialReconnectDelayMilliseconds?: number;
  maxReconnectDelayMilliseconds?: number;
}

export interface WatchSessionActions {
  startSession: (
    requestBody: SessionStartRequestPayload,
  ) => Promise<ControllerSnapshotPayload>;
  stopSession: () => Promise<ControllerSnapshotPayload>;
  pauseSession: () => Promise<ControllerSnapshotPayload>;
  resumeSession: () => Promise<ControllerSnapshotPayload>;
  cancelReply: () => Promise<CancelResponsePayload>;
  setMute: (requestBody?: MuteRequestPayload) => Promise<TTSStatusPayload>;
  askQuestion: (
    requestBody: SessionAskRequestPayload,
  ) => Promise<SessionAskResponsePayload>;
  sendChat: (requestBody: ChatRequestPayload) => Promise<ChatResponsePayload>;
  clearChat: () => Promise<ClearChatResponsePayload>;
  startVoicePtt: (
    requestBody?: VoicePttStartRequestPayload,
  ) => Promise<VoicePttStartResponsePayload>;
  stopVoicePtt: () => Promise<VoicePttStopResponsePayload>;
  toggleVoicePtt: (
    requestBody?: VoicePttStartRequestPayload,
  ) => Promise<VoicePttToggleResponsePayload>;
  cancelVoicePtt: () => Promise<VoicePttCancelResponsePayload>;
  dismissError: () => void;
}

export interface UseWatchSessionResult {
  state: WatchSessionState;
  actions: WatchSessionActions;
}

const DEFAULT_INITIAL_RECONNECT_DELAY_MILLISECONDS = 1000;
const DEFAULT_MAX_RECONNECT_DELAY_MILLISECONDS = 10000;

export function calculateReconnectDelayMilliseconds(
  attempt: number,
  initialDelayMilliseconds: number = DEFAULT_INITIAL_RECONNECT_DELAY_MILLISECONDS,
  maxDelayMilliseconds: number = DEFAULT_MAX_RECONNECT_DELAY_MILLISECONDS,
): number {
  const safeAttempt = Math.max(1, Math.floor(attempt));
  const exponentialDelay =
    initialDelayMilliseconds * Math.pow(2, safeAttempt - 1);
  return Math.min(maxDelayMilliseconds, exponentialDelay);
}

export function useWatchSession(
  options: UseWatchSessionOptions = {},
): UseWatchSessionResult {
  const {
    apiBaseUrl,
    eventSourceFactory,
    fetchImplementation,
    initialReconnectDelayMilliseconds = DEFAULT_INITIAL_RECONNECT_DELAY_MILLISECONDS,
    maxReconnectDelayMilliseconds = DEFAULT_MAX_RECONNECT_DELAY_MILLISECONDS,
  } = options;

  const [state, dispatch] = useReducer(
    watchSessionReducer,
    undefined,
    createInitialWatchSessionState,
  );

  const eventSourceFactoryReference = useRef(eventSourceFactory);
  eventSourceFactoryReference.current = eventSourceFactory;

  useEffect(() => {
    const streamUrl = resolveApiUrl("/api/events", apiBaseUrl);
    let isDisposed = false;
    let activeEventSource: EventSourceLike | null = null;
    let reconnectTimerId: ReturnType<typeof setTimeout> | null = null;
    let reconnectAttempt = 0;

    const clearReconnectTimer = (): void => {
      if (reconnectTimerId !== null) {
        clearTimeout(reconnectTimerId);
        reconnectTimerId = null;
      }
    };

    const detachActiveEventSource = (): void => {
      if (activeEventSource !== null) {
        activeEventSource.onopen = null;
        activeEventSource.onerror = null;
        activeEventSource.close();
        activeEventSource = null;
      }
    };

    const connect = (): void => {
      if (isDisposed) {
        return;
      }
      clearReconnectTimer();
      detachActiveEventSource();

      dispatch({
        type: "connection_state",
        connectionState: reconnectAttempt === 0 ? "connecting" : "reconnecting",
        reconnectAttempt,
      });

      const factory =
        eventSourceFactoryReference.current ??
        ((url: string) => new EventSource(url) as unknown as EventSourceLike);

      let eventSource: EventSourceLike;
      try {
        eventSource = factory(streamUrl);
      } catch {
        scheduleReconnect();
        return;
      }
      activeEventSource = eventSource;

      eventSource.onopen = () => {
        if (isDisposed || activeEventSource !== eventSource) {
          return;
        }
        reconnectAttempt = 0;
        dispatch({
          type: "connection_state",
          connectionState: "connected",
          reconnectAttempt: 0,
        });
      };

      const createNamedEventHandler =
        (expectedEventType: SSEEventType) =>
        (messageEvent: MessageEvent<string>): void => {
          if (isDisposed || activeEventSource !== eventSource) {
            return;
          }
          if (typeof messageEvent.data !== "string" || !messageEvent.data) {
            return;
          }
          try {
            const parsed = JSON.parse(messageEvent.data) as TypedSSEEnvelope;
            if (!parsed || parsed.event_type !== expectedEventType) {
              return;
            }
            dispatch({
              type: "sse_event",
              envelope: parsed,
            });
          } catch {
            // Ignore malformed JSON frames without tearing down the live stream.
          }
        };

      // Named SSE `event: <type>` frames do not trigger `onmessage` in browsers;
      // subscribe explicitly to every backend event type.
      for (const eventType of ALL_SSE_EVENT_TYPES) {
        eventSource.addEventListener(
          eventType,
          createNamedEventHandler(eventType),
        );
      }

      eventSource.onerror = () => {
        if (isDisposed || activeEventSource !== eventSource) {
          return;
        }
        detachActiveEventSource();
        scheduleReconnect();
      };
    };

    const scheduleReconnect = (): void => {
      if (isDisposed) {
        return;
      }
      reconnectAttempt += 1;
      const delayMilliseconds = calculateReconnectDelayMilliseconds(
        reconnectAttempt,
        initialReconnectDelayMilliseconds,
        maxReconnectDelayMilliseconds,
      );
      dispatch({
        type: "connection_state",
        connectionState: "reconnecting",
        reconnectAttempt,
      });
      clearReconnectTimer();
      reconnectTimerId = setTimeout(() => {
        reconnectTimerId = null;
        connect();
      }, delayMilliseconds);
    };

    connect();

    return () => {
      isDisposed = true;
      clearReconnectTimer();
      detachActiveEventSource();
    };
  }, [
    apiBaseUrl,
    initialReconnectDelayMilliseconds,
    maxReconnectDelayMilliseconds,
  ]);

  const requestOptions = useMemo(
    () => ({
      apiBaseUrl,
      fetchImplementation,
    }),
    [apiBaseUrl, fetchImplementation],
  );

  const startSession = useCallback(
    async (requestBody: SessionStartRequestPayload) => {
      const snapshot = await startSessionRequest(requestBody, requestOptions);
      dispatch({ type: "apply_snapshot", payload: snapshot });
      return snapshot;
    },
    [requestOptions],
  );

  const stopSession = useCallback(async () => {
    const snapshot = await stopSessionRequest(requestOptions);
    dispatch({ type: "apply_snapshot", payload: snapshot });
    return snapshot;
  }, [requestOptions]);

  const pauseSession = useCallback(async () => {
    const snapshot = await pauseSessionRequest(requestOptions);
    dispatch({ type: "apply_snapshot", payload: snapshot });
    return snapshot;
  }, [requestOptions]);

  const resumeSession = useCallback(async () => {
    const snapshot = await resumeSessionRequest(requestOptions);
    dispatch({ type: "apply_snapshot", payload: snapshot });
    return snapshot;
  }, [requestOptions]);

  const cancelReply = useCallback(async () => {
    return cancelReplyRequest(requestOptions);
  }, [requestOptions]);

  const setMute = useCallback(
    async (requestBody?: MuteRequestPayload) => {
      const ttsStatus = await setMuteRequest(requestBody, requestOptions);
      dispatch({ type: "apply_tts_status", payload: ttsStatus });
      return ttsStatus;
    },
    [requestOptions],
  );

  const askQuestion = useCallback(
    async (requestBody: SessionAskRequestPayload) => {
      return askQuestionRequest(requestBody, requestOptions);
    },
    [requestOptions],
  );

  const sendChat = useCallback(
    async (requestBody: ChatRequestPayload) => {
      return sendChatRequest(requestBody, requestOptions);
    },
    [requestOptions],
  );

  const clearChat = useCallback(async () => {
    const result = await clearChatRequest(requestOptions);
    dispatch({ type: "clear_chat" });
    return result;
  }, [requestOptions]);

  const startVoicePtt = useCallback(
    async (requestBody?: VoicePttStartRequestPayload) => {
      const response = await startVoicePttRequest(requestBody, requestOptions);
      if (response?.voice) {
        dispatch({ type: "apply_voice_status", payload: response.voice });
      }
      return response;
    },
    [requestOptions],
  );

  const stopVoicePtt = useCallback(async () => {
    const response = await stopVoicePttRequest(requestOptions);
    if (response?.voice) {
      dispatch({ type: "apply_voice_status", payload: response.voice });
    }
    return response;
  }, [requestOptions]);

  const toggleVoicePtt = useCallback(
    async (requestBody?: VoicePttStartRequestPayload) => {
      const response = await toggleVoicePttRequest(requestBody, requestOptions);
      if (response?.voice) {
        dispatch({ type: "apply_voice_status", payload: response.voice });
      }
      return response;
    },
    [requestOptions],
  );

  const cancelVoicePtt = useCallback(async () => {
    const response = await cancelVoicePttRequest(requestOptions);
    if (response?.voice) {
      dispatch({ type: "apply_voice_status", payload: response.voice });
    }
    return response;
  }, [requestOptions]);

  const dismissError = useCallback(() => {
    dispatch({ type: "dismiss_error" });
  }, []);

  return {
    state,
    actions: {
      startSession,
      stopSession,
      pauseSession,
      resumeSession,
      cancelReply,
      setMute,
      askQuestion,
      sendChat,
      clearChat,
      startVoicePtt,
      stopVoicePtt,
      toggleVoicePtt,
      cancelVoicePtt,
      dismissError,
    },
  };
}
