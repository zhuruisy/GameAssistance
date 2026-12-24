import { AlertTriangle, Loader2, X } from "lucide-react";
import { AnimatePresence, LazyMotion, domAnimation, m } from "motion/react";
import { useEffect, useRef, useState } from "react";
import { ChatFeed } from "./components/ChatFeed";
import { ConnectWindowCard } from "./components/ConnectWindowCard";
import { MatchStateDrawer } from "./components/MatchStateDrawer";
import { QuestionComposer } from "./components/QuestionComposer";
import { SessionHeader } from "./components/SessionHeader";
import {
  useWatchSession,
  type UseWatchSessionOptions,
} from "./hooks/useWatchSession";
import {
  fetchDesktopBackendStatus,
  isTauriDesktopRuntime,
  readWindowAlwaysOnTop,
  setWindowAlwaysOnTop,
  type BackendStatusSnapshot,
} from "./lib/tauriDesktop";

export interface AppProps {
  sessionOptions?: UseWatchSessionOptions;
}

export function App({ sessionOptions }: AppProps) {
  const { state, actions } = useWatchSession(sessionOptions);
  const [isDesktopShell] = useState(() => isTauriDesktopRuntime());
  const [isAlwaysOnTop, setIsAlwaysOnTop] = useState(false);
  const [isAlwaysOnTopBusy, setIsAlwaysOnTopBusy] = useState(false);
  const hasUserToggledAlwaysOnTopReference = useRef(false);
  const [backendStatus, setBackendStatus] =
    useState<BackendStatusSnapshot | null>(null);
  const [showTelemetry, setShowTelemetry] = useState(false);
  const [isControlBusy, setIsControlBusy] = useState(false);

  const hasChatMessages = state.chatMessages.length > 0;
  const [isConnectCardOpen, setIsConnectCardOpen] = useState(!hasChatMessages);
  const previousHasChatMessagesReference = useRef(hasChatMessages);
  const previousActiveReference = useRef(state.active);

  useEffect(() => {
    const hadMessages = previousHasChatMessagesReference.current;
    const wasActive = previousActiveReference.current;
    previousHasChatMessagesReference.current = hasChatMessages;
    previousActiveReference.current = state.active;

    if (!hadMessages && hasChatMessages) {
      setIsConnectCardOpen(false);
    } else if (hadMessages && !hasChatMessages) {
      setIsConnectCardOpen(true);
    } else if (wasActive && !state.active) {
      setIsConnectCardOpen(!hasChatMessages);
    }
  }, [hasChatMessages, state.active]);

  useEffect(() => {
    if (!isDesktopShell) {
      return;
    }
    let isDisposed = false;
    void readWindowAlwaysOnTop()
      .then((pinned) => {
        if (!isDisposed && !hasUserToggledAlwaysOnTopReference.current) {
          setIsAlwaysOnTop(pinned);
        }
      })
      .catch(() => {
        // Ignore non-fatal desktop pin read errors during initialization.
      });
    return () => {
      isDisposed = true;
    };
  }, [isDesktopShell]);

  useEffect(() => {
    if (!isDesktopShell || state.connectionState === "connected") {
      return;
    }
    let isDisposed = false;
    let pollTimerId: ReturnType<typeof setTimeout> | null = null;

    const pollStatus = async (): Promise<void> => {
      try {
        const snapshot = await fetchDesktopBackendStatus();
        if (isDisposed || !snapshot) {
          return;
        }
        setBackendStatus(snapshot);
        if (snapshot.mode === "starting") {
          pollTimerId = setTimeout(() => {
            pollTimerId = null;
            void pollStatus();
          }, 350);
        }
      } catch {
        // Ignore transient IPC read errors; SSE reconnect loop continues independently.
      }
    };

    void pollStatus();

    return () => {
      isDisposed = true;
      if (pollTimerId !== null) {
        clearTimeout(pollTimerId);
      }
    };
  }, [isDesktopShell, state.connectionState]);

  const handleToggleAlwaysOnTop = async (): Promise<void> => {
    if (!isDesktopShell || isAlwaysOnTopBusy) {
      return;
    }
    hasUserToggledAlwaysOnTopReference.current = true;
    setIsAlwaysOnTopBusy(true);
    try {
      const nextAlwaysOnTop = !isAlwaysOnTop;
      const updated = await setWindowAlwaysOnTop(nextAlwaysOnTop);
      setIsAlwaysOnTop(updated);
    } catch {
      // Leave current pin state unchanged if window manager rejects the call.
    } finally {
      setIsAlwaysOnTopBusy(false);
    }
  };

  const handleToggleMute = async (): Promise<void> => {
    setIsControlBusy(true);
    try {
      await actions.setMute();
    } catch {
      // Handled gracefully by SSE state.
    } finally {
      setIsControlBusy(false);
    }
  };

  const handlePauseOrResume = async (): Promise<void> => {
    setIsControlBusy(true);
    try {
      if (state.status === "paused") {
        await actions.resumeSession();
      } else {
        await actions.pauseSession();
      }
    } catch {
      // Handled gracefully by SSE state.
    } finally {
      setIsControlBusy(false);
    }
  };

  const handleStop = async (): Promise<void> => {
    setIsControlBusy(true);
    try {
      await actions.stopSession();
    } catch {
      // Handled gracefully by SSE state.
    } finally {
      setIsControlBusy(false);
    }
  };

  const handleClearChat = async (): Promise<void> => {
    setIsControlBusy(true);
    try {
      await actions.clearChat();
    } catch {
      // Handled gracefully by SSE state.
    } finally {
      setIsControlBusy(false);
    }
  };

  const shouldShowMatchStateDrawer =
    state.active ||
    state.notesMarkdown.trim().length > 0 ||
    (state.matchState !== null &&
      Object.keys(state.matchState.structured_fields).length > 0);

  return (
    <LazyMotion features={domAnimation}>
      <div className="flex h-full w-full justify-center bg-background text-foreground">
        <div className="flex h-full w-full max-w-xl flex-col border-x border-border/60 bg-background @container">
          <SessionHeader
            connectionState={state.connectionState}
            active={state.active}
            status={state.status}
            gameSlug={state.gameSlug}
            targetLabel={state.targetLabel}
            pacingMode={state.pacingMode}
            dryRun={state.dryRun}
            activityPulse={state.activityPulse}
            tts={state.tts}
            showTelemetry={showTelemetry}
            isControlBusy={isControlBusy}
            showAlwaysOnTopToggle={isDesktopShell}
            isAlwaysOnTop={isAlwaysOnTop}
            isAlwaysOnTopBusy={isAlwaysOnTopBusy}
            canClearChat={
              hasChatMessages && state.connectionState === "connected"
            }
            onToggleTelemetry={() => setShowTelemetry((previous) => !previous)}
            onToggleAlwaysOnTop={() => void handleToggleAlwaysOnTop()}
            onClearChat={() => void handleClearChat()}
            onToggleMute={() => void handleToggleMute()}
            onPauseOrResume={() => void handlePauseOrResume()}
            onStop={() => void handleStop()}
          />

          <AnimatePresence>
            {isDesktopShell &&
            state.connectionState !== "connected" &&
            backendStatus?.mode === "starting" ? (
              <m.div
                key="desktop-backend-starting"
                initial={{ opacity: 0, y: -6 }}
                animate={{ opacity: 1, y: 0 }}
                exit={{ opacity: 0, y: -6 }}
                transition={{ duration: 0.15 }}
                role="status"
                className="flex shrink-0 items-center gap-2 border-b border-border bg-muted/40 px-3 py-2 text-xs text-muted-foreground"
              >
                <Loader2
                  className="h-3.5 w-3.5 shrink-0 animate-spin text-primary"
                  aria-hidden="true"
                />
                <span className="min-w-0 truncate">
                  {backendStatus.detail ?? "正在自动启动本地 Python 后端..."}
                </span>
              </m.div>
            ) : null}

            {isDesktopShell &&
            state.connectionState !== "connected" &&
            backendStatus?.mode === "failed" ? (
              <m.div
                key="desktop-backend-failed"
                initial={{ opacity: 0, y: -6 }}
                animate={{ opacity: 1, y: 0 }}
                exit={{ opacity: 0, y: -6 }}
                transition={{ duration: 0.15 }}
                role="alert"
                className="flex shrink-0 items-start gap-2 border-b border-destructive/40 bg-destructive/12 px-3 py-2 text-xs text-destructive"
              >
                <AlertTriangle
                  className="mt-0.5 h-3.5 w-3.5 shrink-0"
                  aria-hidden="true"
                />
                <div className="min-w-0 break-words">
                  <span className="font-mono font-medium">
                    [backend_supervisor]
                  </span>{" "}
                  <span>
                    {backendStatus.detail ??
                      "未能自动启动本地 Python 后端，请检查 uv 与 Python 环境。"}
                  </span>
                </div>
              </m.div>
            ) : null}
          </AnimatePresence>

          <AnimatePresence>
            {state.lastError ? (
              <m.div
                key={state.lastError.eventId ?? state.lastError.message}
                initial={{ opacity: 0, y: -6 }}
                animate={{ opacity: 1, y: 0 }}
                exit={{ opacity: 0, y: -6 }}
                transition={{ duration: 0.15 }}
                role="alert"
                className="flex shrink-0 items-start justify-between gap-2 border-b border-destructive/40 bg-destructive/12 px-3 py-2 text-xs text-destructive"
              >
                <div className="flex min-w-0 items-start gap-2">
                  <AlertTriangle
                    className="mt-0.5 h-3.5 w-3.5 shrink-0"
                    aria-hidden="true"
                  />
                  <div className="min-w-0 break-words">
                    <span className="font-mono font-medium">
                      [{state.lastError.stage}]
                    </span>{" "}
                    <span>{state.lastError.message}</span>
                  </div>
                </div>
                <button
                  type="button"
                  aria-label="关闭错误提示"
                  onClick={actions.dismissError}
                  className="inline-flex h-6 w-6 shrink-0 items-center justify-center rounded hover:bg-destructive/20 focus-visible:outline-2 focus-visible:outline-primary cursor-pointer"
                >
                  <X className="h-3.5 w-3.5" aria-hidden="true" />
                </button>
              </m.div>
            ) : null}
          </AnimatePresence>

          {shouldShowMatchStateDrawer ? (
            <MatchStateDrawer
              matchState={state.matchState}
              notesMarkdown={state.notesMarkdown}
              lastStateUpdateFrame={state.lastStateUpdateFrame}
            />
          ) : null}

          <main className="flex min-h-0 flex-1 flex-col">
            {!state.active ? (
              <ConnectWindowCard
                connectionState={state.connectionState}
                open={isConnectCardOpen}
                onOpenChange={setIsConnectCardOpen}
                onStartSession={actions.startSession}
              />
            ) : null}

            <ChatFeed
              active={state.active}
              messages={state.chatMessages}
              showTelemetry={showTelemetry}
              lastDecision={state.lastDecision}
              isPaused={state.status === "paused"}
            />
          </main>

          <QuestionComposer
            connectionState={state.connectionState}
            active={state.active}
            isReplyStreaming={state.isReplyStreaming}
            isTtsSpeaking={Boolean(state.tts.stats?.is_speaking)}
            onSendChat={actions.sendChat}
            onCancel={actions.cancelReply}
          />
        </div>
      </div>
    </LazyMotion>
  );
}

export default App;
