import { useCallback, useEffect, useMemo, useRef, useState } from "react";
import {
  ApiClientError,
  fetchAllProviderModels,
  fetchAudioDevices,
  fetchProviderModels,
  fetchSettings,
  previewTts,
  testApiKey,
  testVoiceInput,
  updateSettings,
  type ApiRequestOptions,
} from "../lib/apiClient";
import type {
  AppSettingsViewPayload,
  AudioInputDevicePayload,
  AudioOutputDevicePayload,
  ConnectionState,
  ProviderCatalogsOverviewPayload,
  ProviderModelsRequestPayload,
  SettingsUpdateRequestPayload,
  SettingsUpdateResponsePayload,
  SingleProviderCatalogResponsePayload,
  TestApiKeyRequestPayload,
  TestApiKeyResponsePayload,
  TTSPreviewRequestPayload,
  TTSPreviewResponsePayload,
  VoiceTestRequestPayload,
  VoiceTestResponsePayload,
} from "../types/events";

const LIVE_VOLUME_THROTTLE_MILLISECONDS = 100;

function isValidSettingsView(value: unknown): value is AppSettingsViewPayload {
  if (!value || typeof value !== "object") {
    return false;
  }
  const candidate = value as Partial<AppSettingsViewPayload>;
  return (
    typeof candidate.has_any_llm_key === "boolean" &&
    Boolean(candidate.api_keys && typeof candidate.api_keys === "object") &&
    Boolean(candidate.values && typeof candidate.values === "object")
  );
}

export interface UseAppSettingsOptions {
  connectionState: ConnectionState;
  sseSettingsSnapshot: AppSettingsViewPayload | null;
  sseTtsVolume: number | null | undefined;
  apiBaseUrl?: string;
  fetchImplementation?: typeof fetch;
}

export interface UseAppSettingsResult {
  settings: AppSettingsViewPayload | null;
  audioDevices: AudioOutputDevicePayload[];
  audioInputDevices: AudioInputDevicePayload[];
  liveVolume: number;
  isLoadingSettings: boolean;
  isLoadingDevices: boolean;
  isSaving: boolean;
  isPreviewing: boolean;
  isTestingVoice: boolean;
  errorMessage: string | null;
  refreshSettings: () => Promise<AppSettingsViewPayload | null>;
  refreshAudioDevices: () => Promise<AudioOutputDevicePayload[]>;
  saveSettings: (
    patch: SettingsUpdateRequestPayload,
  ) => Promise<SettingsUpdateResponsePayload>;
  setLiveVolume: (volume: number, options?: { commit?: boolean }) => void;
  previewVoice: (
    payload?: TTSPreviewRequestPayload,
  ) => Promise<TTSPreviewResponsePayload>;
  runTestApiKey: (
    payload: TestApiKeyRequestPayload,
  ) => Promise<TestApiKeyResponsePayload>;
  loadAllProviderModels: (options?: {
    refresh?: boolean;
  }) => Promise<ProviderCatalogsOverviewPayload>;
  loadProviderModels: (
    payload: ProviderModelsRequestPayload,
  ) => Promise<SingleProviderCatalogResponsePayload>;
  runTestVoiceInput: (
    payload?: VoiceTestRequestPayload,
  ) => Promise<VoiceTestResponsePayload>;
  dismissError: () => void;
}

export function useAppSettings(
  options: UseAppSettingsOptions,
): UseAppSettingsResult {
  const {
    connectionState,
    sseSettingsSnapshot,
    sseTtsVolume,
    apiBaseUrl,
    fetchImplementation,
  } = options;

  const requestOptions = useMemo<ApiRequestOptions>(
    () => ({
      apiBaseUrl,
      fetchImplementation,
    }),
    [apiBaseUrl, fetchImplementation],
  );

  const [settings, setSettings] = useState<AppSettingsViewPayload | null>(null);
  const [audioDevices, setAudioDevices] = useState<AudioOutputDevicePayload[]>(
    [],
  );
  const [audioInputDevices, setAudioInputDevices] = useState<
    AudioInputDevicePayload[]
  >([]);
  const [liveVolume, setLiveVolumeState] = useState<number>(1.0);
  const [isLoadingSettings, setIsLoadingSettings] = useState(false);
  const [isLoadingDevices, setIsLoadingDevices] = useState(false);
  const [isSaving, setIsSaving] = useState(false);
  const [isPreviewing, setIsPreviewing] = useState(false);
  const [isTestingVoice, setIsTestingVoice] = useState(false);
  const [errorMessage, setErrorMessage] = useState<string | null>(null);

  const isDraggingVolumeReference = useRef(false);
  const pendingVolumeReference = useRef<number | null>(null);
  const volumeTimerReference = useRef<ReturnType<typeof setTimeout> | null>(
    null,
  );
  const lastVolumeSentTimestampReference = useRef<number>(0);

  const refreshSettings =
    useCallback(async (): Promise<AppSettingsViewPayload | null> => {
      setIsLoadingSettings(true);
      try {
        const fetched = await fetchSettings(requestOptions);
        if (!isValidSettingsView(fetched)) {
          return null;
        }
        setSettings(fetched);
        if (!isDraggingVolumeReference.current) {
          setLiveVolumeState(fetched.values.tts_volume);
        }
        return fetched;
      } catch {
        // Non-fatal in offline/stub environments or while backend restarts.
        return null;
      } finally {
        setIsLoadingSettings(false);
      }
    }, [requestOptions]);

  const refreshAudioDevices = useCallback(async (): Promise<
    AudioOutputDevicePayload[]
  > => {
    setIsLoadingDevices(true);
    try {
      const response = await fetchAudioDevices(requestOptions);
      if (response && Array.isArray(response.input_devices)) {
        setAudioInputDevices(response.input_devices);
      }
      if (response && Array.isArray(response.devices)) {
        setAudioDevices(response.devices);
        return response.devices;
      }
      return [];
    } catch {
      return [];
    } finally {
      setIsLoadingDevices(false);
    }
  }, [requestOptions]);

  // Fetch initial settings once SSE connects.
  useEffect(() => {
    if (connectionState !== "connected") {
      return;
    }
    void refreshSettings();
  }, [connectionState, refreshSettings]);

  // Synchronize live SSE settings_updated broadcasts from other views/tabs.
  useEffect(() => {
    if (!sseSettingsSnapshot || !isValidSettingsView(sseSettingsSnapshot)) {
      return;
    }
    setSettings(sseSettingsSnapshot);
    if (!isDraggingVolumeReference.current) {
      setLiveVolumeState(sseSettingsSnapshot.values.tts_volume);
    }
  }, [sseSettingsSnapshot]);

  // Synchronize external tts_status volume updates when user is not actively dragging.
  useEffect(() => {
    if (
      typeof sseTtsVolume === "number" &&
      Number.isFinite(sseTtsVolume) &&
      !isDraggingVolumeReference.current
    ) {
      setLiveVolumeState(sseTtsVolume);
    }
  }, [sseTtsVolume]);

  useEffect(() => {
    return () => {
      if (volumeTimerReference.current !== null) {
        clearTimeout(volumeTimerReference.current);
        volumeTimerReference.current = null;
      }
    };
  }, []);

  const saveSettings = useCallback(
    async (
      patch: SettingsUpdateRequestPayload,
    ): Promise<SettingsUpdateResponsePayload> => {
      setIsSaving(true);
      setErrorMessage(null);
      try {
        const response = await updateSettings(patch, requestOptions);
        if (response && isValidSettingsView(response.settings)) {
          setSettings(response.settings);
          if (!isDraggingVolumeReference.current) {
            setLiveVolumeState(response.settings.values.tts_volume);
          }
        }
        return response;
      } catch (error) {
        const detail =
          error instanceof ApiClientError
            ? error.detail
            : error instanceof Error && error.message
              ? error.message
              : "Failed to save settings. Please try again.";
        setErrorMessage(detail);
        throw error;
      } finally {
        setIsSaving(false);
      }
    },
    [requestOptions],
  );

  const flushVolumePatch = useCallback(
    async (volumeValue: number): Promise<void> => {
      lastVolumeSentTimestampReference.current = Date.now();
      try {
        const response = await updateSettings(
          { tts_volume: volumeValue },
          requestOptions,
        );
        if (response && isValidSettingsView(response.settings)) {
          setSettings(response.settings);
        }
      } catch {
        // Transient volume sync errors do not disrupt active UI controls.
      }
    },
    [requestOptions],
  );

  const setLiveVolume = useCallback(
    (volume: number, volumeOptions?: { commit?: boolean }) => {
      const clamped = Math.max(0, Math.min(1.5, Math.round(volume * 100) / 100));
      setLiveVolumeState(clamped);

      const isCommit = Boolean(volumeOptions?.commit);
      if (isCommit) {
        isDraggingVolumeReference.current = false;
        pendingVolumeReference.current = null;
        if (volumeTimerReference.current !== null) {
          clearTimeout(volumeTimerReference.current);
          volumeTimerReference.current = null;
        }
        void flushVolumePatch(clamped);
        return;
      }

      isDraggingVolumeReference.current = true;
      pendingVolumeReference.current = clamped;

      const elapsed = Date.now() - lastVolumeSentTimestampReference.current;
      if (
        elapsed >= LIVE_VOLUME_THROTTLE_MILLISECONDS &&
        volumeTimerReference.current === null
      ) {
        pendingVolumeReference.current = null;
        void flushVolumePatch(clamped);
        return;
      }

      if (volumeTimerReference.current === null) {
        const delayMilliseconds = Math.max(
          16,
          LIVE_VOLUME_THROTTLE_MILLISECONDS - elapsed,
        );
        volumeTimerReference.current = setTimeout(() => {
          volumeTimerReference.current = null;
          const latestPending = pendingVolumeReference.current;
          pendingVolumeReference.current = null;
          if (latestPending !== null) {
            void flushVolumePatch(latestPending);
          }
        }, delayMilliseconds);
      }
    },
    [flushVolumePatch],
  );

  const previewVoice = useCallback(
    async (
      payload?: TTSPreviewRequestPayload,
    ): Promise<TTSPreviewResponsePayload> => {
      setIsPreviewing(true);
      setErrorMessage(null);
      try {
        return await previewTts(payload, requestOptions);
      } catch (error) {
        const detail =
          error instanceof ApiClientError
            ? error.detail
            : error instanceof Error && error.message
              ? error.message
              : "Voice preview failed. Check OpenRouter API Key and network.";
        setErrorMessage(detail);
        throw error;
      } finally {
        setIsPreviewing(false);
      }
    },
    [requestOptions],
  );

  const runTestApiKey = useCallback(
    async (
      payload: TestApiKeyRequestPayload,
    ): Promise<TestApiKeyResponsePayload> => {
      return testApiKey(payload, requestOptions);
    },
    [requestOptions],
  );

  const loadAllProviderModels = useCallback(
    async (catalogOptions?: {
      refresh?: boolean;
    }): Promise<ProviderCatalogsOverviewPayload> => {
      return fetchAllProviderModels({
        ...requestOptions,
        refresh: catalogOptions?.refresh,
      });
    },
    [requestOptions],
  );

  const loadProviderModels = useCallback(
    async (
      payload: ProviderModelsRequestPayload,
    ): Promise<SingleProviderCatalogResponsePayload> => {
      return fetchProviderModels(payload, requestOptions);
    },
    [requestOptions],
  );

  const runTestVoiceInput = useCallback(
    async (
      payload?: VoiceTestRequestPayload,
    ): Promise<VoiceTestResponsePayload> => {
      setIsTestingVoice(true);
      try {
        return await testVoiceInput(payload, requestOptions);
      } finally {
        setIsTestingVoice(false);
      }
    },
    [requestOptions],
  );

  const dismissError = useCallback(() => {
    setErrorMessage(null);
  }, []);

  return {
    settings,
    audioDevices,
    audioInputDevices,
    liveVolume,
    isLoadingSettings,
    isLoadingDevices,
    isSaving,
    isPreviewing,
    isTestingVoice,
    errorMessage,
    refreshSettings,
    refreshAudioDevices,
    saveSettings,
    setLiveVolume,
    previewVoice,
    runTestApiKey,
    loadAllProviderModels,
    loadProviderModels,
    runTestVoiceInput,
    dismissError,
  };
}
