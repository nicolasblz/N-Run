# N-Run

N-Run is a local running dashboard that analyzes Garmin FIT activities. It runs independently of N-Lift. Use a separate clone for each runner. N-Run checks credentials against the existing history to prevent mixing accounts.

For guided setup, give [SETUP_PROMPT.md](SETUP_PROMPT.md) to a coding assistant with access to your clone.

## First launch

Install Python 3.12 or newer with pip and venv, then clone this repository. The first launch requires internet access to install the pinned dependencies. Windows with Python 3.12 has been tested. The macOS and Linux launch instructions are untested.

All paths and commands below are relative to the `App` folder.

1. Create `user/`. Copy [config.example.json](App/config.example.json) to `user/config.json` and set your IANA time zone before importing. New installations default to UTC and port 8765. Existing datasets retain their time zone when no override is set.
2. Save your Garmin Connect personal API key on one line in `user/garmin-api-key.txt`. You can explore the empty site without a key.
3. Optionally [declare completed races and tests](#races-and-tests) before importing. No training profile is required.
4. On Windows, double-click [N-Run.cmd](App/N-Run.cmd). Alternatively, run `python scripts/bootstrap.py` or `python3 scripts/bootstrap.py`. The launcher creates `.venv`, installs dependencies and opens the local site.

## Synchronization and privacy

Starting the site does not download activities. **Sync activities** imports your running history from Garmin and calculates all dashboard views. Subsequent imports download only missing activities, including older uploads.

**Sync weather** is optional. It requests missing temperature and humidity readings from Open-Meteo using training locations and times. Map tiles and municipal lookups also use external services. Outside France, city coverage depends on recognizable activity titles and available boundaries.

## Races and tests

Copy [events.example.csv](App/events.example.csv) to `user/events.csv`. Keep the header and replace all sample rows with your own events. Use dates in `YYYY-MM-DD` format, the type `race` or `test`, the distance in kilometres and a display name. Add an optional `activity_id` column to resolve ambiguous matches.

N-Run checks dates and measured distances. A test can match a recorded workout step or a continuous segment within a longer run. Ties remain unresolved. N-Run retains compatible matches by Garmin activity ID. To associate a separate warm-up, it checks timing, easy intensity and location. An explicit warm-up title can supply evidence when GPS is missing.

Check `categorized/manifest.json` for matching diagnostics. Keep `user/events.csv` when resetting imported activities. Legacy `user/training_context.json` files remain supported.

## Local files

Git excludes the following directories and the machine-specific Windows shortcut. Keep a private backup of your data. Never commit credentials, location traces or personal exports.

| Folder | Contents |
| --- | --- |
| `user/` | Credentials, settings, event declarations, training plans and shoe assignments |
| `uncategorized/` | Original FIT files |
| `categorized/` | Classified copies and matching diagnostics |
| `descriptions/` | Generated workout descriptions |
| `data/` | Analytical CSV files |
| `.run/` | Caches, logs and synchronization state |
| `.venv/` | Local Python environment |

## Maintenance and checks

Let any synchronization finish and stop the server before updating the code. Then reopen the launcher. It refuses to reuse a server from another workspace or an outdated version and leaves unrelated processes running.

To run the server in a visible terminal, use `.venv\Scripts\python.exe -m run serve` on Windows or `.venv/bin/python -m run serve` on macOS and Linux. Press Ctrl+C to stop it.

- With the Python environment activated, run `python -m unittest discover -s tests`. Integration checks that require local data skip when it is unavailable.
- With Node 22 or newer, run `node --test tests/*.mjs`.
