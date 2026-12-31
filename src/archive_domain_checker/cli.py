"""JSON output for both offline analysis and online research."""
import argparse
import json
import sys
from pathlib import Path

from . import analyze_html, check_domain


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    mode = parser.add_mutually_exclusive_group(required=True)
    mode.add_argument("--domain", action="append", help="Public domain (repeatable)")
    mode.add_argument("--html", type=Path, help="Offline UTF-8 HTML file")
    parser.add_argument("--keyword", action="append", default=[])
    parser.add_argument("--start", type=int, default=2015)
    parser.add_argument("--end", type=int)
    parser.add_argument("--pages", type=int, default=6)
    parser.add_argument("--common-crawl", action="store_true")
    args = parser.parse_args()
    try:
        if args.html:
            data = analyze_html(args.html.read_text(encoding="utf-8"), keywords=args.keyword)
            partial = False
        else:
            data = [check_domain(d, start=args.start, end=args.end, pages=args.pages,
                                 keywords=args.keyword, common_crawl=args.common_crawl)
                    for d in args.domain]
            partial = any(item["errors"] for item in data)
    except (ValueError, OSError) as exc:
        parser.error(str(exc))
    sys.stdout.buffer.write((json.dumps(data, ensure_ascii=False, indent=2) + "\n").encode())
    return int(partial)


if __name__ == "__main__":
    sys.exit(main())
