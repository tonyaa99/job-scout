"""Elbit Systems (elbitsystemscareer.com). The site publishes all jobs as one JSON file.

The 'expertise' parameter of the careers URL selects a category
(e.g. https://elbitsystemscareer.com/jobs/?expertise=6 -> Students).
"""
from __future__ import annotations

import html
from urllib.parse import parse_qs, urlparse

from ..models import Job
from .util import to_date

FEED = "https://elbitsystemscareer.com/cron/jobs.json"
JOB_URL = "https://elbitsystemscareer.com/job/?jid={id}"


def categories_from_url(url: str) -> set[int]:
    vals = parse_qs(urlparse(url).query).get("expertise") or []
    out = set()
    for v in vals:
        for part in v.split(","):
            if part.strip().isdigit():
                out.add(int(part))
    return out


def parse(data: list, cfg) -> list[Job]:
    wanted = categories_from_url(cfg["url"])
    jobs = []
    for j in data:
        if j.get("status") not in (None, 1):
            continue
        cats = set(j.get("categoryIds") or []) | ({j["categoryId"]} if j.get("categoryId") else set())
        if wanted and not (cats & wanted):
            continue
        desc = html.unescape(j.get("description") or "")
        for label, key in (("דרישות / Requirements", "requirements"), ("Skills", "skills")):
            if j.get(key):
                desc += f"<h3>{label}</h3>" + html.unescape(j[key])
        area = j.get("area") or ""
        location = j.get("locationAddress") or (f"{area}, Israel" if area else "Israel")
        jobs.append(
            Job(
                company=cfg["name"],
                external_id=str(j.get("jobCode") or j.get("jobId")),
                title=(j.get("jobTitle") or "").strip(),
                location=location,
                posted_at=to_date(j.get("updateDate") or j.get("openDate")),
                description_html=desc,
                apply_url=JOB_URL.format(id=j.get("jobId")),
                tags=j.get("employerName") or "",
            )
        )
    return jobs


async def list_jobs(client, cfg) -> list[Job]:
    r = await client.get(FEED)
    r.raise_for_status()
    return parse(r.json(), cfg)
