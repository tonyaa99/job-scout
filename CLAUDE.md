# CLAUDE.md

This file provides guidance to Claude Code (claude.ai/code) when working with code in this repository.

## What this is

Job Scout is a local, single-user FastAPI site. It scans a list of companies' career sites for student and intern jobs, mostly in Israel with Hebrew and English text, and sorts them into **New**, **Applied** and **Not interested**. The app is server-rendered with Jinja2 plus vanilla JS. Data is stored in SQLite at `data/jobs.db`, which is the user's real job history, so never delete or reset it.

## Commands (Windows, run from the repo root)

- Run the app: `run.bat`.
  - It creates `.venv` with `py -3.12` and installs `requirements.txt` once; the `.venv\installed.flag` file marks that as done.
  - It serves on http://127.0.0.1:8000 and opens the browser.
  - If port 8000 is already listening, it only opens the browser.
  - The desktop shortcut "Job Scout.lnk" points to it.
- Dev server: `.venv\Scripts\python.exe -m uvicorn app.main:app --host 127.0.0.1 --port 8000`.
- All tests: `.venv\Scripts\python -m pytest`.
- Single test: `.venv\Scripts\python -m pytest tests/test_core.py::test_name -q`.

There is no linter or build step.

## Architecture

**Scan pipeline:** `app/main.py` → `app/scanner.py` → `app/adapters/*` → `app/db.py`

- **When scans run:** opening a page calls `maybe_auto_scan` if the last scan was more than `SCAN_INTERVAL_MINUTES` (60) ago. `POST /api/scan` starts one immediately. The UI polls `GET /api/scan-status`. Scans run as an `asyncio` task, which is why the page routes are `async`.
- **Picking an adapter:** `scanner.resolve_config` uses the explicit `ats:` from `companies.yaml` if there is one. Otherwise `adapters.detect()` checks the URL, and if that fails it fetches the page and detects from the HTML. The detection result is cached in the `meta` table under `detect:{url}`.
- **The adapter contract:** each adapter module exposes `async list_jobs(client, cfg) -> list[Job]` and an optional `async fill_details(client, cfg, job)`. Adapters are registered in `ADAPTERS` and `SITE_PATTERNS` in `app/adapters/__init__.py`.
- **Adapter types:**
  - Generic ATS adapters: Comeet, Greenhouse, Lever, Workday, SmartRecruiters.
  - Site-specific adapters: Google, Amazon, Apple, Elbit.
  - `generic_html`: falls back to JSON-LD or CSS `selectors:`.
  - Workday and SmartRecruiters get server-side search terms, and Workday also gets location facets.
- **`ats: manual`:** these companies are never fetched. They are shown as "check these yourself" links (Microsoft, Qualcomm, Tower). They are manual because the sites have bot protection (Eightfold/Cloudflare). **Do not add cookies, Referer spoofing, or other workarounds for bot checks.**

**Filtering (`app/filters.py`, configured in `keywords.yaml`):**
- **Matching:** a job's title must match an include keyword and no exclude keyword.
  - Latin words match as whole words; Hebrew words match as substrings.
  - Spaces and hyphens are interchangeable.
- **Location:** the location must match the Israel list. Empty locations and "N Locations" pass.
- **Per-company override:** `keyword_filter: false` in `companies.yaml` skips the keyword check (the link is already filtered) but still applies the location check.
- **Order:** location is rechecked after `fill_details`.
- **Known pitfall:** short tokens like "IL" cause false matches (e.g. Illinois), so avoid them in the location list.

**DB rules (`app/db.py`, tested in `tests/test_core.py`):**
- **Upserts:** jobs are unique on `(company, external_id)`. `upsert_jobs` never changes a user's `status` or `progress`.
- **Expired jobs:** a job missing from a *successful* scan of its company gets `is_active=0` and stays visible as "expired". Manual jobs (`is_manual=1`, id `manual-<hex>`) are never expired.
- **Deleting:**
  - Only expired or manual jobs can be deleted.
  - Deleting an applied job needs `confirmed_applied=True`. Without it the API returns 409, and the UI asks a second time.
  - Bulk `delete_expired` only works for `new` and `not_interested`.
  - Deleted scraped jobs are written to `deleted_jobs` (tombstones) so scans don't add them back.
- **Schema changes:** migrations are additive in `init_db` (checked with `PRAGMA table_info`). Add new columns there, not by recreating tables.
- **Application tracking:** `progress` holds the application stage (`PROGRESS` dict). The `notes` table holds per-job follow-up notes (`NOTE_KINDS`).
- **NEW badge:** visit timestamps in `meta` (`prev_visit_start`) decide which jobs get the "NEW" badge.

**User-edited config:** `companies.yaml` and `keywords.yaml` can also be edited from the Settings page, through `config.write_yaml_text` and `filters.save_filter`.
- Tests must not overwrite these real files.
- Logos are cached as `app/static/logos/{slug}.png`, fetched from the company `website` favicon.

**UI:**
- `app/templates/list.html` is shared by all three tabs. `job.html` is the detail page, with notes and stage.
- `app/static/app.js` handles status buttons, undo toast, inline stage select, delete confirmations and scan polling.
- Text fields use `dir="auto"` for Hebrew/RTL.
- Job description HTML is sanitized with `nh3`. Outbound links go through `safe_url` (http/https only).

## Testing notes

`tests/test_core.py` covers:
- filters
- DB rules
- ATS detection
- adapter parsers, using inline sample payloads with no network calls
- notes, manual jobs, and deletion and tombstones

DB tests use the `tmpdb` fixture, which calls `db.set_db_path(tmp_path / ...)` and then restores the real path. Use it for any new DB test. Run the suite after changing `db.py`, `filters.py` or any adapter parser.
