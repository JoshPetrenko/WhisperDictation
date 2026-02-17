#!/usr/bin/env bash
set -euo pipefail

DIR="$(cd "$(dirname "$0")" && pwd -P)"
cd "$DIR"

# ── Pretty helpers ───────────────────────────────────────
ok()   { echo "  ✅  $*"; }
info() { echo "  →  $*"; }
fail() { echo "  ❌  $*"; exit 1; }
ask()  {                       # ask "prompt" → returns 0 (yes) / 1 (no)
    printf "  ❓  %s [Y/n] " "$1"
    read -r ans
    case "${ans:-Y}" in [Yy]*) return 0;; *) return 1;; esac
}

echo ""
echo "━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━"
echo "  Whisper Dictation — One-Step Installer"
echo "━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━"
echo ""

# ── Apple Silicon check ──────────────────────────────────
ARCH="$(uname -m)"
if [ "$ARCH" != "arm64" ]; then
    fail "This app requires Apple Silicon (M1/M2/M3/M4). Detected: $ARCH"
fi
ok "Apple Silicon detected ($ARCH)"

# ── macOS version check ──────────────────────────────────
MACOS_VER="$(sw_vers -productVersion)"
ok "macOS $MACOS_VER"

# ── Xcode Command Line Tools ────────────────────────────
if ! xcode-select -p &>/dev/null; then
    info "Installing Xcode Command Line Tools (required by Homebrew)…"
    info "A macOS dialog may appear — click 'Install' and wait for it to finish."
    xcode-select --install 2>/dev/null || true

    # Wait for the install to finish (the dialog is async)
    echo ""
    echo "  ⏳  Waiting for Xcode CLT install to complete…"
    echo "      (click 'Install' in the dialog if it appeared)"
    echo ""
    until xcode-select -p &>/dev/null; do
        sleep 5
    done
    ok "Xcode Command Line Tools installed"
else
    ok "Xcode Command Line Tools"
fi

# ── Homebrew ─────────────────────────────────────────────
if ! command -v brew &>/dev/null; then
    info "Homebrew not found — installing…"
    info "You may be prompted for your password."
    echo ""
    /bin/bash -c "$(curl -fsSL https://raw.githubusercontent.com/Homebrew/install/HEAD/install.sh)"

    # Make brew available in this session (Apple Silicon default path)
    if [ -x /opt/homebrew/bin/brew ]; then
        eval "$(/opt/homebrew/bin/brew shellenv)"
    fi

    if ! command -v brew &>/dev/null; then
        fail "Homebrew installed but not in PATH. Open a new terminal and re-run this script."
    fi
    ok "Homebrew installed"
else
    ok "Homebrew $(brew --version | head -1 | awk '{print $2}')"
fi

# ── ffmpeg ───────────────────────────────────────────────
if ! command -v ffmpeg &>/dev/null; then
    info "Installing ffmpeg (required for audio processing)…"
    brew install ffmpeg
    ok "ffmpeg installed"
else
    ok "ffmpeg $(ffmpeg -version 2>&1 | head -1 | awk '{print $3}')"
fi

# ── Python 3 ─────────────────────────────────────────────
if ! command -v python3 &>/dev/null; then
    info "Installing Python 3…"
    brew install python@3.12
    ok "Python installed"
else
    ok "Python $(python3 --version 2>&1 | awk '{print $2}')"
fi

# ── Virtual environment ──────────────────────────────────
if [ ! -d ".venv" ]; then
    info "Creating virtual environment…"
    python3 -m venv .venv
fi
source .venv/bin/activate
ok "Virtual environment"

# ── Python dependencies ──────────────────────────────────
info "Installing Python dependencies…"
pip install --upgrade pip -q 2>/dev/null
pip install -r requirements.txt py2app -q
ok "Python dependencies"

# ── Whisper models ───────────────────────────────────────
info "Downloading Whisper models (one-time, ~650 MB total)…"
info "This may take a few minutes on the first run."
python3 -c "
from huggingface_hub import snapshot_download
print('  →  Base model (~150 MB)…')
snapshot_download('mlx-community/whisper-base-mlx')
print('  →  Small model (~500 MB)…')
snapshot_download('mlx-community/whisper-small-mlx')
"
ok "Whisper models cached"

# ── Build .app ───────────────────────────────────────────
info "Building Whisper Dictation.app…"
rm -rf build dist
python3 setup.py py2app -A 2>&1 | tail -1
ok "App built"

# ── Install to ~/Applications ────────────────────────────
mkdir -p ~/Applications
rm -rf ~/Applications/"Whisper Dictation.app"
cp -R dist/"Whisper Dictation.app" ~/Applications/
ok "Installed to ~/Applications"

# ── Cleanup old artifacts ────────────────────────────────
rm -rf "$DIR/Whisper Dictation.app"
rm -f "$DIR/run.sh"

echo ""
echo "━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━"
echo "  ✅  All done! Whisper Dictation is ready."
echo "━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━"
echo ""
echo "  Open from Spotlight, Launchpad, or:"
echo "    open ~/Applications/Whisper\ Dictation.app"
echo ""
echo "  First launch will walk you through:"
echo "    1. Granting macOS permissions"
echo "    2. Choosing a Whisper model"
echo "    3. Setting your hold-to-talk hotkey"
echo ""
