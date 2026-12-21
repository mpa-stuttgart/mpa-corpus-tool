"""Validation CLI of the search: python -m backend.data.search "Reibschweißen Kupfer"
[--limit 10] [--doc-type Bericht]."""
from __future__ import annotations

import argparse
import re
import sys

from backend.data import connect
from backend.data.search import search_pages, shared


def main() -> None:
    sys.stdout.reconfigure(encoding="utf-8")
    ap = argparse.ArgumentParser(description="Search the report index")
    ap.add_argument("query")
    ap.add_argument("--limit", type=int, default=10)
    # `--filter field=value`, because which fields exist is the corpus's own
    # declaration. It was `--doc-type`, one of this archive's five columns
    # written into a command-line flag.
    ap.add_argument("--filter", action="append", default=[], metavar="FIELD=VALUE",
                    help="narrow by a declared field (repeatable)")
    args = ap.parse_args()

    filters = dict(f.split("=", 1) for f in args.filter if "=" in f)
    conn = connect()
    hits = search_pages(conn, args.query, args.limit, filters=filters or None)
    for h in hits:
        head = f"{h['filename']}  {shared.place_of(h)}".rstrip()
        facts = " · ".join(f["value"] for f in (h.get("facts") or ()))
        if facts:
            head += f"  ({facts})"
        print(head)
        snippet = re.sub(r"\s+", " ", h["snippet"])
        print(f"      {snippet}")
        if h["project"]:
            print(f"      project: {h['project'][:100]}")
        print()
    if not hits:
        print("no hits")
    conn.close()


if __name__ == "__main__":
    main()
