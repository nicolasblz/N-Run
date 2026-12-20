"""Read-only Garmin import, with durable identity and retry state."""

import io
import json
import time
import zipfile
from datetime import datetime, timezone
from hashlib import sha256
from pathlib import Path, PurePosixPath
from urllib.error import HTTPError, URLError
from urllib.parse import urlencode
from urllib.request import Request, urlopen

from garmin_fit_sdk import Decoder, Stream
from .checksums import file_sha256, fit_inventory
from .managed_files import atomic_json, read_json
from .config import read_key, bind_credentials

BASE = "https://personal.connectapi.garmin.com"
MAX_FILE_BYTES = 64 * 1024 * 1024


def utc_now():
    return datetime.now(timezone.utc).isoformat()


class GarminError(RuntimeError):
    pass


class GarminClient:
    def __init__(self, root):
        self.root = Path(root)
        self.token = None

    def request(self, path, params=None, *, authenticate=False):
        if not authenticate and not self.token:
            self.authenticate()
        key = read_key(self.root) if authenticate else None
        url = BASE + path + ("?" + urlencode(params) if params else "")
        for attempt in range(3):
            headers = {
                "Authorization": ("ApiKey " + key)
                if authenticate
                else ("Bearer " + self.token),
                "Accept": "*/*",
            }
            try:
                with urlopen(
                    Request(
                        url, headers=headers, method="POST" if authenticate else "GET"
                    ),
                    timeout=30,
                ) as r:
                    body = r.read(MAX_FILE_BYTES + 1)
                    if len(body) > MAX_FILE_BYTES:
                        raise GarminError("Garmin response is too large.")
                    return body
            except HTTPError as error:
                if error.code == 401 and not authenticate and attempt == 0:
                    self.authenticate(force=True)
                    continue
                if error.code not in (429, 500, 502, 503, 504) or attempt == 2:
                    raise GarminError(
                        "Garmin rejected the API key."
                        if error.code in (401, 403)
                        else f"Garmin request failed (HTTP {error.code})."
                    ) from None
                try:
                    delay = float(error.headers.get("Retry-After", 5 * (attempt + 1)))
                except ValueError:
                    delay = 5 * (attempt + 1)
                if delay > 60:
                    raise GarminError(
                        "Garmin rate limit reached. Retry later."
                    ) from None
                time.sleep(max(1, delay))
            except (URLError, TimeoutError, OSError):
                if attempt == 2:
                    raise GarminError("Unable to reach Garmin. Retry later.") from None
                time.sleep(2 * (attempt + 1))

    def authenticate(self, force=False):
        path = self.root / ".run/garmin-token.json"
        key = read_key(self.root)
        bind_credentials(self.root, key)
        fingerprint = sha256(key.encode()).hexdigest()
        cached = read_json(path, {})
        if (
            not force
            and cached.get("fingerprint") == fingerprint
            and cached.get("expires_at", 0) > time.time() + 3600
        ):
            self.token = cached["token"]
            return
        token = (
            self.request(
                "/personalapitoken-service/personal-api/personal-api-key/token",
                authenticate=True,
            )
            .decode()
            .strip()
        )
        import base64

        try:
            part = token.split(".")[1]
            expiration = json.loads(
                base64.urlsafe_b64decode(part + "=" * (-len(part) % 4))
            )["exp"]
        except (ValueError, KeyError, IndexError):
            raise GarminError("Garmin returned an invalid access token.") from None
        self.token = token
        atomic_json(
            path, dict(token=token, expires_at=expiration, fingerprint=fingerprint)
        )

    def get(self, path, params=None):
        payload = self.request(path, params)
        try:
            return json.loads(payload)
        except json.JSONDecodeError:
            raise GarminError("Garmin returned invalid JSON.") from None


def running_type_ids(types):
    ids = {
        t.get("key", t.get("typeKey"))
        for t in types
        if t.get("key", t.get("typeKey")) == "running"
    }
    while True:
        expanded = ids | {
            t.get("key", t.get("typeKey"))
            for t in types
            if t.get("parent", t.get("parentTypeKey")) in ids
        }
        if expanded == ids:
            return ids
        ids = expanded


def fit_payload(payload):
    try:
        with zipfile.ZipFile(io.BytesIO(payload)) as archive:
            entries = archive.infolist()
            for entry in entries:
                path = PurePosixPath(entry.filename.replace("\\", "/"))
                if (
                    path.is_absolute()
                    or ".." in path.parts
                    or ":" in entry.filename
                    or entry.file_size > MAX_FILE_BYTES
                ):
                    raise GarminError("Unsafe activity archive.")
            files = [e for e in entries if e.filename.lower().endswith(".fit")]
            if len(files) != 1:
                raise GarminError("Expected one original FIT in the activity archive.")
            raw = archive.read(files[0])
    except (zipfile.BadZipFile, RuntimeError):
        raise GarminError("Invalid activity archive.") from None
    messages, errors = Decoder(Stream.from_byte_array(bytearray(raw))).read()
    if (
        errors
        or len(messages.get("session_mesgs", [])) != 1
        or messages["session_mesgs"][0].get("sport") != "running"
    ):
        raise GarminError("Invalid running FIT.")
    return raw, PurePosixPath(files[0].filename).name, messages["session_mesgs"][0]


def synchronize(root, *, notify=lambda **kw: None, client=None):
    root = Path(root)
    workspace = root / ".run"
    workspace.mkdir(exist_ok=True)
    state_path = workspace / "garmin-sync.json"
    state = read_json(state_path, dict(activities={}, failed={}))
    entries = state["activities"]
    failed = state["failed"]
    sources = root / "uncategorized"
    sources.mkdir(exist_ok=True)
    inventory = fit_inventory(sources)
    digests = {digest: path for path, digest in inventory.items()}
    client = client or GarminClient(root)
    notify(stage="Connecting to Garmin")
    types = client.get("/activity-service/activity/activityTypes/simple")
    running = running_type_ids(types)
    if not running:
        raise GarminError("Garmin running taxonomy is unavailable.")
    counts = dict(found=0, downloaded=0, existing=0, errors=0)
    seen = set()
    offset = 0
    pending = dict(failed)
    while True:
        params = dict(start=offset, limit=50)
        rows = client.get("/activitylist-service/activities/search/activities", params)
        if not isinstance(rows, list):
            raise GarminError("Invalid Garmin activity list.")
        if not rows:
            break
        for row in rows:
            aid = str(row["activityId"])
            if aid in seen:
                raise GarminError("Garmin returned overlapping activity pages.")
            seen.add(aid)
            if row.get("activityType", {}).get("typeKey") in running:
                pending[aid] = row
        offset += len(rows)
        notify(stage="Listing activities", completed=offset)
        time.sleep(0.2)
    counts["found"] = len(pending)
    for index, (aid, row) in enumerate(
        sorted(pending.items(), key=lambda pair: pair[1]["startTimeLocal"])
    ):
        try:
            relative = entries.get(aid, {}).get("file")
            if relative and not (sources / relative).resolve().is_relative_to(
                sources.resolve()
            ):
                raise GarminError("Invalid local activity path.")
            if relative and (sources / relative).is_file():
                digest = inventory.get(relative) or file_sha256(sources / relative)
                if entries.get(aid, {}).get("sha256", digest) != digest:
                    raise GarminError("An imported FIT was modified locally.")
                counts["existing"] += 1
            else:
                raw, name, _ = fit_payload(
                    client.request("/download-service/files/activity/" + aid)
                )
                digest = sha256(raw).hexdigest()
                relative = digests.get(digest)
                if relative:
                    counts["existing"] += 1
                else:
                    date = datetime.fromisoformat(row["startTimeLocal"]).strftime(
                        "%y%m%d"
                    )
                    n = 1
                    while (sources / f"{date}_{n}").exists():
                        n += 1
                    folder = sources / f"{date}_{n}"
                    folder.mkdir()
                    target = folder / name
                    temporary = folder / (name + ".tmp")
                    try:
                        temporary.write_bytes(raw)
                        temporary.replace(target)
                    finally:
                        temporary.unlink(missing_ok=True)
                    relative = target.relative_to(sources).as_posix()
                    digests[digest] = relative
                    counts["downloaded"] += 1
            updated = dict(
                file=relative,
                sha256=digest,
                date=row["startTimeLocal"],
                title=row.get("activityName"),
                type=row.get("activityType"),
            )
            changed = entries.get(aid) != updated or aid in failed
            entries[aid] = updated
            failed.pop(aid, None)
        except (GarminError, OSError, ValueError):
            failed[aid] = row
            counts["errors"] += 1
            changed = True
        if changed:
            atomic_json(state_path, state)
        if changed or (index + 1) % 10 == 0 or index + 1 == len(pending):
            notify(
                stage="Downloading activities",
                completed=index + 1,
                total=len(pending),
                **counts,
            )
    state["last_checked_utc"] = utc_now()
    if not failed:
        state["last_success_utc"] = state["last_checked_utc"]
    state["latest_activity_date"] = max(
        (a["date"] for a in entries.values()), default=None
    )
    atomic_json(state_path, state)
    return counts
