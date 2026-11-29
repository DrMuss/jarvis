"""Jarvis: a local voice second brain for a company folder.

Offline by default: once installed, nothing Jarvis runs needs the internet, so the model libraries are
told not to look for updates or send telemetry. steps/phase-0 (install + verify) downloads models and
doesn't import this package. Set JARVIS_ALLOW_DOWNLOADS=1 to let a jarvis command fetch a missing model.
"""

import os

if os.environ.get("JARVIS_ALLOW_DOWNLOADS") != "1":
    for _key in ("HF_HUB_OFFLINE", "TRANSFORMERS_OFFLINE", "HF_DATASETS_OFFLINE"):
        os.environ.setdefault(_key, "1")
for _key in ("HF_HUB_DISABLE_TELEMETRY", "DO_NOT_TRACK", "ANONYMIZED_TELEMETRY"):
    os.environ.setdefault(_key, "1")
os.environ.setdefault("HF_HUB_DISABLE_TELEMETRY", "1")
