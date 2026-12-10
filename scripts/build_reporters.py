#!/usr/bin/env python3
"""Build the Caselaw Access Project reporter and volume catalog."""
from __future__ import annotations

import json
from pathlib import Path

import requests

ROOT = Path(__file__).resolve().parents[1]
DATA = ROOT / "data"
HEADERS = {"User-Agent": "CitelawResearch/1.0"}


def build() -> None:
    reporters = requests.get("https://static.case.law/ReportersMetadata.json", timeout=120, headers=HEADERS).json()
    volumes = requests.get("https://static.case.law/VolumesMetadata.json", timeout=120, headers=HEADERS).json()
    by_slug: dict[str, dict] = {}
    for reporter in reporters:
        slug = reporter.get("slug")
        if not slug:
            continue
        by_slug[slug] = {
            "slug": slug,
            "name": reporter.get("full_name") or reporter.get("short_name") or slug,
            "short_name": reporter.get("short_name") or "",
            "start_year": reporter.get("start_year"),
            "end_year": reporter.get("end_year"),
            "jurisdictions": reporter.get("jurisdictions") or [],
            "volumes": [],
        }
    for volume in volumes:
        slug = volume.get("reporter_slug")
        folder = volume.get("volume_folder")
        if slug and folder and slug in by_slug:
            by_slug[slug]["volumes"].append(str(folder))
    for entry in by_slug.values():
        entry["volumes"] = sorted(set(entry["volumes"]), key=lambda value: (not value.isdigit(), int(value) if value.isdigit() else value))
        entry["volume_count"] = len(entry["volumes"])
    catalog = sorted(by_slug.values(), key=lambda item: item["name"].lower())
    (DATA / "reporters.json").write_text(json.dumps(catalog, indent=2, ensure_ascii=False))
    print(f"Wrote {len(catalog)} reporters with {sum(x['volume_count'] for x in catalog):,} volumes")


if __name__ == "__main__":
    build()