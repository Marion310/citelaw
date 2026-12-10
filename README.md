# Citelaw

Citelaw is an independent, source-grounded legal research website. It combines a public-law corpus, federal and state legal materials, open secondary sources, citation checking, and a browser-local research workspace.

It is not affiliated with OpenCase or LexisNexis. It does not reproduce either service’s private infrastructure, proprietary editorial content, or licensed databases.

## Model stack

Citelaw uses OpenRouter and mirrors the public production model mix visible on OpenCase’s OpenRouter app profile:

- **Fast:** `openai/gpt-6.1-terra`
- **Deep:** `openai/gpt-6.1-sol`
- **Drafting:** `openai/gpt-6.1-sol`
- **Selectable alternates:** `anthropic/claude-sonnet-5.5`, `anthropic/claude-haiku-5.5`, `google/gemini-3.8-flash`, `openai/gpt-6-luna`, `anthropic/claude-opus-5.5`
- **Fallback chain:** GPT-6 Luna → Claude Haiku 5.5 → Gemini 3.8 Flash → DeepSeek V4.1 Flash

OpenCase’s exact server-side routing is not public. The mix above is evidence-based, not a claim that every request follows an identical route.


## Coverage

### Primary law

- **U.S. Supreme Court opinions** — Caselaw Access Project, U.S. Reports volumes 1–572, with full opinions and source PDFs.
- **Recent Supreme Court decisions** — selected official Supreme Court and GovInfo PDFs.
- **State and federal case-law reporters** — 401 Caselaw Access Project reporters, browsable by reporter and volume, with full opinions and exact state-citation lookup.
- **United States Code** — current public-law release **119-154**, with **59,789 searchable sections across 53 titles**, full statutory text, source credits, and notes.
- **Federal court rules** — **545 rules** across the Federal Rules of Civil Procedure, Criminal Procedure, Appellate Procedure, Evidence, and Bankruptcy Procedure.
- **Official federal court forms** — **432** national forms indexed from the Administrative Office of the U.S. Courts.
- **Code of Federal Regulations** — live eCFR search across current federal regulations.
- **Federal Register** — live search of rules, proposed rules, notices, and presidential documents.
- **State and local law** — an official code/court-rule directory for **51 jurisdictions** (50 states plus D.C.), **72 state-code catalogs**, and full-text search across cached state and local codes through Open Legal Codes.
- **Federal docket records** — RECAP/Internet Archive search for archived federal court cases. Live PACER dockets require a PACER account and may involve fees.

### Research and citator tools

- **Citation network** — **329,995 U.S. Reports cases** and **618,732 case-to-case citation edges**, used to show “cited by” relationships. This is a citation graph, not an editorial citator; it does not classify positive or negative treatment.
- **Citation verification** — existence and source-location checks for U.S. Reports, state reporters, U.S. Code, and C.F.R. citations.
- **Research projects** — saved authorities, notes, deletion, and Markdown/JSON export. Projects are stored in browser `localStorage`.
- **AI research and drafting** — direct cited answers, multi-model choice, file reading, and court-document drafting with Word/PDF export. The extractive source digest remains the no-key fallback.

### Files and court documents

- Upload PDF, DOCX, TXT, MD, CSV, RTF, or HTML up to 20 MB each. Text is extracted server-side and stored with the workspace.
- Ask questions across an attached file or use it as source material for a draft.
- Draft motions, briefs, memos, declarations, demand letters, and contract reviews. Drafts are saved and export to DOCX and PDF.
- Placeholder captions and signature blocks are inserted where facts are missing; every draft still needs attorney review.

### Open secondary sources

- Cornell LII **Wex** legal encyclopedia index (5,624 entries; links to the source)
- **Wikipedia** and **Law Stack Exchange**
- **OpenStax** and the **Open Textbook Library**
- **Federal Judicial Center** manuals and practice guides
- **CALI eLangdell** open law books
- **OpenAlex** open-access legal scholarship

## Run locally

```bash
cd /opt/data/citelaw
python3 -m venv .venv
source .venv/bin/activate
pip install -r requirements.txt
cp .env.example .env   # optional
./run.sh
```

Open `http://127.0.0.1:8010`.

## Build the large local indexes

The app ships with prebuilt local indexes in this workspace. To rebuild them from the public sources:

> The small downloadable code package omits the large U.S. Code and citation-network SQLite files to keep the download manageable. Run the two build scripts below to recreate them. The live workspace already has both indexes built.

```bash
python3 scripts/build_uscode.py             # U.S. Code, ~109 MB download
python3 scripts/build_reporters.py          # 401 case-law reporters and volume catalog
python3 scripts/build_rules.py              # Federal court rules
python3 scripts/build_forms_index.py        # U.S. Courts forms catalog
python3 scripts/refresh_form_titles.py      # Exact form titles
python3 scripts/build_state_directory.py    # 50-state directory + state-code catalogs
python3 scripts/build_wex_index.py          # Wex title/link index
python3 scripts/build_citation_network.py   # CAP citation graph; downloads volume metadata
```

The citation builder caches CAP metadata under `data/citations/metadata/`. That cache is not required at runtime.

## AI configuration

Set these variables in `.env` or the environment:

```bash
OPENROUTER_API_KEY=your-server-side-key
CITELAW_AI_BASE_URL=https://openrouter.ai/api/v1
CITELAW_MODEL_FAST=openai/gpt-6.1-terra
CITELAW_MODEL_DEEP=openai/gpt-6.1-sol
CITELAW_MODEL_DRAFT=openai/gpt-6.1-sol
CITELAW_AI_RATE_LIMIT_MAX=60
```

Keys stay server-side. The server sends only the research question, retrieved public-source excerpts, and any attached file excerpt to the provider. On failure, the model router tries its fallback chain; the old extractive digest remains available in source-search mode. AI calls are limited to 60 per client IP per hour by default.

## API

- `GET /api/health`
- `GET /api/sources`
- `GET /api/search?q=...&source=all|cases|statutes|state_law|regulations|register|secondary|rules|dockets`
- `GET /api/cases/landmark`
- `GET /api/cases/volume/{volume}`
- `GET /api/cases/document?path=/us/347/0483-01`
- `GET /api/cases/cited-by?path=/us/347/0483-01`
- `GET /api/reporters`
- `GET /api/reporters/{slug}`
- `GET /api/reporters/{slug}/volume/{volume}`
- `GET /api/uscode/search?q=...`
- `GET /api/uscode/titles`
- `GET /api/uscode/section?title=42&section=1983`
- `GET /api/rules/search?q=...`
- `GET /api/rules/{rule_id}`
- `GET /api/states/directory`
- `GET /api/states/search?q=...`
- `GET /api/dockets/search?q=...`
- `GET /api/secondary/search?q=...`
- `POST /api/ask`
- `POST /api/chat`
- `POST /api/files`
- `GET /api/files`
- `GET /api/files/{id}`
- `GET /api/files/{id}/raw`
- `DELETE /api/files/{id}`
- `POST /api/documents/draft`
- `GET /api/documents`
- `GET /api/documents/item/{id}`
- `GET /api/documents/{id}.docx`
- `GET /api/documents/{id}.pdf`
- `DELETE /api/documents/{id}`
- `GET /api/models`
- `POST /api/citations/verify`

## Test

```bash
python3 -m unittest discover -s tests -v
node --check static/app.js
python3 -m py_compile app.py
```

The current suite has 26 tests covering the API, text extraction, source integration, citation verification, search, reporter browsing, and the citation network.

## Storage and privacy

Projects and notes live in `localStorage` under the `citelaw.projects.v1` key. They do not sync across browsers or devices. Clearing browser storage deletes them unless you export a project first.

## Important limits

- LexisNexis proprietary databases, Shepard’s editorial treatment, and OpenCase’s private model routing are **not included** and cannot be copied without a license or permission.
- State-code full-text coverage is not uniform: it depends on the public publisher and the Open Legal Codes cache. The 51-jurisdiction directory always links to the official state source.
- The citation graph is not a full citator and does not determine whether a case is still good law.
- State and regional case law is browsable by reporter/volume and exact citation; there is not yet a unified full-text search across every state reporter.
- PACER dockets may require a paid PACER account; the Internet Archive RECAP collection is an archival public record, not a live docket feed.
- Open secondary sources have per-item licenses; attribution and share-alike terms may apply.
- This is legal information, not legal advice. Always read and verify the underlying authority.