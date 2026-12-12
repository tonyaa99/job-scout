"""SmartRecruiters (jobs.smartrecruiters.com/<company>)."""
from __future__ import annotations

from ..models import Job
from .util import join_nonempty, to_date

API = "https://api.smartrecruiters.com/v1/companies/{cid}/postings"


def parse_list(data: dict, cfg) -> list[Job]:
    jobs = []
    for p in data.get("content", []):
        loc = p.get("location") or {}
        jobs.append(
            Job(
                company=cfg["name"],
                external_id=str(p.get("id")),  # refNumber is shared by multi-location postings
                title=p.get("name") or "",
                location=join_nonempty(*(loc.get("fullLocation") or "").split(","))
                or join_nonempty(loc.get("city"), (loc.get("country") or "").upper()),
                posted_at=to_date(p.get("releasedDate")),
                apply_url=f"https://jobs.smartrecruiters.com/{cfg['company_id']}/{p.get('id')}",
                detail_ref=p.get("ref") or "",
            )
        )
    return jobs


async def list_jobs(client, cfg) -> list[Job]:
    """Query once per keyword (big companies have thousands of postings)."""
    found: dict[str, Job] = {}
    for term in cfg.get("search_terms") or [""]:
        offset = 0
        while True:
            params = {"limit": 100, "offset": offset}
            if term:
                params["q"] = term
            r = await client.get(API.format(cid=cfg["company_id"]), params=params)
            r.raise_for_status()
            data = r.json()
            batch = parse_list(data, cfg)
            for j in batch:
                found.setdefault(j.external_id, j)
            offset += 100
            if not batch or offset >= int(data.get("totalFound") or 0) or offset >= 1000:
                break
    return list(found.values())


async def fill_details(client, cfg, job: Job) -> None:
    if not job.detail_ref:
        return
    r = await client.get(job.detail_ref)
    r.raise_for_status()
    d = r.json()
    sections = (d.get("jobAd") or {}).get("sections") or {}
    parts = []
    for key in ("companyDescription", "jobDescription", "qualifications", "additionalInformation"):
        s = sections.get(key) or {}
        if s.get("text"):
            parts.append(f"<h3>{s.get('title', '')}</h3>{s['text']}")
    job.description_html = "".join(parts)
    job.apply_url = d.get("applyUrl") or job.apply_url
