import { AlertTriangle, X } from "lucide-react";
import { AnimatePresence, LazyMotion, domAnimation, m } from "motion/react";
import { useState } from "react";
import { ChatFeed } from "./components/ChatFeed";
import { ConnectWindowCard } from "./components/ConnectWindowCard";
import { MatchStateDrawer } from "./components/MatchStateDrawer";
import { QuestionComposer } from "./components/QuestionComposer";
import { SessionHeader } from "./components/SessionHeader";
import {
  useWatchSession,
  type UseWatchSessionOptions,
} from "./hooks/useWatchSession";

export interface AppProps {
  sessionOptions?: UseWatchSessionOptions;
}

export function App({ sessionOptions }: AppProps) {
  const { state, actions } = useWatchSession(sessionOptions);
  const [showTelemetry, setShowTelemetry] = useState(false);
  const [isControlBusy, setIsControlBusy] = useState(false);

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
            onToggleTelemetry={() => setShowTelemetry((previous) => !previous)}
            onToggleMute={() => void handleToggleMute()}
            onPauseOrResume={() => void handlePauseOrResume()}
            onStop={() => void handleStop()}
          />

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
            {state.active ? (
              <ChatFeed
                messages={state.chatMessages}
                showTelemetry={showTelemetry}
                lastDecision={state.lastDecision}
                isPaused={state.status === "paused"}
              />
            ) : (
              <div className="flex-1 overflow-y-auto">
                <ConnectWindowCard
                  connectionState={state.connectionState}
                  onStartSession={actions.startSession}
                />
              </div>
            )}
          </main>

          <QuestionComposer
            active={state.active}
            isReplyStreaming={state.isReplyStreaming}
            isTtsSpeaking={Boolean(state.tts.stats?.is_speaking)}
            onAsk={actions.askQuestion}
            onCancel={actions.cancelReply}
          />
        </div>
      </div>
    </LazyMotion>
  );
}

export default App;
