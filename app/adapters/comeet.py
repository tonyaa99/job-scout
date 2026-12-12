"""Comeet (comeet.com/jobs/<slug>/<uid>, or a company site embedding Comeet)."""
from __future__ import annotations

import json
import re

from ..models import Job
from .util import to_date

API = "https://www.comeet.co/careers-api/2.0/company/{uid}/positions"

TOKEN_PATTERNS = [
    r'"token"\s*:\s*"([0-9A-Fa-f]{16,})"',
    r"careers-api/2\.0/company/[^/]+/positions[^\"']*?token=([0-9A-Fa-f]{16,})",
    r"comeet_token\s*[:=]\s*[\"']([0-9A-Fa-f]{16,})",
]
UID_PATTERNS = [
    r'"company_uid"\s*:\s*"([0-9A-Za-z]+\.[0-9A-Za-z]+)"',
    r'"company-uid"\s*:\s*"([0-9A-Za-z]+\.[0-9A-Za-z]+)"',
    r"careers-api/2\.0/company/([0-9A-Za-z]+\.[0-9A-Za-z]+)/",
    r"comeet\.com?/jobs/[^/\"']+/([0-9A-Za-z]{2}\.[0-9A-Za-z]{3})",
]


def find_credentials(text: str) -> tuple[str | None, str | None]:
    def first(patterns):
        for p in patterns:
            m = re.search(p, text)
            if m:
                return m.group(1)
        return None

    return first(UID_PATTERNS), first(TOKEN_PATTERNS)


def find_logo(text: str) -> str | None:
    m = re.search(r'(https://www\.comeet\.co/pub/[^"\\]+/logo\?size=medium)', text)
    return m.group(1) if m else None


def parse(data: list, company: str) -> list[Job]:
    jobs = []
    for p in data:
        if p.get("is_internal"):
            continue
        loc = p.get("location") or {}
        location = loc.get("name") or ", ".join(x for x in (loc.get("city"), loc.get("country")) if x)
        if loc.get("country") == "IL" and "israel" not in location.lower():
            location = f"{location}, Israel" if location else "Israel"
        details = sorted(p.get("details") or [], key=lambda d: d.get("order") or 0)
        desc = "".join(
            f"<h3>{d.get('name', '')}</h3>{d['value']}" for d in details if d.get("value")
        )
        jobs.append(
            Job(
                company=company,
                external_id=str(p.get("uid")),
                title=p.get("name") or "",
                location=location,
                posted_at=to_date(p.get("time_updated")),
                description_html=desc,
                apply_url=p.get("url_active_page") or p.get("url_comeet_hosted_page") or "",
                tags=" ".join(x for x in (p.get("experience_level"), p.get("employment_type")) if x),
            )
        )
    return jobs


async def _resolve(client, cfg) -> tuple[str, str]:
    uid, token = cfg.get("uid"), cfg.get("token")
    if uid and token:
        return uid, token
    r = await client.get(cfg["url"])
    r.raise_for_status()
    found_uid, found_token = find_credentials(r.text)
    uid = uid or found_uid
    token = token or found_token
    if (not token) and uid:
        # The company site only links to the Comeet page; the token lives there.
        slug_m = re.search(r"comeet\.com?/jobs/([^/\"']+)/" + re.escape(uid), r.text)
        slug = slug_m.group(1) if slug_m else "x"
        r2 = await client.get(f"https://www.comeet.com/jobs/{slug}/{uid}")
        _, token = find_credentials(r2.text)
        cfg.setdefault("_logo_url", find_logo(r2.text))
    else:
        cfg.setdefault("_logo_url", find_logo(r.text))
    if not (uid and token):
        raise RuntimeError("Could not find Comeet company UID/token on the careers page")
    cfg["uid"], cfg["token"] = uid, token
    return uid, token


async def list_jobs(client, cfg) -> list[Job]:
    uid, token = await _resolve(client, cfg)
    r = await client.get(API.format(uid=uid), params={"token": token, "details": "true"})
    r.raise_for_status()
    data = r.json()
    if not isinstance(data, list):
        raise RuntimeError(f"Unexpected Comeet response: {json.dumps(data)[:200]}")
    return parse(data, cfg["name"])
