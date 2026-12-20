# N-Run

Local running analytics from Garmin FIT activities. Your data stays in your own project folder.

## Start

Install Python 3.12 or newer (including pip and venv), then clone this repository.
On Windows, run `N-Run.cmd` from App. Existing desktop shortcuts are local to each computer. The launcher creates `.venv`, installs the pinned dependencies and opens the site.
Alternatively, on Windows, macOS or Linux, run `python scripts/bootstrap.py` (`python3` where appropriate).
Windows is tested; macOS and Linux launching are provided but have not been tested on those systems.
Initial installation needs internet access to the Python package registry.

Create `user/garmin-api-key.txt` containing only your Garmin personal API key.
Copy `config.example.json` to `user/config.json` and set your IANA timezone and optional port.
Without configuration, a new installation uses UTC and port 8765. Existing datasets retain their timezone.

Choose **Sync activities** to import your running history and calculate all tabs. Later synchronizations download only missing activities, including older uploads. Choose **Sync weather** separately to fetch missing temperature and humidity readings.
No activities are downloaded merely by starting the site.

## Local files

`uncategorized/` contains original FIT files, `categorized/` managed copies, `descriptions/` descriptions, `data/` analytical CSVs and `.run/` caches and synchronization state. These directories and `user/` are excluded from Git. Never commit your key, location traces or personal CSVs.
Use `user/events.csv` for race declarations. Legacy `user/training_context.json` files remain supported. No training profile is required.
For completed races and tests, copy `events.example.csv` to `user/events.csv`. Use ISO dates, `race` or `test`, and kilometers. An optional `activity_id` column can resolve ambiguous activities. Dates and measured distances are checked; tests can match an executed workout step or a continuous passage within a longer activity. Ties remain unresolved rather than being guessed. Compatible bindings are stored by Garmin ID, and nearby separate warm-ups require timing, easy intensity and location evidence (or an explicit warm-up title when GPS is absent). Matching diagnostics are available in `categorized/manifest.json`. Keep this personal declaration file when resetting imported activities.
Use a separate clone for another person. Changing credentials on an existing history is refused to prevent mixing accounts.

Stop the running server before installing a code update, then open `N-Run.cmd` again. A launcher refuses a different workspace or an outdated server on its configured port; it never terminates unrelated processes or interrupts synchronization.
For a visible terminal server: `.venv\Scripts\python.exe -m run serve` on Windows or `.venv/bin/python -m run serve` on macOS/Linux; stop with Ctrl+C.

## Checks

Run `python -m unittest discover -s tests` inside the installed environment. Private FIT integration tests are optional and skip when their corpus is absent.
With Node 22 or newer installed, run `node --test tests/*.mjs`.
