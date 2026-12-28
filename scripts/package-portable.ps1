<#
.SYNOPSIS
    Build and package GameAssistance into a zero-install portable Windows .zip archive.

.DESCRIPTION
    Stages a self-contained GameAssistance folder with GameAssistance.exe at the top
    level, a relocatable standalone Python 3.12 runtime (no venv / no pyvenv.cfg) with
    locked production dependencies from backend/uv.lock, and the production backend/app
    package only. Runs cleanliness and bundled-Python import assertions before zipping
    into dist-release/GameAssistance-<Version>-win64.zip + SHA256SUMS.txt.

    Used identically for local portable builds and GitHub Actions cloud Draft Releases.
#>
[CmdletBinding()]
param(
    [string]$Version = "v0.3.0",
    [string]$OutputDir = "",
    [switch]$SkipTauriBuild
)

Set-StrictMode -Version Latest
$ErrorActionPreference = "Stop"

function Invoke-CheckedCommand {
    param(
        [Parameter(Mandatory = $true)]
        [string]$FilePath,
        [Parameter(Mandatory = $true)]
        [string[]]$ArgumentList,
        [string]$WorkingDirectory = ""
    )

    Write-Host ">>> $FilePath $($ArgumentList -join ' ')" -ForegroundColor Cyan
    if ($WorkingDirectory) {
        Push-Location $WorkingDirectory
    }
    try {
        & $FilePath @ArgumentList
        if ($LASTEXITCODE -ne 0) {
            throw "Command failed with exit code ${LASTEXITCODE}: $FilePath $($ArgumentList -join ' ')"
        }
    }
    finally {
        if ($WorkingDirectory) {
            Pop-Location
        }
    }
}

function Write-Utf8NoBomFile {
    param(
        [Parameter(Mandatory = $true)]
        [string]$Path,
        [Parameter(Mandatory = $true)]
        [string]$Content
    )

    $utf8NoBom = New-Object System.Text.UTF8Encoding($false)
    [System.IO.File]::WriteAllText($Path, $Content, $utf8NoBom)
}

function Resolve-CleanVersion {
    param([string]$RawVersion)
    $trimmed = $RawVersion.Trim()
    if (-not $trimmed) {
        throw "Version must not be empty."
    }
    if ($trimmed -match '[\\/:*?"<>|\s]') {
        throw "Version contains invalid filename characters: '$trimmed'"
    }
    return $trimmed
}

$repoRoot = (Resolve-Path (Join-Path $PSScriptRoot "..")).Path
$backendDir = Join-Path $repoRoot "backend"
$frontendDir = Join-Path $repoRoot "frontend"
$tauriExePath = Join-Path $frontendDir "src-tauri\target\release\game-assistance-desktop.exe"
$pythonVersionFile = Join-Path $backendDir ".python-version"

$cleanVersion = Resolve-CleanVersion -RawVersion $Version
if (-not $OutputDir) {
    $OutputDir = Join-Path $repoRoot "dist-release"
}
elseif (-not [System.IO.Path]::IsPathRooted($OutputDir)) {
    $OutputDir = Join-Path $repoRoot $OutputDir
}

$pythonVersion = (Get-Content -Path $pythonVersionFile -Raw).Trim()
if (-not $pythonVersion) {
    throw "Could not read Python version from $pythonVersionFile"
}

Write-Host "=== Packaging GameAssistance $cleanVersion (Python $pythonVersion) ===" -ForegroundColor Green
Write-Host "Repo root : $repoRoot"
Write-Host "Output dir: $OutputDir"

# 1. Build frontend + Tauri desktop Release executable unless skipped.
if (-not $SkipTauriBuild) {
    Invoke-CheckedCommand -FilePath "npm" -ArgumentList @("--prefix", $frontendDir, "run", "tauri", "build", "--", "--no-bundle")
}
if (-not (Test-Path -LiteralPath $tauriExePath -PathType Leaf)) {
    throw "Expected Tauri Release executable not found at: $tauriExePath"
}

# 2. Prepare clean staging directory.
New-Item -ItemType Directory -Path $OutputDir -Force | Out-Null
$stagingRoot = Join-Path $OutputDir "_staging-$cleanVersion"
if (Test-Path -LiteralPath $stagingRoot) {
    Remove-Item -LiteralPath $stagingRoot -Recurse -Force
}

$appStageDir = Join-Path $stagingRoot "GameAssistance"
$runtimeDir = Join-Path $appStageDir "runtime"
$pythonInstallScratch = Join-Path $stagingRoot "python-install"
$bundledPythonDir = Join-Path $runtimeDir "python"
$bundledBackendDir = Join-Path $runtimeDir "backend"
$bundledAppDir = Join-Path $bundledBackendDir "app"
$requirementsPath = Join-Path $stagingRoot "requirements.prod.txt"

New-Item -ItemType Directory -Path $runtimeDir -Force | Out-Null
New-Item -ItemType Directory -Path $pythonInstallScratch -Force | Out-Null
New-Item -ItemType Directory -Path $bundledBackendDir -Force | Out-Null

try {
    # 3. Export locked production dependencies from backend/uv.lock (zero dev deps, zero project editable).
    Write-Host ">>> Exporting locked production requirements from backend/uv.lock" -ForegroundColor Cyan
    $exportedLines = & uv --directory $backendDir export --frozen --no-dev --no-hashes --no-emit-project --no-header --no-annotate
    if ($LASTEXITCODE -ne 0) {
        throw "uv export failed with exit code $LASTEXITCODE"
    }
    Write-Utf8NoBomFile -Path $requirementsPath -Content (($exportedLines -join "`n") + "`n")

    # 4. Install relocatable standalone Python 3.12 (no venv / no pyvenv.cfg / no registry writes).
    Invoke-CheckedCommand -FilePath "uv" -ArgumentList @(
        "python", "install",
        "--install-dir", $pythonInstallScratch,
        "--no-bin",
        "--no-registry",
        $pythonVersion
    )

    $installedPythonDir = Get-ChildItem -LiteralPath $pythonInstallScratch -Directory |
        Where-Object {
            (-not ($_.Attributes -band [System.IO.FileAttributes]::ReparsePoint)) -and
            (Test-Path -LiteralPath (Join-Path $_.FullName "python.exe") -PathType Leaf)
        } |
        Select-Object -First 1

    if (-not $installedPythonDir) {
        throw "Failed to locate concrete standalone Python directory inside $pythonInstallScratch"
    }

    Move-Item -LiteralPath $installedPythonDir.FullName -Destination $bundledPythonDir
    $bundledPythonExe = Join-Path $bundledPythonDir "python.exe"
    if (-not (Test-Path -LiteralPath $bundledPythonExe -PathType Leaf)) {
        throw "Bundled python.exe missing after staging: $bundledPythonExe"
    }

    # 5. Install pinned wheels directly into runtime/python/Lib/site-packages (--no-deps respects uv.lock exclusions).
    Invoke-CheckedCommand -FilePath "uv" -ArgumentList @(
        "pip", "install",
        "--python", $bundledPythonExe,
        "--system",
        "--break-system-packages",
        "--no-deps",
        "--link-mode=copy",
        "--requirements", $requirementsPath
    )

    # 6. Copy production backend/app package only (never .env, tests, experiments, games, captures, tasks).
    $sourceBackendApp = Join-Path $backendDir "app"
    Copy-Item -LiteralPath $sourceBackendApp -Destination $bundledAppDir -Recurse -Force

    # 7. Copy top-level GameAssistance.exe and bilingual quick-start guide.
    $topLevelExePath = Join-Path $appStageDir "GameAssistance.exe"
    Copy-Item -LiteralPath $tauriExePath -Destination $topLevelExePath -Force

    $quickstartContent = @"
============================================================
GameAssistance ($cleanVersion) - Portable Windows Edition
============================================================

[English Quick Start]
1. Extract this ENTIRE "GameAssistance" folder anywhere on your PC
   (for example: Desktop or D:\Games\GameAssistance).
   Keep "GameAssistance.exe" and the "runtime" folder side by side.
2. Double-click "GameAssistance.exe".
   Note: Because this is an unsigned open-source build, Windows SmartScreen
   may show a blue prompt on first launch. Click "More info" -> "Run anyway".
3. Inside the app, open Settings (gear icon) -> Providers & Models and enter your
   Google Gemini API Key (recommended core brain + voice input) and/or
   OpenRouter API Key (recommended for real-time voice output). You can also
   switch between 6 color palettes and Overlay corner presets in Settings -> General.
   Keys are encrypted locally with Windows DPAPI under:
     %LOCALAPPDATA%\GameAssistance\settings.json
4. Click "Select Game Window" (or enter part of your game window title)
   and press Start. Default global shortcuts:
     - F8          : Push-to-Talk voice question
     - Alt+Shift+X : Stop speaking / cancel reply / dismiss overlay card
     - Alt+Shift+M : Mute / unmute voice
     - Alt+Shift+O : Unlock / lock Smart Overlay HUD to drag position
     (Alt+Shift+P appears when proactive commentary is enabled.)
5. Updating later: replace this folder with the new zip contents. Your
   settings, game wikis, HUD OCR profiles, and session logs live safely in
   %LOCALAPPDATA%\GameAssistance\ and will not be overwritten.

------------------------------------------------------------

[中文快速上手]
1. 请将整个 "GameAssistance" 文件夹完整解压到任意目录（例如桌面或
   D:\Games\GameAssistance），保持 "GameAssistance.exe" 与同级
   "runtime" 文件夹在一起，无需安装 Python 或 uv。
2. 双击运行 "GameAssistance.exe"。
   提示：由于本项目为开源个人签发前的未签名构建，Windows Defender
   SmartScreen 首次运行时可能会弹出提示，点击「更多信息」->「仍要运行」即可。
3. 打开软件右上角「设置（齿轮图标）」->「服务商与模型」，填入 Google Gemini
   API Key（推荐：核心识图与按键说话语音识别）和/或 OpenRouter API Key
   （推荐：低延迟实时语音播报）。也可以在「设置」->「常规默认」中切换 6 套
   界面配色主题与悬浮窗预设位置。密钥会使用 Windows DPAPI 加密保存在：
     %LOCALAPPDATA%\GameAssistance\settings.json
4. 点击「选择游戏窗口」（或手动输入窗口关键词）并开始观战。默认全局快捷键：
     - F8          ：按键说话（局内语音提问）
     - Alt+Shift+X ：立即闭嘴 / 打断回复 / 关闭悬浮卡片
     - Alt+Shift+M ：静音开关
     - Alt+Shift+O ：解锁 / 锁定悬浮窗自由拖拽位置
     （开启主动陪聊后额外支持 Alt+Shift+P 暂停/恢复）
5. 后续升级：直接用新版本压缩包覆盖本文件夹即可。你的密钥设置、游戏攻略
   Wiki、HUD OCR 配置与对局日志全部独立保存在 %LOCALAPPDATA%\GameAssistance\，
   升级不会丢失数据。
"@
    $quickstartPath = Join-Path $appStageDir "README-QUICKSTART.txt"
    Write-Utf8NoBomFile -Path $quickstartPath -Content ($quickstartContent -replace "`r?`n", "`r`n")

    # 8. Prune bytecode caches, unused stdlib dev/GUI modules, and package test folders to slim the zip.
    Write-Host ">>> Pruning bytecode caches and unused stdlib/test files" -ForegroundColor Cyan
    $stdlibUnusedPaths = @(
        "Lib\test",
        "Lib\idlelib",
        "Lib\tkinter",
        "Lib\turtledemo",
        "Lib\ensurepip",
        "Lib\pydoc_data",
        "tcl",
        "include",
        "libs"
    )
    foreach ($relativeUnused in $stdlibUnusedPaths) {
        $fullUnusedPath = Join-Path $bundledPythonDir $relativeUnused
        if (Test-Path -LiteralPath $fullUnusedPath) {
            Remove-Item -LiteralPath $fullUnusedPath -Recurse -Force
        }
    }

    Get-ChildItem -LiteralPath $runtimeDir -Directory -Recurse -Force |
        Where-Object { $_.Name -eq "__pycache__" } |
        Remove-Item -Recurse -Force

    Get-ChildItem -LiteralPath $runtimeDir -File -Recurse -Force |
        Where-Object { $_.Extension -in @(".pyc", ".pyo") } |
        Remove-Item -Force

    $sitePackagesDir = Join-Path $bundledPythonDir "Lib\site-packages"
    if (Test-Path -LiteralPath $sitePackagesDir -PathType Container) {
        Get-ChildItem -LiteralPath $sitePackagesDir -Directory -Recurse -Force |
            Where-Object { $_.Name -in @("tests", "test") } |
            ForEach-Object {
                if (Test-Path -LiteralPath $_.FullName) {
                    Remove-Item -LiteralPath $_.FullName -Recurse -Force
                }
            }
    }

    # 9. Automated cleanliness & layout assertions.
    Write-Host ">>> Running cleanliness & layout assertions" -ForegroundColor Cyan
    $requiredPaths = @(
        $topLevelExePath,
        $quickstartPath,
        $bundledPythonExe,
        (Join-Path $bundledAppDir "main.py")
    )
    foreach ($requiredPath in $requiredPaths) {
        if (-not (Test-Path -LiteralPath $requiredPath -PathType Leaf)) {
            throw "Cleanliness assertion failed: missing required file $requiredPath"
        }
    }

    $forbiddenExactNames = @(".env", "pyvenv.cfg")
    $forbiddenMatches = @(Get-ChildItem -LiteralPath $appStageDir -Recurse -Force |
        Where-Object {
            $_.Name -in $forbiddenExactNames -or
            $_.Name -like ".env.*"
        })
    if ($forbiddenMatches.Count -gt 0) {
        $leakedPaths = ($forbiddenMatches | ForEach-Object { $_.FullName }) -join ", "
        throw "Cleanliness assertion failed: forbidden file(s) found in staging: $leakedPaths"
    }

    $forbiddenTopOrBackendDirs = @(
        (Join-Path $appStageDir "tasks"),
        (Join-Path $appStageDir "captures"),
        (Join-Path $appStageDir "games"),
        (Join-Path $bundledBackendDir "tests"),
        (Join-Path $bundledBackendDir "experiments"),
        (Join-Path $bundledBackendDir "captures"),
        (Join-Path $bundledBackendDir "games"),
        (Join-Path $bundledBackendDir ".venv")
    )
    foreach ($forbiddenDir in $forbiddenTopOrBackendDirs) {
        if (Test-Path -LiteralPath $forbiddenDir) {
            throw "Cleanliness assertion failed: forbidden directory found in staging: $forbiddenDir"
        }
    }

    $fullOpencvDistInfo = @(Get-ChildItem -LiteralPath $sitePackagesDir -Directory -Filter "opencv_python-*.dist-info" -ErrorAction SilentlyContinue)
    if ($fullOpencvDistInfo.Count -gt 0) {
        throw "Cleanliness assertion failed: non-headless opencv-python leaked into site-packages!"
    }
    $headlessOpencvDistInfo = @(Get-ChildItem -LiteralPath $sitePackagesDir -Directory -Filter "opencv_python_headless-*.dist-info" -ErrorAction SilentlyContinue)
    if ($headlessOpencvDistInfo.Count -eq 0) {
        throw "Cleanliness assertion failed: opencv-python-headless not found in site-packages!"
    }

    # 10. Isolated bundled-Python import verification (zero user site, clean temp data dir).
    Write-Host ">>> Verifying bundled Python imports in isolated environment" -ForegroundColor Cyan
    $tempDataDir = Join-Path $stagingRoot "verify-data"
    New-Item -ItemType Directory -Path $tempDataDir -Force | Out-Null

    $previousPythonPath = $env:PYTHONPATH
    $previousNoUserSite = $env:PYTHONNOUSERSITE
    $previousPythonUtf8 = $env:PYTHONUTF8
    $previousDataDir = $env:GAME_ASSISTANCE_DATA_DIR
    try {
        $env:PYTHONPATH = $bundledBackendDir
        $env:PYTHONNOUSERSITE = "1"
        $env:PYTHONUTF8 = "1"
        $env:GAME_ASSISTANCE_DATA_DIR = $tempDataDir

        $verifyScriptPath = Join-Path $stagingRoot "verify_portable_imports.py"
        $verifyScriptContent = @"
import os
import pathlib
import sys

import av
import cv2
import google.genai
import langchain
import onnxruntime
import openai
import rapidocr_onnxruntime
import sounddevice
import uvicorn
import windows_capture

from app.config import (
    resolve_default_captures_directory,
    resolve_default_games_directory,
)
from app.main import app

expected_root = pathlib.Path(os.environ["GAME_ASSISTANCE_DATA_DIR"]).resolve()
actual_games = resolve_default_games_directory().resolve()
actual_captures = resolve_default_captures_directory().resolve()
assert actual_games == expected_root / "games", f"games dir mismatch: {actual_games} != {expected_root / 'games'}"
assert actual_captures == expected_root / "captures", f"captures dir mismatch: {actual_captures} != {expected_root / 'captures'}"
openapi_paths = app.openapi().get("paths", {})
assert "/api/health" in openapi_paths, f"/api/health missing from routes: {sorted(openapi_paths)}"
assert "/api/events" in openapi_paths, f"/api/events missing from routes: {sorted(openapi_paths)}"
assert len(openapi_paths) >= 20, f"unexpected API path count: {len(openapi_paths)}"
print(
    "Bundled Python OK:",
    sys.version.split()[0],
    "cv2",
    cv2.__version__,
    "api_paths",
    len(openapi_paths),
)
"@
        Write-Utf8NoBomFile -Path $verifyScriptPath -Content $verifyScriptContent

        Invoke-CheckedCommand -FilePath $bundledPythonExe -ArgumentList @("-B", $verifyScriptPath) -WorkingDirectory $bundledBackendDir
    }
    finally {
        $env:PYTHONPATH = $previousPythonPath
        $env:PYTHONNOUSERSITE = $previousNoUserSite
        $env:PYTHONUTF8 = $previousPythonUtf8
        $env:GAME_ASSISTANCE_DATA_DIR = $previousDataDir
    }

    # Ensure import verification did not create any stray __pycache__ inside runtime/.
    Get-ChildItem -LiteralPath $runtimeDir -Directory -Recurse -Force |
        Where-Object { $_.Name -eq "__pycache__" } |
        Remove-Item -Recurse -Force

    # 11. Compress GameAssistance/ into GameAssistance-<Version>-win64.zip + SHA256SUMS.txt.
    $zipFileName = "GameAssistance-$cleanVersion-win64.zip"
    $zipPath = Join-Path $OutputDir $zipFileName
    $checksumPath = Join-Path $OutputDir "SHA256SUMS.txt"

    if (Test-Path -LiteralPath $zipPath) {
        Remove-Item -LiteralPath $zipPath -Force
    }

    Write-Host ">>> Compressing portable archive: $zipPath" -ForegroundColor Cyan
    Add-Type -AssemblyName System.IO.Compression.FileSystem
    [System.IO.Compression.ZipFile]::CreateFromDirectory(
        $appStageDir,
        $zipPath,
        [System.IO.Compression.CompressionLevel]::Optimal,
        $true
    )

    $sha256Hash = (Get-FileHash -LiteralPath $zipPath -Algorithm SHA256).Hash.ToLowerInvariant()
    Write-Utf8NoBomFile -Path $checksumPath -Content ("$sha256Hash  $zipFileName`n")

    $zipSizeMb = [math]::Round((Get-Item -LiteralPath $zipPath).Length / 1MB, 2)
    Write-Host "=== Portable package ready ===" -ForegroundColor Green
    Write-Host "Archive  : $zipPath ($zipSizeMb MB)"
    Write-Host "SHA-256  : $sha256Hash"
    Write-Host "Checksum : $checksumPath"
}
finally {
    if (Test-Path -LiteralPath $stagingRoot) {
        Remove-Item -LiteralPath $stagingRoot -Recurse -Force -ErrorAction SilentlyContinue
    }
}
