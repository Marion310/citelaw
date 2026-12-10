from __future__ import annotations

import asyncio
import hashlib
import html
import io
import json
import os
import re
import secrets
import shutil
import sqlite3
import time
import uuid
import xml.etree.ElementTree as ET
from contextlib import asynccontextmanager
from datetime import datetime, timezone
from pathlib import Path
from typing import Any
from urllib.parse import quote

import httpx
from fastapi import FastAPI, File, Form, HTTPException, Query, Request, UploadFile
from fastapi.responses import FileResponse, JSONResponse, Response
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel, Field

ROOT = Path(__file__).resolve().parent
STATIC_DIR = ROOT / "static"
CORPUS_DIR = Path(os.getenv("CITELAW_CORPUS_DIR", str(ROOT / "data"))).resolve()
DATA_DIR = Path(os.getenv("CITELAW_DATA_DIR", str(ROOT / "data"))).resolve()
USCODE_DB = CORPUS_DIR / "uscode" / "uscode.db"
RULES_DB = CORPUS_DIR / "rules" / "court_rules.db"
CITATIONS_DB = CORPUS_DIR / "citations" / "citations.db"
FILES_DIR = DATA_DIR / "files"
DOCUMENTS_DIR = DATA_DIR / "documents"
FILES_INDEX = DATA_DIR / "files.json"
DOCUMENTS_INDEX = DATA_DIR / "documents.json"
USERS_INDEX = DATA_DIR / "users.json"
SESSIONS_INDEX = DATA_DIR / "sessions.json"
FILES_DIR.mkdir(parents=True, exist_ok=True)
DOCUMENTS_DIR.mkdir(parents=True, exist_ok=True)

OPENROUTER_BASE = os.getenv("CITELAW_AI_BASE_URL", "https://openrouter.ai/api/v1").rstrip("/")
MODEL_FAST = os.getenv("CITELAW_MODEL_FAST", "openai/gpt-6.1-terra")
MODEL_DEEP = os.getenv("CITELAW_MODEL_DEEP", "openai/gpt-6.1-sol")
MODEL_DRAFT = os.getenv("CITELAW_MODEL_DRAFT", "openai/gpt-6.1-sol")
MODEL_REVIEW = os.getenv("CITELAW_MODEL_REVIEW", "anthropic/claude-sonnet-5.5")
MODEL_ROSTER = {
    "fast": ("GPT-6.1 Terra", MODEL_FAST, "Fast"),
    "deep": ("GPT-6.1 Sol", MODEL_DEEP, "Deep"),
    "terra": ("GPT-6.1 Terra", "openai/gpt-6.1-terra", "Terra"),
    "sol": ("GPT-6.1 Sol", "openai/gpt-6.1-sol", "Sol"),
    "sonnet": ("Claude Sonnet 5.5", "anthropic/claude-sonnet-5.5", "Sonnet"),
    "haiku": ("Claude Haiku 5.5", "anthropic/claude-haiku-5.5", "Haiku"),
    "gemini": ("Gemini 3.8 Flash", "google/gemini-3.8-flash", "Gemini"),
    "luna": ("GPT-6 Luna", "openai/gpt-6-luna", "Luna"),
    "opus": ("Claude Opus 5.5", "anthropic/claude-opus-5.5", "Opus"),
}
MODEL_FALLBACKS = [
    "openai/gpt-6-luna",
    "anthropic/claude-haiku-5.5",
    "google/gemini-3.8-flash",
    "deepseek/deepseek-v4.1-flash-1017",
]
FILE_STORE_LOCK = asyncio.Lock()
DOC_STORE_LOCK = asyncio.Lock()
MAX_UPLOAD_BYTES = 20 * 1024 * 1024
MAX_ATTACHMENT_CHARS = 60_000


with (CORPUS_DIR / "cases.json").open() as f:
    LANDMARK_CASES: list[dict[str, Any]] = json.load(f)

WEX_INDEX_PATH = CORPUS_DIR / "wex_index.json"
if WEX_INDEX_PATH.exists():
    with WEX_INDEX_PATH.open() as f:
        WEX_ENTRIES: list[dict[str, Any]] = json.load(f)
else:
    WEX_ENTRIES = []

STATE_DIRECTORY_PATH = CORPUS_DIR / "state_directory.json"
if STATE_DIRECTORY_PATH.exists():
    with STATE_DIRECTORY_PATH.open() as f:
        STATE_DIRECTORY: list[dict[str, Any]] = json.load(f)
else:
    STATE_DIRECTORY = []

STATE_CODES_PATH = CORPUS_DIR / "state_codes.json"
if STATE_CODES_PATH.exists():
    with STATE_CODES_PATH.open() as f:
        STATE_CODES: list[dict[str, Any]] = json.load(f)
else:
    STATE_CODES = []

COURT_FORMS_PATH = CORPUS_DIR / "court_forms.json"
if COURT_FORMS_PATH.exists():
    with COURT_FORMS_PATH.open() as f:
        COURT_FORMS: list[dict[str, Any]] = json.load(f)
else:
    COURT_FORMS = []

REPORTERS_PATH = CORPUS_DIR / "reporters.json"
if REPORTERS_PATH.exists():
    with REPORTERS_PATH.open() as f:
        REPORTERS: list[dict[str, Any]] = json.load(f)
else:
    REPORTERS = []
REPORTER_BY_SLUG = {reporter["slug"]: reporter for reporter in REPORTERS}


def build_reporter_citation_patterns(reporters: list[dict[str, Any]]) -> list[tuple[re.Pattern[str], dict[str, Any]]]:
    patterns = []
    for reporter in reporters:
        short = (reporter.get("short_name") or "").strip()
        if not short or short.lower() in {"u.s.", "u.s", "us"}:
            continue
        if reporter.get("slug") == "us":
            continue
        jurisdictions = [
            (j.get("name_long") or j.get("name"))
            for j in reporter.get("jurisdictions") or []
        ]
        if jurisdictions and all(name == "United States" for name in jurisdictions):
            continue
        parts = [part for part in re.split(r"\s+", short) if part]
        if not parts:
            continue
        pattern = r"\b(\d{1,4})\s+" + r"\s*".join(re.escape(part) for part in parts) + r"\s+(\d{1,4})\b"
        try:
            patterns.append((re.compile(pattern, re.I), reporter))
        except re.error:
            continue
    patterns.sort(key=lambda pair: len(pair[1].get("short_name") or ""), reverse=True)
    return patterns


REPORTER_CITATION_PATTERNS = build_reporter_citation_patterns(REPORTERS)

# Recent Supreme Court opinions not yet present in the Caselaw Access Project
# static U.S. Reports collection. These link to the Court's official PDFs.
RECENT_CASES: list[dict[str, Any]] = [
    {
        "id": "riley",
        "name": "Riley v. California",
        "citation": "573 U.S. 373",
        "year": 2014,
        "decision_date": "2014-06-25",
        "court": "Supreme Court of the United States",
        "holding": "Generally required a warrant to search digital information on an arrested person’s phone.",
        "topics": ["Fourth Amendment", "Digital Privacy", "Technology"],
        "source_url": "https://www.govinfo.gov/content/pkg/USREPORTS-573/pdf/USREPORTS-573-373.pdf",
        "source": "U.S. Government Publishing Office",
    },
    {
        "id": "obergefell",
        "name": "Obergefell v. Hodges",
        "citation": "576 U.S. 644",
        "year": 2015,
        "decision_date": "2015-06-26",
        "court": "Supreme Court of the United States",
        "holding": "Required states to license and recognize same-sex marriages.",
        "topics": ["Due Process", "Equal Protection", "Marriage"],
        "source_url": "https://www.govinfo.gov/content/pkg/USREPORTS-576/pdf/USREPORTS-576-644.pdf",
        "source": "U.S. Government Publishing Office",
    },
    {
        "id": "bostock",
        "name": "Bostock v. Clayton County",
        "citation": "590 U.S. 644",
        "year": 2020,
        "decision_date": "2020-06-15",
        "court": "Supreme Court of the United States",
        "holding": "Held that Title VII prohibits employment discrimination based on sexual orientation or transgender status.",
        "topics": ["Employment", "Statutory Interpretation", "Civil Rights"],
        "source_url": "https://www.supremecourt.gov/opinions/19pdf/17-1618_hfci.pdf",
    },
    {
        "id": "dobbs",
        "name": "Dobbs v. Jackson Women’s Health Organization",
        "citation": "597 U.S. 215",
        "year": 2022,
        "decision_date": "2022-06-24",
        "court": "Supreme Court of the United States",
        "holding": "Returned authority to regulate abortion to the people and their elected representatives.",
        "topics": ["Due Process", "Reproductive Rights", "Federalism"],
        "source_url": "https://www.supremecourt.gov/opinions/21pdf/19-1392_6j37.pdf",
    },
    {
        "id": "sffa",
        "name": "Students for Fair Admissions v. Harvard",
        "citation": "600 U.S. 181",
        "year": 2023,
        "decision_date": "2023-06-29",
        "court": "Supreme Court of the United States",
        "holding": "Held that the challenged race-conscious admissions programs were not permissible under the Equal Protection Clause and Title VI.",
        "topics": ["Equal Protection", "Education", "Affirmative Action"],
        "source_url": "https://www.supremecourt.gov/opinions/22pdf/20-1199_hgdj.pdf",
    },
    {
        "id": "loper-bright",
        "name": "Loper Bright Enterprises v. Raimondo",
        "citation": "603 U.S. 369",
        "year": 2024,
        "decision_date": "2024-06-28",
        "court": "Supreme Court of the United States",
        "holding": "Directed courts to exercise independent judgment in deciding whether agencies acted within statutory authority.",
        "topics": ["Administrative Law", "Statutory Interpretation", "Agencies"],
        "source_url": "https://www.supremecourt.gov/opinions/23pdf/22-451_7m58.pdf",
    },
]

ALL_CURATED_CASES = LANDMARK_CASES + RECENT_CASES
CASE_BY_ID = {c["id"]: c for c in ALL_CURATED_CASES}

CACHE: dict[str, tuple[float, Any]] = {}
CACHE_TTL = 60 * 30
MAX_CACHE_ITEMS = 400
AI_RATE_LIMIT: dict[str, list[float]] = {}
AI_RATE_LIMIT_MAX = int(os.getenv("CITELAW_AI_RATE_LIMIT_MAX", "60"))
AI_RATE_LIMIT_WINDOW = 60 * 60


def ai_rate_allowed(request: Request) -> bool:
    forwarded = (request.headers.get("cf-connecting-ip") or request.headers.get("x-forwarded-for") or "")
    client = forwarded.split(",")[0].strip() or (request.client.host if request.client else "unknown")
    now = time.time()
    bucket = [stamp for stamp in AI_RATE_LIMIT.get(client, []) if now - stamp < AI_RATE_LIMIT_WINDOW]
    if len(bucket) >= AI_RATE_LIMIT_MAX:
        AI_RATE_LIMIT[client] = bucket
        return False
    bucket.append(now)
    AI_RATE_LIMIT[client] = bucket
    if len(AI_RATE_LIMIT) > 2000:
        for key, stamps in list(AI_RATE_LIMIT.items()):
            if not stamps or now - max(stamps) > AI_RATE_LIMIT_WINDOW:
                AI_RATE_LIMIT.pop(key, None)
    return True


def cache_get(key: str) -> Any | None:
    entry = CACHE.get(key)
    if not entry:
        return None
    expires, value = entry
    if expires < time.time():
        CACHE.pop(key, None)
        return None
    return value


def cache_set(key: str, value: Any, ttl: int = CACHE_TTL) -> Any:
    if len(CACHE) >= MAX_CACHE_ITEMS:
        oldest = sorted(CACHE.items(), key=lambda item: item[1][0])[:50]
        for old_key, _ in oldest:
            CACHE.pop(old_key, None)
    CACHE[key] = (time.time() + ttl, value)
    return value


def clean_text(value: str | None) -> str:
    if not value:
        return ""
    value = re.sub(r"<span[^>]*>", "", value)
    value = re.sub(r"</span>", "", value)
    value = re.sub(r"<br\s*/?>", " ", value)
    value = re.sub(r"<[^>]+>", "", value)
    return re.sub(r"\s+", " ", html.unescape(value)).strip()


def uscode_available() -> bool:
    return USCODE_DB.exists() and USCODE_DB.stat().st_size > 1_000_000


def uscode_connect() -> sqlite3.Connection | None:
    if not uscode_available():
        return None
    connection = sqlite3.connect(USCODE_DB)
    connection.row_factory = sqlite3.Row
    return connection


def uscode_result(row: sqlite3.Row, snippet: str | None = None) -> dict[str, Any]:
    heading = row["heading"] or ""
    text = row["text"] or ""
    return {
        "id": f"usc-{row['title']}-{row['section']}",
        "type": "statute",
        "title_number": row["title"],
        "section_number": row["section"],
        "title": heading or row["citation"],
        "citation": row["citation"],
        "heading": heading,
        "snippet": snippet or truncate_text(text, 500),
        "source": "United States Code (OLRC)",
        "source_url": row["source_url"],
        "jurisdiction": "Federal",
        "release": row["release"],
        "license": "U.S. government work",
    }


def truncate_text(value: str, limit: int = 500) -> str:
    text = re.sub(r"\s+", " ", value or "").strip()
    return text if len(text) <= limit else text[: limit - 1].rstrip() + "…"


def uscode_search(query: str, page: int = 1, per_page: int = 8) -> dict[str, Any]:
    connection = uscode_connect()
    if connection is None:
        return {"results": [], "total": 0, "available": False}
    try:
        citation_match = re.search(
            r"\b(\d{1,2})\s+U\.?\s?S\.?\s?C\.?\s+(?:§+\s*)?([0-9A-Za-z][0-9A-Za-z.-]*)",
            query,
            re.I,
        )
        offset = max(0, page - 1) * per_page
        if citation_match:
            title, section = citation_match.group(1), citation_match.group(2).rstrip(".,;:")
            rows = connection.execute(
                "SELECT * FROM sections WHERE title = ? AND section = ? LIMIT ? OFFSET ?",
                (title, section, per_page, offset),
            ).fetchall()
            total = connection.execute(
                "SELECT COUNT(*) FROM sections WHERE title = ? AND section = ?", (title, section)
            ).fetchone()[0]
            return {
                "results": [uscode_result(row) for row in rows],
                "total": total,
                "available": True,
            }

        tokens = [token for token in re.split(r"[^a-z0-9]+", query.lower()) if len(token) > 1]
        if not tokens:
            return {"results": [], "total": 0, "available": True}
        match_query = " OR ".join(f'"{token}"' for token in tokens[:12])
        total = connection.execute(
            "SELECT COUNT(*) FROM sections_fts WHERE sections_fts MATCH ?", (match_query,)
        ).fetchone()[0]
        rows = connection.execute(
            """
            SELECT sections.*, snippet(sections_fts, 2, '', '', '…', 26) AS match_snippet,
                   bm25(sections_fts, 5.0, 8.0, 1.0) AS rank
            FROM sections_fts
            JOIN sections ON sections.id = sections_fts.rowid
            WHERE sections_fts MATCH ?
            ORDER BY rank
            LIMIT ? OFFSET ?
            """,
            (match_query, per_page, offset),
        ).fetchall()
        return {
            "results": [uscode_result(row, clean_text(row["match_snippet"])) for row in rows],
            "total": total,
            "available": True,
        }
    except sqlite3.Error:
        return {"results": [], "total": 0, "available": False}
    finally:
        connection.close()


def uscode_titles() -> dict[str, Any]:
    connection = uscode_connect()
    if connection is None:
        return {"titles": [], "available": False}
    try:
        rows = connection.execute(
            "SELECT title, heading, positive_law, section_count FROM titles ORDER BY CAST(title AS INTEGER), title"
        ).fetchall()
        metadata = dict(connection.execute("SELECT key, value FROM metadata").fetchall())
        return {
            "available": True,
            "release": metadata.get("release"),
            "source_url": metadata.get("source_url"),
            "titles": [dict(row) for row in rows],
            "section_count": sum(row["section_count"] or 0 for row in rows),
        }
    finally:
        connection.close()


def uscode_section(title: str, section: str) -> dict[str, Any] | None:
    connection = uscode_connect()
    if connection is None:
        return None
    try:
        row = connection.execute(
            "SELECT * FROM sections WHERE title = ? AND section = ?", (title, section)
        ).fetchone()
        if not row:
            return None
        result = uscode_result(row)
        result["text"] = row["text"] or ""
        return result
    finally:
        connection.close()


def rules_available() -> bool:
    return RULES_DB.exists() and RULES_DB.stat().st_size > 100_000


def rules_connect() -> sqlite3.Connection | None:
    if not rules_available():
        return None
    connection = sqlite3.connect(RULES_DB)
    connection.row_factory = sqlite3.Row
    return connection


def rule_result(row: sqlite3.Row, snippet: str | None = None) -> dict[str, Any]:
    return {
        "id": f"rule-{row['id']}",
        "type": "rule",
        "title": row["heading"] or row["citation"],
        "citation": row["citation"],
        "heading": row["heading"] or "",
        "ruleset": row["ruleset"],
        "rule_number": row["rule_number"],
        "snippet": snippet or truncate_text(row["text"] or "", 500),
        "source": "Federal Court Rules (U.S. Code appendices)",
        "source_url": row["source_url"],
        "jurisdiction": "Federal",
        "release": row["release"],
        "license": "U.S. government work",
    }


def search_forms(query: str, limit: int = 4) -> list[dict[str, Any]]:
    tokens = [token for token in re.split(r"[^a-z0-9]+", query.lower()) if len(token) > 1]
    if not tokens:
        return []
    scored = []
    for entry in COURT_FORMS:
        haystack = f"{entry.get('title', '')} {entry.get('citation', '')}".lower()
        score = sum(3 for token in tokens if token in haystack)
        if score:
            scored.append((score, entry))
    scored.sort(key=lambda pair: (-pair[0], pair[1]["title"]))
    return [dict(entry) for _, entry in scored[:limit]]


def rules_search(query: str, page: int = 1, per_page: int = 8) -> dict[str, Any]:
    forms = search_forms(query, 50)
    page_forms = forms[:4] if page == 1 else []
    connection = rules_connect()
    if connection is None:
        return {"results": page_forms, "total": len(forms), "available": bool(forms)}
    try:
        tokens = [token for token in re.split(r"[^a-z0-9]+", query.lower()) if len(token) > 1]
        if not tokens:
            return {"results": page_forms, "total": len(forms), "available": True}
        match_query = " OR ".join(f'"{token}"' for token in tokens[:12])
        offset = max(0, page - 1) * per_page
        total = connection.execute(
            "SELECT COUNT(*) FROM rules_fts WHERE rules_fts MATCH ?", (match_query,)
        ).fetchone()[0]
        rows = connection.execute(
            """
            SELECT rules.*, snippet(rules_fts, 2, '', '', '…', 26) AS match_snippet,
                   bm25(rules_fts, 5.0, 8.0, 1.0) AS rank
            FROM rules_fts
            JOIN rules ON rules.id = rules_fts.rowid
            WHERE rules_fts MATCH ?
            ORDER BY rank
            LIMIT ? OFFSET ?
            """,
            (match_query, per_page, offset),
        ).fetchall()
        return {
            "results": [rule_result(row, clean_text(row["match_snippet"])) for row in rows] + page_forms,
            "total": total + len(forms),
            "available": True,
        }
    except sqlite3.Error:
        return {"results": page_forms, "total": len(forms), "available": bool(forms)}
    finally:
        connection.close()


def rule_by_id(rule_id: str) -> dict[str, Any] | None:
    connection = rules_connect()
    if connection is None:
        return None
    try:
        numeric = re.sub(r"^rule-", "", rule_id)
        if not numeric.isdigit():
            return None
        row = connection.execute("SELECT * FROM rules WHERE id = ?", (int(numeric),)).fetchone()
        if not row:
            return None
        result = rule_result(row)
        result["text"] = row["text"] or ""
        return result
    finally:
        connection.close()


def citation_network_available() -> bool:
    return CITATIONS_DB.exists() and CITATIONS_DB.stat().st_size > 1_000_000


def cited_by(path: str, limit: int = 12) -> dict[str, Any]:
    if not citation_network_available():
        return {"total": 0, "cases": [], "available": False}
    connection = sqlite3.connect(CITATIONS_DB)
    connection.row_factory = sqlite3.Row
    try:
        total = connection.execute(
            "SELECT COUNT(*) FROM edges WHERE cited_path = ?", (path,)
        ).fetchone()[0]
        rows = connection.execute(
            """
            SELECT cases.path, cases.title, cases.citation, cases.decision_date, edges.cited_cite
            FROM edges
            JOIN cases ON cases.path = edges.citing_path
            WHERE edges.cited_path = ?
            ORDER BY cases.decision_date DESC
            LIMIT ?
            """,
            (path, limit),
        ).fetchall()
        return {
            "total": total,
            "available": True,
            "cases": [
                {
                    "path": row["path"],
                    "title": row["title"] or row["citation"] or row["path"],
                    "citation": row["citation"] or "",
                    "decision_date": row["decision_date"],
                    "cited_as": row["cited_cite"],
                }
                for row in rows
            ],
        }
    except sqlite3.Error:
        return {"total": 0, "cases": [], "available": False}
    finally:
        connection.close()


def find_state_citations(text: str, limit: int = 10) -> list[dict[str, Any]]:
    compact = re.sub(r"[^a-z0-9]", "", text.lower())
    candidates = []
    for pattern, reporter in REPORTER_CITATION_PATTERNS:
        short = reporter.get("short_name") or ""
        short_key = re.sub(r"[^a-z0-9]", "", short.lower())
        if not short_key or short_key not in compact:
            continue
        for match in pattern.finditer(text):
            candidates.append(
                (
                    match.start(),
                    match.end(),
                    reporter,
                    int(match.group(1)),
                    int(match.group(2)),
                    match.group(0),
                )
            )
    candidates.sort(key=lambda item: (item[0], -(item[1] - item[0])))
    results = []
    occupied: list[tuple[int, int]] = []
    for start, end, reporter, volume, page, raw in candidates:
        if any(not (end <= used_start or start >= used_end) for used_start, used_end in occupied):
            continue
        occupied.append((start, end))
        results.append(
            {
                "reporter": reporter,
                "slug": reporter["slug"],
                "short_name": reporter.get("short_name") or reporter["slug"],
                "volume": volume,
                "page": page,
                "input": raw,
            }
        )
        if len(results) >= limit:
            break
    return results


async def resolve_reporter_citation(request: Request, reporter: dict[str, Any], volume: int, page: int) -> dict[str, Any] | None:
    slug = reporter["slug"]
    volume_text = str(volume)
    folders = reporter.get("volumes") or []
    folder = volume_text if volume_text in folders else next(
        (value for value in folders if value.lstrip("0") == volume_text),
        volume_text,
    )
    cache_key = f"reportercite:{slug}:{folder}:{page}"
    cached = cache_get(cache_key)
    if cached is not None:
        return cached
    file_stem = f"{page:04d}-01"
    path = f"/{slug}/{folder}/{file_stem}"
    try:
        data = await fetch_json(
            request,
            f"https://static.case.law/{slug}/{folder}/cases/{file_stem}.json",
            ttl=60 * 60 * 24,
        )
        return cache_set(cache_key, normalize_cap_case(data, path), 60 * 60 * 24)
    except httpx.HTTPError:
        pass
    try:
        metadata = await fetch_json(
            request,
            f"https://static.case.law/{slug}/{folder}/CasesMetadata.json",
            ttl=60 * 60 * 24,
        )
    except httpx.HTTPError:
        return None
    match = next((item for item in metadata if str(item.get("first_page")) == str(page)), None)
    if not match or not match.get("file_name"):
        return None
    try:
        data = await fetch_json(
            request,
            f"https://static.case.law/{slug}/{folder}/cases/{match['file_name']}.json",
            ttl=60 * 60 * 24,
        )
    except httpx.HTTPError:
        return None
    return cache_set(cache_key, normalize_cap_case(data, f"/{slug}/{folder}/{match['file_name']}"), 60 * 60 * 24)


def case_public_url(path: str) -> str:
    match = re.fullmatch(r"/([a-z0-9-]+)/(\d{1,3})/(\d{4})-\d{2}", path)
    if not match:
        return "https://case.law/"
    reporter, volume_text, page_text = match.groups()
    volume = int(volume_text)
    if reporter == "us" and volume >= 569:
        return f"https://www.govinfo.gov/content/pkg/USREPORTS-{volume}/pdf/USREPORTS-{volume}.pdf"
    return f"https://static.case.law/{reporter}/{volume}/case-pdfs/{page_text}-{path.rsplit('-', 1)[-1]}.pdf"


def normalize_cap_case(data: dict[str, Any], path: str, include_text: bool = True) -> dict[str, Any]:
    citations = data.get("citations") or []
    official = next((c.get("cite") for c in citations if c.get("type") == "official"), None)
    if not official:
        official = next((c.get("cite") for c in citations if c.get("cite")), "")
    casebody = data.get("casebody") or {}
    opinions = []
    if include_text:
        for opinion in casebody.get("opinions") or []:
            opinions.append(
                {
                    "type": opinion.get("type") or "opinion",
                    "author": clean_text(opinion.get("author")),
                    "text": opinion.get("text") or "",
                }
            )
    authorities = []
    seen = set()
    for ref in data.get("cites_to") or []:
        cite = ref.get("cite")
        if not cite or cite in seen:
            continue
        seen.add(cite)
        ref_path = next(
            (p for p in ref.get("case_paths") or [] if re.fullmatch(r"/us/\d{1,3}/\d{4}-\d{2}", p)),
            None,
        )
        authorities.append({"citation": cite, "path": ref_path})
        if len(authorities) >= 30:
            break
    volume = path.split("/")[2]
    return {
        "id": f"cap-{data.get('id')}",
        "type": "case",
        "title": data.get("name_abbreviation") or clean_text(data.get("name")).title(),
        "full_name": clean_text(data.get("name")),
        "citation": official,
        "court": (data.get("court") or {}).get("name") or "Supreme Court of the United States",
        "decision_date": data.get("decision_date"),
        "year": int((data.get("decision_date") or "0")[:4] or 0),
        "path": path,
        "volume": int(volume),
        "source": "Harvard Caselaw Access Project",
        "source_url": case_public_url(path),
        "record_url": f"https://static.case.law/us/{volume}/cases/{path.rsplit('/', 1)[-1]}.json",
        "word_count": (data.get("analysis") or {}).get("word_count"),
        "opinions": opinions,
        "authorities": authorities,
    }


async def fetch_json(request: Request, url: str, *, params: dict[str, Any] | None = None, ttl: int = CACHE_TTL) -> Any:
    cache_key = "json:" + hashlib.sha256((url + repr(sorted((params or {}).items()))).encode()).hexdigest()
    cached = cache_get(cache_key)
    if cached is not None:
        return cached
    response = await request.app.state.http.get(url, params=params)
    response.raise_for_status()
    data = response.json()
    return cache_set(cache_key, data, ttl)


async def fetch_text(request: Request, url: str, *, params: dict[str, Any] | None = None, ttl: int = CACHE_TTL) -> str:
    cache_key = "text:" + hashlib.sha256((url + repr(sorted((params or {}).items()))).encode()).hexdigest()
    cached = cache_get(cache_key)
    if cached is not None:
        return cached
    response = await request.app.state.http.get(url, params=params)
    response.raise_for_status()
    return cache_set(cache_key, response.text, ttl)


async def resolve_us_citation(request: Request, volume: int, page: int) -> dict[str, Any] | None:
    if volume < 1 or volume > 999 or page < 1 or page > 9999:
        return None
    cache_key = f"uscite:{volume}:{page}"
    cached = cache_get(cache_key)
    if cached is not None:
        return cached

    direct_path = f"/us/{volume}/{page:04d}-01"
    direct_url = f"https://static.case.law/us/{volume}/cases/{page:04d}-01.json"
    try:
        data = await fetch_json(request, direct_url, ttl=60 * 60 * 24)
        return cache_set(cache_key, normalize_cap_case(data, direct_path), 60 * 60 * 24)
    except httpx.HTTPError:
        pass

    try:
        metadata = await fetch_json(
            request,
            f"https://static.case.law/us/{volume}/CasesMetadata.json",
            ttl=60 * 60 * 24,
        )
    except httpx.HTTPError:
        return None

    match = next((item for item in metadata if str(item.get("first_page")) == str(page)), None)
    if not match or not match.get("file_name"):
        return None
    path = f"/us/{volume}/{match['file_name']}"
    try:
        data = await fetch_json(
            request,
            f"https://static.case.law/us/{volume}/cases/{match['file_name']}.json",
            ttl=60 * 60 * 24,
        )
    except httpx.HTTPError:
        return None
    result = normalize_cap_case(data, path)
    return cache_set(cache_key, result, 60 * 60 * 24)


def search_curated_cases(query: str) -> list[dict[str, Any]]:
    tokens = [token for token in re.split(r"[^a-z0-9]+", query.lower()) if len(token) > 1]
    if not tokens:
        return []
    stop = {"the", "and", "for", "with", "from", "case", "cases", "law", "legal", "what", "when", "does", "have", "that"}
    tokens = [token for token in tokens if token not in stop] or tokens
    scored: list[tuple[int, dict[str, Any]]] = []
    for case in ALL_CURATED_CASES:
        name = case["name"].lower()
        citation = case["citation"].lower()
        topics = " ".join(case.get("topics") or []).lower()
        holding_value = case.get("holding") or ""
        if isinstance(holding_value, list):
            holding_value = " ".join(str(part) for part in holding_value)
        holding = str(holding_value).lower()
        score = 0
        for token in tokens:
            if token in name:
                score += 8
            if token in citation:
                score += 10
            if token in topics:
                score += 5
            if token in holding:
                score += 2
        if score:
            scored.append((score, case))
    scored.sort(key=lambda pair: (-pair[0], -(pair[1].get("year") or 0)))
    results = []
    for _, case in scored[:12]:
        results.append(
            {
                "id": case["id"],
                "type": "case",
                "title": case["name"],
                "citation": case["citation"],
                "court": case.get("court"),
                "decision_date": case.get("decision_date"),
                "year": case.get("year"),
                "snippet": case.get("holding") or "",
                "topics": case.get("topics") or [],
                "path": case.get("path"),
                "source": case.get("source") or ("Harvard Caselaw Access Project" if case.get("path") else "Supreme Court of the United States"),
                "source_url": case.get("source_url") or case_public_url(case["path"]),
                "curated": True,
            }
        )
    return results


async def search_ecfr(request: Request, query: str, page: int, per_page: int = 8) -> dict[str, Any]:
    data = await fetch_json(
        request,
        "https://www.ecfr.gov/api/search/v1/results",
        params={"query": query, "per_page": per_page, "page": page},
        ttl=60 * 15,
    )
    results = []
    for item in data.get("results") or []:
        hierarchy = item.get("hierarchy") or {}
        headings = item.get("headings") or {}
        title = hierarchy.get("title")
        section = hierarchy.get("section")
        part = hierarchy.get("part")
        if not title:
            continue
        if section:
            citation = f"{title} C.F.R. § {section}"
            url = f"https://www.ecfr.gov/current/title-{title}/section-{section}"
        elif part:
            citation = f"{title} C.F.R. Part {part}"
            url = f"https://www.ecfr.gov/current/title-{title}/part-{part}"
        else:
            citation = f"Title {title} C.F.R."
            url = f"https://www.ecfr.gov/current/title-{title}"
        heading = clean_text(headings.get("section") or headings.get("part") or headings.get("title"))
        results.append(
            {
                "id": f"ecfr-{title}-{section or part or hierarchy.get('chapter')}-{item.get('starts_on')}",
                "type": "regulation",
                "title": heading or citation,
                "citation": citation,
                "decision_date": item.get("starts_on"),
                "agency": clean_text(headings.get("chapter") or headings.get("title")),
                "snippet": clean_text(item.get("full_text_excerpt")),
                "source": "Electronic Code of Federal Regulations",
                "source_url": url,
                "hierarchy": hierarchy,
                "content_type": item.get("type"),
            }
        )
    meta = data.get("meta") or {}
    return {"results": results, "total": int(meta.get("total_count") or len(results))}


async def search_federal_register(request: Request, query: str, page: int, per_page: int = 8) -> dict[str, Any]:
    data = await fetch_json(
        request,
        "https://www.federalregister.gov/api/v1/documents.json",
        params={
            "per_page": per_page,
            "page": page,
            "conditions[term]": query,
            "order": "relevance",
        },
        ttl=60 * 15,
    )
    results = []
    for item in data.get("results") or []:
        agencies = [a.get("name") for a in item.get("agencies") or [] if a.get("name")]
        results.append(
            {
                "id": f"fr-{item.get('document_number')}",
                "type": "register",
                "title": item.get("title") or "Federal Register document",
                "citation": f"{item.get('type') or 'Document'} · {item.get('document_number')}",
                "decision_date": item.get("publication_date"),
                "agency": ", ".join(agencies[:2]),
                "snippet": clean_text(item.get("abstract") or item.get("excerpts")),
                "source": "Federal Register",
                "source_url": item.get("html_url"),
                "pdf_url": item.get("pdf_url"),
                "document_number": item.get("document_number"),
            }
        )
    return {"results": results, "total": int(data.get("count") or len(results))}


def search_wex(query: str, limit: int = 4) -> list[dict[str, Any]]:
    tokens = [token for token in re.split(r"[^a-z0-9]+", query.lower()) if len(token) > 1]
    if not tokens:
        return []
    scored = []
    for entry in WEX_ENTRIES:
        title = entry.get("title", "").lower()
        score = sum(5 if token in title else 0 for token in tokens)
        if score:
            scored.append((score, entry))
    scored.sort(key=lambda pair: (-pair[0], pair[1]["title"]))
    results = []
    for _, entry in scored[:limit]:
        item = dict(entry)
        item["snippet"] = "Legal encyclopedia entry from Cornell LII. Open the source to read the definition and related authorities."
        results.append(item)
    return results


def parse_rss_items(xml_text: str, source: str, license_name: str, query: str, limit: int = 2) -> list[dict[str, Any]]:
    tokens = [token for token in re.split(r"[^a-z0-9]+", query.lower()) if len(token) > 1]
    try:
        root = ET.fromstring(xml_text)
    except ET.ParseError:
        return []
    results = []
    for item in root.findall(".//item"):
        title = clean_text(item.findtext("title"))
        link = clean_text(item.findtext("link"))
        description = clean_text(item.findtext("description"))
        haystack = f"{title} {description}".lower()
        if tokens and not any(token in haystack for token in tokens):
            continue
        results.append(
            {
                "id": f"{source.lower().replace(' ', '-')}-{abs(hash(link or title))}",
                "type": "secondary",
                "title": title or "Untitled resource",
                "citation": source,
                "source": source,
                "source_url": link,
                "snippet": description or "Open the source to read this resource.",
                "license": license_name,
                "jurisdiction": "General",
                "decision_date": clean_text(item.findtext("pubDate")),
            }
        )
        if len(results) >= limit:
            break
    return results


async def secondary_search(request: Request, query: str, page: int = 1, per_page: int = 12) -> dict[str, Any]:
    async def wikipedia() -> list[dict[str, Any]]:
        data = await fetch_json(
            request,
            "https://en.wikipedia.org/w/api.php",
            params={"action": "query", "list": "search", "srsearch": query, "format": "json", "srlimit": 3},
            ttl=60 * 30,
        )
        results = []
        for item in (data.get("query") or {}).get("search") or []:
            title = item.get("title") or ""
            results.append(
                {
                    "id": f"wikipedia-{item.get('pageid')}",
                    "type": "secondary",
                    "title": title,
                    "citation": "Wikipedia",
                    "source": "Wikipedia",
                    "source_url": f"https://en.wikipedia.org/wiki/{title.replace(' ', '_')}",
                    "snippet": clean_text(item.get("snippet")),
                    "license": "CC BY-SA 4.0",
                    "jurisdiction": "General",
                }
            )
        return results

    async def stackexchange() -> list[dict[str, Any]]:
        data = await fetch_json(
            request,
            "https://api.stackexchange.com/2.3/search/advanced",
            params={
                "order": "desc",
                "sort": "relevance",
                "q": query,
                "site": "law",
                "filter": "withbody",
                "pagesize": 3,
            },
            ttl=60 * 30,
        )
        results = []
        for item in data.get("items") or []:
            title = html.unescape(item.get("title") or "")
            results.append(
                {
                    "id": f"law-stack-{item.get('question_id')}",
                    "type": "secondary",
                    "title": title,
                    "citation": "Law Stack Exchange",
                    "source": "Law Stack Exchange",
                    "source_url": item.get("link"),
                    "snippet": clean_text(item.get("body"))[:500],
                    "license": item.get("content_license") or "CC BY-SA",
                    "jurisdiction": "General",
                }
            )
        return results

    async def openalex() -> list[dict[str, Any]]:
        data = await fetch_json(
            request,
            "https://api.openalex.org/works",
            params={
                "filter": f"title.search:{query},concepts.id:C199539241,is_oa:true",
                "per-page": 3,
                "select": "id,doi,title,publication_year,open_access,best_oa_location,primary_location",
            },
            ttl=60 * 30,
        )
        results = []
        for item in data.get("results") or []:
            location = item.get("best_oa_location") or item.get("primary_location") or {}
            source = ((location.get("source") or {}).get("display_name")) or "OpenAlex"
            results.append(
                {
                    "id": f"openalex-{str(item.get('id')).rsplit('/', 1)[-1]}",
                    "type": "secondary",
                    "title": item.get("title") or "Open-access legal scholarship",
                    "citation": item.get("doi") or "OpenAlex",
                    "source": source,
                    "source_url": location.get("landing_page_url") or item.get("doi") or item.get("id"),
                    "snippet": f"Open-access legal scholarship · {source} · {item.get('publication_year') or 'date unavailable'}",
                    "license": location.get("license") or "Open access",
                    "jurisdiction": "General",
                }
            )
        return results

    async def openstax() -> list[dict[str, Any]]:
        data = await fetch_json(
            request,
            "https://openstax.org/apps/cms/api/v2/pages/",
            params={
                "type": "books.Book",
                "search": query,
                "fields": "title,license_name,license_version,license_url",
            },
            ttl=60 * 60,
        )
        results = []
        for item in data.get("items") or []:
            meta = item.get("meta") or {}
            license_name = " ".join(
                str(part) for part in [item.get("license_name"), item.get("license_version")] if part
            )
            results.append(
                {
                    "id": f"openstax-{item.get('id')}",
                    "type": "secondary",
                    "title": item.get("title") or "OpenStax textbook",
                    "citation": "OpenStax",
                    "source": "OpenStax",
                    "source_url": meta.get("html_url") or meta.get("detail_url"),
                    "snippet": "Open textbook with licensing metadata supplied by OpenStax.",
                    "license": license_name or "Open license",
                    "jurisdiction": "General",
                }
            )
        return results

    async def open_textbooks() -> list[dict[str, Any]]:
        data = await fetch_json(
            request,
            "https://open.umn.edu/opentextbooks/subjects/11.json",
            params={"q": query},
            ttl=60 * 60 * 24,
        )
        tokens = [token for token in re.split(r"[^a-z0-9]+", query.lower()) if len(token) > 1]
        results = []
        for item in data.get("data") or []:
            haystack = f"{item.get('title', '')} {item.get('description', '')}".lower()
            if tokens and not any(token in haystack for token in tokens):
                continue
            results.append(
                {
                    "id": f"otl-{item.get('id')}",
                    "type": "secondary",
                    "title": item.get("title") or "Open textbook",
                    "citation": "Open Textbook Library",
                    "source": "Open Textbook Library",
                    "source_url": item.get("url") or f"https://open.umn.edu/opentextbooks/textbooks/{item.get('id')}",
                    "snippet": clean_text(item.get("description"))[:500],
                    "license": item.get("license") or "Open license",
                    "jurisdiction": "General",
                }
            )
            if len(results) >= 2:
                break
        return results

    async def fjc_guides() -> list[dict[str, Any]]:
        text = await fetch_text(request, "https://www.fjc.gov/rss.xml", ttl=60 * 60)
        return parse_rss_items(text, "Federal Judicial Center", "U.S. government work / public domain unless noted", query, 2)

    async def cali_books() -> list[dict[str, Any]]:
        text = await fetch_text(request, "https://www.cali.org/rss.xml", ttl=60 * 60)
        return parse_rss_items(text, "CALI eLangdell", "Creative Commons (title-specific)", query, 2)

    tasks = [
        asyncio.to_thread(search_wex, query, 4),
        wikipedia(),
        stackexchange(),
        openalex(),
        openstax(),
        open_textbooks(),
        fjc_guides(),
        cali_books(),
    ]
    gathered = await asyncio.gather(*tasks, return_exceptions=True)
    combined: list[dict[str, Any]] = []
    for result in gathered:
        if isinstance(result, list):
            combined.extend(result)
    total = len(combined)
    start = max(0, page - 1) * per_page
    return {"results": combined[start : start + per_page], "total": total, "available": True}


def detect_state(query: str) -> dict[str, Any] | None:
    lowered = query.lower()
    for entry in STATE_DIRECTORY:
        if re.search(rf"\b{re.escape(entry['name'].lower())}\b", lowered):
            return entry
    for entry in STATE_DIRECTORY:
        if re.search(rf"\b{re.escape(entry['code'])}\b", query):
            return entry
    return None


def state_directory_results(query: str, limit: int = 4) -> list[dict[str, Any]]:
    tokens = [token for token in re.split(r"[^a-z0-9]+", query.lower()) if len(token) > 1]
    if not tokens:
        return []
    scored = []
    for entry in STATE_DIRECTORY:
        name = entry["name"].lower()
        score = sum(4 for token in tokens if token in name)
        if score:
            scored.append((score, entry))
    scored.sort(key=lambda pair: pair[1]["name"])
    results = []
    for _, entry in scored[:limit]:
        results.append(
            {
                "id": f"state-dir-{entry['code']}",
                "type": "state_statute",
                "title": f"{entry['name']} official laws and court rules",
                "citation": f"{entry['name']} ({entry['code']})",
                "source": "Cornell LII state-law directory",
                "source_url": entry.get("statutes_url") or entry.get("source_directory"),
                "court_rules_url": entry.get("court_rules_url"),
                "regulations_url": entry.get("regulations_url"),
                "snippet": "Official state code, constitution, regulations, legislature, and court-rules links.",
                "jurisdiction": entry["name"],
                "state": entry["code"],
                "license": "Public legal sources; see each jurisdiction",
            }
        )
    return results


def state_code_results(query: str, limit: int = 4) -> list[dict[str, Any]]:
    tokens = [token for token in re.split(r"[^a-z0-9]+", query.lower()) if len(token) > 1]
    if not tokens:
        return []
    scored = []
    for entry in STATE_CODES:
        name = entry.get("name", "").lower()
        score = sum(4 for token in tokens if token in name)
        if score:
            scored.append((score, entry))
    scored.sort(key=lambda pair: pair[1]["name"])
    results = []
    for _, entry in scored[:limit]:
        results.append(
            {
                "id": f"state-code-{entry['id']}",
                "type": "state_statute",
                "title": entry["name"],
                "citation": f"{entry['state_name']} · {entry.get('publisher') or 'state code'}",
                "source": "Open Legal Codes",
                "source_url": entry.get("source_url") or entry.get("api_url"),
                "snippet": f"{entry.get('status', 'available').title()} state-code catalog. Open the source or search its text through Citelaw.",
                "jurisdiction": entry["state_name"],
                "state": entry["state"],
                "license": "See originating jurisdiction",
            }
        )
    return results


async def state_law_search(request: Request, query: str, page: int = 1, per_page: int = 12) -> dict[str, Any]:
    state = detect_state(query)
    directory = state_directory_results(query)
    catalog = state_code_results(query)
    params: dict[str, Any] = {"q": query}
    if state:
        params["state"] = state["code"]
    api_results: list[dict[str, Any]] = []
    try:
        data = await fetch_json(
            request,
            "https://openlegalcodes.org/api/v1/search",
            params=params,
            ttl=60 * 15,
        )
        for item in (data.get("data") or {}).get("results") or []:
            jurisdiction_name = item.get("jurisdictionName") or "State/local jurisdiction"
            number = item.get("num") or ""
            heading = item.get("heading") or ""
            title = heading or number or jurisdiction_name
            url = item.get("url") or ""
            if url.startswith("/"):
                url = f"https://openlegalcodes.org{url}"
            api_results.append(
                {
                    "id": f"olc-{item.get('jurisdictionId')}-{item.get('path')}",
                    "type": "state_statute",
                    "title": title,
                    "citation": f"{jurisdiction_name} · {number}" if number else jurisdiction_name,
                    "source": "Open Legal Codes",
                    "source_url": url,
                    "snippet": clean_text(item.get("snippet")),
                    "jurisdiction": state["name"] if state else jurisdiction_name,
                    "state": state["code"] if state else item.get("jurisdictionId", "")[:2].upper(),
                    "license": "See originating jurisdiction",
                }
            )
    except (httpx.HTTPError, ValueError, KeyError):
        pass
    combined = directory + catalog + api_results
    total = len(combined)
    start = max(0, page - 1) * per_page
    return {"results": combined[start : start + per_page], "total": total, "available": True, "state": state}


async def docket_search(request: Request, query: str, page: int = 1, per_page: int = 8) -> dict[str, Any]:
    safe_query = query.replace('"', " ")
    params = {
        "q": f"collection:usfederalcourts AND (title:({safe_query}) OR description:({safe_query}))",
        "fl[]": ["identifier", "title", "description", "date", "creator"],
        "rows": per_page,
        "page": page,
        "output": "json",
    }
    results: list[dict[str, Any]] = []
    total = 0
    try:
        data = await fetch_json(request, "https://archive.org/advancedsearch.php", params=params, ttl=60 * 30)
        response = data.get("response") or {}
        total = int(response.get("numFound") or 0)
        for item in response.get("docs") or []:
            identifier = item.get("identifier") or ""
            title = clean_text(item.get("title")) or identifier
            description = clean_text(item.get("description"))
            results.append(
                {
                    "id": f"recap-{identifier}",
                    "type": "docket",
                    "title": title,
                    "citation": identifier,
                    "source": "RECAP / Internet Archive",
                    "source_url": f"https://archive.org/details/{identifier}",
                    "snippet": description or "Federal court docket record preserved by RECAP.",
                    "decision_date": item.get("date"),
                    "jurisdiction": "Federal",
                    "license": "Public court records; see source",
                }
            )
    except (httpx.HTTPError, ValueError, KeyError):
        pass
    return {"results": results, "total": total, "available": True}


def build_digest(
    query: str,
    cases: list[dict[str, Any]],
    regulations: list[dict[str, Any]],
    register: list[dict[str, Any]],
    statutes: list[dict[str, Any]] | None = None,
    state_law: list[dict[str, Any]] | None = None,
    secondary: list[dict[str, Any]] | None = None,
    rules: list[dict[str, Any]] | None = None,
    dockets: list[dict[str, Any]] | None = None,
) -> dict[str, Any]:
    points = []
    for case in cases[:2]:
        detail = case.get("snippet") or "Primary case-law result."
        points.append({"text": f"{case['title']}, {case['citation']}. {detail}", "url": case.get("source_url"), "kind": "Case"})
    for statute in (statutes or [])[:2]:
        detail = statute.get("snippet") or statute.get("title") or "Federal statutory authority."
        points.append({"text": f"{statute['citation']} — {detail}", "url": statute.get("source_url"), "kind": "Statute"})
    for item in (state_law or [])[:1]:
        detail = item.get("snippet") or item.get("title") or "State or local legal material."
        points.append({"text": f"{item['title']} — {detail}", "url": item.get("source_url"), "kind": "State/local law"})
    for reg in regulations[:2]:
        detail = reg.get("snippet") or reg.get("title") or "Current federal regulation."
        points.append({"text": f"{reg['citation']} — {detail}", "url": reg.get("source_url"), "kind": "Regulation"})
    for doc in register[:1]:
        detail = doc.get("snippet") or doc.get("title")
        points.append({"text": f"{doc['title']} ({doc.get('decision_date') or 'date unavailable'}). {detail}", "url": doc.get("source_url"), "kind": "Federal Register"})
    for rule in (rules or [])[:1]:
        points.append({"text": f"{rule['title']} — {rule.get('snippet') or 'Court rule or form.'}", "url": rule.get("source_url"), "kind": "Court rule"})
    for item in (secondary or [])[:1]:
        points.append({"text": f"{item['title']} — {item.get('snippet') or 'Secondary source.'}", "url": item.get("source_url"), "kind": "Secondary source"})
    for docket in (dockets or [])[:1]:
        points.append({"text": f"{docket['title']} — {docket.get('snippet') or 'Federal docket.'}", "url": docket.get("source_url"), "kind": "Docket"})
    if not points:
        summary = f"No matching primary-law records were found for “{query}”. Try a broader phrase or a specific citation."
    else:
        summary = f"Top primary-law matches for “{query}”. Open each source to read the underlying authority and confirm how it applies to your facts."
    return {"mode": "extractive", "summary": summary, "points": points}


async def run_search(request: Request, query: str, source: str, page: int) -> dict[str, Any]:
    cases: list[dict[str, Any]] = []
    statutes: list[dict[str, Any]] = []
    state_law: list[dict[str, Any]] = []
    regulations: list[dict[str, Any]] = []
    register: list[dict[str, Any]] = []
    secondary: list[dict[str, Any]] = []
    rules: list[dict[str, Any]] = []
    dockets: list[dict[str, Any]] = []
    counts = {"cases": 0, "statutes": 0, "state_law": 0, "regulations": 0, "register": 0, "secondary": 0, "rules": 0, "dockets": 0}
    warnings: list[str] = []

    tasks: dict[str, Any] = {}
    if source in {"all", "cases"}:
        tasks["cases"] = asyncio.create_task(asyncio.to_thread(search_curated_cases, query))
        citation_match = re.search(r"\b(\d{1,3})\s+U\.\s?S\.\s+(\d{1,4})\b", query, re.I)
        if citation_match:
            tasks["citation"] = asyncio.create_task(
                resolve_us_citation(request, int(citation_match.group(1)), int(citation_match.group(2)))
            )
        state_citation_matches = find_state_citations(query, 1)
        if state_citation_matches:
            state_citation = state_citation_matches[0]
            tasks["state_citation"] = asyncio.create_task(
                resolve_reporter_citation(
                    request,
                    state_citation["reporter"],
                    state_citation["volume"],
                    state_citation["page"],
                )
            )
    if source in {"all", "statutes"}:
        tasks["statutes"] = asyncio.create_task(asyncio.to_thread(uscode_search, query, page))
    if source in {"all", "state_law"}:
        tasks["state_law"] = asyncio.create_task(state_law_search(request, query, page))
    if source in {"all", "rules"}:
        tasks["rules"] = asyncio.create_task(asyncio.to_thread(rules_search, query, page))
    if source in {"all", "secondary"}:
        tasks["secondary"] = asyncio.create_task(secondary_search(request, query, page))
    if source in {"all", "dockets"}:
        tasks["dockets"] = asyncio.create_task(docket_search(request, query, page))
    if source in {"all", "regulations"}:
        tasks["regulations"] = asyncio.create_task(search_ecfr(request, query, page))
    if source in {"all", "register"}:
        tasks["register"] = asyncio.create_task(search_federal_register(request, query, page))

    for name, task in tasks.items():
        try:
            value = await task
            if name == "cases":
                cases = value
                counts["cases"] = len(cases)
            elif name == "citation":
                if value and not any(c.get("citation") == value.get("citation") for c in cases):
                    cases.insert(
                        0,
                        {
                            "id": value["id"],
                            "type": "case",
                            "title": value["title"],
                            "citation": value["citation"],
                            "court": value["court"],
                            "decision_date": value["decision_date"],
                            "year": value["year"],
                            "snippet": f"Full opinion available from {value['source']}.",
                            "path": value["path"],
                            "source": value["source"],
                            "source_url": value["source_url"],
                        },
                    )
                    counts["cases"] = len(cases)
            elif name == "state_citation":
                if value and not any(c.get("citation") == value.get("citation") for c in cases):
                    cases.insert(
                        0,
                        {
                            "id": value["id"],
                            "type": "case",
                            "title": value["title"],
                            "citation": value["citation"],
                            "court": value["court"],
                            "decision_date": value["decision_date"],
                            "year": value["year"],
                            "snippet": f"Full opinion available from {value['source']}.",
                            "path": value["path"],
                            "source": value["source"],
                            "source_url": value["source_url"],
                        },
                    )
                    counts["cases"] = len(cases)
            elif name == "statutes":
                statutes = value["results"]
                counts["statutes"] = value["total"]
            elif name == "state_law":
                state_law = value["results"]
                counts["state_law"] = value["total"]
            elif name == "rules":
                rules = value["results"]
                counts["rules"] = value["total"]
            elif name == "secondary":
                secondary = value["results"]
                counts["secondary"] = value["total"]
            elif name == "dockets":
                dockets = value["results"]
                counts["dockets"] = value["total"]
            elif name == "regulations":
                regulations = value["results"]
                counts["regulations"] = value["total"]
            elif name == "register":
                register = value["results"]
                counts["register"] = value["total"]
        except (httpx.HTTPError, ValueError, KeyError) as exc:
            warnings.append(f"{name}: {type(exc).__name__}")

    return {
        "query": query,
        "source": source,
        "page": page,
        "counts": counts,
        "cases": cases,
        "statutes": statutes,
        "state_law": state_law,
        "regulations": regulations,
        "register": register,
        "secondary": secondary,
        "rules": rules,
        "dockets": dockets,
        "digest": build_digest(query, cases, regulations, register, statutes, state_law, secondary, rules, dockets),
        "warnings": warnings,
    }


class CitationRequest(BaseModel):
    text: str = Field(..., min_length=1, max_length=50_000)


class AskRequest(BaseModel):
    question: str = Field(..., min_length=2, max_length=8000)
    source: str = Field("all", pattern="^(all|cases|statutes|state_law|regulations|register|secondary|rules|dockets)$")
    mode: str = Field("fast", pattern="^(fast|deep|terra|sol|sonnet|haiku|gemini|luna|opus|search)$")
    attachment_ids: list[str] = Field(default_factory=list)
    history: list[dict[str, str]] = Field(default_factory=list)
    jurisdiction: str = Field("United States", max_length=80)


class DraftRequest(BaseModel):
    document_type: str = Field(..., min_length=2, max_length=80)
    title: str = Field(..., min_length=2, max_length=200)
    facts: str = Field(..., min_length=2, max_length=20_000)
    instructions: str = Field("", max_length=8000)
    jurisdiction: str = Field("United States", max_length=120)
    model: str = Field("sol", max_length=20)
    attachment_ids: list[str] = Field(default_factory=list)


class ProjectExport(BaseModel):
    project: dict[str, Any]


class RegisterRequest(BaseModel):
    name: str = Field(..., min_length=1, max_length=80)
    email: str = Field(..., min_length=3, max_length=160)
    password: str = Field(..., min_length=4, max_length=200)


class LoginRequest(BaseModel):
    email: str = Field(..., min_length=3, max_length=160)
    password: str = Field(..., min_length=1, max_length=200)


def normalize_email(value: str) -> str:
    return value.strip().lower()


def hash_password(password: str) -> str:
    salt = secrets.token_bytes(16)
    digest = hashlib.pbkdf2_hmac("sha256", password.encode(), salt, 210_000)
    return f"{salt.hex()}:{digest.hex()}"


def verify_password(password: str, stored: str) -> bool:
    try:
        salt_hex, digest_hex = stored.split(":", 1)
        digest = hashlib.pbkdf2_hmac("sha256", password.encode(), bytes.fromhex(salt_hex), 210_000)
        return secrets.compare_digest(digest.hex(), digest_hex)
    except (ValueError, TypeError):
        return False


def user_public(user: dict[str, Any]) -> dict[str, Any]:
    return {
        "id": user["id"],
        "name": user["name"],
        "email": user["email"],
        "role": user.get("role", "user"),
        "created_at": user["created_at"],
    }


def seed_admin() -> None:
    email = normalize_email(os.getenv("CITELAW_ADMIN_EMAIL", "welch4920@gmail.com"))
    password = os.getenv("CITELAW_ADMIN_PASSWORD", "")
    if not password:
        return
    users = read_store(USERS_INDEX)
    admin = next((user for user in users if user["email"] == email), None)
    if admin:
        admin.update({"role": "admin", "name": os.getenv("CITELAW_ADMIN_NAME", admin["name"])})
        if not verify_password(password, admin["password_hash"]):
            admin["password_hash"] = hash_password(password)
    else:
        users.append(
            {
                "id": uuid.uuid4().hex,
                "name": os.getenv("CITELAW_ADMIN_NAME", "Administrator"),
                "email": email,
                "password_hash": hash_password(password),
                "role": "admin",
                "created_at": datetime.now(timezone.utc).isoformat(),
            }
        )
    write_store(USERS_INDEX, users)


def current_user(request: Request) -> dict[str, Any] | None:
    token = request.cookies.get("citelaw_session")
    if not token:
        return None
    sessions = read_store(SESSIONS_INDEX)
    session = next((item for item in sessions if item.get("token") == token), None)
    if not session:
        return None
    if session.get("expires_at", "") < datetime.now(timezone.utc).isoformat():
        return None
    users = read_store(USERS_INDEX)
    return next((user for user in users if user["id"] == session["user_id"]), None)


def create_session(user: dict[str, Any], response: Response) -> None:
    token = secrets.token_urlsafe(32)
    sessions = [item for item in read_store(SESSIONS_INDEX) if item.get("expires_at", "") > datetime.now(timezone.utc).isoformat()]
    sessions.append(
        {
            "token": token,
            "user_id": user["id"],
            "created_at": datetime.now(timezone.utc).isoformat(),
            "expires_at": (datetime.now(timezone.utc) + __import__("datetime").timedelta(days=30)).isoformat(),
        }
    )
    write_store(SESSIONS_INDEX, sessions)
    response.set_cookie(
        "citelaw_session",
        token,
        max_age=30 * 24 * 60 * 60,
        httponly=True,
        samesite="lax",
        secure=bool(os.getenv("RENDER")),
    )



def read_store(path: Path) -> list[dict[str, Any]]:
    try:
        value = json.loads(path.read_text())
        return value if isinstance(value, list) else []
    except (FileNotFoundError, json.JSONDecodeError, OSError):
        return []


def write_store(path: Path, value: list[dict[str, Any]]) -> None:
    temp = path.with_suffix(path.suffix + ".tmp")
    temp.write_text(json.dumps(value, ensure_ascii=False, indent=2))
    temp.replace(path)


def file_public(meta: dict[str, Any], include_text: bool = False) -> dict[str, Any]:
    out = {key: value for key, value in meta.items() if key not in {"path", "text"}}
    if include_text:
        out["text"] = meta.get("text", "")
    return out


def clean_markdown(value: str) -> str:
    value = re.sub(r"\[\[(?:case|statute|rule|regulation):\s*([^\]]+)\]\]", r"\1", value)
    value = re.sub(r"\[(\d+)\]", "", value)
    value = re.sub(r"^#{1,6}\s*", "", value, flags=re.M)
    value = value.replace("**", "").replace("*", "").replace("`", "")
    return value.strip()


def extract_text(path: Path, ext: str) -> str:
    ext = ext.lower()
    if ext == ".pdf":
        from pypdf import PdfReader

        reader = PdfReader(str(path))
        pages = []
        for page in reader.pages[:200]:
            pages.append(page.extract_text() or "")
        return "\n\n".join(pages)
    if ext == ".docx":
        import docx

        doc = docx.Document(str(path))
        return "\n".join(paragraph.text for paragraph in doc.paragraphs)
    if ext in {".txt", ".md", ".markdown", ".csv", ".rtf", ".html", ".htm"}:
        return path.read_text(errors="ignore")
    return ""


async def attachment_context(ids: list[str]) -> tuple[str, list[dict[str, Any]]]:
    if not ids:
        return "", []
    async with FILE_STORE_LOCK:
        files = read_store(FILES_INDEX)
    selected = [item for item in files if item["id"] in ids]
    chunks: list[str] = []
    used = 0
    for item in selected:
        if used >= MAX_ATTACHMENT_CHARS:
            break
        text = (item.get("text") or "").strip()
        if not text:
            continue
        remaining = MAX_ATTACHMENT_CHARS - used
        excerpt = text[:remaining]
        used += len(excerpt)
        chunks.append(f"ATTACHED FILE: {item['name']}\n{excerpt}")
    context = "\n\n".join(chunks)
    return context, [file_public(item) for item in selected]


def retrieval_sources(retrieval: dict[str, Any]) -> list[dict[str, Any]]:
    source_items: list[dict[str, Any]] = []
    buckets = [
        ("cases", 3, "Case"),
        ("statutes", 3, "Statute"),
        ("state_law", 2, "State/local law"),
        ("rules", 2, "Court rule"),
        ("secondary", 1, "Secondary source"),
        ("dockets", 1, "Docket"),
        ("regulations", 2, "Regulation"),
        ("register", 1, "Federal Register"),
    ]
    for bucket, limit, kind in buckets:
        for item in (retrieval.get(bucket) or [])[:limit]:
            source_items.append(
                {
                    "title": item.get("title"),
                    "citation": item.get("citation"),
                    "url": item.get("source_url"),
                    "text": item.get("snippet") or "",
                    "kind": kind,
                    "type": item.get("type"),
                    "path": item.get("path"),
                }
            )
    return source_items


def build_source_context(sources: list[dict[str, Any]]) -> str:
    return "\n\n".join(
        f"[{index + 1}] {item['kind']}: {item.get('title') or ''} — {item.get('citation') or ''}\n{(item.get('text') or '')[:1800]}"
        for index, item in enumerate(sources)
    )


def ai_key() -> str:
    return os.getenv("OPENROUTER_API_KEY") or os.getenv("CITELAW_AI_API_KEY") or ""


async def call_model(
    request: Request,
    messages: list[dict[str, str]],
    model: str,
    *,
    max_tokens: int = 2400,
    temperature: float = 0.1,
    reasoning: str | None = None,
) -> dict[str, Any]:
    key = ai_key()
    if not key:
        raise HTTPException(status_code=503, detail="No AI provider key is configured.")
    candidates = [model] + [candidate for candidate in MODEL_FALLBACKS if candidate != model]
    errors: list[str] = []
    endpoint = f"{OPENROUTER_BASE}/chat/completions" if not OPENROUTER_BASE.endswith("/chat/completions") else OPENROUTER_BASE
    for candidate in candidates:
        payload: dict[str, Any] = {
            "model": candidate,
            "temperature": temperature,
            "max_tokens": max_tokens,
            "messages": messages,
        }
        if reasoning and candidate.startswith(("openai/gpt-6", "openai/gpt-5")):
            payload["reasoning"] = {"effort": reasoning}
        try:
            response = await request.app.state.http.post(
                endpoint,
                headers={
                    "Authorization": f"Bearer {key}",
                    "Content-Type": "application/json",
                    "HTTP-Referer": str(request.base_url).rstrip("/"),
                    "X-Title": "Citelaw",
                },
                json=payload,
                timeout=150.0,
            )
            if response.status_code >= 400:
                errors.append(f"{candidate}: {response.status_code} {response.text[:180]}")
                continue
            body = response.json()
            message = (body.get("choices") or [{}])[0].get("message") or {}
            answer = message.get("content")
            if not isinstance(answer, str) or not answer.strip():
                errors.append(f"{candidate}: empty response")
                continue
            return {
                "answer": answer.strip(),
                "model": candidate,
                "model_name": next((entry[0] for entry in MODEL_ROSTER.values() if entry[1] == candidate), candidate),
                "provider": body.get("provider") or candidate.split("/")[0],
            }
        except (httpx.HTTPError, ValueError, KeyError) as exc:
            errors.append(f"{candidate}: {type(exc).__name__}")
    raise HTTPException(status_code=502, detail="All configured models failed. " + " | ".join(errors[-3:]))


def message_html(markdown_text: str) -> str:
    escaped = html.escape(markdown_text)
    escaped = re.sub(r"\[\[(?:case|statute|rule|regulation):\s*([^\]]+)\]\]", r"<em>\1</em>", escaped)
    escaped = re.sub(r"\[(\d+)\]", r'<sup class="cite-ref">\1</sup>', escaped)
    escaped = re.sub(r"\*\*(.+?)\*\*", r"<strong>\1</strong>", escaped)
    escaped = re.sub(r"(?<!\*)\*([^*]+)\*(?!\*)", r"<em>\1</em>", escaped)
    blocks = [block.strip() for block in re.split(r"\n{2,}", escaped) if block.strip()]
    out: list[str] = []
    for block in blocks:
        if block.startswith("&gt; "):
            out.append(f"<blockquote>{block[5:]}</blockquote>")
            continue
        if block.startswith("### "):
            out.append(f"<h3>{block[4:]}</h3>")
            continue
        if block.startswith("## "):
            out.append(f"<h2>{block[3:]}</h2>")
            continue
        if block.startswith("# "):
            out.append(f"<h2>{block[2:]}</h2>")
            continue
        lines = block.splitlines()
        if lines and all(re.match(r"^[-*]\s+", line) for line in lines):
            out.append("<ul>" + "".join(f"<li>{re.sub(r'^[-*]\\s+', '', line)}</li>" for line in lines) + "</ul>")
            continue
        if lines and all(re.match(r"^\d+[.)]\s+", line) for line in lines):
            out.append("<ol>" + "".join(f"<li>{re.sub(r'^\\d+[.)]\\s+', '', line)}</li>" for line in lines) + "</ol>")
            continue
        out.append("<p>" + block.replace("\n", "<br>") + "</p>")
    return "\n".join(out)


def build_docx(document: dict[str, Any]) -> bytes:
    import docx
    from docx.enum.text import WD_ALIGN_PARAGRAPH
    from docx.shared import Inches, Pt

    doc = docx.Document()
    section = doc.sections[0]
    section.left_margin = Inches(1)
    section.right_margin = Inches(1)
    section.top_margin = Inches(1)
    section.bottom_margin = Inches(1)
    style = doc.styles["Normal"]
    style.font.name = "Times New Roman"
    style.font.size = Pt(12)
    title = doc.add_paragraph()
    title.alignment = WD_ALIGN_PARAGRAPH.CENTER
    run = title.add_run(document["title"].upper())
    run.bold = True
    run.font.size = Pt(13)
    meta = doc.add_paragraph()
    meta.alignment = WD_ALIGN_PARAGRAPH.CENTER
    meta.add_run(f"{document['document_type']} · {document['jurisdiction']} · {document['created_at'][:10]}")
    doc.add_paragraph()
    for block in re.split(r"\n{2,}", document.get("content") or ""):
        block = block.strip()
        if not block:
            continue
        if block.startswith("## "):
            heading = doc.add_paragraph()
            hr = heading.add_run(block[3:])
            hr.bold = True
            continue
        if block.startswith("# "):
            heading = doc.add_paragraph()
            hr = heading.add_run(block[2:])
            hr.bold = True
            continue
        paragraph = doc.add_paragraph(clean_markdown(block))
        paragraph.paragraph_format.space_after = Pt(6)
    buffer = io.BytesIO()
    doc.save(buffer)
    return buffer.getvalue()


def build_pdf(document: dict[str, Any]) -> bytes:
    from reportlab.lib.pagesizes import LETTER
    from reportlab.lib.styles import ParagraphStyle, getSampleStyleSheet
    from reportlab.lib.units import inch
    from reportlab.platypus import Paragraph, SimpleDocTemplate, Spacer

    buffer = io.BytesIO()
    pdf = SimpleDocTemplate(buffer, pagesize=LETTER, leftMargin=inch, rightMargin=inch, topMargin=inch, bottomMargin=inch)
    styles = getSampleStyleSheet()
    title_style = ParagraphStyle("TitleCenter", parent=styles["Title"], fontName="Times-Bold", fontSize=13, leading=17, alignment=1)
    body_style = ParagraphStyle("BodyLegal", parent=styles["BodyText"], fontName="Times-Roman", fontSize=11, leading=16, spaceAfter=8)
    story = [Paragraph(html.escape(document["title"]), title_style), Spacer(1, 8)]
    story.append(Paragraph(html.escape(f"{document['document_type']} · {document['jurisdiction']} · {document['created_at'][:10]}"), body_style))
    story.append(Spacer(1, 10))
    for block in re.split(r"\n{2,}", document.get("content") or ""):
        block = clean_markdown(block.strip())
        if block:
            story.append(Paragraph(html.escape(block).replace("\n", "<br/>"), body_style))
    pdf.build(story)
    return buffer.getvalue()



@asynccontextmanager
async def lifespan(app: FastAPI):
    seed_admin()
    app.state.http = httpx.AsyncClient(
        timeout=httpx.Timeout(25.0, connect=10.0),
        follow_redirects=True,
        headers={
            "User-Agent": "Citelaw/1.0 (public legal research; contact: local-deployment)",
            "Accept": "application/json",
        },
    )
    yield
    await app.state.http.aclose()


app = FastAPI(
    title="Citelaw API",
    description="Source-grounded legal research over public legal materials.",
    version="1.0.0",
    lifespan=lifespan,
)


@app.middleware("http")
async def security_headers(request: Request, call_next):
    response = await call_next(request)
    response.headers["X-Content-Type-Options"] = "nosniff"
    response.headers["X-Frame-Options"] = "SAMEORIGIN"
    response.headers["Referrer-Policy"] = "strict-origin-when-cross-origin"
    response.headers["Permissions-Policy"] = "camera=(), microphone=(), geolocation=()"
    return response


@app.get("/api/health")
async def health():
    return {
        "status": "ok",
        "service": "citelaw",
        "curated_cases": len(ALL_CURATED_CASES),
        "cap_volumes": 572,
        "case_reporters": len(REPORTERS),
        "uscode_sections": uscode_titles().get("section_count", 0),
        "uscode_titles": len(uscode_titles().get("titles", [])),
        "court_rules": 545 if rules_available() else 0,
        "court_forms": len(COURT_FORMS),
        "state_jurisdictions": len(STATE_DIRECTORY),
        "state_code_catalogs": len(STATE_CODES),
        "cfr_titles": 50,
        "ai_configured": bool(ai_key()),
        "ai_model": MODEL_DEEP,
        "ai_models": {key: value[1] for key, value in MODEL_ROSTER.items()},
    }


@app.get("/api/models")
async def models():
    return {
        "configured": bool(ai_key()),
        "models": [
            {"id": key, "name": name, "model": model, "label": label}
            for key, (name, model, label) in MODEL_ROSTER.items()
            if key not in {"terra", "sol"}
        ],
        "default_fast": "fast",
        "default_deep": "deep",
    }


@app.post("/api/auth/register")
async def register(payload: RegisterRequest):
    email = normalize_email(payload.email)
    if "@" not in email:
        raise HTTPException(status_code=400, detail="Enter a valid email address.")
    users = read_store(USERS_INDEX)
    if any(user["email"] == email for user in users):
        raise HTTPException(status_code=409, detail="An account already exists for that email.")
    user = {
        "id": uuid.uuid4().hex,
        "name": payload.name.strip(),
        "email": email,
        "password_hash": hash_password(payload.password),
        "role": "admin" if email == normalize_email(os.getenv("CITELAW_ADMIN_EMAIL", "")) else "user",
        "created_at": datetime.now(timezone.utc).isoformat(),
    }
    users.append(user)
    write_store(USERS_INDEX, users)
    response = JSONResponse({"user": user_public(user)})
    create_session(user, response)
    return response


@app.post("/api/auth/login")
async def login(payload: LoginRequest):
    email = normalize_email(payload.email)
    users = read_store(USERS_INDEX)
    user = next((item for item in users if item["email"] == email), None)
    if not user or not verify_password(payload.password, user["password_hash"]):
        raise HTTPException(status_code=401, detail="Email or password is incorrect.")
    response = JSONResponse({"user": user_public(user)})
    create_session(user, response)
    return response


@app.post("/api/auth/logout")
async def logout(request: Request):
    token = request.cookies.get("citelaw_session")
    if token:
        sessions = [item for item in read_store(SESSIONS_INDEX) if item.get("token") != token]
        write_store(SESSIONS_INDEX, sessions)
    response = JSONResponse({"signed_out": True})
    response.delete_cookie("citelaw_session")
    return response


@app.get("/api/auth/me")
async def me(request: Request):
    user = current_user(request)
    return {"user": user_public(user) if user else None}


@app.post("/api/files")
async def upload_files(files: list[UploadFile] = File(...)):
    if not files:
        raise HTTPException(status_code=400, detail="Choose at least one file.")
    created: list[dict[str, Any]] = []
    allowed = {".pdf", ".docx", ".txt", ".md", ".markdown", ".csv", ".rtf", ".html", ".htm"}
    for upload in files[:10]:
        ext = Path(upload.filename or "file").suffix.lower()
        if ext not in allowed:
            continue
        blob = await upload.read()
        if len(blob) > MAX_UPLOAD_BYTES:
            continue
        file_id = uuid.uuid4().hex
        target = FILES_DIR / f"{file_id}{ext}"
        target.write_bytes(blob)
        try:
            text = await asyncio.to_thread(extract_text, target, ext)
        except Exception:
            text = ""
        meta = {
            "id": file_id,
            "name": Path(upload.filename or "Untitled").name[:180],
            "ext": ext,
            "size": len(blob),
            "chars": len(text),
            "text": text[:400_000],
            "status": "ready" if text else "stored",
            "created_at": datetime.now(timezone.utc).isoformat(),
        }
        async with FILE_STORE_LOCK:
            store = read_store(FILES_INDEX)
            store.insert(0, meta)
            write_store(FILES_INDEX, store)
        created.append(file_public(meta))
    if not created:
        raise HTTPException(status_code=400, detail="No supported files were uploaded.")
    return {"files": created}


@app.get("/api/files")
async def list_files():
    async with FILE_STORE_LOCK:
        store = read_store(FILES_INDEX)
    return {"files": [file_public(item) for item in store]}


@app.get("/api/files/{file_id}")
async def get_file(file_id: str):
    async with FILE_STORE_LOCK:
        store = read_store(FILES_INDEX)
    item = next((entry for entry in store if entry["id"] == file_id), None)
    if not item:
        raise HTTPException(status_code=404, detail="File not found.")
    return {"file": file_public(item, include_text=True)}


@app.get("/api/files/{file_id}/raw")
async def get_file_raw(file_id: str):
    async with FILE_STORE_LOCK:
        store = read_store(FILES_INDEX)
    item = next((entry for entry in store if entry["id"] == file_id), None)
    if not item:
        raise HTTPException(status_code=404, detail="File not found.")
    path = FILES_DIR / f"{file_id}{item['ext']}"
    if not path.is_file():
        raise HTTPException(status_code=404, detail="Stored file not found.")
    return FileResponse(path, filename=item["name"])


@app.delete("/api/files/{file_id}")
async def delete_file(file_id: str):
    async with FILE_STORE_LOCK:
        store = read_store(FILES_INDEX)
        item = next((entry for entry in store if entry["id"] == file_id), None)
        if not item:
            raise HTTPException(status_code=404, detail="File not found.")
        store = [entry for entry in store if entry["id"] != file_id]
        write_store(FILES_INDEX, store)
    for suffix in [""]:
        path = FILES_DIR / f"{file_id}{item['ext']}{suffix}"
        if path.exists():
            path.unlink()
    return {"deleted": True}


@app.post("/api/chat")
async def chat(request: Request, payload: AskRequest):
    if not ai_rate_allowed(request):
        raise HTTPException(status_code=429, detail="AI rate limit reached. Try again later.")
    question = re.sub(r"\s+", " ", payload.question).strip()
    retrieval = await run_search(request, question, payload.source, 1)
    sources = retrieval_sources(retrieval)
    attached_context, attachments = await attachment_context(payload.attachment_ids)

    mode = payload.mode if payload.mode != "search" else "fast"
    model = MODEL_DEEP if mode in {"deep", "sol"} else MODEL_FAST
    if mode in MODEL_ROSTER and mode not in {"fast", "deep"}:
        model = MODEL_ROSTER[mode][1]

    context_parts = []
    if sources:
        context_parts.append("PUBLIC-LAW SOURCES:\n" + build_source_context(sources))
    if attached_context:
        context_parts.append("USER ATTACHMENTS:\n" + attached_context)
    context = "\n\n".join(context_parts) or "No public source results or attachments were retrieved."

    system = (
        "You are Citelaw, a legal research assistant. Answer from the supplied public-law sources and the user's "
        "attached files only. Cite source records inline as [1], [2]. For legal authorities, use the internal form "
        "[[case: Winter v. NRDC, 555 U.S. 7, 20 (2008)]] or [[rule: Fed. R. Civ. P. 65]] immediately before the "
        "supporting sentence's numeric citation. Never invent an authority, quotation, page, or holding. If the "
        "supplied material is insufficient, say exactly what is missing. Organize longer answers with short Markdown "
        "headings. When the user asks for a court document or draft, produce a complete filing, not a summary. State "
        "that this is legal information, not personalized legal advice."
    )
    messages: list[dict[str, str]] = [{"role": "system", "content": system}]
    for turn in payload.history[-8:]:
        role = turn.get("role")
        content = turn.get("content")
        if role in {"user", "assistant"} and content:
            messages.append({"role": role, "content": str(content)[:6000]})
    messages.append(
        {
            "role": "user",
            "content": f"Jurisdiction: {payload.jurisdiction}\n\nResearch question: {question}\n\n{context}",
        }
    )
    result = await call_model(
        request,
        messages,
        model,
        max_tokens=5200 if mode in {"deep", "sol", "opus"} else 3000,
        reasoning="low" if mode in {"deep", "sol"} else None,
    )
    result.update(
        {
            "mode": mode,
            "sources": sources,
            "attachments": attachments,
            "counts": retrieval.get("counts") or {},
            "html": message_html(result["answer"]),
        }
    )
    return result


@app.post("/api/documents/draft")
async def draft_document(request: Request, payload: DraftRequest):
    if not ai_rate_allowed(request):
        raise HTTPException(status_code=429, detail="AI rate limit reached. Try again later.")
    query = " ".join([payload.document_type, payload.title, payload.facts[:700]]).strip()
    retrieval = await run_search(request, query, "all", 1)
    sources = retrieval_sources(retrieval)
    attached_context, attachments = await attachment_context(payload.attachment_ids)
    model = MODEL_ROSTER.get(payload.model, ("", MODEL_DRAFT, ""))[1]

    court_types = {"motion", "brief", "memo", "memorandum", "complaint", "answer", "declaration", "order", "notice"}
    is_court = any(word in payload.document_type.lower() for word in court_types)
    context = build_source_context(sources) if sources else "No source records retrieved."
    if attached_context:
        context += "\n\nUSER ATTACHMENTS:\n" + attached_context

    system = (
        "You are Citelaw's legal drafting assistant. Draft the complete requested document from the facts and "
        "instructions, grounded in the supplied authorities. Use Bluebook-style citations. Cite sources inline as [1], "
        "[2]. Use [[case: citation]] or [[rule: citation]] next to the proposition. Never invent facts, authorities, "
        "or quotations. Where a fact is missing, insert a bracketed placeholder such as [CASE NUMBER]. If this is a "
        "court filing, include a caption block with court, parties, case number, and document title; then the "
        "introduction, legal standard, argument with headings, and conclusion. End with a signature block containing "
        "placeholders. Produce the full document; do not summarize it."
    )
    user = (
        f"Document type: {payload.document_type}\nTitle: {payload.title}\nJurisdiction: {payload.jurisdiction}\n"
        f"{'Include a formal court caption and signature block.' if is_court else ''}\n\n"
        f"FACTS:\n{payload.facts}\n\nINSTRUCTIONS:\n{payload.instructions or 'None'}\n\n"
        f"AUTHORITIES:\n{context}"
    )
    result = await call_model(
        request,
        [{"role": "system", "content": system}, {"role": "user", "content": user}],
        model,
        max_tokens=6400,
        temperature=0.15,
        reasoning="low" if model.startswith("openai/gpt-6") else None,
    )
    document = {
        "id": uuid.uuid4().hex,
        "title": payload.title.strip(),
        "document_type": payload.document_type.strip(),
        "jurisdiction": payload.jurisdiction.strip(),
        "content": result["answer"],
        "html": message_html(result["answer"]),
        "model": result["model"],
        "model_name": result["model_name"],
        "sources": sources,
        "attachments": attachments,
        "status": "draft",
        "created_at": datetime.now(timezone.utc).isoformat(),
    }
    async with DOC_STORE_LOCK:
        store = read_store(DOCUMENTS_INDEX)
        store.insert(0, document)
        write_store(DOCUMENTS_INDEX, store)
    return {"document": {key: value for key, value in document.items() if key != "content"}, "content": document["content"]}


@app.get("/api/documents")
async def list_documents():
    async with DOC_STORE_LOCK:
        store = read_store(DOCUMENTS_INDEX)
    return {"documents": [{key: value for key, value in item.items() if key not in {"content", "html"}} for item in store]}


@app.get("/api/documents/item/{document_id}")
async def get_document(document_id: str):
    async with DOC_STORE_LOCK:
        store = read_store(DOCUMENTS_INDEX)
    item = next((entry for entry in store if entry["id"] == document_id), None)
    if not item:
        raise HTTPException(status_code=404, detail="Document not found.")
    return {"document": {key: value for key, value in item.items() if key not in {"content", "html"}}, "content": item["content"], "html": item["html"]}


@app.get("/api/documents/{document_id}.docx")
async def download_docx(document_id: str):
    async with DOC_STORE_LOCK:
        store = read_store(DOCUMENTS_INDEX)
    item = next((entry for entry in store if entry["id"] == document_id), None)
    if not item:
        raise HTTPException(status_code=404, detail="Document not found.")
    safe_name = re.sub(r"[^A-Za-z0-9._-]+", "-", item["title"]).strip("-")[:80] or "document"
    return Response(
        build_docx(item),
        media_type="application/vnd.openxmlformats-officedocument.wordprocessingml.document",
        headers={"Content-Disposition": f'attachment; filename="{safe_name}.docx"'},
    )


@app.get("/api/documents/{document_id}.pdf")
async def download_pdf(document_id: str):
    async with DOC_STORE_LOCK:
        store = read_store(DOCUMENTS_INDEX)
    item = next((entry for entry in store if entry["id"] == document_id), None)
    if not item:
        raise HTTPException(status_code=404, detail="Document not found.")
    safe_name = re.sub(r"[^A-Za-z0-9._-]+", "-", item["title"]).strip("-")[:80] or "document"
    return Response(
        build_pdf(item),
        media_type="application/pdf",
        headers={"Content-Disposition": f'attachment; filename="{safe_name}.pdf"'},
    )


@app.delete("/api/documents/{document_id}")
async def delete_document(document_id: str):
    async with DOC_STORE_LOCK:
        store = read_store(DOCUMENTS_INDEX)
        if not any(entry["id"] == document_id for entry in store):
            raise HTTPException(status_code=404, detail="Document not found.")
        write_store(DOCUMENTS_INDEX, [entry for entry in store if entry["id"] != document_id])
    return {"deleted": True}



@app.get("/api/sources")
async def sources():
    return {
        "sources": [
            {
                "id": "uscode",
                "name": "United States Code",
                "provider": "Office of the Law Revision Counsel, U.S. House",
                "coverage": "Current public-law release 119-154, with 59,789 searchable sections across 53 titles and appendices",
                "url": "https://uscode.house.gov/",
                "license": "U.S. government work",
            },
            {
                "id": "cap",
                "name": "Caselaw Access Project",
                "provider": "Harvard Law School Library",
                "coverage": "U.S. Reports volumes 1–572 plus 401 state, regional, and federal case-law reporters; full opinions and scanned PDFs",
                "url": "https://case.law/",
                "license": "CC0 case-law data",
            },
            {
                "id": "citation-network",
                "name": "U.S. Reports citation network",
                "provider": "Citelaw index built from Caselaw Access Project metadata",
                "coverage": "329,995 cases and 618,732 case-to-case citation edges; relationship graph, not editorial treatment",
                "url": "https://case.law/",
                "license": "CC0 source metadata",
            },
            {
                "id": "recap",
                "name": "RECAP / PACER records",
                "provider": "Free Law Project / Internet Archive / PACER",
                "coverage": "Searchable archived federal court docket records; PACER Case Locator linked for live dockets",
                "url": "https://www.courtlistener.com/recap/",
                "license": "Public court records; PACER fees may apply at the source",
            },
            {
                "id": "state-law",
                "name": "State and local law",
                "provider": "Cornell LII state directory + Open Legal Codes",
                "coverage": "Official code/court-rule links for 51 jurisdictions, 72 state-code catalogs, and searchable cached state/local codes",
                "url": "https://openlegalcodes.org/",
                "license": "Public legal sources; see each jurisdiction",
            },
            {
                "id": "secondary-open",
                "name": "Open secondary sources",
                "provider": "Wex, Wikipedia, Law Stack Exchange, OpenStax, Open Textbook Library, FJC, CALI, OpenAlex",
                "coverage": "Legal encyclopedia entries, open textbooks, practice guides, and open-access legal scholarship",
                "url": "https://www.law.cornell.edu/wex",
                "license": "Per-item open licenses; attribution and share-alike terms apply",
            },
            {
                "id": "federal-rules",
                "name": "Federal Court Rules",
                "provider": "U.S. Code appendices / U.S. Courts",
                "coverage": "545 rules across civil, criminal, appellate, evidence, and bankruptcy procedure; 432 official federal court forms",
                "url": "https://www.uscourts.gov/forms-rules/current-rules-practice-procedure",
                "license": "U.S. government work",
            },
            {
                "id": "court-forms",
                "name": "Official federal court forms",
                "provider": "Administrative Office of the U.S. Courts",
                "coverage": "432 national forms, including civil, criminal, bankruptcy, appellate, and post-judgment forms",
                "url": "https://www.uscourts.gov/forms-rules/forms",
                "license": "U.S. government work",
            },
            {
                "id": "ecfr",
                "name": "eCFR",
                "provider": "Office of the Federal Register",
                "coverage": "Current Code of Federal Regulations, searched live",
                "url": "https://www.ecfr.gov/",
                "license": "U.S. government public legal material",
            },
            {
                "id": "federal-register",
                "name": "Federal Register",
                "provider": "Office of the Federal Register",
                "coverage": "Rules, proposed rules, notices, and presidential documents, searched live",
                "url": "https://www.federalregister.gov/",
                "license": "U.S. government public legal material",
            },
            {
                "id": "scotus",
                "name": "Supreme Court slip opinions",
                "provider": "Supreme Court of the United States",
                "coverage": "Selected recent opinions linked from the Court’s official website",
                "url": "https://www.supremecourt.gov/opinions/slipopinion",
                "license": "Official court documents",
            },
        ]
    }


@app.get("/api/cases/landmark")
async def landmark_cases():
    return {"cases": ALL_CURATED_CASES, "count": len(ALL_CURATED_CASES)}


@app.get("/api/cases/volume/{volume}")
async def volume_cases(request: Request, volume: int):
    if volume < 1 or volume > 572:
        raise HTTPException(status_code=400, detail="CAP volume must be between 1 and 572.")
    try:
        metadata = await fetch_json(
            request,
            f"https://static.case.law/us/{volume}/CasesMetadata.json",
            ttl=60 * 60 * 24,
        )
    except httpx.HTTPError:
        raise HTTPException(status_code=502, detail="The Caselaw Access Project volume could not be loaded.")
    cases = []
    for item in metadata:
        file_name = item.get("file_name")
        if not file_name:
            continue
        citations = item.get("citations") or []
        official = next((c.get("cite") for c in citations if c.get("type") == "official"), None)
        if not official:
            official = next((c.get("cite") for c in citations if c.get("cite")), "")
        cases.append(
            {
                "id": f"cap-{item.get('id')}",
                "title": item.get("name_abbreviation") or clean_text(item.get("name")).title(),
                "citation": official,
                "decision_date": item.get("decision_date"),
                "path": f"/us/{volume}/{file_name}",
                "source_url": case_public_url(f"/us/{volume}/{file_name}"),
            }
        )
    return {"volume": volume, "count": len(cases), "cases": cases}


@app.get("/api/reporters")
async def reporters_endpoint():
    return {"count": len(REPORTERS), "reporters": REPORTERS}


@app.get("/api/reporters/{slug}")
async def reporter_detail_endpoint(slug: str):
    reporter = REPORTER_BY_SLUG.get(slug)
    if not reporter:
        raise HTTPException(status_code=404, detail="Reporter not found.")
    return reporter


@app.get("/api/reporters/{slug}/volume/{volume}")
async def reporter_volume_endpoint(request: Request, slug: str, volume: str):
    reporter = REPORTER_BY_SLUG.get(slug)
    if not reporter or volume not in reporter.get("volumes", []):
        raise HTTPException(status_code=404, detail="Reporter volume not found.")
    try:
        metadata = await fetch_json(
            request,
            f"https://static.case.law/{slug}/{volume}/CasesMetadata.json",
            ttl=60 * 60 * 24,
        )
    except httpx.HTTPError:
        raise HTTPException(status_code=502, detail="The Caselaw Access Project volume could not be loaded.")
    cases = []
    for item in metadata:
        file_name = item.get("file_name")
        if not file_name:
            continue
        citations = item.get("citations") or []
        official = next((c.get("cite") for c in citations if c.get("type") == "official"), None)
        if not official:
            official = next((c.get("cite") for c in citations if c.get("cite")), "")
        path = f"/{slug}/{volume}/{file_name}"
        cases.append(
            {
                "id": f"cap-{item.get('id')}",
                "title": item.get("name_abbreviation") or clean_text(item.get("name")).title(),
                "citation": official,
                "decision_date": item.get("decision_date"),
                "path": path,
                "source_url": case_public_url(path),
            }
        )
    return {"reporter": reporter["name"], "short_name": reporter.get("short_name"), "slug": slug, "volume": volume, "count": len(cases), "cases": cases}


@app.get("/api/cases/cited-by")
async def cited_by_endpoint(path: str = Query(..., max_length=80)):
    if not re.fullmatch(r"/[a-z0-9-]+/\d{1,3}/\d{4}-\d{2}", path):
        raise HTTPException(status_code=400, detail="Invalid case path.")
    return await asyncio.to_thread(cited_by, path)


@app.get("/api/cases/document")
async def case_document(request: Request, path: str = Query(..., max_length=80)):
    if not re.fullmatch(r"/[a-z0-9-]+/\d{1,3}/\d{4}-\d{2}", path):
        raise HTTPException(status_code=400, detail="Invalid case path.")
    reporter = path.split("/")[1]
    volume = path.split("/")[2]
    file_name = path.rsplit("/", 1)[-1]
    try:
        data = await fetch_json(
            request,
            f"https://static.case.law/{reporter}/{volume}/cases/{file_name}.json",
            ttl=60 * 60 * 24,
        )
    except httpx.HTTPError:
        raise HTTPException(status_code=404, detail="Case not found in the Caselaw Access Project.")
    result = normalize_cap_case(data, path)
    network = await asyncio.to_thread(cited_by, path)
    result["cited_by"] = network["cases"]
    result["cited_by_count"] = network["total"]
    result["citation_network_available"] = network["available"]
    return result


@app.get("/api/uscode/search")
async def uscode_search_endpoint(
    q: str = Query(..., min_length=2, max_length=200),
    page: int = Query(1, ge=1, le=100),
):
    return await asyncio.to_thread(uscode_search, q, page)


@app.get("/api/uscode/titles")
async def uscode_titles_endpoint():
    return await asyncio.to_thread(uscode_titles)


@app.get("/api/uscode/section")
async def uscode_section_endpoint(
    title: str = Query(..., min_length=1, max_length=8, pattern="^[0-9]+[A-Za-z]?$"),
    section: str = Query(..., min_length=1, max_length=40, pattern="^[0-9A-Za-z.-]+$"),
):
    result = await asyncio.to_thread(uscode_section, title, section)
    if not result:
        raise HTTPException(status_code=404, detail="U.S. Code section not found in the local release.")
    return result


@app.get("/api/states/directory")
async def states_directory_endpoint():
    return {
        "count": len(STATE_DIRECTORY),
        "states": STATE_DIRECTORY,
        "state_codes": STATE_CODES,
        "state_code_count": len(STATE_CODES),
    }


@app.get("/api/dockets/search")
async def dockets_search_endpoint(
    request: Request,
    q: str = Query(..., min_length=2, max_length=200),
    page: int = Query(1, ge=1, le=100),
):
    return await docket_search(request, q, page)


@app.get("/api/states/search")
async def states_search_endpoint(
    request: Request,
    q: str = Query(..., min_length=2, max_length=200),
    page: int = Query(1, ge=1, le=100),
):
    return await state_law_search(request, q, page)


@app.get("/api/secondary/search")
async def secondary_search_endpoint(
    request: Request,
    q: str = Query(..., min_length=2, max_length=200),
    page: int = Query(1, ge=1, le=100),
):
    return await secondary_search(request, q, page)


@app.get("/api/rules/search")
async def rules_search_endpoint(
    q: str = Query(..., min_length=2, max_length=200),
    page: int = Query(1, ge=1, le=100),
):
    return await asyncio.to_thread(rules_search, q, page)


@app.get("/api/rules/{rule_id}")
async def rule_detail_endpoint(rule_id: str):
    result = await asyncio.to_thread(rule_by_id, rule_id)
    if not result:
        raise HTTPException(status_code=404, detail="Court rule not found.")
    return result


@app.get("/api/search")
async def search(
    request: Request,
    q: str = Query(..., min_length=2, max_length=200),
    source: str = Query("all", pattern="^(all|cases|statutes|state_law|regulations|register|secondary|rules|dockets)$"),
    page: int = Query(1, ge=1, le=100),
):
    query = re.sub(r"\s+", " ", q).strip()
    if len(query) < 2:
        raise HTTPException(status_code=400, detail="Enter at least two characters.")
    return await run_search(request, query, source, page)


@app.post("/api/ask")
async def ask_research(request: Request, payload: AskRequest):
    if not ai_rate_allowed(request):
        raise HTTPException(status_code=429, detail="AI brief rate limit reached. Try again later.")
    question = re.sub(r"\s+", " ", payload.question).strip()
    retrieval = await run_search(request, question, payload.source, 1)
    source_items: list[dict[str, Any]] = []
    for case in (retrieval.get("cases") or [])[:2]:
        source_items.append(
            {
                "title": case.get("title"),
                "citation": case.get("citation"),
                "url": case.get("source_url"),
                "text": case.get("snippet") or "",
                "kind": "Case",
            }
        )
    for statute in (retrieval.get("statutes") or [])[:2]:
        source_items.append(
            {
                "title": statute.get("title"),
                "citation": statute.get("citation"),
                "url": statute.get("source_url"),
                "text": statute.get("snippet") or "",
                "kind": "Statute",
            }
        )
    for item in (retrieval.get("state_law") or [])[:1]:
        source_items.append(
            {
                "title": item.get("title"),
                "citation": item.get("citation"),
                "url": item.get("source_url"),
                "text": item.get("snippet") or "",
                "kind": "State/local law",
            }
        )
    for rule in (retrieval.get("rules") or [])[:1]:
        source_items.append(
            {
                "title": rule.get("title"),
                "citation": rule.get("citation"),
                "url": rule.get("source_url"),
                "text": rule.get("snippet") or "",
                "kind": "Court rule",
            }
        )
    for item in (retrieval.get("secondary") or [])[:1]:
        source_items.append(
            {
                "title": item.get("title"),
                "citation": item.get("citation"),
                "url": item.get("source_url"),
                "text": item.get("snippet") or "",
                "kind": "Secondary source",
            }
        )
    for item in (retrieval.get("dockets") or [])[:1]:
        source_items.append(
            {
                "title": item.get("title"),
                "citation": item.get("citation"),
                "url": item.get("source_url"),
                "text": item.get("snippet") or "",
                "kind": "Docket",
            }
        )
    for reg in (retrieval.get("regulations") or [])[:2]:
        source_items.append(
            {
                "title": reg.get("title"),
                "citation": reg.get("citation"),
                "url": reg.get("source_url"),
                "text": reg.get("snippet") or "",
                "kind": "Regulation",
            }
        )
    for doc in (retrieval.get("register") or [])[:1]:
        source_items.append(
            {
                "title": doc.get("title"),
                "citation": doc.get("citation"),
                "url": doc.get("source_url"),
                "text": doc.get("snippet") or "",
                "kind": "Federal Register",
            }
        )

    extractive_answer = retrieval["digest"]["summary"]
    if retrieval["digest"].get("points"):
        extractive_answer += "\n\n" + "\n".join(
            f"[{index + 1}] {point['text']}" for index, point in enumerate(retrieval["digest"]["points"])
        )

    api_key = os.getenv("CITELAW_AI_API_KEY")
    model = os.getenv("CITELAW_AI_MODEL")
    if not api_key or not model or not source_items:
        return {
            "mode": "extractive",
            "answer": extractive_answer,
            "sources": source_items,
            "counts": retrieval["counts"],
        }

    context = "\n\n".join(
        f"[{index + 1}] {item['kind']}: {item['title']} — {item['citation']}\n{item['text']}"
        for index, item in enumerate(source_items)
    )
    base_url = os.getenv("CITELAW_AI_BASE_URL", "https://api.openai.com/v1").rstrip("/")
    endpoint = base_url if base_url.endswith("/chat/completions") else f"{base_url}/chat/completions"
    payload: dict[str, Any] = {
        "model": model,
        "temperature": 0.1,
        "max_tokens": 2200,
        "messages": [
            {
                "role": "system",
                "content": (
                    "You are Citelaw's legal research assistant. Answer only from the supplied public-law "
                    "sources. Cite supporting sources inline as [1], [2], and so on. Do not invent authorities, "
                    "quotations, or holdings. If the supplied material is insufficient, say what is missing. "
                    "Provide legal information, not personalized legal advice."
                ),
            },
            {
                "role": "user",
                "content": f"Research question: {question}\n\nPublic-law sources:\n{context}",
            },
        ],
    }
    reasoning_effort = os.getenv("CITELAW_AI_REASONING_EFFORT", "").strip()
    if reasoning_effort:
        payload["reasoning_effort"] = reasoning_effort
    try:
        response = await request.app.state.http.post(
            endpoint,
            headers={"Authorization": f"Bearer {api_key}", "Content-Type": "application/json"},
            json=payload,
            timeout=90.0,
        )
        response.raise_for_status()
        body = response.json()
        answer = body["choices"][0]["message"]["content"]
        if not isinstance(answer, str) or not answer.strip():
            raise ValueError("Empty model response")
        return {
            "mode": "ai",
            "model": model,
            "answer": answer.strip(),
            "sources": source_items,
            "counts": retrieval["counts"],
        }
    except (httpx.HTTPError, KeyError, IndexError, ValueError) as exc:
        return {
            "mode": "extractive",
            "answer": extractive_answer,
            "sources": source_items,
            "counts": retrieval["counts"],
            "warning": f"AI provider unavailable ({type(exc).__name__}); showing the source digest instead.",
        }


@app.post("/api/citations/verify")
async def verify_citations(request: Request, payload: CitationRequest):
    text = payload.text
    found: list[dict[str, Any]] = []
    seen = set()

    us_pattern = re.compile(r"\b(\d{1,3})\s+U\.\s?S\.\s+(\d{1,4})\b", re.I)
    usc_pattern = re.compile(r"\b(\d{1,2})\s+U\.?\s?S\.?\s?C\.?\s+(?:§+\s*)?([0-9A-Za-z][0-9A-Za-z.-]*)", re.I)
    cfr_pattern = re.compile(r"\b(\d{1,2})\s+C\.?\s?F\.?\s?R\.?\s+(?:§+\s*)?(\d+\.\d+(?:[a-zA-Z0-9-]*))\b", re.I)

    for match in us_pattern.finditer(text):
        volume, page = int(match.group(1)), int(match.group(2))
        key = ("us", volume, page)
        if key not in seen:
            seen.add(key)
            found.append({"kind": "us", "volume": volume, "page": page, "input": match.group(0)})
    for state_cite in find_state_citations(text, 10):
        key = ("state", state_cite["slug"], state_cite["volume"], state_cite["page"])
        if key not in seen:
            seen.add(key)
            found.append(
                {
                    "kind": "state_case",
                    "slug": state_cite["slug"],
                    "short_name": state_cite["short_name"],
                    "volume": state_cite["volume"],
                    "page": state_cite["page"],
                    "input": state_cite["input"],
                }
            )
    for match in usc_pattern.finditer(text):
        title, section = match.group(1), match.group(2).rstrip(".,;:")
        key = ("usc", title, section)
        if key not in seen:
            seen.add(key)
            found.append({"kind": "usc", "title": title, "section": section, "input": match.group(0)})
    for match in cfr_pattern.finditer(text):
        title, section = int(match.group(1)), match.group(2)
        key = ("cfr", title, section)
        if key not in seen:
            seen.add(key)
            found.append({"kind": "cfr", "title": title, "section": section, "input": match.group(0)})

    if not found:
        return {
            "count": 0,
            "verified": 0,
            "results": [],
            "supported": [
                "U.S. Reports (for example, 347 U.S. 483)",
                "State reporters (for example, 1 Cal. 4th 1)",
                "U.S. Code (for example, 42 U.S.C. § 1983)",
                "C.F.R. sections (for example, 34 C.F.R. § 300.320)",
            ],
        }

    found = found[:20]

    async def verify_one(item: dict[str, Any]) -> dict[str, Any]:
        if item["kind"] == "us":
            case = await resolve_us_citation(request, item["volume"], item["page"])
            if case:
                return {
                    "input": item["input"],
                    "normalized": f"{item['volume']} U.S. {item['page']}",
                    "status": "verified",
                    "title": case["title"],
                    "citation": case["citation"],
                    "source": case["source"],
                    "url": case["source_url"],
                    "path": case["path"],
                }
            return {
                "input": item["input"],
                "normalized": f"{item['volume']} U.S. {item['page']}",
                "status": "unverified",
                "title": "No matching U.S. Reports opinion found",
                "source": "Harvard Caselaw Access Project",
                "url": None,
            }

        if item["kind"] == "state_case":
            reporter = REPORTER_BY_SLUG.get(item["slug"])
            if reporter:
                case = await resolve_reporter_citation(request, reporter, item["volume"], item["page"])
                if case:
                    return {
                        "input": item["input"],
                        "normalized": f"{item['volume']} {item['short_name']} {item['page']}",
                        "status": "verified",
                        "title": case["title"],
                        "citation": case["citation"],
                        "source": case["source"],
                        "url": case["source_url"],
                        "path": case["path"],
                    }
            return {
                "input": item["input"],
                "normalized": f"{item['volume']} {item['short_name']} {item['page']}",
                "status": "unverified",
                "title": "No matching state reporter case found",
                "source": "Harvard Caselaw Access Project",
                "url": None,
            }

        if item["kind"] == "usc":
            statute = await asyncio.to_thread(uscode_section, str(item["title"]), item["section"])
            if statute:
                return {
                    "input": item["input"],
                    "normalized": f"{item['title']} U.S.C. § {item['section']}",
                    "status": "verified",
                    "title": statute["title"],
                    "citation": statute["citation"],
                    "source": statute["source"],
                    "url": statute["source_url"],
                }
            return {
                "input": item["input"],
                "normalized": f"{item['title']} U.S.C. § {item['section']}",
                "status": "unverified",
                "title": "No matching U.S. Code section found",
                "source": "United States Code (OLRC)",
                "url": None,
            }

        title, section = item["title"], item["section"]
        try:
            data = await fetch_json(
                request,
                "https://www.ecfr.gov/api/search/v1/results",
                params={"query": section, "per_page": 25},
                ttl=60 * 60,
            )
            match = next(
                (
                    result
                    for result in data.get("results") or []
                    if str((result.get("hierarchy") or {}).get("title")) == str(title)
                    and (result.get("hierarchy") or {}).get("section") == section
                    and result.get("type") == "Section"
                ),
                None,
            )
            if match:
                headings = match.get("headings") or {}
                heading = clean_text(headings.get("section") or headings.get("part") or headings.get("title"))
                return {
                    "input": item["input"],
                    "normalized": f"{title} C.F.R. § {section}",
                    "status": "verified",
                    "title": heading or f"Title {title} section {section}",
                    "citation": f"{title} C.F.R. § {section}",
                    "source": "Electronic Code of Federal Regulations",
                    "url": f"https://www.ecfr.gov/current/title-{title}/section-{section}",
                }
        except httpx.HTTPError:
            pass
        return {
            "input": item["input"],
            "normalized": f"{title} C.F.R. § {section}",
            "status": "unverified",
            "title": "No exact current eCFR section found",
            "source": "Electronic Code of Federal Regulations",
            "url": None,
        }

    results = await asyncio.gather(*(verify_one(item) for item in found))
    return {
        "count": len(results),
        "verified": sum(1 for result in results if result["status"] == "verified"),
        "results": results,
        "supported": [
            "U.S. Reports (for example, 347 U.S. 483)",
            "State reporters (for example, 1 Cal. 4th 1)",
            "U.S. Code (for example, 42 U.S.C. § 1983)",
            "C.F.R. sections (for example, 34 C.F.R. § 300.320)",
        ],
    }


@app.get("/static/{file_path:path}")
async def static_files(file_path: str):
    requested = (STATIC_DIR / file_path).resolve()
    if requested.is_file() and STATIC_DIR.resolve() in requested.parents:
        return FileResponse(requested)
    raise HTTPException(status_code=404, detail="Static file not found.")


@app.get("/{full_path:path}")
async def spa(full_path: str):
    if full_path.startswith("api/"):
        raise HTTPException(status_code=404, detail="API route not found.")
    return FileResponse(STATIC_DIR / "index.html")


app.mount("/static", StaticFiles(directory=STATIC_DIR), name="static")
