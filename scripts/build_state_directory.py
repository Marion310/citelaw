#!/usr/bin/env python3
"""Build a 50-state official law directory and Open Legal Codes catalog."""
from __future__ import annotations

import concurrent.futures
import html
import json
import re
import time
from pathlib import Path
from urllib.parse import parse_qsl, urlencode, urlparse, urlunparse

import requests

ROOT = Path(__file__).resolve().parents[1]
OUT = ROOT / "data" / "state_directory.json"
CODES_OUT = ROOT / "data" / "state_codes.json"
STATE_CODES = {
    "Alabama": "AL", "Alaska": "AK", "Arizona": "AZ", "Arkansas": "AR", "California": "CA",
    "Colorado": "CO", "Connecticut": "CT", "Delaware": "DE", "District of Columbia": "DC",
    "Florida": "FL", "Georgia": "GA", "Hawaii": "HI", "Idaho": "ID", "Illinois": "IL",
    "Indiana": "IN", "Iowa": "IA", "Kansas": "KS", "Kentucky": "KY", "Louisiana": "LA",
    "Maine": "ME", "Maryland": "MD", "Massachusetts": "MA", "Michigan": "MI", "Minnesota": "MN",
    "Mississippi": "MS", "Missouri": "MO", "Montana": "MT", "Nebraska": "NE", "Nevada": "NV",
    "New Hampshire": "NH", "New Jersey": "NJ", "New Mexico": "NM", "New York": "NY",
    "North Carolina": "NC", "North Dakota": "ND", "Ohio": "OH", "Oklahoma": "OK", "Oregon": "OR",
    "Pennsylvania": "PA", "Rhode Island": "RI", "South Carolina": "SC", "South Dakota": "SD",
    "Tennessee": "TN", "Texas": "TX", "Utah": "UT", "Vermont": "VT", "Virginia": "VA",
    "Washington": "WA", "West Virginia": "WV", "Wisconsin": "WI", "Wyoming": "WY",
}
OFFICIAL_RULES_OVERRIDES = {
    "AZ": "https://www.azcourts.gov/rules",
    "CO": "https://www.coloradojudicial.gov/supreme-court/adopted-proposed-rule-changes",
    "MD": "https://www.mdcourts.gov/rules",
}
REGULATIONS_OVERRIDES = {
    "CO": "https://www.law.cornell.edu/regulations/colorado",
    "DC": "https://www.dcregs.dc.gov/",
}


def clean(value: str) -> str:
    return re.sub(r"\s+", " ", html.unescape(re.sub(r"<[^>]+>", " ", value))).strip()


def clean_url(value: str) -> str:
    value = html.unescape(value).strip()
    parsed = urlparse(value)
    drop = {"CFID", "CFTOKEN", "cfid", "cftoken"}
    query = [(key, val) for key, val in parse_qsl(parsed.query, keep_blank_values=True) if key not in drop]
    return urlunparse(parsed._replace(query=urlencode(query, doseq=True)))


def get(url: str) -> str:
    response = requests.get(url, timeout=40, headers={"User-Agent": "Mozilla/5.0 CitelawResearch/1.0"})
    response.raise_for_status()
    return response.text


def extract_labeled_link(section: str, label: str, stop_labels: tuple[str, ...] = ()) -> str | None:
    """Find the first anchor after a label block, without wandering into a later block."""
    match = re.search(rf">\s*{re.escape(label)}\s*</div>", section, re.I)
    if not match:
        return None
    segment = section[match.end():]
    for stop in stop_labels:
        stop_match = re.search(rf">\s*{re.escape(stop)}\s*</div>", segment, re.I)
        if stop_match:
            segment = segment[: stop_match.start()]
            break
    anchor = re.search(r'<a[^>]+href="([^"]+)"', segment, re.S | re.I)
    return anchor.group(1) if anchor else None


def parse_state_page(name: str, slug: str) -> dict:
    text = get(f"https://www.law.cornell.edu/states/{slug}")
    links = []
    for match in re.finditer(r'<a[^>]+href="([^"]+)"[^>]*>(.*?)</a>', text, re.S | re.I):
        href, label = match.group(1), clean(match.group(2))
        if href and label:
            links.append((label, href))
    entry = {
        "name": name,
        "code": STATE_CODES[name],
        "slug": slug,
        "statutes_url": None,
        "constitution_url": None,
        "court_rules_url": None,
        "regulations_url": None,
        "legislature_url": None,
    }
    legislation_start = text.find("Constitution and Legislation")
    judiciary_start = text.find("Judiciary", legislation_start + 1 if legislation_start >= 0 else 0)
    legislation = text[legislation_start:judiciary_start] if legislation_start >= 0 and judiciary_start > legislation_start else text
    judiciary = text[judiciary_start:] if judiciary_start >= 0 else ""
    labeled = {
        "constitution_url": extract_labeled_link(legislation, "Constitution", ("Statutes", "Pending Bills", "Legislature")),
        "statutes_url": extract_labeled_link(legislation, "Statutes", ("Pending Bills", "Legislature")),
        "legislature_url": extract_labeled_link(legislation, "Legislature"),
        "court_rules_url": extract_labeled_link(judiciary, "Court Rules", ("Opinions",)),
    }
    for key, value in labeled.items():
        if value:
            entry[key] = clean_url(value if value.startswith("http") else f"https://www.law.cornell.edu{value}")
    # Fallback classifiers only for values the labeled parser missed.
    for label, href in links:
        lower = label.lower()
        absolute = clean_url(href if href.startswith("http") else f"https://www.law.cornell.edu{href}")
        if not entry["statutes_url"] and any(word in lower for word in ("code", "statute")) and "court" not in lower and "cornell.edu/uscode" not in absolute:
            entry["statutes_url"] = absolute
        if not entry["constitution_url"] and "constitution" in lower and "cornell" not in lower:
            entry["constitution_url"] = absolute
        if not entry["court_rules_url"] and ("rules of court" in lower or "court rules" in lower or lower == "rules"):
            entry["court_rules_url"] = absolute
        if not entry["regulations_url"] and "/regulations/" in href:
            entry["regulations_url"] = absolute
        if not entry["legislature_url"] and "legislature" in lower:
            entry["legislature_url"] = absolute
    if not entry["statutes_url"]:
        entry["statutes_url"] = f"https://www.law.cornell.edu/states/{slug}"
    if entry["code"] in OFFICIAL_RULES_OVERRIDES:
        entry["court_rules_url"] = OFFICIAL_RULES_OVERRIDES[entry["code"]]
    if entry["code"] in REGULATIONS_OVERRIDES:
        entry["regulations_url"] = REGULATIONS_OVERRIDES[entry["code"]]
    entry["source_directory"] = f"https://www.law.cornell.edu/states/{slug}"
    return entry


def fetch_state_codes(entry: dict) -> list[dict]:
    code = entry["code"]
    try:
        response = requests.get(
            f"https://openlegalcodes.org/api/v1/jurisdictions?state={code}",
            timeout=40,
            headers={"User-Agent": "CitelawResearch/1.0"},
        )
        response.raise_for_status()
        data = response.json().get("data") or []
    except Exception as exc:
        print(f"{code}: code catalog unavailable: {exc}", flush=True)
        return []
    results = []
    for item in data:
        if item.get("type") != "state":
            continue
        results.append(
            {
                "id": item.get("id"),
                "name": item.get("name"),
                "state": code,
                "state_name": entry["name"],
                "publisher": item.get("publisher"),
                "source_url": item.get("sourceUrl"),
                "status": item.get("status"),
                "api_url": f"https://openlegalcodes.org/api/v1/jurisdictions/{item.get('id')}",
            }
        )
    return results


def build() -> None:
    listing = get("https://www.law.cornell.edu/states/listing")
    states = []
    for match in re.finditer(r'<a href="/states/([a-z_]+)">\s*([^<]+?)\s*</a>', listing, re.I):
        slug, name = match.group(1), clean(match.group(2))
        if name in STATE_CODES:
            states.append((name, slug))
    states = sorted(set(states))
    print(f"Found {len(states)} jurisdictions", flush=True)
    directory = []
    with concurrent.futures.ThreadPoolExecutor(max_workers=6) as executor:
        for entry in executor.map(lambda pair: parse_state_page(*pair), states):
            directory.append(entry)
            print(f"{entry['code']}: statutes={bool(entry['statutes_url'])} rules={bool(entry['court_rules_url'])}", flush=True)
    directory.sort(key=lambda item: item["name"])
    OUT.write_text(json.dumps(directory, indent=2, ensure_ascii=False))
    all_codes = []
    with concurrent.futures.ThreadPoolExecutor(max_workers=6) as executor:
        for codes in executor.map(fetch_state_codes, directory):
            all_codes.extend(codes)
    CODES_OUT.write_text(json.dumps(all_codes, indent=2, ensure_ascii=False))
    print(f"Wrote {len(directory)} jurisdictions and {len(all_codes)} state-code catalogs", flush=True)


if __name__ == "__main__":
    build()
