# Job Scout

A local website that scans your chosen companies for student and intern positions.

## Start
Double-click **`run.bat`**. The first run creates a Python environment and installs packages. The site opens at http://localhost:8000. Close the black window to stop it.

## Pages
- **New**: student/intern jobs you haven't acted on. Jobs found since your last visit get a **NEW** badge.
- **Applied**: jobs you marked as applied, with the date.
- **Not interested**: jobs you dismissed. They can be restored.
- **Job page**: click a job to see the full description and an **Apply on the company site** button.
- **Settings**: scan results per company, keyword and location filters, and the company list.

Opening the site scans automatically if the last scan was more than an hour ago. **Refresh now** scans immediately.

## Adding companies
Edit `companies.yaml`, or use the Settings page:
```yaml
companies:
  - name: Evinced
    url: https://evinced.com/careers   # careers page or job-board link
    website: evinced.com               # optional, used for the logo
```
The job system is detected automatically from the URL or page. Supported systems: Comeet, Greenhouse, Lever, Workday and SmartRecruiters. For other sites, the scanner falls back to the page's structured job data, or to `selectors:` you configure for that company (see `app/adapters/generic_html.py`).

## Files
- `keywords.yaml`: include/exclude title keywords and the location filter (Israel by default).
- `data/jobs.db`: your jobs and their statuses. Back this file up to keep your history.
- Tests: `.venv\Scripts\python -m pytest`
