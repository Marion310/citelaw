#!/usr/bin/env python3
"""Refresh U.S. Courts form titles from their official detail pages."""
from __future__ import annotations

import concurrent.futures
import html
import json
import re
import time
from pathlib import Path

import requests

ROOT = Path(__file__).resolve().parents[1]
PATH = ROOT / "data" / "court_forms.json"
HEADERS = {"User-Agent": "Mozilla/5.0 CitelawResearch/1.0"}


def clean(value: str) -> str:
    return re.sub(r"\s+", " ", html.unescape(re.sub(r"<[^>]+>", " ", value))).strip()


def fetch_title(item: dict) -> dict:
    url = item["source_url"]
    for attempt in range(3):
        try:
            response = requests.get(url, timeout=30, headers=HEADERS)
            if response.status_code == 200:
                match = re.search(r"<h1[^>]*>(.*?)</h1>", response.text, re.S | re.I)
                title = clean(match.group(1)) if match else ""
                if not title:
                    match = re.search(r"<title>(.*?)</title>", response.text, re.S | re.I)
                    title = clean(match.group(1)).replace(" | United States Courts", "") if match else ""
                if title:
                    item["title"] = title
                return item
        except requests.RequestException:
            pass
        time.sleep(1 + attempt)
    return item


def main() -> None:
    items = json.loads(PATH.read_text())
    updated = []
    with concurrent.futures.ThreadPoolExecutor(max_workers=6) as executor:
        for index, item in enumerate(executor.map(fetch_title, items), 1):
            updated.append(item)
            if index % 50 == 0:
                print(f"{index}/{len(items)}", flush=True)
    PATH.write_text(json.dumps(sorted(updated, key=lambda x: x["title"]), indent=2, ensure_ascii=False))
    print(f"Updated {len(updated)} form titles", flush=True)


if __name__ == "__main__":
    main()
