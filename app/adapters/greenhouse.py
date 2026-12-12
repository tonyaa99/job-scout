"""Greenhouse job boards (boards.greenhouse.io / job-boards.greenhouse.io)."""
from __future__ import annotations

import html

from ..models import Job
from .util import to_date

API = "https://boards-api.greenhouse.io/v1/boards/{board}/jobs?content=true"


def parse(data: dict, company: str) -> list[Job]:
    jobs = []
    for j in data.get("jobs", []):
        jobs.append(
            Job(
                company=company,
                external_id=str(j.get("id")),
                title=j.get("title") or "",
                location=(j.get("location") or {}).get("name") or "",
                posted_at=to_date(j.get("first_published") or j.get("updated_at")),
                description_html=html.unescape(j.get("content") or ""),
                apply_url=j.get("absolute_url") or "",
            )
        )
    return jobs


async def list_jobs(client, cfg) -> list[Job]:
    r = await client.get(API.format(board=cfg["board"]))
    r.raise_for_status()
    return parse(r.json(), cfg["name"])
