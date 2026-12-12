"""FastAPI web app: job lists, job detail, settings and scan control."""
from __future__ import annotations

import asyncio
from contextlib import asynccontextmanager
from datetime import datetime, timedelta, timezone
from urllib.parse import quote

import yaml
from fastapi import FastAPI, Form, HTTPException, Request
from fastapi.responses import HTMLResponse, JSONResponse, RedirectResponse
from fastapi.staticfiles import StaticFiles
from fastapi.templating import Jinja2Templates

from . import db, scanner
from .config import (
    COMPANIES_FILE, LOGO_DIR, SCAN_INTERVAL_MINUTES, STATIC_DIR, TEMPLATE_DIR,
    VISIT_GAP_MINUTES, load_companies, read_text, slugify, write_yaml_text,
)
from .adapters.util import text_to_html
from .filters import load_filter, save_filter

@asynccontextmanager
async def lifespan(_app):
    db.init_db()
    LOGO_DIR.mkdir(parents=True, exist_ok=True)
    yield


app = FastAPI(title="Job Scout", lifespan=lifespan)
app.mount("/static", StaticFiles(directory=STATIC_DIR), name="static")
templates = Jinja2Templates(directory=TEMPLATE_DIR)

VIEWS = {
    "new": {"path": "/", "title": "New jobs", "empty": "No new student/intern postings right now."},
    "applied": {"path": "/applied", "title": "Applied", "empty": "You haven't marked any job as applied yet."},
    "not_interested": {"path": "/hidden", "title": "Not interested", "empty": "Nothing here."},
}

_bg_tasks: set = set()




# ---------- helpers ----------
def _parse(ts: str | None):
    if not ts:
        return None
    return datetime.fromisoformat(ts.replace("Z", "+00:00"))


def fmt_date(value: str | None) -> str:
    """YYYY-MM-DD or ISO timestamp -> DD/MM/YYYY."""
    if not value:
        return ""
    try:
        d = _parse(value) if "T" in value else datetime.strptime(value[:10], "%Y-%m-%d")
        if "T" in value:
            d = d.astimezone()
        return d.strftime("%d/%m/%Y")
    except ValueError:
        return value


def fmt_datetime(value: str | None) -> str:
    d = _parse(value)
    return d.astimezone().strftime("%d/%m/%Y %H:%M") if d else "never"


templates.env.filters["date"] = fmt_date
templates.env.filters["datetime"] = fmt_datetime


def logo_url(company: str) -> str | None:
    slug = slugify(company)
    return f"/static/logos/{slug}.png" if (LOGO_DIR / f"{slug}.png").exists() else None


templates.env.globals["logo_url"] = logo_url


def initials(name: str) -> str:
    words = [w for w in name.replace("-", " ").split() if w]
    return "".join(w[0] for w in words[:2]).upper() or "?"


templates.env.filters["initials"] = initials


def start_scan() -> bool:
    if scanner.state["running"]:
        return False
    task = asyncio.create_task(scanner.scan_all())
    _bg_tasks.add(task)
    task.add_done_callback(_bg_tasks.discard)
    scanner.state["running"] = True  # visible immediately; scan_all resets it when done
    return True


def maybe_auto_scan() -> None:
    last = db.last_scan()
    if not load_companies():
        return
    if not last or _parse(last["finished_at"]) < datetime.now(timezone.utc) - timedelta(minutes=SCAN_INTERVAL_MINUTES):
        start_scan()


def register_visit() -> str | None:
    """Track visits; returns the start time of the previous visit (jobs newer than it get NEW)."""
    now = datetime.now(timezone.utc)
    last_view = _parse(db.get_meta("last_view"))
    prev_visit = db.get_meta("prev_visit_start")
    if last_view is None or now - last_view > timedelta(minutes=VISIT_GAP_MINUTES):
        prev_visit = db.get_meta("visit_start")
        db.set_meta("prev_visit_start", prev_visit)
        db.set_meta("visit_start", db.now_iso())
    db.set_meta("last_view", db.now_iso())
    return prev_visit


def base_context(request: Request, active: str) -> dict:
    return {
        "request": request,
        "active": active,
        "counts": db.counts(),
        "scan": scanner.state,
        "last_scan": db.last_scan(),
        "views": VIEWS,
        "PROGRESS": db.PROGRESS,
        "NOTE_KINDS": db.NOTE_KINDS,
    }


# ---------- pages ----------
def render_list(request: Request, status: str, q: str, company: str, progress: str = "",
                show_expired: bool = False):
    prev_visit = register_visit() if status == "new" else None
    if status == "new":
        maybe_auto_scan()
    progress = progress if progress in db.PROGRESS else ""
    show_expired = show_expired or status != "new"  # New hides expired jobs unless asked
    jobs = db.list_jobs(status, q=q.strip(), company=company, include_inactive=show_expired,
                        progress=progress)
    ctx = base_context(request, status)
    ctx.update(
        view=VIEWS[status],
        status=status,
        jobs=jobs,
        q=q,
        company=company,
        progress=progress,
        show_expired=show_expired,
        expired_total=db.expired_count(status),
        progress_counts=db.progress_counts() if status == "applied" else {},
        companies=db.companies_with_jobs(status),
        prev_visit=prev_visit or "",
        has_companies=bool(load_companies()),
        manual=[c for c in load_companies() if c.get("ats") == "manual"] if status == "new" else [],
    )
    return templates.TemplateResponse(request, "list.html", ctx)


@app.get("/", response_class=HTMLResponse)
async def page_new(request: Request, q: str = "", company: str = "", expired: str = ""):
    return render_list(request, "new", q, company, show_expired=expired == "1")


@app.get("/applied", response_class=HTMLResponse)
async def page_applied(request: Request, q: str = "", company: str = "", progress: str = ""):
    return render_list(request, "applied", q, company, progress)


@app.get("/hidden", response_class=HTMLResponse)
async def page_hidden(request: Request, q: str = "", company: str = ""):
    return render_list(request, "not_interested", q, company)


@app.get("/job/{job_id}", response_class=HTMLResponse)
async def page_job(request: Request, job_id: int):
    job = db.get_job(job_id)
    if not job:
        raise HTTPException(404, "Job not found")
    ctx = base_context(request, job["status"])
    ctx["job"] = job
    ctx["notes"] = db.list_notes(job_id)
    ctx["today"] = datetime.now().strftime("%Y-%m-%d")
    return templates.TemplateResponse(request, "job.html", ctx)


# ---------- application progress & notes ----------
def _back_to_job(job_id: int, anchor: str = "notes") -> RedirectResponse:
    return RedirectResponse(f"/job/{job_id}#{anchor}", status_code=303)


@app.post("/job/{job_id}/progress")
async def post_progress(job_id: int, progress: str = Form(...)):
    job = db.get_job(job_id)
    if not job:
        raise HTTPException(404, "Job not found")
    if progress not in db.PROGRESS:
        raise HTTPException(400, "bad progress")
    if job["status"] != "applied":  # setting a stage implies you applied
        db.set_status(job_id, "applied")
    db.set_progress(job_id, progress)
    return _back_to_job(job_id, "tracking")


@app.post("/job/{job_id}/notes")
async def post_note(job_id: int, body: str = Form(""), kind: str = Form("note"),
                    interview_no: str = Form(""), note_date: str = Form("")):
    if not db.get_job(job_id):
        raise HTTPException(404, "Job not found")
    db.add_note(job_id, kind, interview_no, note_date, body)
    return _back_to_job(job_id)


@app.post("/notes/{note_id}/edit")
async def post_note_edit(note_id: int, body: str = Form(""), kind: str = Form("note"),
                         interview_no: str = Form(""), note_date: str = Form("")):
    note = db.get_note(note_id)
    if not note:
        raise HTTPException(404, "Note not found")
    db.update_note(note_id, kind, interview_no, note_date, body)
    return _back_to_job(note["job_id"], f"note-{note_id}")


@app.post("/notes/{note_id}/delete")
async def post_note_delete(note_id: int):
    note = db.get_note(note_id)
    if not note:
        raise HTTPException(404, "Note not found")
    db.delete_note(note_id)
    return _back_to_job(note["job_id"])


@app.get("/settings", response_class=HTMLResponse)
async def page_settings(request: Request, saved: str = "", error: str = ""):
    kw = load_filter()
    ctx = base_context(request, "settings")
    ctx.update(
        kw=kw,
        companies_text=read_text(COMPANIES_FILE),
        companies=load_companies(),
        saved=saved,
        error=error,
    )
    return templates.TemplateResponse(request, "settings.html", ctx)


@app.post("/settings/keywords")
def save_keywords(include: str = Form(""), exclude: str = Form(""), search_description: str = Form(""),
                  locations: str = Form("")):
    save_filter(include.splitlines(), exclude.splitlines(), bool(search_description), locations.splitlines())
    return RedirectResponse("/settings?saved=keywords", status_code=303)


@app.post("/settings/companies")
def save_companies(companies_text: str = Form("")):
    try:
        write_yaml_text(COMPANIES_FILE, companies_text.replace("\r\n", "\n"))
    except yaml.YAMLError as e:
        msg = str(e).replace("\n", " ")[:300]
        return RedirectResponse(f"/settings?error={quote(msg)}", status_code=303)
    return RedirectResponse("/settings?saved=companies", status_code=303)


# ---------- API ----------
@app.post("/api/job/{job_id}/status")
async def api_set_status(job_id: int, request: Request):
    body = await request.json()
    status = body.get("status")
    if status not in db.STATUSES:
        raise HTTPException(400, "bad status")
    if not db.set_status(job_id, status):
        raise HTTPException(404, "Job not found")
    return {"ok": True, "counts": db.counts()}


@app.post("/api/scan")
async def api_scan():
    started = start_scan()
    return {"started": started, **_scan_status()}


def _scan_status() -> dict:
    last = db.last_scan()
    return {
        "running": scanner.state["running"],
        "progress": scanner.state["progress"],
        "new_found": scanner.state["new_found"],
        "last_finished": last["finished_at"] if last else None,
        "last_finished_text": fmt_datetime(last["finished_at"]) if last else "never",
        "errors": sum(1 for r in (last or {}).get("summary", []) if r.get("error")),
    }


@app.get("/api/scan-status")
async def api_scan_status():
    return JSONResponse(_scan_status())


# ---------- jobs added by hand ----------
import html as _html  # noqa: E402
import re as _re  # noqa: E402

import httpx  # noqa: E402

from .config import USER_AGENT  # noqa: E402

FORM_FIELDS = ("company", "website", "title", "external_id", "location", "posted_at",
               "apply_url", "description", "status", "applied_on", "progress", "note_kind", "note_body")


def safe_url(url: str) -> str:
    """Only http(s) links are allowed in hrefs; a bare domain gets https://."""
    url = (url or "").strip()
    if not url:
        return ""
    if not _re.match(r"^https?://", url, _re.I):
        if _re.match(r"^[a-z][a-z0-9+.-]*:", url, _re.I):  # javascript:, data:, …
            return ""
        url = "https://" + url
    return url


def html_to_text(value: str) -> str:
    text = _re.sub(r"</p>\s*<p>", "\n\n", value or "")
    text = _re.sub(r"<br\s*/?>", "\n", text)
    text = _re.sub(r"<[^>]+>", "", text)
    return _html.unescape(text).strip()


def _job_form(request: Request, values: dict, mode: str, job=None, error: str = "", dup_id: int | None = None):
    ctx = base_context(request, "applied" if values.get("status") == "applied" else "new")
    names = {c["name"] for c in load_companies()} | set(db.all_company_names())
    ctx.update(values=values, mode=mode, job=job, error=error, dup_id=dup_id,
               company_names=sorted(names, key=str.lower), today=datetime.now().strftime("%Y-%m-%d"))
    return templates.TemplateResponse(request, "job_form.html", ctx, status_code=400 if error else 200)


def _fields_from(values: dict) -> dict:
    return {
        "company": values["company"].strip(),
        "title": values["title"].strip(),
        "external_id": values.get("external_id", "").strip(),
        "location": values.get("location", "").strip(),
        "posted_at": values.get("posted_at", "")[:10],
        "apply_url": safe_url(values.get("apply_url", "")),
        "description_html": text_to_html(values.get("description", "")),
    }


async def _fetch_logo(company: str, website: str) -> None:
    if not website.strip():
        return
    try:
        async with httpx.AsyncClient(headers={"User-Agent": USER_AGENT}, timeout=15, follow_redirects=True) as c:
            await scanner.ensure_logo(c, {"name": company, "url": "", "website": website.strip()})
    except Exception:
        pass  # a missing logo just shows the company initials


@app.get("/jobs/add", response_class=HTMLResponse)
async def page_add_job(request: Request, status: str = "applied", company: str = ""):
    values = {"status": status if status in ("new", "applied") else "applied", "company": company,
              "progress": "applied", "note_kind": "note", "applied_on": datetime.now().strftime("%Y-%m-%d")}
    return _job_form(request, values, "add")


@app.post("/jobs/add", response_class=HTMLResponse)
async def post_add_job(request: Request):
    form = await request.form()
    values = {k: str(form.get(k, "")) for k in FORM_FIELDS}
    if not values["company"].strip() or not values["title"].strip():
        return _job_form(request, values, "add", error="Company and job title are required.")
    if values["apply_url"].strip() and not safe_url(values["apply_url"]):
        return _job_form(request, values, "add", error="The link must start with http:// or https://")
    status = values["status"] if values["status"] in ("new", "applied") else "applied"
    try:
        job_id = db.create_manual_job(_fields_from(values), status, values["progress"], values["applied_on"][:10])
    except db.DuplicateJob as e:
        return _job_form(request, values, "add", dup_id=e.job_id,
                         error="This company already has a job with that Job ID.")
    if values["note_body"].strip():
        db.add_note(job_id, values["note_kind"], "", values["applied_on"][:10], values["note_body"])
    await _fetch_logo(values["company"], values["website"])
    return RedirectResponse(f"/job/{job_id}", status_code=303)


@app.get("/job/{job_id}/edit", response_class=HTMLResponse)
async def page_edit_job(request: Request, job_id: int):
    job = db.get_job(job_id)
    if not job or not job["is_manual"]:
        raise HTTPException(404, "Only jobs you added yourself can be edited")
    values = {
        "company": job["company"], "title": job["title"],
        "external_id": "" if job["external_id"].startswith("manual-") else job["external_id"],
        "location": job["location"], "posted_at": job["posted_at"], "apply_url": job["apply_url"],
        "description": html_to_text(job["description_html"]), "status": job["status"],
        "applied_on": (job["status_changed_at"] or "")[:10], "website": "",
    }
    return _job_form(request, values, "edit", job=job)


@app.post("/job/{job_id}/edit", response_class=HTMLResponse)
async def post_edit_job(request: Request, job_id: int):
    job = db.get_job(job_id)
    if not job or not job["is_manual"]:
        raise HTTPException(404, "Only jobs you added yourself can be edited")
    form = await request.form()
    values = {k: str(form.get(k, "")) for k in FORM_FIELDS}
    values["status"] = job["status"]
    if not values["company"].strip() or not values["title"].strip():
        return _job_form(request, values, "edit", job=job, error="Company and job title are required.")
    if values["apply_url"].strip() and not safe_url(values["apply_url"]):
        return _job_form(request, values, "edit", job=job, error="The link must start with http:// or https://")
    try:
        db.update_manual_job(job_id, _fields_from(values), values["applied_on"][:10])
    except db.DuplicateJob as e:
        return _job_form(request, values, "edit", job=job, dup_id=e.job_id,
                         error="This company already has a job with that Job ID.")
    await _fetch_logo(values["company"], values["website"])
    return RedirectResponse(f"/job/{job_id}", status_code=303)


@app.post("/api/job/{job_id}/delete")
async def api_delete_job(job_id: int, request: Request):
    """Delete an expired (or self-added) job.

    Jobs you applied to need {"confirm_applied": true}: the page only sends that after you
    confirmed twice, and without it the server refuses (409).
    """
    body = await request.json() if (await request.body()) else {}
    job = db.get_job(job_id)
    try:
        db.delete_job(job_id, confirmed_applied=body.get("confirm_applied") is True)
    except db.NeedsConfirmation:
        return JSONResponse({"ok": False, "needs_confirmation": True}, status_code=409)
    except db.CannotDelete as e:
        return JSONResponse({"ok": False, "error": str(e)}, status_code=403)
    back = {"applied": "/applied", "not_interested": "/hidden"}.get(job["status"], "/")
    return {"ok": True, "redirect": back, "counts": db.counts()}


@app.post("/api/delete-expired")
async def api_delete_expired(request: Request):
    status = (await request.json()).get("status")
    try:
        n = db.delete_expired(status)
    except db.CannotDelete as e:
        return JSONResponse({"ok": False, "error": str(e)}, status_code=403)
    return {"ok": True, "deleted": n, "counts": db.counts()}


@app.post("/api/job/{job_id}/progress")
async def api_set_progress(job_id: int, request: Request):
    body = await request.json()
    progress = body.get("progress")
    if progress not in db.PROGRESS:
        raise HTTPException(400, "bad progress")
    job = db.get_job(job_id)
    if not job:
        raise HTTPException(404, "Job not found")
    if job["status"] != "applied":
        db.set_status(job_id, "applied")
    db.set_progress(job_id, progress)
    return {"ok": True, "label": db.PROGRESS[progress], "counts": db.counts()}
