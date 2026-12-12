"""Apple (jobs.apple.com). Reads the JSON embedded in the search and job pages.

Use the search page URL with your filters as the company 'url', e.g.
https://jobs.apple.com/en-il/search?search=student&location=israel-ISR
"""
from __future__ import annotations

import json
import re
from urllib.parse import parse_qsl, urlencode, urlparse, urlunparse

from ..models import Job
from .util import text_to_html, to_date

HYDRATION_RE = re.compile(r"window\.__staticRouterHydrationData\s*=\s*JSON\.parse\((\".*?\")\);", re.S)


def hydration(page_html: str) -> dict:
    m = HYDRATION_RE.search(page_html)
    if not m:
        raise RuntimeError("Apple jobs page format changed (data not found)")
    return json.loads(json.loads(m.group(1))).get("loaderData") or {}


def _locale_prefix(url: str) -> str:
    m = re.search(r"jobs\.apple\.com/([a-z]{2}-[a-z]{2})/", url)
    return m.group(1) if m else "en-us"


def parse_search(data: dict, cfg) -> tuple[list[Job], int]:
    s = data.get("search") or {}
    locale = _locale_prefix(cfg["url"])
    jobs = []
    for j in s.get("searchResults") or []:
        locs = j.get("locations") or []
        location = "; ".join(
            ", ".join(x for x in (l.get("name"), l.get("countryName")) if x) for l in locs
        )
        job_id = j.get("id") or j.get("reqId")
        url = f"https://jobs.apple.com/{locale}/details/{job_id}/{j.get('transformedPostingTitle') or 'job'}"
        jobs.append(
            Job(
                company=cfg["name"],
                external_id=str(job_id),
                title=j.get("postingTitle") or "",
                location=location,
                posted_at=to_date(j.get("postDateInGMT") or j.get("postingDate")),
                apply_url=url,
                detail_ref=url,
            )
        )
    return jobs, int(s.get("totalRecords") or 0)


def _with_page(url: str, page: int) -> str:
    u = urlparse(url)
    qs = [(k, v) for k, v in parse_qsl(u.query) if k != "page"] + [("page", str(page))]
    return urlunparse(u._replace(query=urlencode(qs)))


async def list_jobs(client, cfg) -> list[Job]:
    jobs: list[Job] = []
    for page in range(1, 21):
        r = await client.get(_with_page(cfg["url"], page))
        r.raise_for_status()
        batch, total = parse_search(hydration(r.text), cfg)
        jobs += batch
        if not batch or len(jobs) >= total:
            break
    return jobs


async def fill_details(client, cfg, job: Job) -> None:
    r = await client.get(job.detail_ref)
    r.raise_for_status()
    d = (hydration(r.text).get("jobDetails") or {}).get("jobsData") or {}
    parts = [text_to_html(d.get("jobSummary") or "")]
    for label, key in (("Description", "description"),
                       ("Minimum qualifications", "minimumQualifications"),
                       ("Preferred qualifications", "preferredQualifications")):
        if d.get(key):
            parts.append(f"<h3>{label}</h3>" + text_to_html(d[key]))
    job.description_html = "".join(parts)
