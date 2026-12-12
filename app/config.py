"""Paths and loading of the user-editable YAML files."""
from __future__ import annotations

import hashlib
import re
from pathlib import Path

import yaml

ROOT = Path(__file__).resolve().parent.parent
DATA_DIR = ROOT / "data"
DB_PATH = DATA_DIR / "jobs.db"
COMPANIES_FILE = ROOT / "companies.yaml"
KEYWORDS_FILE = ROOT / "keywords.yaml"
STATIC_DIR = ROOT / "app" / "static"
LOGO_DIR = STATIC_DIR / "logos"
TEMPLATE_DIR = ROOT / "app" / "templates"

# Auto-scan when the site is opened and the last scan is older than this.
SCAN_INTERVAL_MINUTES = 60
# A new "visit" starts after this many minutes without page views (for NEW badges).
VISIT_GAP_MINUTES = 30

USER_AGENT = (
    "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
    "(KHTML, like Gecko) Chrome/124.0 Safari/537.36"
)


def slugify(name: str) -> str:
    slug = re.sub(r"[^a-z0-9]+", "-", name.lower()).strip("-")
    if not slug:  # e.g. a Hebrew-only name
        slug = "c-" + hashlib.md5(name.encode("utf-8")).hexdigest()[:10]
    return slug


def load_companies() -> list[dict]:
    if not COMPANIES_FILE.exists():
        return []
    data = yaml.safe_load(COMPANIES_FILE.read_text(encoding="utf-8")) or {}
    out = []
    for c in data.get("companies") or []:
        if not isinstance(c, dict) or not c.get("name") or not c.get("url"):
            continue
        if c.get("enabled", True) is False:
            continue
        c["name"] = str(c["name"]).strip()
        c["url"] = str(c["url"]).strip()
        out.append(c)
    return out


def read_text(path: Path) -> str:
    return path.read_text(encoding="utf-8") if path.exists() else ""


def write_yaml_text(path: Path, text: str) -> None:
    yaml.safe_load(text)  # raises yaml.YAMLError if invalid
    path.write_text(text, encoding="utf-8")
