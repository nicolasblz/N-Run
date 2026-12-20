import csv
import json
import io
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

from .time_windows import RECENT_HISTORY_DAYS
from urllib.parse import urlparse, parse_qs
from .analysis import Analytics
from .tables import SCHEMAS
from .checksums import file_sha256
from .result_cache import cached_result, signature
from .classify_run import publication_lock
from threading import RLock
from .sync_jobs import SyncJobs


def sample_index(path):
    offsets = {}
    with path.open("rb") as stream:
        header = stream.readline()
        while line := stream.readline():
            end = stream.tell()
            sid = line.split(b",", 1)[0].decode("utf-8")
            if sid not in offsets:
                offsets[sid] = [end - len(line), end]
            else:
                offsets[sid][1] = end
    return offsets, header


def read_points(directory, header, offsets, sid):
    points = []
    a, b = offsets[sid]
    with (directory / "samples.csv").open("rb") as stream:
        stream.seek(a)
        text = (header + stream.read(b - a)).decode("utf-8")
    for row in csv.DictReader(io.StringIO(text)):
        points.append(
            {
                k: (float(row[k]) if row[k] else None)
                for k in (
                    "elapsed_s",
                    "speed_mps",
                    "heart_rate_bpm",
                    "chain_id",
                    "altitude_m",
                    "cadence_spm",
                    "valid_duration_s",
                    "timer_active",
                    "distance_increment_m",
                    "power_w",
                    "step_length_m",
                    "contact_time_ms",
                    "vertical_oscillation_mm",
                    "vertical_ratio_pct",
                    "respiration_bpm",
                )
            }
        )
    return points


def create_server(root, port=8765):
    root = Path(root).resolve()
    directory = root / "data"
    from .export_data import initialize_empty

    initialize_empty(root)
    state_lock = RLock()
    jobs = SyncJobs(root)
    from .config import workspace_id
    from .fingerprints import server_version

    identity = dict(workspace=workspace_id(root), version=server_version())
    analytics = None
    event_efforts = {}
    offsets = {}
    header = b""
    generation = None

    def refresh():
        nonlocal analytics, event_efforts, offsets, header, generation
        current = json.loads((directory / "manifest.json").read_text(encoding="utf-8"))
        if current["generation"] == generation:
            return
        with publication_lock(root / ".run/data.lock"):
            current = json.loads(
                (directory / "manifest.json").read_text(encoding="utf-8")
            )
            if current["generation"] == generation:
                return
            def verify():
                for name in SCHEMAS:
                    if file_sha256(directory / (name + ".csv")) != current["hashes"][name]:
                        raise ValueError("Inconsistent CSV generation.")
                return True

            cached_result(root / ".run/verified-tables.json",
                          [current["hashes"], {name: signature(directory / (name + ".csv")) for name in SCHEMAS}],
                          verify)
            candidate = Analytics(directory, previous=analytics)
            if analytics is not None and (
                analytics.table_hashes.get("samples") == current["hashes"]["samples"]
            ):
                new_offsets, new_header = offsets, header
            else:
                def build_index():
                    positions, first_line = sample_index(directory / "samples.csv")
                    return dict(offsets=positions, header=first_line.hex())

                saved_index = cached_result(root / ".run/sample-index.json",
                    [current["hashes"]["samples"], signature(directory / "samples.csv")], build_index)
                new_offsets, new_header = saved_index["offsets"], bytes.fromhex(saved_index["header"])
            classified = root / "categorized/manifest.json"
            new_event_efforts = {}
            if classified.is_file():
                activities = json.loads(classified.read_text(encoding="utf-8")).get(
                    "activities", []
                )
                for row in activities:
                    effort = (row.get("event") or {}).get("effort")
                    if effort:
                        new_event_efforts[row["source"].split("/", 1)[0]] = dict(
                            distance_m=effort["distance"], duration_s=effort["seconds"]
                        )
            from .session_detail import load, sprint_estimates

            def sprint_results():
                results = {}
                for session in candidate.sessions:
                    sid = session["session_id"]
                    if session["category"] != "sprint" or sid not in new_offsets:
                        continue
                    points = read_points(directory, new_header, new_offsets, sid)
                    laps = load(root, sid, points).get("recorded_laps", [])
                    work = [r for r in candidate.intervals
                            if r["session_id"] == sid and r["role"] == "work"]
                    results[sid] = sprint_estimates(work, laps, points)
                return results

            estimates = cached_result(root / ".run/sprint-estimates.json",
                                      current["hashes"], sprint_results)
            for session in candidate.sessions:
                if session["session_id"] in estimates:
                    session["sprint_estimates"] = estimates[session["session_id"]]
            candidate.event_efforts = new_event_efforts
            analytics = candidate
            event_efforts = new_event_efforts
            offsets = new_offsets
            header = new_header
            generation = current["generation"]

    refresh()
    static = Path(__file__).parent / "static"

    class Handler(BaseHTTPRequestHandler):
        def send(self, value, status=200, kind="application/json"):
            data = (
                json.dumps(value, allow_nan=False).encode()
                if kind == "application/json"
                else value
            )
            self.send_response(status)
            self.send_header("Content-Type", kind + "; charset=utf-8")
            self.send_header("Content-Length", str(len(data)))
            self.send_header("Cache-Control", "no-store")
            self.send_header("X-Content-Type-Options", "nosniff")
            self.end_headers()
            self.wfile.write(data)

        def valid_host(self):
            return self.headers.get("Host") in (f"127.0.0.1:{port}", f"localhost:{port}")

        def do_POST(self):
            if not self.valid_host() or self.headers.get("Origin") != "http://" + self.headers["Host"]:
                return self.send({"error": "Invalid origin"}, 403)
            actions = {
                "/api/sync/activities": "sync-activities",
                "/api/sync/weather": "sync-weather",
                "/api/sync/temperatures": "sync-temperatures",
            }
            if self.path == "/api/gear":
                from .gear import mutate, GearConflict

                try:
                    length = int(self.headers.get("Content-Length", "0"))
                    if not 0 < length <= 1024 * 1024:
                        raise ValueError("Invalid gear request size.")
                    return self.send(mutate(root, json.loads(self.rfile.read(length))))
                except GearConflict as error:
                    return self.send({"error": str(error)}, 409)
                except (ValueError, TypeError, KeyError) as error:
                    return self.send({"error": str(error)}, 400)
                except OSError:
                    return self.send({"error": "Unable to save gear. Retry."}, 500)
            if self.path == "/api/planning":
                from .planning import mutate, PlanningConflict

                try:
                    length = int(self.headers.get("Content-Length", "0"))
                    if not 0 < length <= 8192:
                        raise ValueError("Invalid planning request size.")
                    return self.send(mutate(root, json.loads(self.rfile.read(length))))
                except PlanningConflict as error:
                    return self.send({"error": str(error)}, 409)
                except (ValueError, UnicodeError) as error:
                    return self.send({"error": str(error)}, 400)
                except OSError:
                    return self.send({"error": "Unable to save planning. Retry."}, 500)
            if self.path not in actions:
                return self.send({"error": "Not found"}, 404)
            try:
                return self.send(jobs.start(actions[self.path]), 202)
            except ValueError:
                return self.send(
                    {"error": "A synchronization job is already running."}, 409
                )

        def do_GET(self):
            if not self.valid_host():
                return self.send({"error": "Invalid host"}, 403)
            parsed = urlparse(self.path)
            path = parsed.path
            if path == "/api/gear":
                from .gear import read

                try:
                    return self.send(read(root))
                except (ValueError, OSError, TypeError, KeyError) as error:
                    return self.send({"error": str(error)}, 400)
            if path == "/api/planning":
                from .planning import read

                try:
                    return self.send(read(root))
                except (ValueError, OSError) as error:
                    return self.send({"error": str(error)}, 400)
            if path == "/api/instance":
                return self.send(identity)
            if path == "/api/sync/status":
                return self.send(dict(jobs.status(), sync_api_version=1))
            with state_lock:
                try:
                    if path.startswith(("/api/", "/download/")):
                        refresh()
                    snapshot = (analytics, event_efforts, offsets, header, generation)
                except (OSError, ValueError):
                    return self.send(
                        {"error": "Data update in progress. Retry shortly."}, 503
                    )
            return self.read_GET(snapshot, parsed)

        def read_GET(self, snapshot, parsed):
            analytics, event_efforts, offsets, header, generation = snapshot
            try:
                path = parsed.path
                query = parse_qs(parsed.query)
                if path == "/api/dashboard":
                    from .config import load_config

                    return self.send(
                        dict(
                            analytics.dashboard(),
                            timezone=load_config(root).timezone,
                            event_efforts=event_efforts,
                            recent_history_days=RECENT_HISTORY_DAYS,
                            **analytics.performance_scores,
                            endurance_scores=analytics.endurance_scores,
                            endurance_progress_scores=analytics.endurance_progress_scores,
                            hr_scores=analytics.hr_scores,
                            cardiac_drifts=analytics.cardiac_drifts,
                            hr_progress_scores=analytics.hr_progress_scores,
                        )
                    )
                if path == "/api/routes":
                    from .routes import index, batch

                    try:
                        if "keys" in query:
                            return self.send(
                                batch(
                                    root,
                                    query["keys"][0].split(","),
                                    query.get("detail", [""])[0] == "1",
                                )
                            )
                        return self.send(
                            index(
                                root,
                                query.get("from", [""])[0],
                                query.get("to", [""])[0],
                                query.get("session", [None])[0],
                            )
                        )
                    except (ValueError, OSError):
                        return self.send(
                            {
                                "error": "Unable to load routes. Check the date range and retry."
                            },
                            400,
                        )
                if path == "/api/cities":
                    from .cities import ranking

                    try:
                        return self.send(
                            ranking(
                                root,
                                query.get("from", [""])[0],
                                query.get("to", [""])[0],
                            )
                        )
                    except (OSError, ValueError):
                        return self.send(
                            {"error": "Unable to load cities. Retry shortly."}, 503
                        )
                if path == "/api/map-config":
                    config = root / "user/map.json"
                    value = json.loads(config.read_bytes()) if config.exists() else {}
                    return self.send(
                        dict(
                            tile_url=value.get(
                                "tile_url",
                                "https://tile.openstreetmap.org/{z}/{x}/{y}.png",
                            ),
                            attribution=value.get(
                                "attribution",
                                '&copy; <a href="https://www.openstreetmap.org/copyright">OpenStreetMap</a> contributors',
                            ),
                        )
                    )
                if path == "/api/events":
                    from .events import event_names

                    return self.send(event_names(root))
                if path == "/api/progress/inspect":
                    return self.send(
                        analytics.inspect_progress(query.get("date", [""])[0])
                    )
                if path == "/api/progress":
                    from datetime import datetime
                    from zoneinfo import ZoneInfo
                    from .config import load_config
                    from .running_dynamics import progress as dynamics_progress

                    today = datetime.now(ZoneInfo(load_config(root).timezone)).date()
                    return self.send(
                        dict(
                            analytics.progress(),
                            running_dynamics=dynamics_progress(
                                analytics.directory,
                                analytics.sessions,
                                analytics.table_hashes["samples"],
                                today,
                            ),
                        )
                    )
                if path == "/api/maximum-speed":
                    from .maximum_speed import record

                    return self.send(record(analytics))
                if path == "/api/efforts":
                    return self.send(analytics.selected_efforts())
                if path.startswith("/api/session/"):
                    sid = path.rsplit("/", 1)[-1]
                    session = next(
                        (s for s in analytics.sessions if s["session_id"] == sid), None
                    )
                    if not session:
                        return self.send({"error": "Session not found"}, 404)
                    # Read the requested trace only; never transmit the entire samples table.
                    points = []
                    with publication_lock(root / ".run/data.lock"):
                        if (
                            json.loads((directory / "manifest.json").read_text())[
                                "generation"
                            ]
                            != generation
                        ):
                            return self.send(
                                {"error": "Dataset updated. Restart the server."}, 409
                            )
                        if sid in offsets:
                            points = read_points(directory, header, offsets, sid)
                    from .session_detail import (
                        load as load_session_detail,
                        enrich_intervals,
                    )

                    recorded = load_session_detail(root, sid, points)
                    drift = analytics.cardiac_drifts.get(sid)
                    return self.send(
                        dict(
                            session=dict(
                                session,
                                endurance_score=analytics.endurance_scores.get(sid),
                                endurance_progress_score=analytics.endurance_progress_scores.get(
                                    sid
                                ),
                                hr_score=analytics.hr_scores.get(sid),
                                hr_progress_score=analytics.hr_progress_scores.get(sid),
                                performance_score=analytics.performance_scores[
                                    "performance_scores"
                                ].get(sid),
                                performance_progress_score=analytics.performance_scores[
                                    "performance_progress_scores"
                                ].get(sid),
                            ),
                            **recorded,
                            cardiac_drift=drift,
                            samples=points,
                            intervals=enrich_intervals(
                                points,
                                [
                                    i
                                    for i in analytics.intervals
                                    if i["session_id"] == sid
                                ],
                            ),
                            efforts=[
                                e for e in analytics.efforts if e["session_id"] == sid
                            ],
                        )
                    )
                if path.startswith("/download/"):
                    name = path.rsplit("/", 1)[-1]
                    if name not in {k + ".csv" for k in SCHEMAS}:
                        return self.send({"error": "Not found"}, 404)
                    with publication_lock(root / ".run/data.lock"):
                        return self.send(
                            (directory / name).read_bytes(), kind="text/csv"
                        )
                files = {
                    "/": "index.html",
                    "/shell.js": "shell.js",
                    "/logos/n-run.svg": "logos/n-run.svg",
                    "/logos/n-run-icon.svg": "logos/n-run-icon.svg",
                    "/logos/card.svg": "logos/card.svg",

                    "/app.js": "app.js",
                    "/session_detail.js": "session_detail.js",
                    "/charts.js": "charts.js",
                    "/format.js": "format.js",
                    "/ui_state.js": "ui_state.js",
                    "/progress_stats.js": "progress_stats.js",
                    "/score_rankings.js": "score_rankings.js",
                    "/runner_card.js": "runner_card.js",
                    "/planning.js": "planning.js",
                    "/gear.js": "gear.js",
                    "/maps.js": "maps.js",
                    "/vendor/leaflet.js": "vendor/leaflet.js",
                    "/vendor/leaflet.css": "vendor/leaflet.css",
                    "/style.css": "style.css",
                }
                if path not in files:
                    return self.send({"error": "Not found"}, 404)
                file = static / files[path]
                return self.send(
                    file.read_bytes(),
                    kind={
                        ".html": "text/html",
                        ".js": "text/javascript",
                        ".css": "text/css",
                        ".svg": "image/svg+xml",
                    }[file.suffix],
                )
            except (ValueError, OSError, KeyError):
                self.send(
                    {
                        "error": "Unable to read this dataset. Reload the page or run Sync activities."
                    },
                    400,
                )

    server = ThreadingHTTPServer(("127.0.0.1", port), Handler)
    if port == 0:
        port = server.server_port
    server.daemon_threads = True
    return server


def serve(root, port=8765):
    server = create_server(root, port)
    print(f"Run: http://127.0.0.1:{server.server_port}", flush=True)
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        pass
    finally:
        server.server_close()
