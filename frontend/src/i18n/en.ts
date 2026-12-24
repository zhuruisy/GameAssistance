export const enMessages = {
  // App-level chrome, banners & wide workbench
  "app.documentTitle": "GameAssistance · Real-Time Game Companion",
  "app.backendStartingFallback": "Starting local Python backend...",
  "app.backendFailedFallback":
    "Failed to start local Python backend. Check uv and Python environment.",
  "app.missingKeyBanner":
    "No model API key configured yet. Add a Gemini, OpenRouter, or OpenAI key in Settings to get started.",
  "app.configureApiKeys": "Configure API Keys",
  "app.dismissError": "Dismiss error",
  "app.workbenchAriaLabel": "Watch workbench",
  "app.activeWatchWindow": "Watching Window",
  "app.connectedGameFallback": "Connected Game",
  "app.resumeWatch": "Resume Watch",
  "app.pauseAutoTalk": "Pause Auto Talk",
  "app.stop": "Stop",
  "app.quickVoiceVolume": "Quick Voice Volume",

  // Header & status chrome
  "header.pacing.fast": "Fast",
  "header.pacing.balanced": "Balanced",
  "header.pacing.strategy": "Strategy",
  "header.status.reconnecting": "Disconnected, reconnecting",
  "header.status.connecting": "Connecting to backend",
  "header.status.running": "Watching live",
  "header.status.paused": "Auto-watch paused",
  "header.status.stopping": "Stopping",
  "header.status.stopped": "Watch ended",
  "header.status.idle": "Waiting to connect a game window",
  "header.ttsDisabled.idle":
    "Voice on standby (wakes automatically when chatting or watching)",
  "header.ttsDisabled.dry_run": "Voice disabled in dry-run mode",
  "header.ttsDisabled.disabled_by_request":
    "Voice disabled for this session",
  "header.ttsDisabled.missing_api_key":
    "OPENROUTER_API_KEY not configured — text-only mode",
  "header.ttsDisabled.audio_device_unavailable":
    "No audio output device detected — text-only mode",
  "header.ttsDisabled.tts_unavailable":
    "TTS service unavailable — text-only mode",
  "header.ttsDisabled.default": "Voice output is currently disabled",
  "header.mute.unmuteTitle": "Unmute voice output",
  "header.mute.muteTitle": "Mute voice output (saves TTS cost)",
  "header.toolbarAriaLabel": "Session controls",
  "header.layout.ariaLabel": "Toggle Standard and Compact companion layout",
  "header.layout.toStandardTitle": "Expand to Standard two-column window (1080×720)",
  "header.layout.toCompactTitle": "Shrink to Compact companion sidebar (420×780)",
  "header.layout.standard": "Standard",
  "header.layout.compact": "Compact",
  "header.pin.ariaLabel": "Always on top",
  "header.pin.unpinTitle": "Disable always on top",
  "header.pin.pinTitle": "Pin window on top",
  "header.pin.pinned": "Pinned",
  "header.pin.pin": "Pin",
  "header.telemetry.ariaLabel": "Toggle telemetry",
  "header.telemetry.title": "Toggle frame, model, and latency telemetry",
  "header.telemetry.label": "Stats",
  "header.clearChat.ariaLabel": "Clear chat",
  "header.clearChat.title": "Clear current conversation history",
  "header.clearChat.label": "Clear",
  "header.voice.ariaLabel": "Mute voice",
  "header.voice.noVoice": "No Voice",
  "header.voice.muted": "Muted",
  "header.voice.active": "Voice",
  "header.pause.resumeAria": "Resume watching",
  "header.pause.pauseAria": "Pause watching",
  "header.pause.resumeTitle": "Resume proactive commentary",
  "header.pause.pauseTitle":
    "Pause proactive speech (keeps capture running for live Q&A)",
  "header.pause.resume": "Resume",
  "header.pause.pause": "Pause",
  "header.stop.ariaLabel": "Stop watching",
  "header.stop.title": "Stop active watch session and release capture worker",
  "header.stop.label": "Stop",
  "header.language.switchToZhAria": "Switch interface and AI replies to 中文",
  "header.language.switchToEnAria": "Switch interface and AI replies to EN",
  "header.language.switchToZhTitle": "Switch UI & AI replies to Simplified Chinese (简体中文)",
  "header.language.switchToEnTitle": "Switch UI & AI replies to English",
  "header.settings.ariaLabel": "Settings",
  "header.settings.closeTitle": "Close Settings and return to chat",
  "header.settings.openTitle": "Open Settings",
  "header.settings.label": "Settings",
  "header.ttsSpeaking": "TTS Speaking",

  // Connect Window Card
  "connect.sectionAria": "Connect game window",
  "connect.title": "Connect Game Window",
  "connect.expandHint": "· Click to expand",
  "connect.privacyDesktop":
    "Pick a visible window to connect by exact handle; scanning runs locally on click and is never sent to the backend or AI.",
  "connect.privacyBrowser":
    "Matches only the keyword you enter without enumerating other open windows.",
  "connect.pickWindow": "Choose Game Window",
  "connect.changeWindow": "Change Game Window",
  "connect.clearWindow": "Clear selected window",
  "connect.protectedProcess": "Protected process",
  "connect.minimizedBadge": "Minimized",
  "connect.minimizedWarning":
    "This window is minimized. Restore it first to avoid capturing a black screen.",
  "connect.recentWindows": "Recent",
  "connect.removeRecentAria": "Remove recent window {title}",
  "connect.removeRecentTitle": "Remove {title}",
  "connect.manualToggle": "Or enter window title keyword manually",
  "connect.windowKeywordLabel": "Game Window Title Keyword",
  "connect.windowKeywordPlaceholder": "e.g. Dota 2 or The Bazaar",
  "connect.pacingLabel": "Game Pacing Preset",
  "connect.pacingLegend": "Select game pacing preset",
  "connect.pacing.auto": "Auto",
  "connect.pacing.fast": "Fast",
  "connect.pacing.balanced": "Balanced",
  "connect.pacing.strategy": "Strategy",
  "connect.advancedToggle": "Advanced Options",
  "connect.gameNameLabel": "Profile Name Override (game_name, optional)",
  "connect.gameNamePlaceholder": "Defaults to window title",
  "connect.fastModelLabel": "Companion Model Override (fast_model, optional)",
  "connect.fastModelPlaceholder": "e.g. qwen/qwen3-vl-235b-a22b-instruct",
  "connect.engineLabel": "Model Engine",
  "connect.engineLegend": "Select model engine",
  "connect.engine.default": "Default",
  "connect.videoModeLabel": "Motion Escalation (video_mode)",
  "connect.videoModeLegend": "Select motion escalation mode",
  "connect.videoMode.dual": "Dual Frame",
  "connect.videoMode.mp4": "Short Clip",
  "connect.videoMode.off": "Off",
  "connect.enableTts": "Enable local voice output (TTS)",
  "connect.dryRun": "Dry-run (routing only)",
  "connect.ttsSpeedLabel": "Speech Speed (tts_speed, optional)",
  "connect.reconnectingHint":
    "Event stream is reconnecting. Make sure the local FastAPI backend (:8000) is running.",
  "connect.reselectWindow": "Choose Another Window",
  "connect.submitting": "Connecting...",
  "connect.startWatching": "Start Watching",
  "connect.errorNeedWindowDesktop":
    "Select a game window first, or enter a window title keyword below.",
  "connect.errorNeedWindowBrowser": "Enter a game window title keyword first.",
  "connect.errorInvalidSpeed": "Speech speed must be between 0.25 and 4.0.",
  "connect.errorStartFailed":
    "Failed to start watch session. Confirm the game window is open and the backend is running.",

  // Window Picker Dialog
  "picker.closeAria": "Close window picker",
  "picker.title": "Choose a Game Window to Watch",
  "picker.privacyDescription":
    "Thumbnails are rendered temporarily in local memory only — never written to disk or sent to the backend or AI.",
  "picker.searchLabel": "Filter by window title or process name",
  "picker.searchPlaceholder":
    "Filter by title or process (e.g. Dota 2, dota2.exe)...",
  "picker.refresh": "Refresh",
  "picker.scanning": "Scanning open desktop windows...",
  "picker.loadErrorTitle": "Could not list desktop windows",
  "picker.loadErrorFallback":
    "Failed to enumerate local windows. You can enter a window title keyword manually instead.",
  "picker.retry": "Retry Scan",
  "picker.emptyTitle": "No capturable desktop windows detected.",
  "picker.emptyHint":
    "Launch your game and click Refresh, or close this dialog to connect by keyword.",
  "picker.noMatch": "No windows matching \"{query}\".",
  "picker.clearFilter": "Clear Filter",
  "picker.listAria": "Capturable windows list",
  "picker.previewLoading": "Generating preview...",
  "picker.previewMinimized": "Minimized · Restore to preview",
  "picker.previewBlankTitle": "Preview unavailable for this renderer",
  "picker.previewBlankHint": "WGC capture still works once selected",
  "picker.previewUnavailable": "Static preview unavailable",
  "picker.utilityBadge": "App",
  "picker.footerRefreshing": "Refreshing window list...",
  "picker.footerCount": "{count} windows · Double-click a card to start",
  "picker.cancel": "Cancel",
  "picker.confirm": "Select Window",
  "picker.quickStart": "Start Now",

  // Chat Feed & Message Row
  "chat.feedAria": "Chat and companion message feed",
  "chat.emptyIdleTitle": "Chat anytime or prep a new game profile",
  "chat.emptyPausedTitle": "Auto-watch is paused",
  "chat.emptyWatchingTitle": "Quietly watching your game",
  "chat.emptyIdleBody":
    "Chat about builds, ask the Agent to build a local game Wiki, or connect a game window to start watching.",
  "chat.emptyPausedBody":
    "Ask a question anytime below — pick a fast live-frame tier or switch to Agent for tools.",
  "chat.emptyWatchingBody":
    "I'll chime in on big plays or turning points. You can also ask anytime or have Agent lock rosters & calibrate OCR.",
  "chat.jumpToLatest": "Jump to latest",
  "chat.userBadge": "You",
  "chat.voiceBadge": "Voice",
  "chat.voiceBadgeTitle": "Voice question",
  "chat.tier.fast": "Fast",
  "chat.tier.medium": "Tactical",
  "chat.tier.strong": "Coach",
  "chat.tier.utility": "Notes",
  "chat.tier.agent": "Agent",
  "chat.role.companion": "Buddy",
  "chat.role.agent": "Assistant",
  "chat.role.ask": "Q&A",
  "chat.role.coach": "Coach",
  "chat.role.tactical": "Tactical",
  "chat.streaming": "Thinking...",
  "chat.cancelled": "Interrupted",
  "chat.cancelledBeforeSpeaking": "[Interrupted before speaking]",
  "chat.toolActivityAria": "Tool calls",
  "chat.tool.web_search_game_info": "Web Search Game Info",
  "chat.tool.build_or_update_game_wiki": "Build / Update Game Wiki",
  "chat.tool.read_game_knowledge": "Read Local Profile & Logs",
  "chat.tool.get_watch_status_and_state": "Read Watch & Match State",
  "chat.tool.inspect_live_game_media": "Inspect Live Frame / Clip",
  "chat.tool.bootstrap_match_roster_and_state": "Bootstrap Match Roster",
  "chat.tool.calibrate_game_hud_ocr": "Calibrate Local HUD OCR",
  "chat.tool.control_watch_session": "Control Watch Session",
  "chat.telemetry.ttft": "TTFT {seconds}s",
  "chat.telemetry.total": "Total {seconds}s",
  "chat.telemetry.video": "Dual-frame / Clip",

  // Match State Drawer
  "state.panelAria": "Live match memory",
  "state.title": "Match Memory",
  "state.updatedAt": "Updated #{frame}",
  "state.loaded": "Memory loaded",
  "state.waiting": "Waiting for first read",
  "state.fieldCount": "{count} fields",
  "state.fieldTooltip": "Source: {source} | Frame #{frame}",
  "state.emptyNotes":
    "No low-frequency match notes yet — updates automatically once in-game.",
  "state.boolTrue": "Yes",
  "state.boolFalse": "No",
  "state.unknown": "Unknown",
  "state.source.bootstrap": "Roster",
  "state.source.ocr": "OCR",
  "state.source.decision": "Route",
  "state.source.vision": "Vision",
  "state.source.log": "Log",

  // Question Composer
  "composer.modeLegend": "Select reply mode or model tier",
  "composer.mode.fast": "Fast",
  "composer.mode.medium": "Tactical",
  "composer.mode.strong": "Coach",
  "composer.mode.agent": "Agent",
  "composer.modeHint.agent": "Tools",
  "composer.silence": "Silence",
  "composer.silenceTitle":
    "Interrupt active reply and stop voice output (Esc)",
  "composer.listeningToggle":
    "Listening... Press hotkey or click mic again to send",
  "composer.listeningHold": "Listening... Release to transcribe and send",
  "composer.transcribing": "Transcribing speech...",
  "composer.cancelVoiceAria": "Cancel voice question",
  "composer.cancel": "Cancel",
  "composer.textareaAria": "Send a message to your game companion",
  "composer.placeholderConnecting": "Connecting to local backend...",
  "composer.placeholderIdle":
    "Chat anytime, build a game Wiki, or say 'watch Dota 2'...",
  "composer.placeholderAgent":
    "Ask Agent to search patches, lock rosters, calibrate OCR, or control watch...",
  "composer.placeholderInGame":
    "Ask about the current screen (Enter interrupts & sends, Shift+Enter newline)",
  "composer.micToggleStopAria": "Stop recording and send",
  "composer.micToggleStartAria": "Click to start voice question",
  "composer.micHoldAria": "Hold to speak voice question",
  "composer.micToggleStopTitle": "Click to stop recording and send",
  "composer.micToggleStartTitle":
    "Click to start voice question (uses active reply tier)",
  "composer.micHoldTitle":
    "Hold to speak, release to send (uses active reply tier)",
  "composer.sendAria": "Send message",
  "composer.pttHintToggle": " · Press {key} to talk",
  "composer.pttHintHold": " · Hold {key} to talk",
  "composer.helperConnecting": "Connecting to local backend (:8000)...",
  "composer.helperInGame": "Enter interrupts & sends · Esc silences{pttHint}",
  "composer.helperIdle": "Always-on Agent · Enter sends · Esc silences{pttHint}",
  "composer.errorSendFailed": "Failed to send message. Please try again.",
  "composer.errorMicStart": "Failed to start microphone recording.",
  "composer.errorMicStop": "Failed to stop recording.",
  "composer.errorMicToggle": "Voice question action failed.",

  // Settings View Shell
  "settings.sectionAria": "App Settings",
  "settings.backToChat": "Back to Chat",
  "settings.title": "Settings",
  "settings.escHint": "Press Esc to return · Background watch stays active",
  "settings.navAria": "Settings sections",
  "settings.tab.api_keys": "API Keys",
  "settings.tab.voice_audio": "Voice & Audio",
  "settings.tab.shortcuts_voice": "Shortcuts & Voice",
  "settings.tab.models": "Models",
  "settings.tab.general": "General",
  "settings.loading": "Loading settings...",
  "settings.unavailableTitle": "Could not load backend settings",
  "settings.unavailableBody":
    "Confirm the local Python backend (:8000) is connected and try again.",
  "settings.reload": "Reload",

  // Settings -> API Keys
  "settings.apiKeys.title": "API Keys",
  "settings.apiKeys.subtitle":
    "Keys are stored only in your local user folder, never committed to git, and never sent back in plaintext.",
  "settings.apiKeys.dpapiNote":
    " Encrypted at rest on Windows using current-user DPAPI.",
  "settings.apiKeys.geminiDesc":
    "Core vision brain, Decision 2 gating, Google Search grounding, and Gemini 3.5 Transcribe STT (Recommended).",
  "settings.apiKeys.geminiPlaceholder": "Paste Google AI Studio API Key (AIza...)",
  "settings.apiKeys.openrouterDesc":
    "Powers real-time voice output (Seed-TTS 3.0) and optional open-source vision models like Qwen / DeepSeek.",
  "settings.apiKeys.openrouterPlaceholder": "Paste OpenRouter API Key (sk-or-v1-...)",
  "settings.apiKeys.openaiDesc":
    "Optional backup vision and outer Agent model engine (Responses API, store=False).",
  "settings.apiKeys.openaiPlaceholder": "Paste OpenAI API Key (sk-...)",
  "settings.apiKeys.badgeMissing": "Not Set",
  "settings.apiKeys.badgeDpapi": "Encrypted (DPAPI)",
  "settings.apiKeys.badgeSaved": "Saved",
  "settings.apiKeys.badgeEnv": "From .env / env",
  "settings.apiKeys.updateLabel": "Update key (leave blank to keep current)",
  "settings.apiKeys.enterLabel": "Enter API Key",
  "settings.apiKeys.hideKeyAria": "Hide {provider} key",
  "settings.apiKeys.showKeyAria": "Show {provider} key",
  "settings.apiKeys.save": "Save Key",
  "settings.apiKeys.test": "Test Connection",
  "settings.apiKeys.clearSaved": "Clear Saved",
  "settings.apiKeys.errorEmpty": "Paste a new API key before saving.",
  "settings.apiKeys.savedDpapi":
    "Encrypted with Windows DPAPI and applied immediately.",
  "settings.apiKeys.savedPlain": "Saved to local settings and applied immediately.",
  "settings.apiKeys.saveFailed": "Failed to save API key. Please try again.",
  "settings.apiKeys.clearedFallback":
    "Cleared saved key. Now falling back to .env / environment variable.",
  "settings.apiKeys.cleared": "Cleared saved key.",
  "settings.apiKeys.clearFailed": "Failed to clear key.",
  "settings.apiKeys.testFailed":
    "Connection test failed. Check local backend service.",
  "settings.apiKeys.configPathLabel": "Local settings file:",

  // Settings -> Voice & Audio
  "settings.voice.title": "Voice & Audio",
  "settings.voice.subtitle":
    "Volume adjusts smoothly within 20 ms in the audio callback; voice, speed, and output device hot-reload without reconnecting.",
  "settings.voice.liveVolume": "Live Voice Volume",
  "settings.voice.muted": "Muted",
  "settings.voice.mute": "Mute",
  "settings.voice.volZero": "0% (Silent)",
  "settings.voice.volNormal": "100% (Native)",
  "settings.voice.volBoost": "150% (Boost · Soft-clipped)",
  "settings.voice.outputDevice": "Audio Output Device (Windows WASAPI Shared)",
  "settings.voice.refreshDevices": "Refresh",
  "settings.voice.systemDefaultDevice": "Follow System Default Output (Recommended)",
  "settings.voice.missingDevice":
    "{name} (Disconnected — falls back to system default)",
  "settings.voice.defaultTag": " [System Default]",
  "settings.voice.speed": "Speech Speed",
  "settings.voice.speedAria": "{speed}x speed",
  "settings.voice.speedSlow": "0.50× Slow",
  "settings.voice.speedRecommended": "1.12× Recommended",
  "settings.voice.speedFast": "2.00× Fast",
  "settings.voice.model": "TTS Voice Model (OpenRouter)",
  "settings.voice.voiceId": "Voice ID",
  "settings.voice.instructions":
    "Style Instructions (optional — leave blank for most natural tone)",
  "settings.voice.instructionsPlaceholder":
    "Leave blank (recommended); supported models accept hints like 'cheerful and casual'",
  "settings.voice.enableByDefault":
    "Enable voice output by default when starting watch",
  "settings.voice.preview": "Preview Voice",
  "settings.voice.save": "Save Audio Settings",
  "settings.voice.reset": "Reset Defaults",
  "settings.voice.savedMsg":
    "Audio settings saved and hot-reloaded (volume is instant; voice/speed applies on the next line).",
  "settings.voice.saveFailed": "Failed to save audio settings.",
  "settings.voice.resetMsg": "Voice & audio settings restored to defaults.",
  "settings.voice.resetFailed": "Failed to restore default settings.",
  "settings.voice.previewSuccess":
    "Playing sample (TTFA {ttfa} ms · Device: {device}).",
  "settings.voice.previewFallbackDevice": "System Default",
  "settings.voice.previewFailed":
    "Voice preview failed. Confirm your OpenRouter API Key is configured.",

  // Settings -> Shortcuts & Voice Input
  "settings.shortcuts.title": "Shortcuts & Voice Input",
  "settings.shortcuts.subtitle":
    "Trigger Push-to-Talk, interrupt speech, mute, or pause auto-watch without alt-tabbing out of your game.",
  "settings.shortcuts.cardTitle":
    "Global Shortcuts (Windows RegisterHotKey · Anti-Cheat Safe)",
  "settings.shortcuts.desktopOnlyBadge": "Desktop Only",
  "settings.shortcuts.browserNotice":
    "Running in browser mode — OS global hotkeys require the Tauri desktop app. You can still edit and save bindings here, and the composer mic button works in browser mode.",
  "settings.shortcuts.pttLabel": "Push-to-Talk / Voice Question",
  "settings.shortcuts.pttDesc":
    "Ask by voice without alt-tabbing; immediately interrupts active speech and starts listening",
  "settings.shortcuts.cancelLabel": "Silence / Interrupt Reply",
  "settings.shortcuts.cancelDesc":
    "Stops active reply generation, recording, and remaining voice playback",
  "settings.shortcuts.muteLabel": "Mute / Unmute Voice",
  "settings.shortcuts.muteDesc":
    "Skips cloud TTS synthesis while muted to save cost; text still streams live",
  "settings.shortcuts.pauseLabel": "Pause / Resume Auto-Watch",
  "settings.shortcuts.pauseDesc":
    "Toggles proactive commentary while keeping capture alive for voice Q&A",
  "settings.shortcuts.statusRegistered": "Active",
  "settings.shortcuts.statusDisabled": "Disabled",
  "settings.shortcuts.statusConflict": "Conflict",
  "settings.shortcuts.statusInvalid": "Invalid",
  "settings.shortcuts.conflictFallback": "Shortcut conflict or invalid format",
  "settings.shortcuts.recordAria": "Record shortcut for {label}",
  "settings.shortcuts.capturing": "Press keys... (Esc to cancel)",
  "settings.shortcuts.unbound": "Unbound (Click to set)",
  "settings.shortcuts.clearAria": "Clear shortcut for {label}",
  "settings.shortcuts.clearTitle": "Clear and disable this shortcut",
  "settings.shortcuts.tip":
    "Tip: Click a key slot and press a key or combo (e.g. F8, Alt+Shift+X). Press Backspace to disable. Works seamlessly in windowed/borderless games; games running as Administrator require matching elevation due to Windows UIPI.",
  "settings.shortcuts.voiceCardTitle": "Push-to-Talk & Speech-to-Text (STT)",
  "settings.shortcuts.triggerModeLabel": "Push-to-Talk Trigger Mode",
  "settings.shortcuts.triggerModeLegend": "Select push-to-talk trigger mode",
  "settings.shortcuts.triggerHold": "Hold to Talk",
  "settings.shortcuts.triggerToggle": "Press to Toggle",
  "settings.shortcuts.triggerModeHint":
    "Hold: hold key to record, release to send. Toggle: press once to start, press again to send.",
  "settings.shortcuts.inGameModeLabel": "Default In-Game Voice Reply Tier",
  "settings.shortcuts.inGameModeLegend": "Select in-game voice reply tier",
  "settings.shortcuts.inGameModeHint":
    "Defaults to Tactical (Helium) for low-latency screen Q&A; switch to Agent for web search or tools. Out-of-game (IDLE) always uses Agent.",
  "settings.shortcuts.inGameMediumHint": "Helium · Rec",
  "settings.shortcuts.inGameAgentHint": "Tools",
  "settings.shortcuts.micLabel": "Microphone Input Device (Windows WASAPI)",
  "settings.shortcuts.micDefault": "Follow System Default Microphone (Recommended)",
  "settings.shortcuts.micMissing":
    "{name} (Disconnected — falls back to system default)",
  "settings.shortcuts.sttProviderLabel": "Speech-to-Text Provider (STT)",
  "settings.shortcuts.sttProviderLegend": "Select speech-to-text provider",
  "settings.shortcuts.sttAuto": "Auto",
  "settings.shortcuts.sttAutoHint": "Rec",
  "settings.shortcuts.sttOpenRouterHint": "Unified",
  "settings.shortcuts.sttOpenAIHint": "Native",
  "settings.shortcuts.sttModelLabel":
    "Custom STT Model ID (leave blank for provider default)",
  "settings.shortcuts.sttModelPlaceholder":
    "Default (Gemini: gemini-3.5-transcribe with live match vocabulary)",
  "settings.shortcuts.cueEnabled":
    "Play subtle audio cues for Push-to-Talk and global hotkeys",
  "settings.shortcuts.micTestTitle": "Microphone & Transcription Self-Test",
  "settings.shortcuts.micTestDesc":
    "Records 3 seconds of audio and runs one STT check (never added to chat history).",
  "settings.shortcuts.micTestRunning": "Recording & transcribing (3s)...",
  "settings.shortcuts.micTestButton": "Test Mic & STT (3s)",
  "settings.shortcuts.micTestPassed": "Test Passed",
  "settings.shortcuts.micTestFailed": "Test Failed",
  "settings.shortcuts.micTestDefaultDevice": "Default Mic",
  "settings.shortcuts.micTestLevel": "Level {percent}%",
  "settings.shortcuts.micTestTranscript": "Transcript: ",
  "settings.shortcuts.micTestEmptyTranscript": "(No speech detected)",
  "settings.shortcuts.micTestErrorFallback":
    "No audio detected or transcription failed.",
  "settings.shortcuts.save": "Save Shortcuts & Voice",
  "settings.shortcuts.savedDesktop":
    "Shortcuts and voice settings saved; global hotkeys re-registered.",
  "settings.shortcuts.savedBrowser":
    "Shortcuts and voice settings saved (global hotkeys activate in the desktop app).",
  "settings.shortcuts.saveFailed": "Failed to save shortcut & voice settings.",
  "settings.shortcuts.resetMsg":
    "Shortcuts and voice settings restored to defaults.",
  "settings.shortcuts.resetFailed": "Failed to restore defaults.",

  // Settings -> Models
  "settings.models.title": "Model Preferences",
  "settings.models.subtitlePrefix":
    "Choose your default engine and assign models by tier. Under Gemini, you can also enter an OpenRouter",
  "settings.models.subtitleSuffix":
    "slug in Fast Companion for low-cost hybrid mixing.",
  "settings.models.activeSessionNotice":
    "Watch session is active: inner 4-tier model changes take effect on the next watch connection; outer Agent changes apply on the next message.",
  "settings.models.defaultEngine": "Default Primary Engine",
  "settings.models.defaultEngineLegend": "Select default primary engine",
  "settings.models.engineGeminiHint": "Rec",
  "settings.models.engineOpenRouterHint": "Multi",
  "settings.models.engineOpenAIHint": "Backup",
  "settings.models.fastLabel":
    "Fast Companion (Fast) · Pure emotional reactions & instant replies",
  "settings.models.mediumLabel":
    "Tactical Advice (Medium) · 1–2 min tips & live screen Q&A",
  "settings.models.mediumOpenAIPlaceholder": "Leave blank to follow Strong tier",
  "settings.models.strongLabel":
    "Macro Coach (Strong) · 3–5 min macro strategy & Match Bootstrap",
  "settings.models.agentLabel":
    "Outer Agent Model (optional — leave blank to follow Tactical tier)",
  "settings.models.agentPlaceholder":
    "Leave blank to follow active engine's Tactical tier",
  "settings.models.advancedToggle":
    "Advanced Model Slots (Background Notes / Decision Router)",
  "settings.models.utilityLabel":
    "Match Notes Model (Utility — decoupled from Fast to prevent state drift)",
  "settings.models.utilityOpenRouterPlaceholder":
    "Leave blank to follow OpenRouter Fast tier",
  "settings.models.decisionLabel":
    "Decision Routing Model (Gemini Decisions API)",
  "settings.models.openrouterReasoning":
    "Enable extended reasoning on OpenRouter models (off lowers TTFT significantly)",
  "settings.models.save": "Save Model Preferences",
  "settings.models.reset": "Reset Recommended Defaults",
  "settings.models.savedRestartNote":
    "Model preferences saved: outer Agent updates next turn; active watch session models update on next reconnect.",
  "settings.models.savedMsg":
    "Model preferences saved for upcoming chats and watch sessions.",
  "settings.models.saveFailed": "Failed to save model preferences.",
  "settings.models.resetMsg": "Restored recommended model defaults.",
  "settings.models.resetFailed": "Failed to reset model defaults.",

  // Settings -> General
  "settings.general.title": "General & Defaults",
  "settings.general.subtitle":
    "Configure app language and default watch parameters (you can always override per window).",
  "settings.general.languageTitle": "Language / 界面与回复语言",
  "settings.general.languageLegend": "Select app interface and AI reply language",
  "settings.general.languageHint":
    "Updates the entire desktop UI, AI commentary, Agent replies, and voice preview immediately without restarting.",
  "settings.general.defaultPacing": "Default Game Pacing Preset",
  "settings.general.defaultPacingLegend": "Select default game pacing preset",
  "settings.general.defaultVideoMode": "Default Motion Escalation (video_mode)",
  "settings.general.defaultVideoModeLegend": "Select default motion escalation mode",
  "settings.general.videoDual": "Dual Frame",
  "settings.general.videoDualHint": "Rec",
  "settings.general.videoMp4": "Short Clip",
  "settings.general.videoOff": "Off",
  "settings.general.videoOffHint": "Single",
  "settings.general.enableSessionLog":
    "Auto-save incremental match JSON logs by default (for post-match review & latency metrics)",
  "settings.general.desktopLayoutTitle": "Desktop Window Layout",
  "settings.general.desktopLayoutDesc":
    "Resizes immediately and remembers your choice. You can also toggle from the header or drag window edges.",
  "settings.general.desktopLayoutLegend": "Select desktop window layout",
  "settings.general.layoutStandard": "Standard Split",
  "settings.general.layoutCompact": "Compact Sidebar",
  "settings.general.save": "Save General Settings",
  "settings.general.reset": "Reset Defaults",
  "settings.general.savedMsg":
    "General defaults saved for new watch sessions.",
  "settings.general.saveFailed": "Failed to save general settings.",
  "settings.general.resetMsg": "Restored general defaults.",
  "settings.general.resetFailed": "Failed to reset defaults.",

  // Activity Pulses (sessionReducer)
  "pulse.connecting": "Connecting to local backend...",
  "pulse.reconnecting": "Disconnected — reconnecting (attempt {attempt})...",
  "pulse.chatCleared": "Conversation cleared",
  "pulse.toolStarted": "Running tool: {tool}...",
  "pulse.toolFailed": "Tool failed: {tool}",
  "pulse.toolCompleted": "Tool finished: {tool}",
  "pulse.watchEnded": "Watch session ended",
  "pulse.noWindow": "No game window connected",
  "pulse.paused": "Auto-watch paused (live Q&A still active)",
  "pulse.stopping": "Stopping watch session...",
  "pulse.watchingFrame": "Watching (#{frame})",
  "pulse.waitingFrames": "Connected, waiting for game frames...",
  "pulse.windowClosed": "Game window closed — watch ended automatically",
  "pulse.captureStopped": "Capture worker stopped — watch ended",
  "pulse.resumed": "Live watch resumed",
  "pulse.userStopped": "Watch stopped",
  "pulse.serverShutdown": "Backend server shut down",
  "pulse.watchingLive": "Watching live...",
  "pulse.lowMotionFrame": "Scene still (L0 skipped #{frame})",
  "pulse.lowMotion": "Scene still (L0 skipped)",
  "pulse.sameFrameNum": "No new frame (#{frame})",
  "pulse.sameFrame": "No new frame",
  "pulse.waitingScreen": "Waiting for game frames...",
  "pulse.tickSkipped": "Tick skipped ({reason})",
  "pulse.decisionSilent": "Watching · staying quiet (#{frame})",
  "pulse.decisionFast": "Jumping in (#{frame})...",
  "pulse.decisionTactical": "Preparing tactical note (#{frame})...",
  "pulse.decisionStrong": "Analyzing macro game state (#{frame})...",
  "pulse.userAskAgentActive": "Agent thinking with live screen...",
  "pulse.userAskAgentIdle": "Assistant thinking...",
  "pulse.userAskScreen": "Looking at screen to answer...",
  "pulse.replyCompanion": "Buddy chiming in...",
  "pulse.replyAgent": "Assistant replying...",
  "pulse.replyUserAsk": "Answering your question...",
  "pulse.replyCoach": "Coach sharing macro read...",
  "pulse.replyTactical": "Sharing tactical tip...",
  "pulse.replyAgentDoneFrame": "Assistant replied (#{frame})",
  "pulse.replyAgentDone": "Assistant replied",
  "pulse.replyAskDone": "Answered question (#{frame})",
  "pulse.replyCancelled": "Interrupted active reply",
  "pulse.stateUpdated": "Match memory updated (#{frame})",
  "pulse.voiceRecording": "Listening for voice question...",
  "pulse.voiceTranscribing": "Transcribing speech...",
  "pulse.voiceError": "Voice: {message}",
  "pulse.fatalError": "Error: {message}",

  // Hook-level generic fallbacks
  "errors.saveSettingsFallback": "Failed to save settings. Please try again.",
  "errors.previewVoiceFallback":
    "Voice preview failed. Check OpenRouter API Key and network.",
  "errors.testKeyFallback": "Key test failed. Check local backend.",
  "errors.testVoiceFallback": "Microphone test failed.",
} as const;
