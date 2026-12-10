#!/usr/bin/env python3
"""Build a title/link index of Cornell LII Wex legal encyclopedia entries.

Only titles and links are stored; definitions remain at the source and are
subject to LII's CC BY-NC-SA terms.
"""
from __future__ import annotations

import html
import json
import re
import time
from pathlib import Path

import requests

ROOT = Path(__file__).resolve().parents[1]
OUT = ROOT / "data" / "wex_index.json"
LETTERS = list("abcdefghijklmnopqrstuvwxyz") + list("123456789")


def clean(value: str) -> str:
    return re.sub(r"\s+", " ", html.unescape(re.sub(r"<[^>]+>", " ", value))).strip()


def build() -> None:
    entries = {}
    for letter in LETTERS:
        url = f"https://www.law.cornell.edu/wex/all/{letter}"
        try:
            response = requests.get(url, timeout=30, headers={"User-Agent": "CitelawResearch/1.0"})
            response.raise_for_status()
        except requests.RequestException as exc:
            print(f"Skipping {url}: {exc}", flush=True)
            continue
        for match in re.finditer(r'<a[^>]+href="(/wex/([^"]+))"[^>]*>(.*?)</a>', response.text, re.S | re.I):
            href, slug, label = match.groups()
            if slug.startswith(("category/", "all/", "wex_articles")):
                continue
            title = clean(label)
            if not title or len(title) > 180:
                continue
            entries[slug] = {
                "id": f"wex-{slug}",
                "type": "secondary",
                "title": title,
                "citation": "Wex legal encyclopedia",
                "source": "Cornell Legal Information Institute — Wex",
                "source_url": f"https://www.law.cornell.edu{href}",
                "license": "CC BY-NC-SA (LII-created content)",
                "jurisdiction": "General",
            }
        print(f"{letter}: {len(entries)} entries", flush=True)
        time.sleep(0.15)
    OUT.write_text(json.dumps(sorted(entries.values(), key=lambda item: item["title"].lower()), indent=2, ensure_ascii=False))
    print(f"Wrote {len(entries)} entries to {OUT}", flush=True)


if __name__ == "__main__":
    build()
