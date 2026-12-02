"""The game/mod folder history is shared with earlier versions of the comparer."""

import json
import os
from pathlib import Path
import sys
import tempfile


def history_path():
    # Keep the original application-data location so existing folder history carries over.
    if sys.platform == "win32":
        root = Path(os.environ.get("LOCALAPPDATA") or Path.home() / "AppData" / "Local") / "FM_Production"
    elif sys.platform == "darwin":
        root = Path.home() / "Library" / "Application Support"
    else:
        root = Path(os.environ.get("XDG_DATA_HOME") or Path.home() / ".local" / "share")
    return root / "BK2_Stats_Compare" / "recent_items.json"


def load_recent_items():
    try:
        items = json.loads(history_path().read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return []
    if not isinstance(items, list):
        return []
    return [
        item
        for item in items
        if isinstance(item, list) and len(item) == 3 and all(isinstance(part, str) for part in item)
    ][-16:]


def save_recent_items(items):
    path = history_path()
    path.parent.mkdir(parents=True, exist_ok=True)
    # A second instance can safely read the old list while this one is saving.
    with tempfile.NamedTemporaryFile(mode="w", encoding="utf-8", dir=path.parent, delete=False) as out:
        tmp = Path(out.name)
    try:
        tmp.write_text(json.dumps(items, ensure_ascii=False), encoding="utf-8")
        os.replace(tmp, path)
    finally:
        tmp.unlink(missing_ok=True)
