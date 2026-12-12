"""Keyword filter that decides whether a posting is a student/intern position."""
from __future__ import annotations

import re
from dataclasses import dataclass, field

import yaml

from .config import KEYWORDS_FILE

DEFAULT_INCLUDE = [
    "student", "students", "intern", "interns", "internship", "internships",
    "junior", "graduate", "graduates", "new grad", "entry level", "entry-level",
    "סטודנט", "מתמחה", "התמחות", "משרת סטודנט",
]
DEFAULT_EXCLUDE = ["senior", "principal", "director", "team lead"]
# Empty = any location. Otherwise a job's location must contain one of these.
DEFAULT_LOCATIONS: list[str] = []


def _compile(words: list[str]) -> re.Pattern | None:
    parts = []
    for w in words:
        w = str(w).strip()
        if not w:
            continue
        # Spaces and hyphens are interchangeable: "Petah Tikva" matches "Petah-Tikva".
        esc = r"[\s\-]+".join(re.escape(part) for part in re.split(r"[\s\-]+", w))
        if re.search(r"[A-Za-z]", w):
            # Whole-word match for Latin text, so "intern" does not match "internal".
            parts.append(rf"(?<![A-Za-z]){esc}(?![A-Za-z])")
        else:
            # Hebrew: substring match (prefixes like ה/ל and suffixes like ית/ים attach to words).
            parts.append(esc)
    return re.compile("|".join(parts), re.IGNORECASE) if parts else None


@dataclass
class KeywordFilter:
    include: list[str] = field(default_factory=lambda: list(DEFAULT_INCLUDE))
    exclude: list[str] = field(default_factory=lambda: list(DEFAULT_EXCLUDE))
    search_description: bool = False
    locations: list[str] = field(default_factory=lambda: list(DEFAULT_LOCATIONS))

    def __post_init__(self):
        self._inc = _compile(self.include)
        self._exc = _compile(self.exclude)
        self._loc = _compile(self.locations)

    def location_ok(self, location: str) -> bool:
        location = (location or "").strip()
        if self._loc is None or not location:
            return True  # no filter, or location unknown: keep it
        if re.fullmatch(r"\d+\s+locations?", location, re.IGNORECASE):
            return True  # Workday "3 Locations": can't tell, keep it
        return bool(self._loc.search(location))

    def matches(self, title: str, description: str = "") -> bool:
        title = title or ""
        if self._exc and self._exc.search(title):
            return False
        if self._inc is None:
            return True  # empty include list = keep everything
        if self._inc.search(title):
            return True
        if self.search_description and description:
            text = re.sub(r"<[^>]+>", " ", description)
            return bool(self._inc.search(text))
        return False


def load_filter() -> KeywordFilter:
    if not KEYWORDS_FILE.exists():
        return KeywordFilter()
    data = yaml.safe_load(KEYWORDS_FILE.read_text(encoding="utf-8")) or {}
    return KeywordFilter(
        include=list(data.get("include") or []),
        exclude=list(data.get("exclude") or []),
        search_description=bool(data.get("search_description", False)),
        locations=list(data.get("locations") or []),
    )


def _clean(lines: list[str]) -> list[str]:
    return [w for w in (s.strip() for s in lines) if w]


def save_filter(include: list[str], exclude: list[str], search_description: bool,
                locations: list[str]) -> None:
    data = {
        "include": _clean(include),
        "exclude": _clean(exclude),
        "search_description": search_description,
        "locations": _clean(locations),
    }
    header = (
        "# Postings whose TITLE matches any 'include' word are kept,\n"
        "# unless the title also matches an 'exclude' word.\n"
        "# English words match whole words; Hebrew words match anywhere in the text.\n"
        "# search_description: also look for include-words in the job description.\n"
        "# locations: if not empty, a job's location must contain one of these\n"
        "#            (jobs with no location listed are always kept).\n"
    )
    KEYWORDS_FILE.write_text(
        header + yaml.safe_dump(data, allow_unicode=True, sort_keys=False), encoding="utf-8"
    )
