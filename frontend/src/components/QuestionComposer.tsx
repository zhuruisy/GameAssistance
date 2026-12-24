import { Loader2, Mic, SendHorizontal, Square, X } from "lucide-react";
import {
  useEffect,
  useId,
  useMemo,
  useRef,
  useState,
  type CompositionEvent,
  type FormEvent,
  type KeyboardEvent,
  type PointerEvent,
} from "react";
import { useI18n } from "../i18n";
import { ApiClientError } from "../lib/apiClient";
import type {
  AskMode,
  ChatRequestPayload,
  ConnectionState,
  VoicePttStartRequestPayload,
  VoiceStatusPayload,
  VoiceTriggerMode,
} from "../types/events";
import { Button } from "./ui/button";
import { RadioPills, type RadioPillOption } from "./ui/radio-pills";

const POST_COMPOSITION_GUARD_MILLISECONDS = 50;
const MAX_CHAT_CHARACTERS = 1000;

export interface QuestionComposerProps {
  connectionState: ConnectionState;
  active: boolean;
  isReplyStreaming: boolean;
  isTtsSpeaking: boolean;
  voice?: VoiceStatusPayload;
  voiceTriggerMode?: VoiceTriggerMode;
  shortcutPttLabel?: string | null;
  isDesktopShell?: boolean;
  disableEscapeShortcut?: boolean;
  onSendChat: (requestBody: ChatRequestPayload) => Promise<unknown>;
  onCancel: () => Promise<unknown>;
  onStartVoicePtt?: (
    requestBody?: VoicePttStartRequestPayload,
  ) => Promise<unknown>;
  onStopVoicePtt?: () => Promise<unknown>;
  onToggleVoicePtt?: (
    requestBody?: VoicePttStartRequestPayload,
  ) => Promise<unknown>;
  onCancelVoicePtt?: () => Promise<unknown>;
}

export function QuestionComposer({
  connectionState,
  active,
  isReplyStreaming,
  isTtsSpeaking,
  voice,
  voiceTriggerMode = "hold",
  shortcutPttLabel = null,
  isDesktopShell = false,
  disableEscapeShortcut = false,
  onSendChat,
  onCancel,
  onStartVoicePtt,
  onStopVoicePtt,
  onToggleVoicePtt,
  onCancelVoicePtt,
}: QuestionComposerProps) {
  const { t } = useI18n();
  const textareaId = useId();
  const lastCompositionEndTimestampReference = useRef<number | null>(null);
  const isPointerHoldingMicReference = useRef(false);

  const [questionText, setQuestionText] = useState("");
  const [selectedInGameMode, setSelectedInGameMode] =
    useState<AskMode>("medium");
  const [isSending, setIsSending] = useState(false);
  const [isCancelling, setIsCancelling] = useState(false);
  const [composerError, setComposerError] = useState<string | null>(null);

  const isConnected = connectionState === "connected";
  const effectiveMode: AskMode = active ? selectedInGameMode : "agent";
  const voiceState = voice?.state ?? "idle";
  const isVoiceRecording = voiceState === "recording";
  const isVoiceTranscribing = voiceState === "transcribing";
  const isSpeakingOrStreaming =
    isReplyStreaming || isTtsSpeaking || isVoiceRecording || isVoiceTranscribing;
  const hasVoiceHandlers = Boolean(
    onStartVoicePtt && onStopVoicePtt && onToggleVoicePtt,
  );

  const askModeOptions = useMemo<readonly RadioPillOption<AskMode>[]>(
    () => [
      { value: "fast", label: t("composer.mode.fast"), hint: "Fast", disabled: !active },
      { value: "medium", label: t("composer.mode.medium"), hint: "Helium", disabled: !active },
      { value: "strong", label: t("composer.mode.strong"), hint: "Neon", disabled: !active },
      { value: "agent", label: t("composer.mode.agent"), hint: t("composer.modeHint.agent") },
    ],
    [active, t],
  );

  const triggerCancel = async (): Promise<void> => {
    if (!isConnected || isCancelling) {
      return;
    }
    setIsCancelling(true);
    try {
      await onCancel();
    } catch {
      // Errors are surfaced via SSE or ignored if already idle.
    } finally {
      setIsCancelling(false);
    }
  };

  // Window-level Escape shortcut to silence speech or cancel agent stream immediately.
  useEffect(() => {
    if (!isConnected || disableEscapeShortcut) {
      return;
    }
    const handleWindowKeyDown = (keyboardEvent: globalThis.KeyboardEvent) => {
      if (keyboardEvent.key !== "Escape") {
        return;
      }
      if (keyboardEvent.defaultPrevented) {
        return;
      }
      if (keyboardEvent.isComposing || keyboardEvent.keyCode === 229) {
        return;
      }
      void onCancel();
    };
    window.addEventListener("keydown", handleWindowKeyDown);
    return () => {
      window.removeEventListener("keydown", handleWindowKeyDown);
    };
  }, [isConnected, disableEscapeShortcut, onCancel]);

  const handleCompositionEnd = (
    compositionEvent: CompositionEvent<HTMLTextAreaElement>,
  ) => {
    lastCompositionEndTimestampReference.current =
      compositionEvent.nativeEvent.timeStamp;
  };

  const handleKeyDown = (keyboardEvent: KeyboardEvent<HTMLTextAreaElement>) => {
    if (keyboardEvent.key !== "Enter" || keyboardEvent.shiftKey) {
      return;
    }
    // Suppress default newline before checking IME state.
    keyboardEvent.preventDefault();

    const nativeEvent = keyboardEvent.nativeEvent;
    const lastCompositionTimestamp =
      lastCompositionEndTimestampReference.current;
    const isWithinCompositionWindow =
      lastCompositionTimestamp !== null &&
      Math.abs(nativeEvent.timeStamp - lastCompositionTimestamp) <
        POST_COMPOSITION_GUARD_MILLISECONDS;

    if (
      nativeEvent.isComposing ||
      nativeEvent.keyCode === 229 ||
      isWithinCompositionWindow
    ) {
      return;
    }

    keyboardEvent.currentTarget.form?.requestSubmit();
  };

  const handleSubmit = async (submitEvent: FormEvent<HTMLFormElement>) => {
    submitEvent.preventDefault();
    const trimmedQuestion = questionText.trim();
    if (!isConnected || !trimmedQuestion || isSending) {
      return;
    }

    setComposerError(null);
    setQuestionText("");
    setIsSending(true);
    try {
      await onSendChat({
        text: trimmedQuestion,
        mode: effectiveMode,
      });
    } catch (error) {
      if (error instanceof ApiClientError) {
        setComposerError(error.detail);
      } else if (error instanceof Error && error.message) {
        setComposerError(error.message);
      } else {
        setComposerError(t("composer.errorSendFailed"));
      }
    } finally {
      setIsSending(false);
    }
  };

  const handleMicPointerDown = (pointerEvent: PointerEvent<HTMLButtonElement>) => {
    if (!isConnected || !hasVoiceHandlers || voiceTriggerMode !== "hold") {
      return;
    }
    if (pointerEvent.button !== 0 || isVoiceTranscribing) {
      return;
    }
    pointerEvent.preventDefault();
    setComposerError(null);
    isPointerHoldingMicReference.current = true;
    try {
      pointerEvent.currentTarget.setPointerCapture(pointerEvent.pointerId);
    } catch {
      // Ignore synthetic PointerEvent environments without pointer capture.
    }
    void onStartVoicePtt?.({ mode: effectiveMode, source: "ui" }).catch(
      (error) => {
        isPointerHoldingMicReference.current = false;
        const message =
          error instanceof ApiClientError
            ? error.detail
            : error instanceof Error && error.message
              ? error.message
              : t("composer.errorMicStart");
        setComposerError(message);
      },
    );
  };

  const handleMicPointerRelease = (
    pointerEvent: PointerEvent<HTMLButtonElement>,
  ) => {
    if (voiceTriggerMode !== "hold" || !isPointerHoldingMicReference.current) {
      return;
    }
    isPointerHoldingMicReference.current = false;
    try {
      if (pointerEvent.currentTarget.hasPointerCapture(pointerEvent.pointerId)) {
        pointerEvent.currentTarget.releasePointerCapture(pointerEvent.pointerId);
      }
    } catch {
      // Ignore release errors.
    }
    void onStopVoicePtt?.().catch((error) => {
      const message =
        error instanceof ApiClientError
          ? error.detail
          : error instanceof Error && error.message
            ? error.message
            : t("composer.errorMicStop");
      setComposerError(message);
    });
  };

  const handleMicClick = () => {
    if (!isConnected || !hasVoiceHandlers || voiceTriggerMode !== "toggle") {
      return;
    }
    if (isVoiceTranscribing) {
      return;
    }
    setComposerError(null);
    void onToggleVoicePtt?.({ mode: effectiveMode, source: "ui" }).catch(
      (error) => {
        const message =
          error instanceof ApiClientError
            ? error.detail
            : error instanceof Error && error.message
              ? error.message
              : t("composer.errorMicToggle");
        setComposerError(message);
      },
    );
  };

  let placeholderText = t("composer.placeholderConnecting");
  if (isConnected) {
    if (!active) {
      placeholderText = t("composer.placeholderIdle");
    } else if (effectiveMode === "agent") {
      placeholderText = t("composer.placeholderAgent");
    } else {
      placeholderText = t("composer.placeholderInGame");
    }
  }

  const pttHintSuffix =
    isDesktopShell && shortcutPttLabel
      ? voiceTriggerMode === "toggle"
        ? t("composer.pttHintToggle", { key: shortcutPttLabel })
        : t("composer.pttHintHold", { key: shortcutPttLabel })
      : "";

  const helperText = !isConnected
    ? t("composer.helperConnecting")
    : active
      ? t("composer.helperInGame", { pttHint: pttHintSuffix })
      : t("composer.helperIdle", { pttHint: pttHintSuffix });

  return (
    <div className="shrink-0 border-t border-border bg-sidebar/95 px-3 py-2.5">
      <div className="mx-auto w-full max-w-3xl">
        <div className="mb-2 flex flex-wrap items-center justify-between gap-2">
          <RadioPills
            name="ask-mode"
            legend={t("composer.modeLegend")}
            value={effectiveMode}
            options={askModeOptions}
            onChange={(nextMode) => {
              if (active) {
                setSelectedInGameMode(nextMode);
              }
            }}
            disabled={!isConnected}
            compact
          />

          <Button
            type="button"
            variant={isSpeakingOrStreaming ? "destructive" : "dangerSoft"}
            size="sm"
            disabled={!isConnected || isCancelling}
            onClick={() => void triggerCancel()}
            title={t("composer.silenceTitle")}
            className="h-7 px-2.5 font-medium"
          >
            <Square className="h-3 w-3 fill-current" aria-hidden="true" />
            {t("composer.silence")}
          </Button>
        </div>

        {isVoiceRecording || isVoiceTranscribing ? (
          <div
            role="status"
            className="mb-2 flex items-center justify-between gap-2 rounded-md border border-primary/45 bg-primary/12 px-2.5 py-1.5 text-xs text-foreground"
          >
            <div className="flex min-w-0 items-center gap-2">
              {isVoiceRecording ? (
                <span className="inline-block h-2 w-2 shrink-0 animate-pulse rounded-full bg-destructive" />
              ) : (
                <Loader2
                  className="h-3.5 w-3.5 shrink-0 animate-spin text-primary"
                  aria-hidden="true"
                />
              )}
              <span className="truncate font-medium">
                {isVoiceRecording
                  ? voiceTriggerMode === "toggle"
                    ? t("composer.listeningToggle")
                    : t("composer.listeningHold")
                  : t("composer.transcribing")}
              </span>
            </div>
            {onCancelVoicePtt ? (
              <button
                type="button"
                aria-label={t("composer.cancelVoiceAria")}
                onClick={() => void onCancelVoicePtt()}
                className="inline-flex shrink-0 items-center gap-1 rounded px-1.5 py-0.5 text-[11px] text-muted-foreground hover:bg-muted hover:text-foreground cursor-pointer"
              >
                <X className="h-3 w-3" aria-hidden="true" />
                {t("composer.cancel")}
              </button>
            ) : null}
          </div>
        ) : voiceState === "error" && voice?.error_message ? (
          <div
            role="alert"
            className="mb-2 rounded-md border border-destructive/45 bg-destructive/12 px-2.5 py-1.5 text-xs text-destructive"
          >
            {voice.error_message}
          </div>
        ) : null}

        {composerError ? (
          <div
            role="alert"
            className="mb-2 rounded-md border border-destructive/45 bg-destructive/12 px-2.5 py-1.5 text-xs text-destructive"
          >
            {composerError}
          </div>
        ) : null}

        <form onSubmit={handleSubmit} className="relative flex items-end gap-2">
          <label htmlFor={textareaId} className="sr-only">
            {t("composer.textareaAria")}
          </label>
          <textarea
            id={textareaId}
            value={questionText}
            onChange={(changeEvent) => {
              setQuestionText(changeEvent.target.value);
              if (composerError) {
                setComposerError(null);
              }
            }}
            onCompositionEnd={handleCompositionEnd}
            onKeyDown={handleKeyDown}
            disabled={!isConnected}
            rows={1}
            maxLength={MAX_CHAT_CHARACTERS}
            placeholder={placeholderText}
            className="composer-textarea flex-1 resize-none rounded-md border border-border bg-input px-3 py-2 text-sm text-foreground placeholder:text-muted-foreground/75 focus-visible:outline-2 focus-visible:outline-offset-1 focus-visible:outline-primary disabled:cursor-not-allowed disabled:opacity-55"
          />

          {hasVoiceHandlers ? (
            <Button
              type="button"
              variant={isVoiceRecording ? "destructive" : "secondary"}
              size="icon"
              aria-label={
                voiceTriggerMode === "toggle"
                  ? isVoiceRecording
                    ? t("composer.micToggleStopAria")
                    : t("composer.micToggleStartAria")
                  : t("composer.micHoldAria")
              }
              aria-pressed={isVoiceRecording}
              title={
                voiceTriggerMode === "toggle"
                  ? isVoiceRecording
                    ? t("composer.micToggleStopTitle")
                    : t("composer.micToggleStartTitle")
                  : t("composer.micHoldTitle")
              }
              disabled={!isConnected || isVoiceTranscribing}
              onPointerDown={handleMicPointerDown}
              onPointerUp={handleMicPointerRelease}
              onPointerCancel={handleMicPointerRelease}
              onClick={handleMicClick}
              className="h-9 w-9 shrink-0 select-none touch-none"
            >
              {isVoiceTranscribing ? (
                <Loader2 className="h-4 w-4 animate-spin" aria-hidden="true" />
              ) : (
                <Mic className="h-4 w-4" aria-hidden="true" />
              )}
            </Button>
          ) : null}

          <Button
            type="submit"
            variant="primary"
            size="icon"
            aria-label={t("composer.sendAria")}
            disabled={!isConnected || isSending || !questionText.trim()}
            className="h-9 w-9 shrink-0"
          >
            <SendHorizontal className="h-4 w-4" aria-hidden="true" />
          </Button>
        </form>

        <div className="mt-1.5 flex select-none items-center justify-between gap-2 text-[11px] text-muted-foreground">
          <span>{helperText}</span>
          {isConnected && questionText.length > 0 ? (
            <span className="font-mono tabular-nums">
              {questionText.length}/{MAX_CHAT_CHARACTERS}
            </span>
          ) : null}
        </div>
      </div>
    </div>
  );
}
