"""SQLite storage for jobs, scans and small key/value metadata."""
from __future__ import annotations

import json
import sqlite3
from contextlib import contextmanager
from datetime import datetime, timezone

import nh3

from .config import DATA_DIR, DB_PATH
from .models import Job

STATUSES = ("new", "applied", "not_interested")

SCHEMA = """
CREATE TABLE IF NOT EXISTS jobs (
    id INTEGER PRIMARY KEY,
    company TEXT NOT NULL,
    external_id TEXT NOT NULL,
    title TEXT NOT NULL,
    location TEXT DEFAULT '',
    posted_at TEXT DEFAULT '',
    description_html TEXT DEFAULT '',
    apply_url TEXT DEFAULT '',
    first_seen_at TEXT NOT NULL,
    last_seen_at TEXT NOT NULL,
    status TEXT NOT NULL DEFAULT 'new',
    status_changed_at TEXT,
    is_active INTEGER NOT NULL DEFAULT 1,
    UNIQUE (company, external_id)
);
CREATE INDEX IF NOT EXISTS idx_jobs_status ON jobs(status);
CREATE TABLE IF NOT EXISTS scans (
    id INTEGER PRIMARY KEY,
    started_at TEXT NOT NULL,
    finished_at TEXT,
    summary_json TEXT
);
CREATE TABLE IF NOT EXISTS meta (key TEXT PRIMARY KEY, value TEXT);
CREATE TABLE IF NOT EXISTS notes (
    id INTEGER PRIMARY KEY,
    job_id INTEGER NOT NULL REFERENCES jobs(id) ON DELETE CASCADE,
    note_date TEXT NOT NULL,          -- YYYY-MM-DD the note is about (e.g. the interview day)
    kind TEXT NOT NULL DEFAULT 'note',
    interview_no INTEGER,
    body TEXT NOT NULL,
    created_at TEXT NOT NULL,
    updated_at TEXT
);
CREATE INDEX IF NOT EXISTS idx_notes_job ON notes(job_id);
-- Jobs the user deleted: scans skip them so they don't come back as "new".
CREATE TABLE IF NOT EXISTS deleted_jobs (
    company TEXT NOT NULL,
    external_id TEXT NOT NULL,
    title TEXT,
    deleted_at TEXT NOT NULL,
    PRIMARY KEY (company, external_id)
);
"""

# Where an application stands (only meaningful for jobs with status 'applied').
PROGRESS = {
    "applied": "Applied",
    "waiting": "Waiting for response",
    "interview_scheduled": "Interview scheduled",
    "interviewing": "In interview process",
    "passed": "Passed a stage",
    "offer": "Offer received",
    "rejected": "Rejected",
    "withdrawn": "Withdrew",
}

NOTE_KINDS = {
    "note": "General note",
    "interview": "Interview",
    "questions": "Questions asked",
    "result": "Result / feedback",
    "contact": "Contact / follow-up",
}

_db_path = DB_PATH  # overridable in tests


def set_db_path(path) -> None:
    global _db_path
    _db_path = path


def now_iso() -> str:
    return datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%S.%fZ")


@contextmanager
def connect():
    DATA_DIR.mkdir(parents=True, exist_ok=True)
    conn = sqlite3.connect(_db_path)
    conn.row_factory = sqlite3.Row
    try:
        yield conn
        conn.commit()
    finally:
        conn.close()


def init_db() -> None:
    with connect() as c:
        c.executescript(SCHEMA)
        cols = {r["name"] for r in c.execute("PRAGMA table_info(jobs)")}
        if "progress" not in cols:  # added after the first version; keeps existing data
            c.execute("ALTER TABLE jobs ADD COLUMN progress TEXT NOT NULL DEFAULT 'applied'")
        if "is_manual" not in cols:  # jobs the user added by hand
            c.execute("ALTER TABLE jobs ADD COLUMN is_manual INTEGER NOT NULL DEFAULT 0")


# ---------- meta ----------
def get_meta(key: str, default=None):
    with connect() as c:
        row = c.execute("SELECT value FROM meta WHERE key=?", (key,)).fetchone()
    return json.loads(row["value"]) if row else default


def set_meta(key: str, value) -> None:
    with connect() as c:
        c.execute(
            "INSERT INTO meta(key, value) VALUES(?, ?) "
            "ON CONFLICT(key) DO UPDATE SET value=excluded.value",
            (key, json.dumps(value, ensure_ascii=False)),
        )


# ---------- jobs ----------
def sanitize(html: str) -> str:
    return nh3.clean(html or "")


def existing_descriptions(company: str) -> dict[str, bool]:
    """external_id -> whether a description is already stored."""
    with connect() as c:
        rows = c.execute(
            "SELECT external_id, description_html != '' AS has FROM jobs WHERE company=?",
            (company,),
        ).fetchall()
    return {r["external_id"]: bool(r["has"]) for r in rows}


def upsert_jobs(company: str, jobs: list[Job], seen_at: str | None = None) -> int:
    """Insert/update the jobs found for one company. Returns how many were new.

    Jobs of this company that were not seen in this scan are marked inactive.
    A job's status is never changed here.
    """
    seen_at = seen_at or now_iso()
    new_count = 0
    with connect() as c:
        deleted = {r["external_id"] for r in c.execute(
            "SELECT external_id FROM deleted_jobs WHERE company = ?", (company,))}
        for j in jobs:
            if j.external_id in deleted:
                continue  # the user deleted this job; don't bring it back
            exists = c.execute(
                "SELECT 1 FROM jobs WHERE company=? AND external_id=?",
                (company, j.external_id),
            ).fetchone()
            if not exists:
                new_count += 1
            c.execute(
                """
                INSERT INTO jobs (company, external_id, title, location, posted_at,
                                  description_html, apply_url, first_seen_at, last_seen_at)
                VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)
                ON CONFLICT(company, external_id) DO UPDATE SET
                    title = excluded.title,
                    location = CASE WHEN excluded.location != '' THEN excluded.location ELSE jobs.location END,
                    posted_at = CASE WHEN excluded.posted_at != '' THEN excluded.posted_at ELSE jobs.posted_at END,
                    description_html = CASE WHEN excluded.description_html != ''
                                            THEN excluded.description_html ELSE jobs.description_html END,
                    apply_url = CASE WHEN excluded.apply_url != '' THEN excluded.apply_url ELSE jobs.apply_url END,
                    last_seen_at = excluded.last_seen_at,
                    is_active = 1
                """,
                (
                    company, j.external_id, j.title.strip(), j.location or "", j.posted_at or "",
                    sanitize(j.description_html), j.apply_url or "", seen_at, seen_at,
                ),
            )
        c.execute(
            "UPDATE jobs SET is_active = 0 WHERE company = ? AND last_seen_at < ? AND is_manual = 0",
            (company, seen_at),
        )
    return new_count


def list_jobs(status: str, q: str = "", company: str = "", include_inactive: bool = True,
              progress: str = ""):
    sql = """
        SELECT jobs.*,
               (SELECT COUNT(*) FROM notes n WHERE n.job_id = jobs.id) AS note_count,
               (SELECT body FROM notes n WHERE n.job_id = jobs.id
                ORDER BY n.note_date DESC, n.id DESC LIMIT 1) AS last_note
        FROM jobs WHERE status = ?"""
    args: list = [status]
    if not include_inactive:
        sql += " AND is_active = 1"
    if q:
        sql += (" AND (title LIKE ? OR location LIKE ? OR company LIKE ? OR external_id LIKE ?"
                " OR EXISTS (SELECT 1 FROM notes n WHERE n.job_id = jobs.id AND n.body LIKE ?))")
        like = f"%{q}%"
        args += [like] * 5
    if company:
        sql += " AND company = ?"
        args.append(company)
    if progress:
        sql += " AND progress = ?"
        args.append(progress)
    order = "status_changed_at DESC" if status != "new" else "posted_at DESC, first_seen_at DESC"
    sql += f" ORDER BY {order}, id DESC"
    with connect() as c:
        return c.execute(sql, args).fetchall()


def get_job(job_id: int):
    with connect() as c:
        return c.execute("SELECT * FROM jobs WHERE id = ?", (job_id,)).fetchone()


def set_status(job_id: int, status: str) -> bool:
    if status not in STATUSES:
        raise ValueError(status)
    with connect() as c:
        cur = c.execute(
            "UPDATE jobs SET status = ?, status_changed_at = ? WHERE id = ?",
            (status, now_iso(), job_id),
        )
        return cur.rowcount > 0


def counts() -> dict[str, int]:
    out = {s: 0 for s in STATUSES}
    with connect() as c:
        rows = c.execute(
            "SELECT status, COUNT(*) AS n FROM jobs "
            "WHERE status != 'new' OR is_active = 1 GROUP BY status"
        ).fetchall()
    for r in rows:
        out[r["status"]] = r["n"]
    return out


def companies_with_jobs(status: str) -> list[str]:
    with connect() as c:
        rows = c.execute(
            "SELECT DISTINCT company FROM jobs WHERE status = ? ORDER BY company", (status,)
        ).fetchall()
    return [r["company"] for r in rows]


# ---------- scans ----------
def record_scan(started_at: str, finished_at: str, summary: list[dict]) -> None:
    with connect() as c:
        c.execute(
            "INSERT INTO scans(started_at, finished_at, summary_json) VALUES (?, ?, ?)",
            (started_at, finished_at, json.dumps(summary, ensure_ascii=False)),
        )


def last_scan():
    with connect() as c:
        row = c.execute("SELECT * FROM scans ORDER BY id DESC LIMIT 1").fetchone()
    if not row:
        return None
    return {
        "started_at": row["started_at"],
        "finished_at": row["finished_at"],
        "summary": json.loads(row["summary_json"] or "[]"),
    }


# ---------- application progress & notes ----------
def set_progress(job_id: int, progress: str) -> None:
    if progress not in PROGRESS:
        raise ValueError(progress)
    with connect() as c:
        c.execute("UPDATE jobs SET progress = ? WHERE id = ?", (progress, job_id))


def progress_counts() -> dict[str, int]:
    with connect() as c:
        rows = c.execute(
            "SELECT progress, COUNT(*) AS n FROM jobs WHERE status = 'applied' GROUP BY progress"
        ).fetchall()
    return {r["progress"]: r["n"] for r in rows}


def list_notes(job_id: int):
    with connect() as c:
        return c.execute(
            "SELECT * FROM notes WHERE job_id = ? ORDER BY note_date DESC, id DESC", (job_id,)
        ).fetchall()


def get_note(note_id: int):
    with connect() as c:
        return c.execute("SELECT * FROM notes WHERE id = ?", (note_id,)).fetchone()


def _clean_note(kind: str, interview_no, note_date: str, body: str):
    kind = kind if kind in NOTE_KINDS else "note"
    try:
        interview_no = int(interview_no) if str(interview_no or "").strip() else None
    except ValueError:
        interview_no = None
    note_date = (note_date or "")[:10] or now_iso()[:10]
    return kind, interview_no, note_date, (body or "").strip()


def add_note(job_id: int, kind: str, interview_no, note_date: str, body: str) -> int | None:
    kind, interview_no, note_date, body = _clean_note(kind, interview_no, note_date, body)
    if not body:
        return None
    with connect() as c:
        cur = c.execute(
            "INSERT INTO notes (job_id, note_date, kind, interview_no, body, created_at) "
            "VALUES (?, ?, ?, ?, ?, ?)",
            (job_id, note_date, kind, interview_no, body, now_iso()),
        )
        return cur.lastrowid


def update_note(note_id: int, kind: str, interview_no, note_date: str, body: str) -> None:
    kind, interview_no, note_date, body = _clean_note(kind, interview_no, note_date, body)
    if not body:
        return
    with connect() as c:
        c.execute(
            "UPDATE notes SET kind = ?, interview_no = ?, note_date = ?, body = ?, updated_at = ? WHERE id = ?",
            (kind, interview_no, note_date, body, now_iso(), note_id),
        )


def delete_note(note_id: int) -> None:
    with connect() as c:
        c.execute("DELETE FROM notes WHERE id = ?", (note_id,))


# ---------- jobs added by hand ----------
MANUAL_FIELDS = ("company", "title", "external_id", "location", "posted_at", "apply_url", "description_html")


class DuplicateJob(Exception):
    def __init__(self, job_id: int):
        self.job_id = job_id


def find_job(company: str, external_id: str):
    with connect() as c:
        return c.execute(
            "SELECT * FROM jobs WHERE company = ? AND external_id = ?", (company, external_id)
        ).fetchone()


def create_manual_job(fields: dict, status: str, progress: str, applied_on: str) -> int:
    """fields: company, title, external_id (may be ''), location, posted_at, apply_url, description_html."""
    if status not in STATUSES:
        raise ValueError(status)
    now = now_iso()
    ext = fields.get("external_id") or ""
    if ext:
        existing = find_job(fields["company"], ext)
        if existing:
            raise DuplicateJob(existing["id"])
    else:
        import uuid
        ext = "manual-" + uuid.uuid4().hex[:10]
    changed = f"{applied_on}T12:00:00Z" if (status == "applied" and applied_on) else now
    with connect() as c:
        cur = c.execute(
            """INSERT INTO jobs (company, external_id, title, location, posted_at, description_html, apply_url,
                                 first_seen_at, last_seen_at, status, status_changed_at, is_active, progress, is_manual)
               VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, 1, ?, 1)""",
            (fields["company"], ext, fields["title"], fields.get("location", ""), fields.get("posted_at", ""),
             sanitize(fields.get("description_html", "")), fields.get("apply_url", ""),
             now, now, status, changed, progress if progress in PROGRESS else "applied"),
        )
        return cur.lastrowid


def update_manual_job(job_id: int, fields: dict, applied_on: str = "") -> None:
    job = get_job(job_id)
    if not job or not job["is_manual"]:
        raise ValueError("Only jobs you added yourself can be edited")
    ext = fields.get("external_id") or job["external_id"]
    if ext != job["external_id"] or fields["company"] != job["company"]:
        other = find_job(fields["company"], ext)
        if other and other["id"] != job_id:
            raise DuplicateJob(other["id"])
    with connect() as c:
        c.execute(
            """UPDATE jobs SET company = ?, external_id = ?, title = ?, location = ?, posted_at = ?,
                              apply_url = ?, description_html = ? WHERE id = ?""",
            (fields["company"], ext, fields["title"], fields.get("location", ""), fields.get("posted_at", ""),
             fields.get("apply_url", ""), sanitize(fields.get("description_html", "")), job_id),
        )
        if applied_on and job["status"] == "applied":
            c.execute("UPDATE jobs SET status_changed_at = ? WHERE id = ?", (f"{applied_on}T12:00:00Z", job_id))


class CannotDelete(Exception):
    """Only expired jobs and jobs the user added can be deleted."""


class NeedsConfirmation(Exception):
    """Deleting a job you applied to needs a second, explicit confirmation."""


def can_delete(job) -> bool:
    return bool(job) and (not job["is_active"] or bool(job["is_manual"]))


def delete_job(job_id: int, confirmed_applied: bool = False) -> None:
    job = get_job(job_id)
    if not job:
        raise CannotDelete("Job not found")
    if not can_delete(job):
        raise CannotDelete("Only expired jobs and jobs you added yourself can be deleted")
    if job["status"] == "applied" and not confirmed_applied:
        raise NeedsConfirmation()
    with connect() as c:
        c.execute("DELETE FROM notes WHERE job_id = ?", (job_id,))
        c.execute("DELETE FROM jobs WHERE id = ?", (job_id,))
        if not job["is_manual"]:
            c.execute(
                "INSERT OR REPLACE INTO deleted_jobs (company, external_id, title, deleted_at) VALUES (?, ?, ?, ?)",
                (job["company"], job["external_id"], job["title"], now_iso()),
            )


def delete_expired(status: str) -> int:
    """Bulk-delete expired jobs in New or Not interested (never Applied: those go one by one)."""
    if status not in ("new", "not_interested"):
        raise CannotDelete("Expired applied jobs must be deleted one at a time")
    with connect() as c:
        rows = c.execute(
            "SELECT id, company, external_id, title FROM jobs WHERE status = ? AND is_active = 0 AND is_manual = 0",
            (status,),
        ).fetchall()
        for r in rows:
            c.execute("DELETE FROM notes WHERE job_id = ?", (r["id"],))
            c.execute("DELETE FROM jobs WHERE id = ?", (r["id"],))
            c.execute(
                "INSERT OR REPLACE INTO deleted_jobs (company, external_id, title, deleted_at) VALUES (?, ?, ?, ?)",
                (r["company"], r["external_id"], r["title"], now_iso()),
            )
    return len(rows)


def expired_count(status: str) -> int:
    with connect() as c:
        return c.execute(
            "SELECT COUNT(*) FROM jobs WHERE status = ? AND is_active = 0 AND is_manual = 0", (status,)
        ).fetchone()[0]


def all_company_names() -> list[str]:
    with connect() as c:
        return [r["company"] for r in c.execute("SELECT DISTINCT company FROM jobs ORDER BY company")]
