"""Lever job boards (jobs.lever.co / jobs.eu.lever.co)."""
from __future__ import annotations

from ..models import Job
from .util import to_date


def parse(data: list, company: str) -> list[Job]:
    jobs = []
    for p in data:
        parts = [p.get("description") or ""]
        for lst in p.get("lists") or []:
            parts.append(f"<h3>{lst.get('text', '')}</h3><ul>{lst.get('content', '')}</ul>")
        parts.append(p.get("additional") or "")
        cats = p.get("categories") or {}
        location = cats.get("location") or ", ".join(cats.get("allLocations") or [])
        jobs.append(
            Job(
                company=company,
                external_id=str(p.get("id")),
                title=p.get("text") or "",
                location=location or "",
                posted_at=to_date(p.get("createdAt")),
                description_html="".join(parts),
                apply_url=p.get("hostedUrl") or p.get("applyUrl") or "",
            )
        )
    return jobs


async def list_jobs(client, cfg) -> list[Job]:
    host = "api.eu.lever.co" if cfg.get("eu") else "api.lever.co"
    r = await client.get(f"https://{host}/v0/postings/{cfg['site']}", params={"mode": "json"})
    r.raise_for_status()
    return parse(r.json(), cfg["name"])
