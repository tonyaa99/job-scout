from __future__ import annotations

import re
import html as _html
from datetime import datetime, timedelta, timezone


class BotBlocked(Exception):
    """The site answered with a bot-protection challenge. Retrying cannot help."""


def is_bot_challenge(resp) -> bool:
    """True for a Cloudflare managed challenge (cf-mitigated header or its 'Security Check' page)."""
    if resp.headers.get("cf-mitigated", "").lower() == "challenge":
        return True
    return resp.status_code in (403, 429, 503) and "_cf_chl_opt" in resp.text[:20000]


def to_date(value) -> str:
    """Normalize many date formats (ISO strings, epoch ms/s) to YYYY-MM-DD, or ''."""
    if value in (None, ""):
        return ""
    if isinstance(value, (int, float)):
        ts = value / 1000 if value > 1e11 else value
        return datetime.fromtimestamp(ts, tz=timezone.utc).strftime("%Y-%m-%d")
    s = re.sub(r"\s+", " ", str(value)).strip().replace("Sept ", "Sep ")
    m = re.match(r"(\d{4})-(\d{2})-(\d{2})", s)
    if m:
        return f"{m.group(1)}-{m.group(2)}-{m.group(3)}"
    for fmt in ("%d/%m/%Y", "%d.%m.%Y", "%B %d, %Y", "%b %d, %Y", "%d %B %Y", "%d %b %Y"):
        try:
            return datetime.strptime(s, fmt).strftime("%Y-%m-%d")
        except ValueError:
            pass
    return ""


def relative_to_date(text: str) -> str:
    """'Posted Today' / 'Posted Yesterday' / 'Posted 3 Days Ago' / '30+ Days Ago' -> YYYY-MM-DD."""
    if not text:
        return ""
    t = text.lower()
    today = datetime.now(timezone.utc).date()
    if "today" in t:
        return today.isoformat()
    if "yesterday" in t:
        return (today - timedelta(days=1)).isoformat()
    m = re.search(r"(\d+)\+?\s*day", t)
    if m:
        return (today - timedelta(days=int(m.group(1)))).isoformat()
    return ""


def join_nonempty(*parts, sep=", ") -> str:
    return sep.join(str(p).strip() for p in parts if p and str(p).strip())


def text_to_html(text: str) -> str:
    """Plain text with newlines -> safe HTML paragraphs/line breaks."""
    if not text:
        return ""
    paras = re.split(r"\n\s*\n", str(text).strip())
    return "".join("<p>" + _html.escape(p).replace("\n", "<br>") + "</p>" for p in paras)


def slug(text: str) -> str:
    return re.sub(r"[^a-z0-9]+", "-", (text or "").lower()).strip("-")
