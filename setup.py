from setuptools import setup

setup(
    app=["dictation.py"],
    options={"py2app": {
        "argv_emulation": False,
        "packages": ["mlx", "mlx_whisper", "rumps", "pynput",
                     "sounddevice", "numpy", "huggingface_hub"],
        "plist": {
            "CFBundleName": "Whisper Dictation",
            "CFBundleDisplayName": "Whisper Dictation",
            "CFBundleIdentifier": "com.local.whisper-dictation",
            "CFBundleVersion": "1.0.0",
            "CFBundleShortVersionString": "1.0",
            "LSUIElement": True,
            "NSMicrophoneUsageDescription":
                "Records your voice for local-only speech-to-text.",
        },
    }},
    setup_requires=["py2app"],
)
