import os
from pathlib import Path


def notes_root() -> Path:
    return Path(os.environ.get("NOTES_ROOT") or "~/apps/notes").expanduser().resolve()


def data_dir() -> Path:
    base = os.environ.get("XDG_DATA_HOME") or "~/.local/share"
    d = Path(base).expanduser() / "notesapp"
    d.mkdir(parents=True, exist_ok=True)
    return d
