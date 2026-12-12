"""Scans every company, filters student/intern postings and stores them."""
from __future__ import annotations

import asyncio
import logging
from urllib.parse import urlparse

import httpx

from . import db
from .adapters import ADAPTERS, detect, is_ats_domain
from .adapters.util import BotBlocked
from .config import LOGO_DIR, USER_AGENT, load_companies, slugify
from .filters import KeywordFilter, load_filter

log = logging.getLogger("scanner")

COMPANY_TIMEOUT = 300  # seconds per company (Workday requests are paced and may back off)
DETAIL_CONCURRENCY = 4

state = {"running": False, "started_at": None, "finished_at": None, "new_found": 0, "progress": ""}


async def resolve_config(client, company: dict) -> dict:
    """Work out which adapter to use (explicit 'ats', URL pattern, or by reading the page)."""
    cfg = dict(company)
    if cfg.get("ats"):
        if cfg["ats"] != "html":
            found = detect(cfg["url"]) or {}
            for k, v in found.items():
                cfg.setdefault(k, v)
        return cfg
    found = detect(cfg["url"])
    if not found:
        cache_key = f"detect:{cfg['url']}"
        found = db.get_meta(cache_key)
        if not found:
            r = await client.get(cfg["url"])
            r.raise_for_status()
            found = detect(r.text) or {"ats": "html"}
            # The Comeet token may be on the company page; keep it.
            db.set_meta(cache_key, found)
    cfg.update({k: v for k, v in found.items() if k not in cfg})
    return cfg


def _search_terms(kw: KeywordFilter) -> list[str]:
    """Workday search terms: the include words, with plurals dropped (its search is stemmed)."""
    terms = [str(w).strip().lower() for w in kw.include if str(w).strip()]
    # Hebrew terms never match English-language Workday boards; skip them to save requests.
    terms = [t for t in terms if t.isascii()]
    return [t for t in terms if not (t.endswith("s") and t[:-1] in terms)] or [""]


async def scan_company(client, company: dict, kw: KeywordFilter) -> dict:
    name = company["name"]
    result = {"company": name, "ats": company.get("ats", "?"), "total": 0, "matched": 0, "new": 0, "error": None}
    if company.get("ats") == "manual":
        result["note"] = "Check manually (site blocks automated access)"
        return result
    try:
        cfg = await resolve_config(client, company)
        result["ats"] = cfg["ats"]
        mod = ADAPTERS.get(cfg["ats"])
        if mod is None:
            raise RuntimeError(f"Unknown ats '{cfg['ats']}'")
        if cfg["ats"] in ("workday", "smartrecruiters"):
            cfg.setdefault("search_terms", _search_terms(kw))
            if kw.locations:
                cfg["_location_ok"] = kw.location_ok

        async def run():
            jobs = await mod.list_jobs(client, cfg)
            result["total"] = len(jobs)
            use_keywords = cfg.get("keyword_filter", True) is not False
            matched = [
                j for j in jobs
                if (not use_keywords or kw.matches(f"{j.title} {j.tags}".strip(), j.description_html))
                and kw.location_ok(j.location)
            ]
            # Fetch full descriptions only for jobs we don't already have one for.
            have = db.existing_descriptions(name)
            fill = getattr(mod, "fill_details", None)
            if fill:
                sem = asyncio.Semaphore(DETAIL_CONCURRENCY)

                async def detail(j):
                    if j.description_html or have.get(j.external_id):
                        return
                    async with sem:
                        try:
                            await fill(client, cfg, j)
                        except Exception as e:  # keep the job even without a description
                            log.warning("details failed for %s %s: %s", name, j.external_id, e)

                await asyncio.gather(*(detail(j) for j in matched))
                # Details may reveal the real location (e.g. Workday "2 Locations").
                matched = [j for j in matched if kw.location_ok(j.location)]
            return matched

        matched = await asyncio.wait_for(run(), COMPANY_TIMEOUT)
        result["matched"] = len(matched)
        result["new"] = db.upsert_jobs(name, matched)
        await ensure_logo(client, cfg)
    except asyncio.TimeoutError:
        result["error"] = f"Timed out after {COMPANY_TIMEOUT}s"
    except BotBlocked as e:
        result["error"] = str(e)
    except httpx.HTTPStatusError as e:
        result["error"] = f"HTTP {e.response.status_code} from {e.request.url}"
    except Exception as e:
        result["error"] = f"{type(e).__name__}: {e}"
    if result["error"]:
        log.warning("%s: %s", name, result["error"])
        db.set_meta(f"detect:{company['url']}", None)  # re-detect the job system next time
    return result


async def ensure_logo(client, cfg: dict) -> None:
    path = LOGO_DIR / f"{slugify(cfg['name'])}.png"
    if path.exists():
        return
    url = cfg.get("logo") or cfg.get("_logo_url")
    if not url:
        domain = cfg.get("website")
        if not domain and not is_ats_domain(cfg["url"]):
            domain = urlparse(cfg["url"]).hostname
        if domain:
            domain = urlparse(domain if "//" in domain else f"//{domain}").hostname
            url = f"https://www.google.com/s2/favicons?domain={domain}&sz=128"
    if not url:
        return
    try:
        r = await client.get(url)
        if r.status_code == 200 and r.headers.get("content-type", "").startswith("image"):
            LOGO_DIR.mkdir(parents=True, exist_ok=True)
            path.write_bytes(r.content)
    except Exception as e:
        log.info("logo fetch failed for %s: %s", cfg["name"], e)


async def scan_all() -> list[dict]:
    state.update(running=True, started_at=db.now_iso(), new_found=0, progress="Starting…")
    summary: list[dict] = []
    try:
        companies = load_companies()
        kw = load_filter()
        state["progress"] = f"Scanning {len(companies)} companies…"
        limits = httpx.Limits(max_connections=20)
        async with httpx.AsyncClient(
            headers={"User-Agent": USER_AGENT, "Accept-Language": "en-US,en;q=0.9,he;q=0.8"},
            timeout=30, follow_redirects=True, limits=limits,
        ) as client:
            summary = list(await asyncio.gather(*(scan_company(client, c, kw) for c in companies)))
        state["new_found"] = sum(r["new"] for r in summary)
    finally:
        finished = db.now_iso()
        db.record_scan(state["started_at"], finished, summary)
        state.update(running=False, finished_at=finished, progress="")
    return summary
