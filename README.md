# Whisper Dictation

Private, local-only dictation for macOS. Hold a hotkey to record, release to transcribe and paste into any text field.

- Runs 100% locally on Apple Silicon (MLX Whisper)
- Zero network connections at runtime
- Menu bar app — no dock icon, no window
- Transcription history log

## Requirements

- macOS on Apple Silicon (M1/M2/M3/M4)

That's it. The installer handles everything else automatically.

## Setup

```bash
chmod +x setup.sh
./setup.sh
```

The installer will automatically check for and install (if needed):
1. Xcode Command Line Tools
2. Homebrew
3. ffmpeg (for audio decoding)
4. Python 3
5. All Python dependencies
6. Whisper models (~650 MB total, one-time download)
7. Build and install **Whisper Dictation.app** to `~/Applications`

You may be prompted for your password during Homebrew installation.

## Usage

Open from **Spotlight**, **Launchpad**, or:

```bash
open ~/Applications/Whisper\ Dictation.app
```

On first launch, a setup wizard will walk you through:
1. Granting macOS permissions (Accessibility, Input Monitoring, Microphone)
2. Choosing a model (Base or Small)
3. Setting your hold-to-talk hotkey
4. Testing the hotkey

After setup, hold your hotkey to record and release to transcribe. The text is pasted into whatever text field has focus.

## Menu Bar Options

- View / open / clear transcription history
- Change hotkey
- Switch model (Base ↔ Small)
- Restart app

## Privacy & Security

- All speech-to-text runs locally via MLX on Apple Silicon — nothing leaves your machine
- Hotkey detection uses a Quartz CGEventTap in **ListenOnly** mode with integer keycode comparison only — it never sees what you type
- Config and log files are restricted to owner-only (`chmod 600`)
- No network imports, no eval/exec, no dynamic code execution
- The only network call is the one-time model download during setup

## Models

| Model | RAM | Accuracy | Speed |
|-------|-----|----------|-------|
| Base (default) | ~250 MB | ~95% | Faster |
| Small | ~1 GB | ~97% | Slower |

You can switch between models anytime from the menu bar.

## Uninstall

```bash
rm -rf ~/Applications/Whisper\ Dictation.app
rm -rf ~/.whisper-dictation
# Optionally remove the source:
rm -rf /path/to/WhisperDictation
```
