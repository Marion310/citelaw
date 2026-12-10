import os
import tarfile
import urllib.request
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
TARGET = Path(os.getenv("CITELAW_CORPUS_DIR", str(ROOT / "corpus")))
PART_DIR = ROOT / "corpus_parts"
URL = os.getenv("CITELAW_CORPUS_URL", "").strip()

if (TARGET / "cases.json").exists():
    print("Corpus already present:", TARGET)
    raise SystemExit(0)

TARGET.mkdir(parents=True, exist_ok=True)
archive = Path("/tmp/citelaw-corpus.tar.gz")
parts = sorted(PART_DIR.glob("citelaw-corpus.tar.gz.part-*"))
if parts:
    print("Assembling corpus from", len(parts), "repo parts")
    with archive.open("wb") as out:
        for part in parts:
            out.write(part.read_bytes())
elif URL:
    print("Downloading corpus…")
    urllib.request.urlretrieve(URL, archive)
else:
    raise SystemExit("No corpus parts and CITELAW_CORPUS_URL is not set.")

print("Extracting to", TARGET)
with tarfile.open(archive, "r:gz") as tar:
    tar.extractall(TARGET)
nested = TARGET / "data"
if nested.is_dir():
    for child in nested.iterdir():
        child.replace(TARGET / child.name)
    nested.rmdir()
print("Corpus ready:", TARGET)
