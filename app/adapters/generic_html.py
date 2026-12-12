"""Fallback for custom careers sites.

Two strategies, tried in order:
1. CSS selectors configured per company in companies.yaml, e.g.
     selectors:
       item: ".job-card"          # one element per posting (required)
       title: "h3"                # inside item (default: the link text)
       link: "a"                  # inside item (default: first <a>)
       location: ".location"      # optional
       date: ".date"              # optional
       description: ".job-body"   # on the job's own page (optional)
2. Schema.org JobPosting JSON-LD found on the page (many sites include it).
"""
from __future__ import annotations

import hashlib
import json
from urllib.parse import urljoin

from bs4 import BeautifulSoup

from ..models import Job
from .util import to_date


def _jsonld_postings(soup) -> list[dict]:
    out = []
    for tag in soup.find_all("script", type="application/ld+json"):
        try:
            data = json.loads(tag.string or "")
        except (json.JSONDecodeError, TypeError):
            continue
        stack = data if isinstance(data, list) else [data]
        while stack:
            d = stack.pop()
            if isinstance(d, dict):
                if d.get("@type") == "JobPosting":
                    out.append(d)
                stack.extend(v for k, v in d.items() if isinstance(v, (list, dict)) and k == "@graph")
            elif isinstance(d, list):
                stack.extend(d)
    return out


def _jsonld_location(d: dict) -> str:
    loc = d.get("jobLocation")
    if isinstance(loc, list):
        loc = loc[0] if loc else {}
    addr = (loc or {}).get("address") or {}
    if isinstance(addr, str):
        return addr
    return ", ".join(x for x in (addr.get("addressLocality"), addr.get("addressCountry")) if isinstance(x, str) and x)


def _id_for(url: str) -> str:
    return hashlib.md5(url.encode("utf-8")).hexdigest()[:12]


def parse_html(html: str, page_url: str, cfg) -> list[Job]:
    soup = BeautifulSoup(html, "html.parser")
    sel = cfg.get("selectors") or {}
    jobs: list[Job] = []
    if sel.get("item"):
        for item in soup.select(sel["item"]):
            link_el = item.select_one(sel["link"]) if sel.get("link") else (item if item.name == "a" else item.find("a"))
            href = link_el.get("href") if link_el else None
            title_el = item.select_one(sel["title"]) if sel.get("title") else link_el
            title = (title_el.get_text(" ", strip=True) if title_el else "").strip()
            if not title:
                continue
            url = urljoin(page_url, href) if href else page_url
            loc_el = item.select_one(sel["location"]) if sel.get("location") else None
            date_el = item.select_one(sel["date"]) if sel.get("date") else None
            jobs.append(
                Job(
                    company=cfg["name"],
                    external_id=_id_for(url if href else title),
                    title=title,
                    location=loc_el.get_text(" ", strip=True) if loc_el else "",
                    posted_at=to_date(date_el.get_text(strip=True)) if date_el else "",
                    apply_url=url,
                    detail_ref=url if href else "",
                )
            )
        return jobs
    for d in _jsonld_postings(soup):
        url = d.get("url") or page_url
        ident = d.get("identifier")
        if isinstance(ident, dict):
            ident = ident.get("value")
        jobs.append(
            Job(
                company=cfg["name"],
                external_id=str(ident or _id_for(url + (d.get("title") or ""))),
                title=d.get("title") or "",
                location=_jsonld_location(d),
                posted_at=to_date(d.get("datePosted")),
                description_html=d.get("description") or "",
                apply_url=url,
            )
        )
    return jobs


async def list_jobs(client, cfg) -> list[Job]:
    r = await client.get(cfg["url"])
    r.raise_for_status()
    jobs = parse_html(r.text, str(r.url), cfg)
    if not jobs and not (cfg.get("selectors") or {}).get("item"):
        raise RuntimeError(
            "No supported job system detected on this page. "
            "Add 'selectors' for this company in companies.yaml."
        )
    return jobs


async def fill_details(client, cfg, job: Job) -> None:
    if not job.detail_ref:
        return
    r = await client.get(job.detail_ref)
    r.raise_for_status()
    soup = BeautifulSoup(r.text, "html.parser")
    for d in _jsonld_postings(soup):
        if d.get("description"):
            job.description_html = d["description"]
            job.posted_at = job.posted_at or to_date(d.get("datePosted"))
            return
    sel = (cfg.get("selectors") or {}).get("description")
    el = soup.select_one(sel) if sel else (soup.find("main") or soup.find("article"))
    if el:
        job.description_html = str(el)
