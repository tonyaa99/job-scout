from __future__ import annotations

from dataclasses import dataclass


@dataclass
class Job:
    company: str
    external_id: str
    title: str
    location: str = ""
    posted_at: str = ""  # YYYY-MM-DD (published or last updated)
    description_html: str = ""
    apply_url: str = ""
    detail_ref: str = ""  # adapter-specific pointer used to fetch the full description
    tags: str = ""  # extra text checked by the keyword filter (e.g. Comeet's experience level)
