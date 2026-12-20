"""Local configuration. Secrets are never part of public configuration."""

from dataclasses import dataclass
from hashlib import sha256
import json
from pathlib import Path
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError


@dataclass(frozen=True)
class Config:
    timezone: str = "UTC"
    port: int = 8765


def load_config(root):
    root = Path(root)
    path = root / "user/config.json"
    values = json.loads(path.read_text(encoding="utf-8-sig")) if path.exists() else {}
    if not isinstance(values, dict) or values.keys() - {"timezone", "port"}:
        raise ValueError(
            "Invalid user/config.json. Supported settings: timezone, port."
        )
    timezone = values.get("timezone")
    if timezone is None:
        manifest = root / "data/manifest.json"
        timezone = (
            json.loads(manifest.read_text(encoding="utf-8")).get("timezone", "UTC")
            if manifest.exists()
            else "UTC"
        )
    try:
        ZoneInfo(timezone)
    except (ZoneInfoNotFoundError, TypeError, ValueError):
        raise ValueError("Invalid timezone in user/config.json.") from None
    port = values.get("port", 8765)
    if isinstance(port, bool) or not isinstance(port, int) or not 1024 <= port <= 65535:
        raise ValueError("Port must be an integer between 1024 and 65535.")
    return Config(timezone, port)


def read_key(root):
    path = Path(root) / "user/garmin-api-key.txt"
    if not path.exists() or not (key := path.read_text(encoding="utf-8-sig").strip()):
        raise ValueError(
            "Add your Garmin API key to user/garmin-api-key.txt, then retry."
        )
    if "\n" in key or "\r" in key or key == "YOUR_GARMIN_API_KEY":
        raise ValueError("Enter a valid Garmin API key in user/garmin-api-key.txt.")
    return key


def bind_credentials(root, key):
    from .managed_files import atomic_json

    root = Path(root)
    fingerprint = sha256(key.encode()).hexdigest()
    path = root / ".run/account.json"
    binding = json.loads(path.read_text()) if path.exists() else {}
    legacy = root / ".run/garmin-token.json"
    previous = binding.get("fingerprint")
    if not previous and legacy.exists():
        previous = json.loads(legacy.read_text()).get("fingerprint")
    has_history = any((root / "uncategorized").rglob("*.fit"))
    if has_history and previous != fingerprint:
        raise ValueError(
            "This history belongs to different or unverified credentials. Use a separate Run folder for this key."
        )
    atomic_json(path, {"fingerprint": fingerprint})


def workspace_id(root):
    return sha256(str(Path(root).resolve()).encode()).hexdigest()
