import { SendHorizontal, Square } from "lucide-react";
import {
  useEffect,
  useId,
  useMemo,
  useRef,
  useState,
  type CompositionEvent,
  type FormEvent,
  type KeyboardEvent,
} from "react";
import { ApiClientError } from "../lib/apiClient";
import type {
  AskMode,
  ChatRequestPayload,
  ConnectionState,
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
  disableEscapeShortcut?: boolean;
  onSendChat: (requestBody: ChatRequestPayload) => Promise<unknown>;
  onCancel: () => Promise<unknown>;
}

export function QuestionComposer({
  connectionState,
  active,
  isReplyStreaming,
  isTtsSpeaking,
  disableEscapeShortcut = false,
  onSendChat,
  onCancel,
}: QuestionComposerProps) {
  const textareaId = useId();
  const lastCompositionEndTimestampReference = useRef<number | null>(null);

  const [questionText, setQuestionText] = useState("");
  const [selectedInGameMode, setSelectedInGameMode] =
    useState<AskMode>("medium");
  const [isSending, setIsSending] = useState(false);
  const [isCancelling, setIsCancelling] = useState(false);
  const [composerError, setComposerError] = useState<string | null>(null);

  const isConnected = connectionState === "connected";
  const effectiveMode: AskMode = active ? selectedInGameMode : "agent";
  const isSpeakingOrStreaming = isReplyStreaming || isTtsSpeaking;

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

  const helperText = !isConnected
    ? "正在连接本地后端服务 (:8000)..."
    : active
      ? "Enter 立即打断并发送 · Shift+Enter 换行 · Esc 闭嘴"
      : "全时段 Agent 模式 · Enter 发送 · Shift+Enter 换行 · Esc 闭嘴";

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
