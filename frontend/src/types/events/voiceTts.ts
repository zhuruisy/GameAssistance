/**
 * Voice input (PTT / STT), audio device discovery, and TTS wire contracts.
 */

import type { AskMode } from "./common";

export type VoiceStatusState = "idle" | "recording" | "transcribing" | "error";
export type VoiceTriggerMode = "hold" | "toggle";
export type VoiceSttProvider = "auto" | "gemini" | "openrouter" | "openai";
export type VoiceInputSource = "text" | "voice";

export interface VoiceStatusPayload {
  state: VoiceStatusState;
  trigger_mode: VoiceTriggerMode;
  input_device: string | null;
  started_at_epoch: number | null;
  duration_seconds: number | null;
  rms_level: number | null;
  last_transcript: string | null;
  last_stt_latency_seconds: number | null;
  last_stt_model: string | null;
  error_message: string | null;
}

export interface TTSStatsPayload {
  sentences_enqueued: number;
  sentences_synthesized: number;
  sentences_cancelled: number;
  interrupts_count: number;
  errors_count: number;
  bytes_played: number;
  last_ttfa_seconds: number | null;
  is_speaking: boolean;
  is_muted: boolean;
}

export interface TTSStatusPayload {
  enabled: boolean;
  status_reason: string;
  muted: boolean;
  model: string | null;
  voice: string | null;
  speed: number | null;
  volume?: number | null;
  output_device?: string | null;
  stats: TTSStatsPayload | null;
}

export interface AudioOutputDevicePayload {
  name: string;
  host_api: string;
  is_default: boolean;
  is_wasapi: boolean;
}

export interface AudioInputDevicePayload {
  name: string;
  host_api: string;
  is_default: boolean;
  is_wasapi: boolean;
  default_sample_rate_hz?: number;
  max_input_channels?: number;
}

export interface AudioDevicesResponsePayload {
  selected_device: string | null;
  selected_output_device?: string | null;
  selected_input_device?: string | null;
  devices: AudioOutputDevicePayload[];
  output_devices?: AudioOutputDevicePayload[];
  input_devices?: AudioInputDevicePayload[];
}

export interface VoicePttStartRequestPayload {
  mode?: AskMode | null;
  source?: "hotkey" | "ui";
}

export interface VoicePttStartResponsePayload {
  ok: boolean;
  already_recording: boolean;
  voice: VoiceStatusPayload;
}

export interface VoicePttStopResponsePayload {
  ok: boolean;
  accepted: boolean;
  reason: string;
  duration_seconds?: number | null;
  rms_level?: number | null;
  voice: VoiceStatusPayload;
}

export interface VoicePttToggleResponsePayload {
  action: "started" | "stopped";
  ok: boolean;
  accepted?: boolean;
  reason?: string;
  voice: VoiceStatusPayload;
}

export interface VoicePttCancelResponsePayload {
  ok: boolean;
  cancelled: boolean;
  voice: VoiceStatusPayload;
}

export interface VoiceTestRequestPayload {
  duration_seconds?: number;
  input_device?: string | null;
  stt_provider?: VoiceSttProvider | null;
  stt_model?: string | null;
}

export interface VoiceTestResponsePayload {
  ok: boolean;
  device_name: string | null;
  duration_seconds: number;
  rms_level: number;
  peak_level: number;
  silence_detected: boolean;
  transcript: string;
  stt_provider: string | null;
  stt_model: string | null;
  stt_latency_seconds: number | null;
  error: string | null;
}

export interface TTSPreviewRequestPayload {
  text?: string;
  model?: string | null;
  voice?: string | null;
  speed?: number | null;
  volume?: number | null;
  output_device?: string | null;
  instructions?: string | null;
}

export interface TTSPreviewResponsePayload {
  ok: boolean;
  model: string;
  voice: string;
  speed: number;
  volume: number;
  output_device: string | null;
  ttfa_seconds: number;
}
