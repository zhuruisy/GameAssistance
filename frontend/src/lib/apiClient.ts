import type {
  AppSettingsViewPayload,
  AudioDevicesResponsePayload,
  CancelResponsePayload,
  ChatRequestPayload,
  ChatResponsePayload,
  ClearChatResponsePayload,
  ControllerSnapshotPayload,
  GameWikiBuildRequestPayload,
  GameWikiBuildResponsePayload,
  GameWikiUpdateRequestPayload,
  GameWikiViewPayload,
  HealthResponsePayload,
  MuteRequestPayload,
  ProviderCatalogsOverviewPayload,
  ProviderModelsRequestPayload,
  SessionAskRequestPayload,
  SessionAskResponsePayload,
  SessionStartRequestPayload,
  SettingsUpdateRequestPayload,
  SettingsUpdateResponsePayload,
  SingleProviderCatalogResponsePayload,
  TestApiKeyRequestPayload,
  TestApiKeyResponsePayload,
  TTSPreviewRequestPayload,
  TTSPreviewResponsePayload,
  TTSStatusPayload,
  VoicePttCancelResponsePayload,
  VoicePttStartRequestPayload,
  VoicePttStartResponsePayload,
  VoicePttStopResponsePayload,
  VoicePttToggleResponsePayload,
  VoiceTestRequestPayload,
  VoiceTestResponsePayload,
} from "../types/events";

export interface ApiRequestOptions {
  apiBaseUrl?: string;
  signal?: AbortSignal;
  fetchImplementation?: typeof fetch;
}

export class ApiClientError extends Error {
  readonly statusCode: number;
  readonly detail: string;
  readonly responsePayload: unknown;

  constructor(
    message: string,
    statusCode: number,
    detail: string,
    responsePayload: unknown = null,
  ) {
    super(message);
    this.name = "ApiClientError";
    this.statusCode = statusCode;
    this.detail = detail;
    this.responsePayload = responsePayload;
  }
}

export const DEFAULT_LOCAL_BACKEND_BASE_URL = "http://127.0.0.1:8000";

export interface RuntimeWindowLike {
  readonly location?: {
    readonly protocol?: string;
    readonly hostname?: string;
  };
  readonly __TAURI_INTERNALS__?: unknown;
}

export function isTauriRuntimeWindow(
  targetWindow: RuntimeWindowLike | undefined = typeof window !== "undefined"
    ? (window as unknown as RuntimeWindowLike)
    : undefined,
): boolean {
  if (!targetWindow) {
    return false;
  }
  const hostname = targetWindow.location?.hostname?.toLowerCase() ?? "";
  const protocol = targetWindow.location?.protocol?.toLowerCase() ?? "";
  if (hostname === "tauri.localhost" || protocol === "tauri:") {
    return true;
  }
  return Boolean(targetWindow.__TAURI_INTERNALS__);
}

export function getConfiguredApiBaseUrl(
  overrideBaseUrl?: string,
  targetWindow?: RuntimeWindowLike,
): string {
  if (overrideBaseUrl !== undefined) {
    return overrideBaseUrl.trim().replace(/\/+$/, "");
  }
  const configuredEnvBaseUrl = (import.meta.env.VITE_API_BASE_URL ?? "")
    .trim()
    .replace(/\/+$/, "");
  if (configuredEnvBaseUrl) {
    return configuredEnvBaseUrl;
  }
  if (isTauriRuntimeWindow(targetWindow)) {
    return DEFAULT_LOCAL_BACKEND_BASE_URL;
  }
  return "";
}

export function resolveApiUrl(path: string, apiBaseUrl?: string): string {
  const normalizedPath = path.startsWith("/") ? path : `/${path}`;
  const resolvedBaseUrl = getConfiguredApiBaseUrl(apiBaseUrl);
  return resolvedBaseUrl ? `${resolvedBaseUrl}${normalizedPath}` : normalizedPath;
}

function extractFastApiErrorDetail(payload: unknown, fallbackMessage: string): string {
  if (payload && typeof payload === "object" && "detail" in payload) {
    const detail = (payload as { detail?: unknown }).detail;
    if (typeof detail === "string" && detail.trim()) {
      return detail.trim();
    }
    if (Array.isArray(detail) && detail.length > 0) {
      const formattedItems = detail
        .map((entry) => {
          if (typeof entry === "string") {
            return entry;
          }
          if (entry && typeof entry === "object") {
            const record = entry as { loc?: unknown; msg?: unknown };
            const fieldPath = Array.isArray(record.loc)
              ? record.loc.filter((part) => part !== "body").join(".")
              : "";
            const message = typeof record.msg === "string" ? record.msg : "";
            if (fieldPath && message) {
              return `${fieldPath}: ${message}`;
            }
            if (message) {
              return message;
            }
          }
          return null;
        })
        .filter((item): item is string => Boolean(item));
      if (formattedItems.length > 0) {
        return formattedItems.join("；");
      }
    }
  }
  return fallbackMessage;
}

async function requestJson<TResponse>(
  path: string,
  method: "GET" | "POST" | "PATCH",
  body?: unknown,
  options: ApiRequestOptions = {},
): Promise<TResponse> {
  const fetchFunction = options.fetchImplementation ?? globalThis.fetch;
  const targetUrl = resolveApiUrl(path, options.apiBaseUrl);
  const headers: Record<string, string> = {
    Accept: "application/json",
  };
  let serializedBody: string | undefined;
  if (body !== undefined) {
    headers["Content-Type"] = "application/json";
    serializedBody = JSON.stringify(body);
  }

  let response: Response;
  try {
    response = await fetchFunction(targetUrl, {
      method,
      headers,
      body: serializedBody,
      signal: options.signal,
    });
  } catch (networkError) {
    const fallbackMessage =
      networkError instanceof Error && networkError.message
        ? networkError.message
        : "无法连接到后端服务";
    throw new ApiClientError(fallbackMessage, 0, fallbackMessage, null);
  }

  const rawText = await response.text();
  let parsedPayload: unknown = null;
  if (rawText.trim()) {
    try {
      parsedPayload = JSON.parse(rawText);
    } catch {
      parsedPayload = rawText;
    }
  }

  if (!response.ok) {
    const fallbackMessage = `请求失败 (HTTP ${response.status})`;
    const detail = extractFastApiErrorDetail(parsedPayload, fallbackMessage);
    throw new ApiClientError(detail, response.status, detail, parsedPayload);
  }

  return parsedPayload as TResponse;
}

export function fetchHealth(
  options?: ApiRequestOptions,
): Promise<HealthResponsePayload> {
  return requestJson<HealthResponsePayload>("/api/health", "GET", undefined, options);
}

export function fetchSessionSnapshot(
  options?: ApiRequestOptions,
): Promise<ControllerSnapshotPayload> {
  return requestJson<ControllerSnapshotPayload>(
    "/api/session",
    "GET",
    undefined,
    options,
  );
}

export function startSession(
  requestBody: SessionStartRequestPayload,
  options?: ApiRequestOptions,
): Promise<ControllerSnapshotPayload> {
  return requestJson<ControllerSnapshotPayload>(
    "/api/session/start",
    "POST",
    requestBody,
    options,
  );
}

export function stopSession(
  options?: ApiRequestOptions,
): Promise<ControllerSnapshotPayload> {
  return requestJson<ControllerSnapshotPayload>(
    "/api/session/stop",
    "POST",
    undefined,
    options,
  );
}

export function pauseSession(
  options?: ApiRequestOptions,
): Promise<ControllerSnapshotPayload> {
  return requestJson<ControllerSnapshotPayload>(
    "/api/session/pause",
    "POST",
    undefined,
    options,
  );
}

export function resumeSession(
  options?: ApiRequestOptions,
): Promise<ControllerSnapshotPayload> {
  return requestJson<ControllerSnapshotPayload>(
    "/api/session/resume",
    "POST",
    undefined,
    options,
  );
}

export function cancelReply(
  options?: ApiRequestOptions,
): Promise<CancelResponsePayload> {
  return requestJson<CancelResponsePayload>(
    "/api/session/cancel",
    "POST",
    undefined,
    options,
  );
}

export function setMute(
  requestBody?: MuteRequestPayload,
  options?: ApiRequestOptions,
): Promise<TTSStatusPayload> {
  return requestJson<TTSStatusPayload>(
    "/api/session/mute",
    "POST",
    requestBody,
    options,
  );
}

export function askQuestion(
  requestBody: SessionAskRequestPayload,
  options?: ApiRequestOptions,
): Promise<SessionAskResponsePayload> {
  return requestJson<SessionAskResponsePayload>(
    "/api/session/ask",
    "POST",
    requestBody,
    options,
  );
}

export function sendChat(
  requestBody: ChatRequestPayload,
  options?: ApiRequestOptions,
): Promise<ChatResponsePayload> {
  return requestJson<ChatResponsePayload>(
    "/api/chat",
    "POST",
    requestBody,
    options,
  );
}

export function clearChat(
  options?: ApiRequestOptions,
): Promise<ClearChatResponsePayload> {
  return requestJson<ClearChatResponsePayload>(
    "/api/chat/clear",
    "POST",
    undefined,
    options,
  );
}

export function fetchSettings(
  options?: ApiRequestOptions,
): Promise<AppSettingsViewPayload> {
  return requestJson<AppSettingsViewPayload>(
    "/api/settings",
    "GET",
    undefined,
    options,
  );
}

export function updateSettings(
  requestBody: SettingsUpdateRequestPayload,
  options?: ApiRequestOptions,
): Promise<SettingsUpdateResponsePayload> {
  return requestJson<SettingsUpdateResponsePayload>(
    "/api/settings",
    "PATCH",
    requestBody,
    options,
  );
}

export function testApiKey(
  requestBody: TestApiKeyRequestPayload,
  options?: ApiRequestOptions,
): Promise<TestApiKeyResponsePayload> {
  return requestJson<TestApiKeyResponsePayload>(
    "/api/settings/test-key",
    "POST",
    requestBody,
    options,
  );
}

export function fetchAllProviderModels(
  options?: ApiRequestOptions & { refresh?: boolean },
): Promise<ProviderCatalogsOverviewPayload> {
  const query = options?.refresh ? "?refresh=true" : "";
  return requestJson<ProviderCatalogsOverviewPayload>(
    `/api/settings/provider-models${query}`,
    "GET",
    undefined,
    options,
  );
}

export function fetchProviderModels(
  requestBody: ProviderModelsRequestPayload,
  options?: ApiRequestOptions,
): Promise<SingleProviderCatalogResponsePayload> {
  return requestJson<SingleProviderCatalogResponsePayload>(
    "/api/settings/provider-models",
    "POST",
    requestBody,
    options,
  );
}

export function fetchAudioDevices(
  options?: ApiRequestOptions,
): Promise<AudioDevicesResponsePayload> {
  return requestJson<AudioDevicesResponsePayload>(
    "/api/audio/devices",
    "GET",
    undefined,
    options,
  );
}

export function previewTts(
  requestBody?: TTSPreviewRequestPayload,
  options?: ApiRequestOptions,
): Promise<TTSPreviewResponsePayload> {
  return requestJson<TTSPreviewResponsePayload>(
    "/api/tts/preview",
    "POST",
    requestBody ?? {},
    options,
  );
}

export function toggleSessionPause(
  options?: ApiRequestOptions,
): Promise<ControllerSnapshotPayload> {
  return requestJson<ControllerSnapshotPayload>(
    "/api/session/toggle-pause",
    "POST",
    undefined,
    options,
  );
}

export function startVoicePtt(
  requestBody?: VoicePttStartRequestPayload,
  options?: ApiRequestOptions,
): Promise<VoicePttStartResponsePayload> {
  return requestJson<VoicePttStartResponsePayload>(
    "/api/voice/ptt/start",
    "POST",
    requestBody ?? { source: "ui" },
    options,
  );
}

export function stopVoicePtt(
  options?: ApiRequestOptions,
): Promise<VoicePttStopResponsePayload> {
  return requestJson<VoicePttStopResponsePayload>(
    "/api/voice/ptt/stop",
    "POST",
    undefined,
    options,
  );
}

export function toggleVoicePtt(
  requestBody?: VoicePttStartRequestPayload,
  options?: ApiRequestOptions,
): Promise<VoicePttToggleResponsePayload> {
  return requestJson<VoicePttToggleResponsePayload>(
    "/api/voice/ptt/toggle",
    "POST",
    requestBody ?? { source: "ui" },
    options,
  );
}

export function cancelVoicePtt(
  options?: ApiRequestOptions,
): Promise<VoicePttCancelResponsePayload> {
  return requestJson<VoicePttCancelResponsePayload>(
    "/api/voice/ptt/cancel",
    "POST",
    undefined,
    options,
  );
}

export function testVoiceInput(
  requestBody?: VoiceTestRequestPayload,
  options?: ApiRequestOptions,
): Promise<VoiceTestResponsePayload> {
  return requestJson<VoiceTestResponsePayload>(
    "/api/voice/test",
    "POST",
    requestBody ?? {},
    options,
  );
}

export function fetchGameWiki(
  gameName?: string | null,
  options?: ApiRequestOptions,
): Promise<GameWikiViewPayload> {
  const query = gameName?.trim()
    ? `?game_name=${encodeURIComponent(gameName.trim())}`
    : "";
  return requestJson<GameWikiViewPayload>(
    `/api/wiki${query}`,
    "GET",
    undefined,
    options,
  );
}

export function updateGameWiki(
  requestBody: GameWikiUpdateRequestPayload,
  options?: ApiRequestOptions,
): Promise<GameWikiViewPayload> {
  return requestJson<GameWikiViewPayload>(
    "/api/wiki",
    "PATCH",
    requestBody,
    options,
  );
}

export function buildGameWiki(
  requestBody: GameWikiBuildRequestPayload,
  options?: ApiRequestOptions,
): Promise<GameWikiBuildResponsePayload> {
  return requestJson<GameWikiBuildResponsePayload>(
    "/api/wiki/build",
    "POST",
    requestBody,
    options,
  );
}
