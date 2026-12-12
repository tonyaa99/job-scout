"""Google Careers. Reads the job data embedded in the search results page.

Use the search page URL with your filters (location, experience level, …) as the
company 'url'. Results are paged 20 at a time with &page=N.
"""
from __future__ import annotations

import json
import re
from datetime import datetime, timezone
from urllib.parse import parse_qsl, urlencode, urlparse, urlunparse

from ..models import Job
from .util import slug

DATA_RE = re.compile(
    r"AF_initDataCallback\(\{key: 'ds:1', hash: '[^']*', data:(.*?), sideChannel: \{\}\}\);</script>", re.S
)


def _html_at(row, i) -> str:
    v = row[i] if len(row) > i else None
    return v[1] if isinstance(v, list) and len(v) > 1 and isinstance(v[1], str) else ""


def _epoch_date(v) -> str:
    if isinstance(v, list) and v and isinstance(v[0], (int, float)):
        return datetime.fromtimestamp(v[0], tz=timezone.utc).strftime("%Y-%m-%d")
    return ""


def parse_page(page_html: str, company: str) -> tuple[list[Job], int]:
    m = DATA_RE.search(page_html)
    if not m:
        raise RuntimeError("Google careers page format changed (job data not found)")
    data = json.loads(m.group(1))
    rows = data[0] or []
    total = data[2] if len(data) > 2 and isinstance(data[2], int) else len(rows)
    jobs = []
    for row in rows:
        job_id, title = str(row[0]), row[1] or ""
        locs = row[9] if len(row) > 9 and isinstance(row[9], list) else []
        location = "; ".join(l[0] for l in locs if isinstance(l, list) and l and l[0])
        about, resp, quals = _html_at(row, 10), _html_at(row, 3), _html_at(row, 4)
        desc = about
        if resp:
            desc += "<h3>Responsibilities</h3>" + resp
        desc += quals  # already contains its own headings
        jobs.append(
            Job(
                company=company,
                external_id=job_id,
                title=title,
                location=location,
                posted_at=_epoch_date(row[12] if len(row) > 12 else None),
                description_html=desc,
                apply_url=f"https://www.google.com/about/careers/applications/jobs/results/{job_id}-{slug(title)}",
            )
        )
    return jobs, total


def _with_page(url: str, page: int) -> str:
    u = urlparse(url)
    qs = [(k, v) for k, v in parse_qsl(u.query) if k != "page"] + [("page", str(page))]
    return urlunparse(u._replace(query=urlencode(qs)))


async def list_jobs(client, cfg) -> list[Job]:
    jobs: list[Job] = []
    for page in range(1, 26):
        r = await client.get(_with_page(cfg["url"], page))
        r.raise_for_status()
        batch, total = parse_page(r.text, cfg["name"])
        jobs += batch
        if not batch or len(jobs) >= total:
            break
    return jobs
