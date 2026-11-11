"""Per-camera settings keyed by serial number: %APPDATA%\\XtionCamera\\settings.json."""
import json
import os
from pathlib import Path

PATH = Path(os.environ.get("APPDATA") or Path.home()) / "XtionCamera" / "settings.json"


def load() -> dict:
    try:
        data = json.loads(PATH.read_text(encoding="utf-8"))
        return data if isinstance(data, dict) else {}
    except (OSError, ValueError):
        return {}


def save(data: dict) -> None:
    PATH.parent.mkdir(parents=True, exist_ok=True)
    tmp = PATH.with_suffix(".tmp")  # write-then-rename: a crash never leaves half a file
    tmp.write_text(json.dumps(data, indent=1), encoding="utf-8")
    tmp.replace(PATH)
