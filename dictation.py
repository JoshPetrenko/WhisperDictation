#!/usr/bin/env python3
"""
Whisper Dictation — Private, local-only dictation for macOS.
Hold your hotkey to record, release to transcribe & paste.

PRIVACY NOTE:
  During normal operation, the app uses a Quartz CGEventTap in
  ListenOnly mode that checks ONLY the integer keycode of each
  key event against the configured hotkey. It never extracts,
  stores, or processes the actual character of any other key.
  pynput is used briefly during first-run setup only.
"""

import os
import sys
import json
import time
import wave
import queue
import threading
import subprocess
import tempfile

# macOS GUI apps don't inherit the shell PATH, so Homebrew tools like
# ffmpeg aren't visible.  Prepend the standard Homebrew paths once at
# startup so that mlx_whisper (and anything else) can find them.
_BREW_PATHS = ("/opt/homebrew/bin", "/opt/homebrew/sbin",
               "/usr/local/bin", "/usr/local/sbin")
_path = os.environ.get("PATH", "")
_missing = [p for p in _BREW_PATHS if p not in _path.split(":")]
if _missing:
    os.environ["PATH"] = ":".join(_missing) + ":" + _path

import numpy as np
import sounddevice as sd
import rumps
import Quartz
from datetime import datetime
from pathlib import Path
from pynput.keyboard import Key, Controller as KBController

# ─── Config ───────────────────────────────────────────────

APP_NAME    = "Whisper Dictation"
CONFIG_DIR  = Path.home() / ".whisper-dictation"
CONFIG_FILE = CONFIG_DIR / "config.json"
LOG_FILE    = CONFIG_DIR / "dictation_log.txt"
SAMPLE_RATE = 16000
MIN_DURATION = 0.4
MODEL_REPO  = "mlx-community/whisper-base-mlx"
ALLOWED_MODELS = frozenset({
    "mlx-community/whisper-tiny-mlx",
    "mlx-community/whisper-base-mlx",
    "mlx-community/whisper-small-mlx",
    "mlx-community/whisper-medium-mlx",
    "mlx-community/whisper-large-v3-mlx",
})

# Models offered to the user (user-friendly picker)
MODEL_CHOICES = [
    ("mlx-community/whisper-base-mlx",  "Base  — light (~250 MB, 95% accuracy)"),
    ("mlx-community/whisper-small-mlx", "Small — better (~1 GB, 97% accuracy)"),
]

HALLUCINATIONS = frozenset({
    "", "[BLANK_AUDIO]", "(blank audio)", "you", "You",
    "Thank you.", "Thanks for watching!", "Bye.", "Bye!",
    "Thank you for watching!", ".", "...",
})

# ─── Keycode maps ─────────────────────────────────────────
# macOS virtual keycodes for common hotkey choices.
# Used by the Quartz event tap (integer comparison only).

_NAME_TO_KEYCODE = {
    # Modifier keys (detected via flags-changed events)
    "alt_r": 61, "alt_l": 58, "cmd_r": 54, "cmd_l": 55,
    "ctrl_r": 62, "ctrl_l": 59, "shift_r": 60, "shift_l": 56,
    # Function keys
    "f1": 122, "f2": 120, "f3": 99,  "f4": 118,
    "f5": 96,  "f6": 97,  "f7": 98,  "f8": 100,
    "f9": 101, "f10": 109, "f11": 103, "f12": 111,
    "f13": 105, "f14": 107, "f15": 113, "f16": 106,
    "f17": 64,  "f18": 79,  "f19": 80,  "f20": 90,
    # Other useful keys
    "caps_lock": 57, "tab": 48, "space": 49,
    "page_up": 116, "page_down": 121,
    "home": 115, "end": 119,
}

_MODIFIER_KEYCODES = {58, 61, 54, 55, 59, 62, 56, 60, 57}

_MODIFIER_FLAG_BITS = {
    58: Quartz.kCGEventFlagMaskAlternate,    # alt_l
    61: Quartz.kCGEventFlagMaskAlternate,    # alt_r
    54: Quartz.kCGEventFlagMaskCommand,      # cmd_r
    55: Quartz.kCGEventFlagMaskCommand,      # cmd_l
    59: Quartz.kCGEventFlagMaskControl,      # ctrl_l
    62: Quartz.kCGEventFlagMaskControl,      # ctrl_r
    56: Quartz.kCGEventFlagMaskShift,        # shift_l
    60: Quartz.kCGEventFlagMaskShift,        # shift_r
}

# ─── Helpers ──────────────────────────────────────────────

def save_config(cfg):
    CONFIG_DIR.mkdir(parents=True, exist_ok=True)
    CONFIG_FILE.write_text(json.dumps(cfg, indent=2))

def load_config() -> dict:
    if CONFIG_FILE.exists():
        cfg = json.loads(CONFIG_FILE.read_text())
        # Validate model field — only allow known models
        if cfg.get("model") not in ALLOWED_MODELS:
            cfg["model"] = MODEL_REPO
        return cfg
    return {}

def save_wav(path, audio, sr=SAMPLE_RATE):
    pcm = (audio.flatten() * 32767).astype(np.int16)
    with wave.open(path, "wb") as wf:
        wf.setnchannels(1)
        wf.setsampwidth(2)
        wf.setframerate(sr)
        wf.writeframes(pcm.tobytes())

def secure_log_file():
    """Ensure log file exists with restricted permissions (owner-only)."""
    CONFIG_DIR.mkdir(parents=True, exist_ok=True)
    os.chmod(str(CONFIG_DIR), 0o700)
    LOG_FILE.touch(exist_ok=True)
    os.chmod(str(LOG_FILE), 0o600)
    os.chmod(str(CONFIG_FILE), 0o600) if CONFIG_FILE.exists() else None

def _dialog(msg, buttons=("OK",), title=APP_NAME):
    btns = ", ".join(f'"{b}"' for b in buttons)
    r = subprocess.run(
        ["osascript", "-e",
         f'display dialog "{msg}" with title "{title}" '
         f'buttons {{{btns}}} default button "{buttons[-1]}"'],
        capture_output=True, text=True)
    # Returns the button label that was clicked, e.g. "button returned:OK"
    out = r.stdout.strip()
    for b in buttons:
        if b in out:
            return b
    return buttons[-1]

def _notify(msg, title=APP_NAME):
    subprocess.run(
        ["osascript", "-e",
         f'display notification "{msg}" with title "{title}"'],
        capture_output=True)

# ─── Quartz hotkey monitor (privacy-focused) ─────────────
#
# Unlike pynput (which sees all key characters), this uses a
# CGEventTap in ListenOnly mode that ONLY compares the integer
# keycode. Non-matching keys are discarded without any
# character extraction or processing.

class HotkeyMonitor:
    """Monitor a single hotkey via Quartz. Never sees other keys' characters."""

    def __init__(self, hotkey_name, on_press, on_release):
        self.keycode = _NAME_TO_KEYCODE.get(hotkey_name)
        self.is_modifier = self.keycode in _MODIFIER_KEYCODES if self.keycode else False
        self.hotkey_name = hotkey_name
        self.on_press = on_press
        self.on_release = on_release
        self._pressed = False
        self._thread = None
        self._running = False

    def start(self):
        if self.keycode is None:
            return
        self._running = True
        self._thread = threading.Thread(target=self._run, daemon=True)
        self._thread.start()

    def stop(self):
        self._running = False

    def update_hotkey(self, new_name):
        self.hotkey_name = new_name
        self.keycode = _NAME_TO_KEYCODE.get(new_name)
        self.is_modifier = self.keycode in _MODIFIER_KEYCODES if self.keycode else False
        self._pressed = False

    def _run(self):
        mask = (
            (1 << Quartz.kCGEventKeyDown) |
            (1 << Quartz.kCGEventKeyUp) |
            (1 << Quartz.kCGEventFlagsChanged)
        )

        def callback(proxy, event_type, event, refcon):
            if not self._running or self.keycode is None:
                return event

            kc = Quartz.CGEventGetIntegerValueField(
                event, Quartz.kCGKeyboardEventKeycode)

            # Integer comparison ONLY — never extract the character
            if kc != self.keycode:
                return event

            if self.is_modifier:
                # For modifiers, check if the flag is set (press) or cleared
                flags = Quartz.CGEventGetFlags(event)
                flag_bit = _MODIFIER_FLAG_BITS.get(self.keycode, 0)
                if flags & flag_bit and not self._pressed:
                    self._pressed = True
                    self.on_press()
                elif not (flags & flag_bit) and self._pressed:
                    self._pressed = False
                    self.on_release()
            else:
                if event_type == Quartz.kCGEventKeyDown and not self._pressed:
                    self._pressed = True
                    self.on_press()
                elif event_type == Quartz.kCGEventKeyUp and self._pressed:
                    self._pressed = False
                    self.on_release()

            return event

        tap = Quartz.CGEventTapCreate(
            Quartz.kCGSessionEventTap,
            Quartz.kCGHeadInsertEventTap,
            Quartz.kCGEventTapOptionListenOnly,  # READ-ONLY — cannot modify events
            mask,
            callback,
            None,
        )

        if tap is None:
            return

        source = Quartz.CFMachPortCreateRunLoopSource(None, tap, 0)
        loop = Quartz.CFRunLoopGetCurrent()
        Quartz.CFRunLoopAddSource(loop, source, Quartz.kCFRunLoopCommonModes)
        Quartz.CGEventTapEnable(tap, True)
        Quartz.CFRunLoopRun()

# ─── Setup wizard (uses pynput briefly, one-time only) ────

def _pynput_key_name(key) -> str:
    try:
        return key.char
    except AttributeError:
        return getattr(key, "name", str(key))

def step_permissions():
    _dialog(
        "Welcome to Whisper Dictation!\\n\\n"
        "Before we start, the app needs 3 macOS permissions:\\n\\n"
        "  ACCESSIBILITY\\n"
        "  → So it can simulate Cmd+V to paste text\\n\\n"
        "  INPUT MONITORING\\n"
        "  → So it can detect your hotkey globally\\n\\n"
        "  MICROPHONE\\n"
        "  → So it can record your voice\\n\\n"
        "Click Continue to open System Settings.\\n"
        "Add  Whisper Dictation  to Accessibility\\n"
        "AND Input Monitoring, then come back.",
        buttons=("Continue",),
        title=f"{APP_NAME} — Setup (1/4)")

    subprocess.run(
        ["open", "x-apple.systempreferences:"
         "com.apple.preference.security?Privacy_Accessibility"],
        capture_output=True)

    _dialog(
        "After adding Whisper Dictation to both:\\n"
        "  • Accessibility\\n"
        "  • Input Monitoring\\n\\n"
        "Click OK to continue.",
        title=f"{APP_NAME} — Setup (1/4)")


def step_choose_model() -> str:
    """Let user pick between Base and Small models."""
    choice = _dialog(
        "Choose your transcription model:\\n\\n"
        "  BASE  (recommended)\\n"
        "  ~250 MB RAM · 95% accuracy · faster\\n\\n"
        "  SMALL\\n"
        "  ~1 GB RAM · 97% accuracy · slower\\n\\n"
        "Both run 100% locally on your Mac.",
        buttons=("Base", "Small"),
        title=f"{APP_NAME} — Setup (2/4)")
    if choice == "Small":
        return "mlx-community/whisper-small-mlx"
    return "mlx-community/whisper-base-mlx"


def step_load_model(model_repo: str):
    _notify("Loading Whisper model — please wait…")
    try:
        import mlx_whisper
        tmp = tempfile.NamedTemporaryFile(suffix=".wav", delete=False)
        silence = np.zeros(SAMPLE_RATE, dtype=np.float32)
        save_wav(tmp.name, silence)
        tmp.close()
        mlx_whisper.transcribe(tmp.name, path_or_hf_repo=model_repo)
        os.unlink(tmp.name)
        _notify("Model loaded!")
        return True
    except Exception as e:
        _dialog(f"Failed to load model:\\n{e}")
        return False


def step_capture_hotkey() -> str:
    """Capture hotkey. Uses pynput ONLY here, briefly, then discards it."""
    from pynput import keyboard as kb

    result = {"name": None}
    captured = threading.Event()

    def on_press(k):
        result["name"] = _pynput_key_name(k)
        captured.set()
        return False

    _dialog(
        "Next: choose your hold-to-talk hotkey.\\n\\n"
        "After you click OK, a notification will appear.\\n"
        "Press ANY key — that becomes your hotkey.\\n\\n"
        "Common choices: Right Option, Right Command,\\n"
        "F5, F6, Page Up, or any key you don't normally use.",
        buttons=("OK",),
        title=f"{APP_NAME} — Setup (3/4)")

    listener = kb.Listener(on_press=on_press)
    listener.start()
    _notify("Press your desired hotkey now…")
    captured.wait(timeout=20)
    listener.stop()
    # pynput listener is now stopped and garbage collected

    hotkey = result["name"] or "alt_r"

    if hotkey not in _NAME_TO_KEYCODE:
        _dialog(
            f"Key  '{hotkey}'  isn't in the supported list.\\n\\n"
            "Supported keys:\\n"
            "  Modifiers: alt_r, alt_l, cmd_r, cmd_l, ctrl_r, shift_r\\n"
            "  Function: f1–f20\\n"
            "  Other: page_up, page_down, home, end, space, tab\\n\\n"
            "Defaulting to  alt_r.  You can change it later.",
            buttons=("OK",))
        hotkey = "alt_r"

    return hotkey


def step_test_hotkey(hotkey_name: str) -> bool:
    detected = threading.Event()

    def on_press():
        detected.set()

    _dialog(
        f"Hotkey set to:  {hotkey_name}\\n\\n"
        f"Quick test — after clicking OK, press  {hotkey_name}  again\\n"
        f"to confirm it's working.",
        buttons=("OK",),
        title=f"{APP_NAME} — Setup (4/4)")

    monitor = HotkeyMonitor(hotkey_name, on_press=on_press, on_release=lambda: None)
    monitor.start()
    _notify(f"Press  {hotkey_name}  now to test…")
    detected.wait(timeout=10)
    monitor.stop()

    if detected.is_set():
        _dialog(
            f"Hotkey  {hotkey_name}  works!\\n\\n"
            "Hold to record · Release to transcribe & paste.\\n"
            "Look for the 🎙 icon in your menu bar.",
            buttons=("Let's go!",))
        return True
    else:
        _dialog(
            f"Didn't detect  {hotkey_name}.\\n\\n"
            "Make sure you granted Input Monitoring permission.\\n"
            "You can change the hotkey later from the menu bar.",
            buttons=("Continue anyway",))
        return False


def first_run() -> dict:
    step_permissions()
    model_repo = step_choose_model()
    if not step_load_model(model_repo):
        sys.exit(1)
    hotkey = step_capture_hotkey()
    step_test_hotkey(hotkey)
    cfg = {"hotkey": hotkey, "model": model_repo}
    save_config(cfg)
    secure_log_file()
    return cfg

# ─── App ──────────────────────────────────────────────────

class DictationApp(rumps.App):

    def __init__(self, cfg):
        super().__init__("⏳", quit_button=None)
        self.hotkey_name      = cfg["hotkey"]
        self.model_repo       = cfg.get("model", MODEL_REPO)
        self.recording        = False
        self.capturing_hotkey = False
        self.model_ready      = False
        self.audio_chunks     = []
        self.stream           = None
        self.kb               = KBController()

        # Queue for dispatching UI updates to the main thread
        self._ui_queue = queue.Queue()

        secure_log_file()

        self.status_item  = rumps.MenuItem("Loading model…")
        self.hotkey_label = rumps.MenuItem(f"Hotkey:  {self.hotkey_name}  (hold)")
        self.model_label  = rumps.MenuItem(self._model_display_name())
        self.menu = [
            self.status_item, None,
            rumps.MenuItem("View History",  callback=self.show_history),
            rumps.MenuItem("Open Log File", callback=self.open_log),
            rumps.MenuItem("Clear History", callback=self.clear_history),
            None,
            self.hotkey_label,
            rumps.MenuItem("Change Hotkey", callback=self.change_hotkey),
            None,
            self.model_label,
            rumps.MenuItem("Switch Model", callback=self.switch_model),
            None,
            rumps.MenuItem("Restart App", callback=self.restart_app),
            rumps.MenuItem("Quit", callback=rumps.quit_application),
        ]

        # Timer runs on main thread every 0.1s — drains the UI queue
        self._ui_timer = rumps.Timer(self._drain_ui, 0.1)
        self._ui_timer.start()

        threading.Thread(target=self._load_model, daemon=True).start()

        # Privacy-focused hotkey monitor (Quartz, ListenOnly, keycode-only)
        self._monitor = HotkeyMonitor(
            self.hotkey_name,
            on_press=self._on_hotkey_press,
            on_release=self._on_hotkey_release)
        self._monitor.start()

    # ── Main-thread UI helpers ──────────────────────────────

    def _drain_ui(self, _):
        """Called by rumps.Timer on the main thread. Processes queued UI updates."""
        while not self._ui_queue.empty():
            try:
                self._ui_queue.get_nowait()()
            except queue.Empty:
                break
            except Exception:
                pass

    def _set_ui(self, title=None, status=None, hotkey_label=None, model_label=None):
        """Queue a UI update to run on the main thread."""
        def do():
            if title is not None:
                self.title = title
            if status is not None:
                self.status_item.title = status
            if hotkey_label is not None:
                self.hotkey_label.title = hotkey_label
            if model_label is not None:
                self.model_label.title = model_label
        self._ui_queue.put(do)

    def _load_model(self):
        try:
            import mlx_whisper  # noqa
            self.model_ready = True
            self._set_ui(title="🎙", status="Ready — hold hotkey to dictate")
        except Exception as e:
            self._set_ui(title="⚠️", status=f"Model error: {e}")

    def _on_hotkey_press(self):
        if not self.recording and self.model_ready:
            self._rec_start()

    def _on_hotkey_release(self):
        if self.recording:
            self._rec_stop()

    def _rec_start(self):
        self.audio_chunks.clear()
        self.recording = True
        self._set_ui(title="🔴", status="Recording…")
        try:
            self.stream = sd.InputStream(
                samplerate=SAMPLE_RATE, channels=1,
                dtype="float32", callback=self._audio_cb)
            self.stream.start()
        except Exception as e:
            self.recording = False
            self._set_ui(title="⚠️", status=f"Mic error: {e}")

    def _audio_cb(self, indata, frames, time_info, status):
        if self.recording:
            self.audio_chunks.append(indata.copy())

    def _rec_stop(self):
        self.recording = False
        if self.stream:
            self.stream.stop(); self.stream.close(); self.stream = None
        if not self.audio_chunks:
            self._set_ui(title="🎙", status="Ready — hold hotkey to dictate")
            return
        audio = np.concatenate(self.audio_chunks)
        if len(audio) / SAMPLE_RATE < MIN_DURATION:
            self._set_ui(title="🎙", status="Too short — hold longer")
            return
        self._set_ui(title="⏳", status="Transcribing…")
        threading.Thread(target=self._transcribe, args=(audio,), daemon=True).start()

    def _transcribe(self, audio):
        try:
            import mlx_whisper
            tmp = tempfile.NamedTemporaryFile(suffix=".wav", delete=False)
            save_wav(tmp.name, audio); tmp.close()
            result = mlx_whisper.transcribe(tmp.name, path_or_hf_repo=self.model_repo)
            os.unlink(tmp.name)
            text = result.get("text", "").strip()
            if text and text not in HALLUCINATIONS:
                self._paste(text); self._log(text)
                p = (text[:60] + "…") if len(text) > 60 else text
                self._set_ui(title="🎙", status=f"✓  {p}")
            else:
                self._set_ui(title="🎙", status="No speech detected")
        except Exception as e:
            self._set_ui(title="🎙", status=f"Error: {str(e)[:60]}")

    def _paste(self, text):
        subprocess.run(["pbcopy"], input=text.encode(), check=True)
        time.sleep(0.05)
        with self.kb.pressed(Key.cmd):
            self.kb.tap("v")

    def _log(self, text):
        ts = datetime.now().strftime("%Y-%m-%d %H:%M:%S")
        with open(LOG_FILE, "a") as f:
            f.write(f"[{ts}] {text}\n")

    def show_history(self, _):
        lines = LOG_FILE.read_text().strip().splitlines()
        if not lines:
            rumps.alert(APP_NAME, "No dictation history yet.")
            return
        w = rumps.Window(
            message="Recent transcriptions (last 50):",
            title=f"{APP_NAME} — History", ok="Close",
            dimensions=(620, 400))
        w.default_text = "\n".join(lines[-50:])
        w.run()

    def open_log(self, _):
        subprocess.Popen(["open", str(LOG_FILE)])

    def clear_history(self, _):
        if rumps.alert(APP_NAME, "Clear all history?", ok="Clear", cancel="Cancel") == 1:
            LOG_FILE.write_text("")
            self.status_item.title = "History cleared"

    def _model_display_name(self):
        if "small" in self.model_repo:
            return "Model:  Small (97% accuracy)"
        return "Model:  Base (95% accuracy)"

    def switch_model(self, _):
        """Switch between Base and Small models."""
        if "small" in self.model_repo:
            new_repo = "mlx-community/whisper-base-mlx"
            label = "Base"
        else:
            new_repo = "mlx-community/whisper-small-mlx"
            label = "Small"

        choice = _dialog(
            f"Switch to {label} model?\\n\\n"
            + ("Base: ~250 MB RAM, 95% accuracy, faster\\n"
               if label == "Base" else
               "Small: ~1 GB RAM, 97% accuracy, more precise\\n")
            + "\\nThe app will reload the model.",
            buttons=("Cancel", f"Switch to {label}"))

        if choice == f"Switch to {label}":
            self.model_ready = False
            self.model_repo = new_repo
            save_config({"hotkey": self.hotkey_name, "model": new_repo})
            self._set_ui(title="⏳", status=f"Loading {label} model…",
                         model_label=self._model_display_name())
            threading.Thread(target=self._warm_model, daemon=True).start()

    def _warm_model(self):
        """Download (if needed) and warm up the current model."""
        try:
            import mlx_whisper
            tmp = tempfile.NamedTemporaryFile(suffix=".wav", delete=False)
            silence = np.zeros(SAMPLE_RATE, dtype=np.float32)
            save_wav(tmp.name, silence)
            tmp.close()
            mlx_whisper.transcribe(tmp.name, path_or_hf_repo=self.model_repo)
            os.unlink(tmp.name)
            self.model_ready = True
            self._set_ui(title="🎙", status="Ready — hold hotkey to dictate")
        except Exception as e:
            self._set_ui(title="⚠️", status=f"Model error: {str(e)[:60]}")

    def restart_app(self, _):
        """Relaunch the app."""
        app_path = os.path.join(os.path.expanduser("~"),
                                "Applications", "Whisper Dictation.app")
        subprocess.Popen(["open", "-n", app_path])
        rumps.quit_application()

    def change_hotkey(self, _):
        """Change hotkey — uses pynput briefly for capture only."""
        self._set_ui(title="⌨️", status="Press your new hotkey…")
        threading.Thread(target=self._do_change_hotkey, daemon=True).start()

    def _do_change_hotkey(self):
        """Runs in background thread so the main thread stays responsive."""
        from pynput import keyboard as kb

        result = {"name": None}
        captured = threading.Event()

        def on_press(k):
            result["name"] = _pynput_key_name(k)
            captured.set()
            return False

        listener = kb.Listener(on_press=on_press)
        listener.start()
        captured.wait(timeout=15)
        listener.stop()

        new_key = result["name"]
        if new_key and new_key in _NAME_TO_KEYCODE:
            self.hotkey_name = new_key
            self._monitor.update_hotkey(new_key)
            save_config({"hotkey": new_key, "model": self.model_repo})
            self._set_ui(title="🎙", status=f"Hotkey changed → {new_key}",
                         hotkey_label=f"Hotkey:  {new_key}  (hold)")
        else:
            self._set_ui(title="🎙",
                         status=f"Key '{new_key}' not supported — unchanged")

# ─── Main ─────────────────────────────────────────────────

def main():
    cfg = load_config()
    if not cfg.get("hotkey"):
        cfg = first_run()
    DictationApp(cfg).run()

if __name__ == "__main__":
    main()
