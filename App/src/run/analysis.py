"""Analyses consume only published CSV observations."""

from collections import defaultdict
from datetime import date, timedelta
from functools import cached_property
from threading import Lock
import json
import os
import tempfile
from hashlib import sha256

from .tables import load_table, iter_table, number
from .progress_model import (
    inspect_day,
    nonoverlapping,
    fit_day,
    summarize,
    limit_summary,
)
from .progress_settings import SETTINGS
from .weather import daily_weather
from .time_windows import RECENT_HISTORY_DAYS


class Analytics:
    def __init__(self, directory, *, previous=None):
        manifest = json.loads((directory / "manifest.json").read_text(encoding="utf-8"))
        self.table_hashes = manifest.get("hashes", {})
        self.event_efforts = {}
        if not SETTINGS.matches_extraction(manifest.get("progress_settings", {})):
            raise ValueError(
                "Progress configuration changed. Run Sync activities to update the dataset."
            )
        self.sessions = load_table(directory, "sessions")
        if "hr_progress_scores" in manifest:
            self._stored_hr_scores = manifest.get("hr_scores", {})
            self._stored_hr_progress_scores = manifest["hr_progress_scores"]
        else:
            self._stored_hr_scores = {}
            self._stored_hr_progress_scores = manifest.get("hr_scores", {})
        self._hr_score_bands = manifest.get("hr_score_bands", {})
        self._hr_score_version = manifest.get("hr_score_version")
        self.intervals = load_table(directory, "intervals")
        self._windows = None
        if (
            previous is not None
            and self.table_hashes.get("hr_windows") is not None
            and self.table_hashes["hr_windows"]
            == previous.table_hashes.get("hr_windows")
        ):
            self._windows = previous._windows
        self._windows_lock = Lock()
        self.efforts = load_table(directory, "best_efforts")
        self.directory = directory
        self.generation = manifest["generation"]
        self.progress_generation = manifest.get("progress_generation", self.generation)
        self._progress_lock = Lock()
        if (
            previous is not None
            and previous.progress_generation == self.progress_generation
        ):
            if hasattr(previous, "_dashboard"):
                self._dashboard = dict(previous._dashboard, sessions=self.sessions)
            if hasattr(previous, "_progress"):
                self._progress = previous._progress

    def _progress_cache_key(self, model_key):
        return sha256(
            (getattr(self, "progress_generation", self.generation) + model_key).encode()
        ).hexdigest()

    @cached_property
    def cardiac_scores(self):
        return self._cached_analysis("cardiac-scores", self._cardiac_scores)

    def _cached_analysis(self, name, build):
        if not hasattr(self, "directory"):
            return build()
        from .result_cache import cached_result

        return cached_result(self.directory.parent / ".run" / (name + ".json"),
                             [self.generation, self.table_hashes, self.event_efforts], build)

    def _cardiac_scores(self):
        from .hr_score import SCORE_VERSION, score_workouts

        if self._hr_score_bands and self._hr_score_version != SCORE_VERSION:
            return score_workouts(
                self.sessions, self.intervals, self._hr_score_bands, self.event_efforts
            )
        return dict(
            hr_scores=self._stored_hr_scores,
            hr_progress_scores=self._stored_hr_progress_scores,
        )

    @property
    def hr_scores(self):
        return self.cardiac_scores["hr_scores"]

    @property
    def hr_progress_scores(self):
        return self.cardiac_scores["hr_progress_scores"]

    @cached_property
    def endurance_progress_scores(self):
        from .endurance_score import progress_scores

        return self._cached_analysis("endurance-progress-scores", lambda: progress_scores(self.sessions))

    @cached_property
    def endurance_scores(self):
        from .endurance_score import score_sessions

        return self._cached_analysis("endurance-scores", lambda: score_sessions(self.sessions))

    @cached_property
    def performance_scores(self):
        from .performance_score import score_sessions

        return self._cached_analysis("performance-scores", lambda: score_sessions(self.sessions, self.intervals, self.event_efforts))

    @cached_property
    def cardiac_drifts(self):
        return self._cached_analysis("cardiac-drifts", self._cardiac_drifts)

    def _cardiac_drifts(self):
        from .cardiac_drift import calculate

        windows = defaultdict(list)
        intervals = defaultdict(list)
        for window in self.windows:
            windows[window["session_id"]].append(window)
        for interval in self.intervals:
            intervals[interval["session_id"]].append(interval)
        return {
            session["session_id"]: calculate(
                session,
                windows[session["session_id"]],
                [dict(elapsed_s=session.get("elapsed_s") or 0, timer_active=1)],
                intervals[session["session_id"]],
            )
            for session in self.sessions
        }

    @property
    def windows(self):
        if self._windows is None:
            with self._windows_lock:
                if self._windows is None:
                    from .classify_run import publication_lock

                    with publication_lock(
                        self.directory.parent / ".run/data.lock", timeout=60
                    ):
                        current = json.loads(
                            (self.directory / "manifest.json").read_text()
                        )
                        if current["generation"] != self.generation:
                            raise ValueError("Dataset updated. Reload the page.")
                        self._windows = nonoverlapping(
                            iter_table(self.directory, "hr_windows"), presorted=True
                        )
        return self._windows

    @windows.setter
    def windows(self, value):
        self._windows = value

    def _read_progress_cache(self):
        try:
            stored = json.loads(
                (self.directory.parent / ".run/progress-cache.json").read_text(
                    encoding="utf-8"
                )
            )
            content = {k: stored[k] for k in ("payload", "day_inputs", "model_key")}
            if (
                stored["digest"]
                == sha256(
                    json.dumps(content, sort_keys=True, allow_nan=False).encode()
                ).hexdigest()
            ):
                return stored
        except (OSError, ValueError, KeyError, TypeError):
            pass
        return {}

    @cached_property
    def max_heart_rate_bpm(self):
        """Highest daily peak corroborated within 2 bpm on another day."""
        peaks = defaultdict(float)
        for session in self.sessions:
            peak = session.get("max_heart_rate_bpm")
            day = session["date"]
            if day and session["status"] == "ok" and number(peak) and peak > 0:
                peaks[day] = max(peaks[day], peak)
        ordered = sorted(peaks.values(), reverse=True)
        return next(
            (high for high, low in zip(ordered, ordered[1:]) if high - low <= 2), None
        )

    def overview(self):
        weeks = defaultdict(
            lambda: dict(distance_m=0, timer_s=0, sessions=0, days=set())
        )
        months = defaultdict(lambda: dict(distance_m=0, timer_s=0, sessions=0))
        categories = defaultdict(int)
        for s in self.sessions:
            if s["status"] != "ok":
                continue
            day = date.fromisoformat(s["date"])
            week = (day - timedelta(days=day.weekday())).isoformat()
            for bucket in (weeks[week], months[s["date"][:7]]):
                bucket["distance_m"] += s["distance_m"]
                bucket["timer_s"] += s["timer_s"]
                bucket["sessions"] += 1
            weeks[week]["days"].add(s["date"])
            categories[s["category"]] += 1
        weekly = []
        if weeks:
            cursor = date.fromisoformat(min(weeks))
            end = date.fromisoformat(max(weeks))
            while cursor <= end:
                value = weeks[cursor.isoformat()]
                weekly.append(
                    dict(
                        date=cursor.isoformat(),
                        **{k: v for k, v in value.items() if k != "days"},
                        running_days=len(value["days"]),
                    )
                )
                cursor += timedelta(days=7)
        daily = defaultdict(float)
        good = [s for s in self.sessions if s["status"] == "ok"]
        for s in good:
            daily[s["date"]] += s["distance_m"] / 1000
        trend = []
        if good:
            cursor = date.fromisoformat(min(daily))
            end = date.fromisoformat(max(daily))
            rolling = 0
            while cursor <= end:
                rolling += (
                    daily[cursor.isoformat()]
                    - daily[(cursor - timedelta(days=RECENT_HISTORY_DAYS)).isoformat()]
                )
                trend.append(
                    dict(
                        date=cursor.isoformat(),
                        km_per_week=7 * rolling / RECENT_HISTORY_DAYS,
                    )
                )
                cursor += timedelta(days=1)
            for week in weekly:
                week["partial"] = (
                    date.fromisoformat(week["date"]) + timedelta(days=6) > end
                )
        return dict(weekly=weekly, trend=trend, categories=dict(categories))

    def dashboard(self):
        if hasattr(self, "_dashboard"):
            return self._dashboard
        self._dashboard = self._cached_analysis("dashboard", self._build_dashboard)
        return self._dashboard

    def _build_dashboard(self):
        dates = [
            date.fromisoformat(s["date"])
            for s in self.sessions
            if s["status"] == "ok" and s["date"]
        ]
        latest = max(dates) if dates else None
        previous_year = (
            latest.replace(
                year=latest.year - 1,
                day=28 if latest.month == 2 and latest.day == 29 else latest.day,
            )
            if latest
            else None
        )
        pace_summary = []
        if latest:
            from .pipeline import code_hash

            model_key = sha256(
                (SETTINGS.fingerprint() + code_hash("progress")).encode()
            ).hexdigest()
            cached = self._read_progress_cache() if hasattr(self, "directory") else {}
            key = (
                self._progress_cache_key(model_key)
                if hasattr(self, "generation")
                else None
            )
            if cached.get("key") == key and key is not None:
                by_date = {d["date"]: d for d in cached["payload"]["cardiac"]}
                pace_summary = [
                    by_date.get(day.isoformat())
                    or summarize(fit_day(self.windows, day, sessions=self.sessions))
                    for day in (previous_year, latest)
                ]
            else:
                pace_summary = [
                    summarize(fit_day(self.windows, day, sessions=self.sessions))
                    for day in (previous_year, latest)
                ]
        self._dashboard = dict(
            sessions=self.sessions,
            overview=self.overview(),
            pace_summary=[
                limit_summary(day, self.max_heart_rate_bpm) for day in pace_summary
            ],
            max_heart_rate_bpm=self.max_heart_rate_bpm,
        )
        return self._dashboard

    def progress(self, *, notify=lambda **kw: None):
        raw = dict(
            self._load_progress(notify=notify),
            temperatures=daily_weather(self.sessions),
        )
        if self.max_heart_rate_bpm is None:
            return raw
        days = [limit_summary(day, self.max_heart_rate_bpm) for day in raw["cardiac"]]
        return dict(
            raw,
            cardiac=days,
            pace_hr=[dict(date=d["date"], heart_rates=d["heart_rates"]) for d in days],
        )

    def _load_progress(self, *, notify):
        with self._progress_lock:
            if not hasattr(self, "_progress"):
                from .pipeline import code_hash

                model_key = sha256(
                    (SETTINGS.fingerprint() + code_hash("progress")).encode()
                ).hexdigest()
                key = self._progress_cache_key(model_key)
                cache = self.directory.parent / ".run/progress-cache.json"
                stored = self._read_progress_cache()
                if stored.get("key") == key:
                    self._progress = stored["payload"]
                    return self._progress
                dates = [
                    date.fromisoformat(s["date"]) for s in self.sessions if s["date"]
                ]
                daily = defaultdict(list)
                for w in self.windows:
                    daily[w["date"]].append(w)
                for s in self.sessions:
                    if s["status"] == "ok":
                        daily[s["date"]].append(dict(session_id=s["session_id"]))
                daily = {
                    d: sha256(
                        json.dumps(rows, sort_keys=True, allow_nan=False).encode()
                    ).hexdigest()
                    for d, rows in daily.items()
                }
                inputs = {}
                days = []
                reusable = (
                    {d["date"]: d for d in stored.get("payload", {}).get("cardiac", [])}
                    if stored.get("model_key") == model_key
                    else {}
                )
                if dates:
                    cursor = min(dates)
                    end = max(dates)
                    total = (end - cursor).days + 1
                    notify(completed=0, total=total)
                    while cursor <= end:
                        day = cursor.isoformat()
                        inputs[day] = sha256(
                            json.dumps(
                                [
                                    daily.get((cursor - timedelta(days=i)).isoformat())
                                    for i in range(SETTINGS.history_days)
                                ]
                            ).encode()
                        ).hexdigest()
                        if (
                            day in reusable
                            and stored.get("day_inputs", {}).get(day) == inputs[day]
                        ):
                            days.append(reusable[day])
                        else:
                            days.append(
                                summarize(
                                    fit_day(
                                        self.windows, cursor, sessions=self.sessions
                                    )
                                )
                            )
                        cursor += timedelta(days=1)
                        notify(completed=len(days), total=total)
                from dataclasses import asdict

                self._progress = dict(
                    cardiac=days,
                    pace_hr=[
                        dict(date=d["date"], heart_rates=d["heart_rates"]) for d in days
                    ],
                    as_of=max(dates).isoformat() if dates else None,
                    settings=json.loads(json.dumps(asdict(SETTINGS))),
                )
                if (
                    json.loads((self.directory / "manifest.json").read_text())[
                        "generation"
                    ]
                    != self.generation
                ):
                    del self._progress
                    raise ValueError("Dataset updated. Restart the server.")
                if (
                    model_key
                    == sha256(
                        (SETTINGS.fingerprint() + code_hash("progress")).encode()
                    ).hexdigest()
                ):
                    stage = None
                    try:
                        cache.parent.mkdir(exist_ok=True)
                        with tempfile.NamedTemporaryFile(
                            "w", encoding="utf-8", dir=cache.parent, delete=False
                        ) as stream:
                            stage = stream.name
                            content = dict(
                                payload=self._progress,
                                day_inputs=inputs,
                                model_key=model_key,
                            )
                            json.dump(
                                dict(
                                    key=key,
                                    **content,
                                    digest=sha256(
                                        json.dumps(
                                            content, sort_keys=True, allow_nan=False
                                        ).encode()
                                    ).hexdigest(),
                                ),
                                stream,
                                allow_nan=False,
                            )
                            stream.flush()
                            os.fsync(stream.fileno())
                        os.replace(stage, cache)
                    except OSError:
                        pass
                    finally:
                        if stage:
                            from pathlib import Path

                            Path(stage).unlink(missing_ok=True)
            return self._progress

    def inspect_progress(self, day):
        date.fromisoformat(day)
        return inspect_day(
            self.windows,
            day,
            sessions=self.sessions,
            maximum_hr=self.max_heart_rate_bpm,
        )

    def selected_efforts(self, *, notify=lambda **kw: None):
        if not hasattr(self, "_selected"):
            from .effort_selection import select_efforts

            selected = select_efforts(
                self.directory, self.sessions, self.intervals, notify=notify
            )
            record_distances = {400, 1000, 3000}
            sessions = {s["session_id"]: s for s in self.sessions if s["status"] == "ok"}
            self._selected = [
                effort for effort in selected
                if effort["target_unit"] != "distance"
                or effort["target_value"] not in record_distances
            ] + [
                dict(effort, date=sessions[effort["session_id"]]["date"],
                     description=sessions[effort["session_id"]]["description"])
                for effort in self.efforts
                if effort["target_unit"] == "distance"
                and effort["target_value"] in record_distances
                and effort["session_id"] in sessions
            ]
        return self._selected
