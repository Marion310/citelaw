#!/usr/bin/env python3
"""Build a searchable catalog of official U.S. Courts national forms."""
from __future__ import annotations

import concurrent.futures
import json
import re
from pathlib import Path

import requests

ROOT = Path(__file__).resolve().parents[1]
OUT = ROOT / "data" / "court_forms.json"
HEADERS = {"User-Agent": "Mozilla/5.0 CitelawResearch/1.0"}


def get(url: str) -> str:
    response = requests.get(url, timeout=40, headers=HEADERS)
    response.raise_for_status()
    return response.text


def title_from_url(url: str) -> str:
    slug = url.rstrip("/").rsplit("/", 1)[-1]
    return re.sub(r"\s+", " ", slug.replace("-", " ")).strip().title()


def build() -> None:
    index = get("https://www.uscourts.gov/sitemap.xml")
    pages = re.findall(r"<loc>([^<]+)</loc>", index)
    pages = [page for page in pages if "sitemap.xml?page=" in page]
    print(f"{len(pages)} sitemap pages", flush=True)
    forms = {}
    def fetch(page: str) -> list[str]:
        try:
            return re.findall(r"<loc>([^<]+)</loc>", get(page))
        except Exception as exc:
            print(f"Skipping {page}: {exc}", flush=True)
            return []
    with concurrent.futures.ThreadPoolExecutor(max_workers=6) as executor:
        for urls in executor.map(fetch, pages):
            for url in urls:
                if "/forms-rules/forms/" in url and not url.endswith("/forms/"):
                    forms[url] = {
                        "id": "court-form-" + url.rstrip("/").rsplit("/", 1)[-1],
                        "type": "form",
                        "title": title_from_url(url),
                        "citation": "U.S. Courts national form",
                        "source": "Administrative Office of the U.S. Courts",
                        "source_url": url,
                        "snippet": "Official national federal court form. Open the source page for the fillable PDF or DOCX.",
                        "jurisdiction": "Federal",
                        "license": "U.S. government work",
                    }
    OUT.write_text(json.dumps(sorted(forms.values(), key=lambda item: item["title"]), indent=2, ensure_ascii=False))
    print(f"Wrote {len(forms)} forms to {OUT}", flush=True)


if __name__ == "__main__":
    build()
