"""Amazon (amazon.jobs). Uses the public search.json feed, filtered to one country."""
from __future__ import annotations

import re
from urllib.parse import parse_qs, urlparse

from ..models import Job
from .util import text_to_html, to_date

API = "https://www.amazon.jobs/en/search.json"
ISO2_TO_ISO3 = {"IL": "ISR", "US": "USA", "GB": "GBR", "DE": "DEU", "IN": "IND"}


def country_from_url(url: str) -> str:
    qs = parse_qs(urlparse(url).query)
    for key in ("country[]", "country", "normalized_country_code[]"):
        if qs.get(key):
            c = qs[key][0].upper()
            return ISO2_TO_ISO3.get(c, c)
    return "ISR"


def parse(data: dict, company: str) -> list[Job]:
    jobs = []
    for j in data.get("jobs", []):
        desc = text_to_html(j.get("description") or "")
        for label, key in (("Basic qualifications", "basic_qualifications"),
                           ("Preferred qualifications", "preferred_qualifications")):
            if j.get(key):
                desc += f"<h3>{label}</h3>" + text_to_html(j[key])
        jobs.append(
            Job(
                company=company,
                external_id=str(j.get("id_icims") or j.get("id")),
                title=re.sub(r"\s+", " ", j.get("title") or "").strip(),
                location=j.get("normalized_location") or j.get("location") or "",
                posted_at=to_date(j.get("posted_date")),
                description_html=desc,
                apply_url="https://www.amazon.jobs" + (j.get("job_path") or ""),
                tags=j.get("job_schedule_type") or "",
            )
        )
    return jobs


async def list_jobs(client, cfg) -> list[Job]:
    country = cfg.get("country") or country_from_url(cfg["url"])
    jobs: list[Job] = []
    offset = 0
    while True:
        r = await client.get(API, params={"normalized_country_code[]": country,
                                          "result_limit": 100, "offset": offset, "sort": "recent"})
        r.raise_for_status()
        data = r.json()
        batch = parse(data, cfg["name"])
        jobs += batch
        offset += 100
        if not batch or offset >= int(data.get("hits") or 0) or offset >= 2000:
            return jobs
