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
      { value: "fast", label: "快答", hint: "Fast", disabled: !active },
      { value: "medium", label: "战术", hint: "Helium", disabled: !active },
      { value: "strong", label: "教练", hint: "Neon", disabled: !active },
      { value: "agent", label: "Agent", hint: "工具" },
    ],
    [active],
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
        setComposerError("消息发送失败，请稍后重试。");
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
              : "启动麦克风录音失败。";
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
            : "停止录音失败。";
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
              : "语音提问操作失败。";
        setComposerError(message);
      },
    );
  };

  let placeholderText = "正在连接本地后端服务...";
  if (isConnected) {
    if (!active) {
      placeholderText =
        "随时闲聊、联网建游戏 Wiki，或直接说「连上 Dota 2 开始观战」...";
    } else if (effectiveMode === "agent") {
      placeholderText =
        "结合当前画面让 Agent 查资料、锁阵容、校准 OCR 或调整观战...";
    } else {
      placeholderText =
        "输入问题看图提问（Enter 打断并发送，Shift+Enter 换行）";
    }
  }

  const pttHintSuffix =
    isDesktopShell && shortcutPttLabel
      ? voiceTriggerMode === "toggle"
        ? ` · 轻按 ${shortcutPttLabel} 语音提问`
        : ` · 按住 ${shortcutPttLabel} 说话`
      : "";

  const helperText = !isConnected
    ? "正在连接本地后端服务 (:8000)..."
    : active
      ? `Enter 立即打断并发送 · Esc 闭嘴${pttHintSuffix}`
      : `全时段 Agent 模式 · Enter 发送 · Esc 闭嘴${pttHintSuffix}`;

  return (
    <div className="shrink-0 border-t border-border bg-sidebar/95 px-3 py-2.5">
      <div className="mx-auto w-full max-w-3xl">
      <div className="mb-2 flex flex-wrap items-center justify-between gap-2">
        <RadioPills
          name="ask-mode"
          legend="选择回答模式或模型档位"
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
          title="立即打断当前回复并停止语音播报（快捷键 Esc）"
          className="h-7 px-2.5 font-medium"
        >
          <Square className="h-3 w-3 fill-current" aria-hidden="true" />
          闭嘴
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
                  ? "正在聆听语音提问... 再次按键或点击麦克风结束发送"
                  : "正在聆听语音提问... 松手自动转写发送"
                : "正在转写语音..."}
            </span>
          </div>
          {onCancelVoicePtt ? (
            <button
              type="button"
              aria-label="取消语音提问"
              onClick={() => void onCancelVoicePtt()}
              className="inline-flex shrink-0 items-center gap-1 rounded px-1.5 py-0.5 text-[11px] text-muted-foreground hover:bg-muted hover:text-foreground cursor-pointer"
            >
              <X className="h-3 w-3" aria-hidden="true" />
              取消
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

      <form onSubmit={handleSubmit} className="flex items-end gap-2">
        <label htmlFor={textareaId} className="sr-only">
          向游戏陪玩助手发送消息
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
                  ? "停止录音并发送"
                  : "点击开始语音提问"
                : "按住说话语音提问"
            }
            aria-pressed={isVoiceRecording}
            title={
              voiceTriggerMode === "toggle"
                ? isVoiceRecording
                  ? "点击停止录音并发送"
                  : "点击开始语音提问（跟随当前回答档位）"
                : "按住说话，松手发送（跟随当前回答档位）"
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
          aria-label="发送消息"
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
