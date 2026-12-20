"""Opt-in end-to-end check against an already running local Run server."""

import json
from urllib.request import Request, urlopen
from urllib.error import HTTPError


def check(base="http://127.0.0.1:8765"):
    def request(path, payload=None):
        req = Request(
            base + path,
            data=json.dumps(payload).encode() if payload is not None else None,
            headers={"Content-Type": "application/json"},
        )
        with urlopen(req, timeout=60) as response:
            body = response.read()
            assert response.status == 200
            print(path, response.status, len(body))
            return (
                json.loads(body)
                if response.headers.get_content_type() == "application/json"
                else body
            )

    for path in ("/", "/app.js", "/progress_stats.js", "/style.css"):
        assert request(path)
    status = request("/api/sync/status")
    assert status["status"] in ("idle", "running", "complete", "error")
    for origin in (None, "https://example.com"):
        headers = {"Content-Type": "application/json"}
        if origin:
            headers["Origin"] = origin
        try:
            urlopen(
                Request(base + "/api/sync/activities", data=b"{}", headers=headers),
                timeout=5,
            )
        except HTTPError as error:
            assert error.code == 403
        else:
            raise AssertionError("Cross-origin or missing-origin POST accepted")
    for path in ("/user/garmin-api-key.txt", "/.run/garmin-token.json"):
        try:
            request(path)
        except HTTPError as error:
            assert error.code == 404
        else:
            raise AssertionError("Credential file exposed")
    dashboard = request("/api/dashboard")
    progress = request("/api/progress")
    if not dashboard["sessions"]:
        assert dashboard["overview"]["weekly"] == []
        assert progress["cardiac"] == [] and progress["pace_hr"] == []
        assert request("/api/efforts") == []
        print("Empty first-launch HTTP checks passed")
        return
    assert "pace_hr" in progress
    for summary in dashboard["pace_summary"]:
        daily = next(
            (d for d in progress["cardiac"] if d["date"] == summary["date"]), None
        )
        if daily is not None:
            assert summary["paces"] == daily["paces"]
    from run.progress_model import hr_at

    maximum_hr = dashboard["max_heart_rate_bpm"]
    for day, curve in zip(progress["cardiac"], progress["pace_hr"]):
        assert day["date"] == curve["date"]
        assert day["heart_rates"] == curve["heart_rates"]
        for pace, value in curve["heart_rates"].items():
            expected = hr_at(day["model"], float(pace)) if day["model"] else None
            if (
                maximum_hr is not None
                and expected is not None
                and expected > maximum_hr
            ):
                expected = None
            assert value == expected
        if maximum_hr is not None:
            assert all(
                value is None
                for hr, value in day["paces"].items()
                if float(hr) > maximum_hr
            )
    latest = request("/api/progress/inspect?date=" + progress["as_of"])
    assert latest["heart_rates"] == progress["pace_hr"][-1]["heart_rates"]
    assert latest["paces"] == progress["cardiac"][-1]["paces"]
    assert "predictions" not in dashboard
    assert request("/api/efforts")
    sid = dashboard["sessions"][-1]["session_id"]
    detail = request("/api/session/" + sid)
    assert detail["samples"]
    assert detail["intervals"]
    assert request("/download/sessions.csv").startswith(b"session_id,")
    try:
        request("/download/../pyproject.toml")
    except HTTPError as error:
        assert error.code == 404
    else:
        raise AssertionError("Unexpected file exposure")
    for path in ("/api/plan", "/api/predictions"):
        try:
            request(path)
        except HTTPError as error:
            assert error.code == 404
        else:
            raise AssertionError("Removed module is still exposed")
    print("HTTP checks passed")


if __name__ == "__main__":
    import sys

    check(sys.argv[1] if len(sys.argv) > 1 else "http://127.0.0.1:8765")
