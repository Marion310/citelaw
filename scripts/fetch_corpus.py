import os
import tarfile
import urllib.request
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
TARGET = Path(os.getenv("CITELAW_CORPUS_DIR", str(ROOT / "corpus")))
URL = os.getenv("CITELAW_CORPUS_URL", "").strip()

if (TARGET / "cases.json").exists():
    print("Corpus already present:", TARGET)
    raise SystemExit(0)
if not URL:
    raise SystemExit("CITELAW_CORPUS_URL is not set.")

TARGET.mkdir(parents=True, exist_ok=True)
archive = Path("/tmp/citelaw-corpus.tar.gz")
print("Downloading corpus…")
urllib.request.urlretrieve(URL, archive)
print("Extracting to", TARGET)
with tarfile.open(archive, "r:gz") as tar:
    tar.extractall(TARGET)
nested = TARGET / "data"
if nested.is_dir():
    for child in nested.iterdir():
        child.replace(TARGET / child.name)
    nested.rmdir()
print("Corpus ready:", TARGET)
