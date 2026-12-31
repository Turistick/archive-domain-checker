"""Small public API for interactive research and batch jobs."""
from datetime import date
from threading import Event

from . import core


def analyze_html(html, *, keywords=()):
    """Analyze one HTML string locally without sending any requests."""
    return core.analyze_html(html, list(core.PATTERNS), list(keywords))


def check_domain(domain, *, start=2015, end=None, pages=6, keywords=(),
                 common_crawl=False):
    """Sample Wayback captures and optionally two Common Crawl indexes."""
    current = date.today().year
    end = current if end is None else end
    if not 1996 <= start <= end <= current or not 1 <= pages <= 50:
        raise ValueError(f"Use years 1996–{current} in order and 1–50 pages")
    options = dict(start=start, end=end, pages=pages, indexes=2, wayback=True,
                   common=common_crawl, keywords=list(keywords),
                   categories=list(core.PATTERNS), language="")
    return core.run_domain(core.normalize_domain(domain), options, Event(), lambda _: None)
