"""Workday career sites (<tenant>.wdN.myworkdayjobs.com/<site>).

Workday boards can hold thousands of postings, so we query its search API once per
English include-keyword instead of downloading everything.
"""
from __future__ import annotations

import asyncio
import re
from urllib.parse import parse_qs, urlparse

from ..models import Job
from .util import BotBlocked, is_bot_challenge, relative_to_date, to_date

URL_RE = re.compile(
    r"https?://([A-Za-z0-9-]+)\.(wd\d+)\.myworkdayjobs\.com/(?:[a-z]{2}-[A-Z]{2}/)?([A-Za-z0-9_-]+)"
)


# Workday rate-limits per IP (HTTP 429) and all tenants are scanned at once, so every
# Workday request goes through one shared pacer and backs off politely on 429/503.
# Some tenants sit behind a Cloudflare bot challenge (also HTTP 429, no Retry-After).
# That is a block, not a rate limit: we fail fast with BotBlocked and never retry or work around it.
API_HEADERS = {"Accept": "application/json"}
MIN_INTERVAL = 0.5   # seconds between request starts, across all Workday companies
MAX_TRIES = 5
MAX_WAIT = 45        # longest single back-off, seconds

_pace_lock = asyncio.Lock()
_next_slot = 0.0


async def _pace() -> None:
    global _next_slot
    async with _pace_lock:
        loop = asyncio.get_running_loop()
        now = loop.time()
        wait = _next_slot - now
        _next_slot = max(now, _next_slot) + MIN_INTERVAL
    if wait > 0:
        await asyncio.sleep(wait)


async def _request(client, method: str, url: str, **kw):
    """Paced request; retries on 429/503 honoring Retry-After. Returns the final response."""
    global _next_slot
    for attempt in range(MAX_TRIES):
        await _pace()
        r = await client.request(method, url, headers=API_HEADERS, **kw)
        if is_bot_challenge(r):
            raise BotBlocked("Blocked by Cloudflare bot check - open this site manually (ats: manual)")
        if r.status_code not in (429, 503) or attempt == MAX_TRIES - 1:
            return r
        try:
            delay = float(r.headers.get("retry-after", ""))
        except ValueError:
            delay = 2.0 * 2 ** attempt
        delay = min(max(delay, 1.0), MAX_WAIT)
        # Slow every Workday request down, not just this one.
        loop = asyncio.get_running_loop()
        _next_slot = max(_next_slot, loop.time() + delay)
        await asyncio.sleep(delay)
    return r


def _base(cfg) -> str:
    return f"https://{cfg['tenant']}.{cfg['wd']}.myworkdayjobs.com/wday/cxs/{cfg['tenant']}/{cfg['site']}"


def _public(cfg, path: str) -> str:
    return f"https://{cfg['tenant']}.{cfg['wd']}.myworkdayjobs.com/{cfg['site']}{path}"


def parse_list(data: dict, cfg) -> list[Job]:
    jobs = []
    for p in data.get("jobPostings", []):
        path = p.get("externalPath") or ""
        if not path:
            continue
        bullets = p.get("bulletFields") or []
        jobs.append(
            Job(
                company=cfg["name"],
                external_id=str(bullets[0] if bullets else path.rsplit("_", 1)[-1]),
                title=p.get("title") or "",
                # "2 Locations" is resolved from the job details instead.
                location="" if re.fullmatch(r"\d+ Locations?", p.get("locationsText") or "")
                else (p.get("locationsText") or ""),
                posted_at=relative_to_date(p.get("postedOn") or ""),
                apply_url=_public(cfg, path),
                detail_ref=path,
            )
        )
    return jobs


COUNTRY_FACETS = ("locationHierarchy1", "locationCountry", "Location_Country")


def _iter_facets(facets):
    for f in facets or []:
        yield f
        nested = [v for v in f.get("values") or [] if v.get("facetParameter")]
        yield from _iter_facets(nested)


def location_facets(facets, location_ok) -> dict:
    """Workday facet filter for the user's locations (country level if possible)."""
    matches: dict[str, list[str]] = {}
    for f in _iter_facets(facets):
        param = f.get("facetParameter") or ""
        if "location" not in param.lower():
            continue
        ids = [v["id"] for v in f.get("values") or []
               if v.get("id") and v.get("descriptor") and location_ok(v["descriptor"])]
        if ids:
            matches[param] = ids
    for param in COUNTRY_FACETS:
        if param in matches:
            return {param: matches[param]}
    return dict(list(matches.items())[:1])


NON_FACET_PARAMS = {"q", "searchText", "source", "src", "page"}


def url_facets(url: str) -> dict:
    """Filters chosen on the Workday site, e.g. ?locations=abc&locations=def -> facets."""
    qs = parse_qs(urlparse(url).query)
    return {k: v for k, v in qs.items() if k not in NON_FACET_PARAMS and not k.startswith("utm_")}


async def list_jobs(client, cfg) -> list[Job]:
    terms = cfg.get("search_terms") or [""]
    applied: dict = url_facets(cfg.get("url") or "")
    location_ok = cfg.get("_location_ok")
    if location_ok and not applied:
        r = await _request(
            client, "POST", f"{_base(cfg)}/jobs",
            json={"appliedFacets": {}, "limit": 1, "offset": 0, "searchText": ""},
        )
        r.raise_for_status()
        applied = location_facets(r.json().get("facets"), location_ok)
    found: dict[str, Job] = {}
    for term in terms:
        offset = 0
        while True:
            r = await _request(
                client, "POST", f"{_base(cfg)}/jobs",
                json={"appliedFacets": applied, "limit": 20, "offset": offset, "searchText": term},
            )
            r.raise_for_status()
            data = r.json()
            batch = parse_list(data, cfg)
            for j in batch:
                found.setdefault(j.external_id, j)
            offset += 20
            if not batch or offset >= int(data.get("total") or 0) or offset >= 400:
                break
    return list(found.values())


async def fill_details(client, cfg, job: Job) -> None:
    r = await _request(client, "GET", f"{_base(cfg)}{job.detail_ref}")
    r.raise_for_status()
    info = r.json().get("jobPostingInfo") or {}
    job.description_html = info.get("jobDescription") or ""
    job.posted_at = to_date(info.get("startDate")) or job.posted_at
    locs = [info.get("location")] + list(info.get("additionalLocations") or [])
    job.location = "; ".join(x for x in locs if x) or job.location
    job.apply_url = info.get("externalUrl") or job.apply_url
    # external_id is kept from the list call so rescans match the same row.
