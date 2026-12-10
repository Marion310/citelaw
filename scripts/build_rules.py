#!/usr/bin/env python3
"""Extract federal court rules from the official U.S. Code appendix XML."""
from __future__ import annotations

import json
import re
import sqlite3
import time
import zipfile
from pathlib import Path
from xml.etree.ElementTree import parse as et_parse

ROOT = Path(__file__).resolve().parents[1]
DATA_DIR = ROOT / "data" / "rules"
DB_PATH = DATA_DIR / "court_rules.db"
ZIP_PATH = ROOT / "data" / "uscode" / "xml_uscAll@119-154.zip"
NS = "{http://xml.house.gov/schemas/uslm/1.0}"
RELEASE = "119-154"
RULE_FILES = {
    "usc11a.xml": "Bankruptcy",
    "usc18a.xml": "Criminal",
    "usc28a.xml": "Title 28 Appendix",
}
OFFICIAL_PDFS = {
    "FEDERAL RULES OF BANKRUPTCY PROCEDURE": "https://www.uscourts.gov/sites/default/files/document/federal-rules-of-bankruptcy-procedure.pdf",
    "FEDERAL RULES OF CRIMINAL PROCEDURE": "https://www.uscourts.gov/sites/default/files/document/federal-rules-of-criminal-procedure.pdf",
    "FEDERAL RULES OF APPELLATE PROCEDURE": "https://www.uscourts.gov/sites/default/files/document/federal-rules-of-appellate-procedure.pdf",
    "FEDERAL RULES OF CIVIL PROCEDURE": "https://www.uscourts.gov/sites/default/files/document/federal-rules-of-civil-procedure.pdf",
    "FEDERAL RULES OF EVIDENCE": "https://www.uscourts.gov/sites/default/files/document/federal-rules-of-evidence.pdf",
}


def text_of(element) -> str:
    return " ".join("".join(element.itertext()).split())


def build() -> None:
    DATA_DIR.mkdir(parents=True, exist_ok=True)
    if DB_PATH.exists():
        DB_PATH.unlink()
    connection = sqlite3.connect(DB_PATH)
    connection.executescript(
        """
        CREATE TABLE metadata (key TEXT PRIMARY KEY, value TEXT);
        CREATE TABLE rules (
            id INTEGER PRIMARY KEY,
            ruleset TEXT NOT NULL,
            rule_number TEXT,
            heading TEXT,
            citation TEXT NOT NULL,
            text TEXT,
            source_url TEXT,
            release TEXT NOT NULL
        );
        """
    )
    total = 0
    with zipfile.ZipFile(ZIP_PATH) as archive:
        for filename in RULE_FILES:
            with archive.open(filename) as stream:
                root = et_parse(stream).getroot()
            collections = root.findall(f".//{NS}courtRules")
            for collection in collections:
                heading_node = collection.find(f"{NS}heading")
                ruleset = text_of(heading_node) if heading_node is not None else "Federal Court Rules"
                for element in collection.findall(f".//{NS}courtRule"):
                    number_node = element.find(f"{NS}num")
                    heading_node = element.find(f"{NS}heading")
                    number = (number_node.attrib.get("value") if number_node is not None else "") or ""
                    heading = text_of(heading_node)
                    identifier = element.attrib.get("identifier") or ""
                    if not identifier:
                        identifier = f"{filename}:{element.attrib.get('id', '')}"
                    text = text_of(element)
                    citation = f"{ruleset} Rule {number}" if number else ruleset
                    source_url = OFFICIAL_PDFS.get(ruleset)
                    if identifier.startswith("/us/usc/"):
                        source_url = f"https://uscode.house.gov{identifier}/"
                    connection.execute(
                        "INSERT INTO rules(ruleset, rule_number, heading, citation, text, source_url, release) VALUES (?, ?, ?, ?, ?, ?, ?)",
                        (ruleset, number, heading, citation, text, source_url, RELEASE),
                    )
                    total += 1
            print(f"Parsed {filename}: {total} rules so far", flush=True)
    connection.executescript(
        """
        CREATE VIRTUAL TABLE rules_fts USING fts5(
            citation,
            heading,
            text,
            content='rules',
            content_rowid='id',
            tokenize='porter unicode61'
        );
        INSERT INTO rules_fts(rowid, citation, heading, text) SELECT id, citation, heading, text FROM rules;
        """
    )
    metadata = {
        "release": RELEASE,
        "rules": total,
        "source": "Office of the Law Revision Counsel, U.S. Code appendices",
        "built_at": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()),
    }
    connection.executemany("INSERT INTO metadata(key, value) VALUES (?, ?)", metadata.items())
    connection.commit()
    connection.close()
    print(f"Built {DB_PATH} with {total} rules", flush=True)


if __name__ == "__main__":
    build()
