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

## macOS Permissions

The app requests three macOS permissions on first launch. Here's exactly what each one is used for and why:

### Accessibility

**What it does:** Allows the app to simulate keyboard shortcuts.

**Why it's needed:** After transcribing your speech, the app needs to paste the text into whatever app you're using. It does this by copying the text to your clipboard and then simulating `Cmd+V`. Without Accessibility permission, macOS blocks apps from sending keystrokes to other apps.

**What it does NOT do:** It does not read the screen, inspect other windows, or interact with any other app in any way. The only keystroke it ever sends is `Cmd+V` to paste.

### Input Monitoring

**What it does:** Allows the app to detect when you press your hotkey.

**Why it's needed:** The app listens for your configured hold-to-talk key (e.g. Right Option) globally, so it works no matter what app is in the foreground. Without Input Monitoring, macOS blocks apps from seeing key events outside their own window.

**How it works safely:** The hotkey listener uses a Quartz `CGEventTap` in **ListenOnly** mode. It receives each key event as a raw integer keycode, compares it to your hotkey's keycode, and immediately discards everything else. It never extracts the character, never sees what you type, and cannot modify or block any key events. It is physically read-only at the OS level.

### Microphone

**What it does:** Allows the app to record audio from your microphone.

**Why it's needed:** The app records your voice while you hold the hotkey, then sends that audio to the local Whisper model for transcription. The audio is saved to a temporary file, transcribed, and immediately deleted. No audio is stored permanently or sent anywhere.

## Privacy & Security

This app was designed with privacy as a core principle. Here's a full breakdown:

### Everything stays on your machine

- Speech-to-text runs entirely locally using [MLX Whisper](https://github.com/ml-explore/mlx-examples/tree/main/whisper) on Apple Silicon — your audio never leaves your Mac
- The only network call the app ever makes is the one-time model download during setup (from Hugging Face). After that, it never contacts any server
- There are no analytics, no telemetry, no crash reporting, no phone-home of any kind

### Hotkey monitoring is keycode-only

- The Quartz `CGEventTap` runs in `kCGEventTapOptionListenOnly` — it **cannot** modify or suppress key events
- Each event is reduced to a single integer (the virtual keycode) and compared against your hotkey. Non-matching keycodes are discarded with zero processing
- No key characters are ever extracted, logged, or stored — the app literally cannot see what you type
- `pynput` is used **only** during the initial setup wizard (and when changing your hotkey) to capture a single keypress, then the listener is immediately stopped and discarded

### Audio is ephemeral

- Audio is recorded to a temporary `.wav` file, transcribed, and the file is deleted immediately after
- No audio is stored permanently anywhere on disk
- The audio stream is opened only while the hotkey is held and closed the instant you release it

### Files are locked down

- Config (`~/.whisper-dictation/config.json`) and log (`~/.whisper-dictation/dictation_log.txt`) are created with `chmod 600` — only your user account can read them
- The config directory itself is `chmod 700`
- The transcription log contains only timestamps and transcribed text

### No dangerous patterns

- No use of `eval()`, `exec()`, or dynamic code execution
- No shell injection vectors — all subprocess calls use explicit argument lists
- No network imports or remote code loading
- The entire app is a single Python file (~660 lines) — easy to audit yourself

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
