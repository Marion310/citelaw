#!/usr/bin/env python3
"""Build a case-to-case citation network from CAP U.S. Reports metadata.

This is a citation graph, not an editorial citator: it shows which later
opinions cite a case, but does not label positive or negative treatment.
"""
from __future__ import annotations

import concurrent.futures
import json
import sqlite3
import time
from pathlib import Path

import requests

ROOT = Path(__file__).resolve().parents[1]
DATA_DIR = ROOT / "data" / "citations"
CACHE_DIR = DATA_DIR / "metadata"
DB_PATH = DATA_DIR / "citations.db"
VOLUMES = list(range(1, 573))


def fetch_volume(volume: int) -> tuple[int, list[dict]]:
    cache = CACHE_DIR / f"{volume}.json"
    if cache.exists() and cache.stat().st_size > 100:
        try:
            return volume, json.loads(cache.read_text())
        except Exception:
            pass
    url = f"https://static.case.law/us/{volume}/CasesMetadata.json"
    for attempt in range(3):
        try:
            response = requests.get(url, timeout=90, headers={"User-Agent": "CitelawResearch/1.0"})
            response.raise_for_status()
            data = response.json()
            cache.write_text(json.dumps(data))
            return volume, data
        except Exception:
            if attempt == 2:
                raise
            time.sleep(2 * (attempt + 1))
    return volume, []


def build() -> None:
    DATA_DIR.mkdir(parents=True, exist_ok=True)
    CACHE_DIR.mkdir(parents=True, exist_ok=True)
    if DB_PATH.exists():
        DB_PATH.unlink()
    connection = sqlite3.connect(DB_PATH)
    connection.execute("PRAGMA journal_mode=WAL")
    connection.execute("PRAGMA synchronous=NORMAL")
    connection.executescript(
        """
        CREATE TABLE metadata (key TEXT PRIMARY KEY, value TEXT);
        CREATE TABLE cases (
            path TEXT PRIMARY KEY,
            title TEXT,
            citation TEXT,
            decision_date TEXT
        );
        CREATE TABLE edges (
            citing_path TEXT NOT NULL,
            cited_path TEXT NOT NULL,
            cited_cite TEXT,
            PRIMARY KEY (citing_path, cited_path, cited_cite)
        ) WITHOUT ROWID;
        """
    )
    started = time.time()
    total_cases = 0
    total_edges = 0
    with concurrent.futures.ThreadPoolExecutor(max_workers=8) as executor:
        futures = {executor.submit(fetch_volume, volume): volume for volume in VOLUMES}
        for index, future in enumerate(concurrent.futures.as_completed(futures), 1):
            volume = futures[future]
            try:
                _, items = future.result()
            except Exception as exc:
                print(f"Volume {volume} failed: {exc}", flush=True)
                continue
            case_rows = []
            edge_rows = []
            for item in items:
                file_name = item.get("file_name")
                if not file_name:
                    continue
                path = f"/us/{volume}/{file_name}"
                citations = item.get("citations") or []
                official = next((c.get("cite") for c in citations if c.get("type") == "official"), "")
                title = item.get("name_abbreviation") or ""
                date = item.get("decision_date")
                case_rows.append((path, title, official, date))
                for ref in item.get("cites_to") or []:
                    cited_cite = ref.get("cite") or ""
                    for cited_path in ref.get("case_paths") or []:
                        if cited_path.startswith("/us/"):
                            edge_rows.append((path, cited_path, cited_cite))
            connection.executemany(
                "INSERT OR IGNORE INTO cases(path, title, citation, decision_date) VALUES (?, ?, ?, ?)",
                case_rows,
            )
            connection.executemany(
                "INSERT OR IGNORE INTO edges(citing_path, cited_path, cited_cite) VALUES (?, ?, ?)",
                edge_rows,
            )
            connection.commit()
            total_cases += len(case_rows)
            total_edges += len(edge_rows)
            if index % 25 == 0 or index == len(VOLUMES):
                print(
                    f"[{index}/{len(VOLUMES)}] cases={total_cases:,} edges={total_edges:,} elapsed={time.time()-started:.0f}s",
                    flush=True,
                )
    connection.executescript(
        """
        CREATE INDEX idx_edges_cited ON edges(cited_path);
        CREATE INDEX idx_edges_citing ON edges(citing_path);
        """
    )
    metadata = {
        "volumes": len(VOLUMES),
        "cases": total_cases,
        "edges": total_edges,
        "source": "Harvard Caselaw Access Project U.S. Reports metadata",
        "built_at": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()),
        "note": "Citation graph only; no editorial treatment signals.",
    }
    connection.executemany("INSERT INTO metadata(key, value) VALUES (?, ?)", metadata.items())
    connection.commit()
    connection.close()
    print(f"Built {DB_PATH} with {total_cases:,} cases and {total_edges:,} citation edges", flush=True)


if __name__ == "__main__":
    build()
