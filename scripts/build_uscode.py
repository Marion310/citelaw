#!/usr/bin/env python3
"""Build a local full-text index of the current United States Code.

Source: Office of the Law Revision Counsel, U.S. House of Representatives.
The release point is read from the official download page so the index can be
rebuilt when a newer public release is available.
"""
from __future__ import annotations

import io
import json
import re
import sqlite3
import sys
import time
import urllib.request
import zipfile
from pathlib import Path
from xml.etree.ElementTree import iterparse

ROOT = Path(__file__).resolve().parents[1]
DATA_DIR = ROOT / "data" / "uscode"
DB_PATH = DATA_DIR / "uscode.db"
RELEASE = "119-154"
BASE_URL = f"https://uscode.house.gov/download/releasepoints/us/pl/119/154/"
ZIP_NAME = f"xml_uscAll@{RELEASE}.zip"
ZIP_PATH = DATA_DIR / ZIP_NAME
NS = "{http://xml.house.gov/schemas/uslm/1.0}"


def download() -> None:
    DATA_DIR.mkdir(parents=True, exist_ok=True)
    if ZIP_PATH.exists() and ZIP_PATH.stat().st_size > 100_000_000:
        print(f"Using cached {ZIP_PATH}", flush=True)
        return
    url = BASE_URL + ZIP_NAME
    print(f"Downloading {url}", flush=True)
    request = urllib.request.Request(url, headers={"User-Agent": "CitelawResearch/1.0"})
    with urllib.request.urlopen(request, timeout=180) as response, ZIP_PATH.open("wb") as output:
        while True:
            chunk = response.read(1024 * 1024)
            if not chunk:
                break
            output.write(chunk)
    print(f"Downloaded {ZIP_PATH.stat().st_size:,} bytes", flush=True)


def text_of(element) -> str:
    if element is None:
        return ""
    return " ".join("".join(element.itertext()).split())


def child_text(parent, tag: str) -> str:
    child = parent.find(f"{NS}{tag}")
    return text_of(child)


def section_text(section) -> str:
    parts = []
    for tag in ("content", "sourceCredit", "notes"):
        node = section.find(f"{NS}{tag}")
        if node is not None:
            value = text_of(node)
            if value:
                parts.append(value)
    return "\n\n".join(parts)


def build() -> None:
    download()
    if DB_PATH.exists():
        DB_PATH.unlink()
    connection = sqlite3.connect(DB_PATH)
    connection.execute("PRAGMA journal_mode=WAL")
    connection.execute("PRAGMA synchronous=NORMAL")
    connection.execute("PRAGMA temp_store=MEMORY")
    connection.executescript(
        """
        CREATE TABLE metadata (key TEXT PRIMARY KEY, value TEXT);
        CREATE TABLE titles (
            title TEXT PRIMARY KEY,
            heading TEXT,
            positive_law TEXT,
            section_count INTEGER DEFAULT 0
        );
        CREATE TABLE sections (
            id INTEGER PRIMARY KEY,
            title TEXT NOT NULL,
            section TEXT NOT NULL,
            heading TEXT,
            citation TEXT NOT NULL,
            text TEXT,
            source_url TEXT NOT NULL,
            release TEXT NOT NULL
        );
        """
    )
    started = time.time()
    total_sections = 0
    with zipfile.ZipFile(ZIP_PATH) as archive:
        names = sorted(name for name in archive.namelist() if name.endswith(".xml"))
        print(f"Parsing {len(names)} title files", flush=True)
        for index, name in enumerate(names, 1):
            title_sections = 0
            with archive.open(name) as stream:
                for event, element in iterparse(stream, events=("end",)):
                    if element.tag == f"{NS}title":
                        identifier = element.attrib.get("identifier", "")
                        match = re.fullmatch(r"/us/usc/t([^/]+)", identifier)
                        if match:
                            title = match.group(1)
                            heading = child_text(element, "heading")
                            positive = ""
                            meta = element.find(f"{NS}meta")
                            if meta is not None:
                                prop = meta.find(f"{NS}property[@role='is-positive-law']")
                                if prop is not None:
                                    positive = (prop.text or "").strip()
                            connection.execute(
                                "INSERT OR REPLACE INTO titles(title, heading, positive_law) VALUES (?, ?, ?)",
                                (title, heading, positive),
                            )
                    elif element.tag == f"{NS}section":
                        identifier = element.attrib.get("identifier", "")
                        match = re.fullmatch(r"/us/usc/t([^/]+)/s([^/]+)", identifier)
                        if match:
                            title, section = match.groups()
                            heading = child_text(element, "heading")
                            citation = f"{title} U.S.C. § {section}"
                            text = section_text(element)
                            source_url = f"https://uscode.house.gov/us/usc/t{title}/s{section}/"
                            connection.execute(
                                "INSERT INTO sections(title, section, heading, citation, text, source_url, release) VALUES (?, ?, ?, ?, ?, ?, ?)",
                                (title, section, heading, citation, text, source_url, RELEASE),
                            )
                            title_sections += 1
                            total_sections += 1
                        element.clear()
            connection.execute(
                "UPDATE titles SET section_count = ? WHERE title = ?",
                (title_sections, re.sub(r"\D.*", "", name[6:-4]) or name),
            )
            connection.commit()
            print(f"[{index}/{len(names)}] {name}: {title_sections:,} sections (total {total_sections:,})", flush=True)

    # The per-title update above is intentionally supplemented with exact counts
    # derived from the sections table; title filenames can include suffixes.
    connection.execute(
        "UPDATE titles SET section_count = (SELECT COUNT(*) FROM sections WHERE sections.title = titles.title)"
    )
    connection.executescript(
        """
        CREATE VIRTUAL TABLE sections_fts USING fts5(
            citation,
            heading,
            text,
            content='sections',
            content_rowid='id',
            tokenize='porter unicode61'
        );
        INSERT INTO sections_fts(rowid, citation, heading, text)
            SELECT id, citation, heading, text FROM sections;
        CREATE INDEX idx_sections_title_section ON sections(title, section);
        """
    )
    metadata = {
        "release": RELEASE,
        "source": "Office of the Law Revision Counsel, U.S. House of Representatives",
        "source_url": BASE_URL + ZIP_NAME,
        "built_at": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()),
        "sections": total_sections,
        "titles": connection.execute("SELECT COUNT(*) FROM titles").fetchone()[0],
    }
    connection.executemany("INSERT INTO metadata(key, value) VALUES (?, ?)", metadata.items())
    connection.commit()
    connection.execute("PRAGMA optimize")
    connection.close()
    print(f"Built {DB_PATH} with {total_sections:,} sections in {time.time() - started:.1f}s", flush=True)


if __name__ == "__main__":
    try:
        build()
    except Exception as exc:
        print(f"ERROR: {exc}", file=sys.stderr, flush=True)
        raise
