"""Adapter registry and automatic detection of the job system behind a careers URL."""
from __future__ import annotations

import re

from . import amazon, apple, comeet, elbit, generic_html, google, greenhouse, lever, smartrecruiters, workday

ADAPTERS = {
    "comeet": comeet,
    "greenhouse": greenhouse,
    "lever": lever,
    "smartrecruiters": smartrecruiters,
    "workday": workday,
    "html": generic_html,
    "google": google,
    "amazon": amazon,
    "apple": apple,
    "elbit": elbit,
}

SITE_PATTERNS = [
    (r"google\.com/about/careers", "google"),
    (r"amazon\.jobs", "amazon"),
    (r"jobs\.apple\.com", "apple"),
    (r"elbitsystemscareer\.com", "elbit"),
]

ATS_DOMAINS = ("greenhouse.io", "lever.co", "myworkdayjobs.com", "smartrecruiters.com", "comeet.co", "comeet.com")


def detect(text: str) -> dict | None:
    """Find a known job system in a URL or in a page's HTML. Returns adapter config or None."""
    if text.startswith("http"):
        for pattern, ats in SITE_PATTERNS:
            if re.search(pattern, text.split("?")[0]):
                return {"ats": ats}
    m = re.search(r"greenhouse\.io/embed/job_board(?:/js)?\?for=([A-Za-z0-9_-]+)", text)
    if not m:
        m = re.search(r"boards-api\.greenhouse\.io/v1/boards/([A-Za-z0-9_-]+)", text)
    if not m:
        m = re.search(r"(?:job-boards|boards)(?:\.eu)?\.greenhouse\.io/(?!embed)([A-Za-z0-9_-]+)", text)
    if m:
        return {"ats": "greenhouse", "board": m.group(1)}

    m = re.search(r"jobs\.(eu\.)?lever\.co/([A-Za-z0-9_.-]+)", text)
    if m:
        return {"ats": "lever", "site": m.group(2), "eu": bool(m.group(1))}

    m = workday.URL_RE.search(text)
    if m:
        return {"ats": "workday", "tenant": m.group(1), "wd": m.group(2), "site": m.group(3)}

    m = re.search(r"(?:jobs|careers)\.smartrecruiters\.com/(?!oneclick)([A-Za-z0-9_-]+)", text)
    if m:
        return {"ats": "smartrecruiters", "company_id": m.group(1)}

    if re.search(r"comeet\.com?/", text):
        uid, token = comeet.find_credentials(text)
        if uid:
            out = {"ats": "comeet", "uid": uid}
            if token:
                out["token"] = token
            return out
    return None


def is_ats_domain(url: str) -> bool:
    return any(d in url for d in ATS_DOMAINS)
