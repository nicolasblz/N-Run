# N-Run

N-Run is a local running dashboard for a single Garmin account. It runs independently of N-Lift. Each runner needs a separate clone and their own Garmin Connect personal API key to import activities.

## First launch

For guided setup, give [SETUP_PROMPT.md](SETUP_PROMPT.md) to a coding assistant with access to your clone.

1. Install Python 3.12 or newer with pip and venv. Python 3.12 is the tested version.
2. Open `App`. Create `user`, copy `config.example.json` to `user/config.json` and set your IANA time zone before importing. The defaults are UTC and port 8765.
3. Save your personal API key as a single line in `user/garmin-api-key.txt`. You can explore the empty site without a key.
4. Optionally add past races and tests to `user/events.csv` using the header in `events.example.csv`. Replace the entire sample history with your own.
5. On Windows, double-click `App/N-Run.cmd`. Alternatively, from `App`, run `python scripts/bootstrap.py` or `python3 scripts/bootstrap.py`. The first launch installs dependencies and opens the local site.
6. Choose **Sync activities** when ready. **Sync weather** is separate and optional.

The local shortcut, environment, keys, activity files, calendar, shoe assignments, caches and exports stay outside Git. Keep a private backup of your data. A clone contains code and examples only.

Garmin imports contact Garmin. Weather requests send location and time information to Open-Meteo. Map tiles and municipal lookups use external services. Outside France, city coverage depends on recognizable activity titles and available boundaries.

See [App/README.md](App/README.md) for storage, checks and maintenance.
