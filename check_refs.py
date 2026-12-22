import json
import re
from pathlib import Path

import requests

PAPERS_FILE = Path(__file__).resolve().parent / "outputs" / "last_run_papers.json"
KEYWORDS = [
    "bevformer",
    "mile",
    "2.8x",
    "failure",
    "corner",
    "long-tail",
    "modular",
    "end-to-end",
]


def reconstruct_abstract(inv_index: dict | None) -> str:
    if not inv_index or not isinstance(inv_index, dict):
        return ""
    positions = {}
    for word, pos_list in inv_index.items():
        for pos in pos_list:
            positions[pos] = word
    return " ".join(positions[i] for i in sorted(positions.keys()))


def main():
    if not PAPERS_FILE.exists():
        print(f"File not found: {PAPERS_FILE}. Pehle python main.py run karo.")
        return

    payload = json.loads(PAPERS_FILE.read_text(encoding="utf-8"))
    papers = payload.get("papers", [])

    if not papers:
        print("last_run_papers.json mein koi paper nahi mila.")
        return

    for idx, paper in enumerate(papers, start=1):
        tag = paper.get("citation_id") or f"P{idx}"
        doi = paper.get("doi")
        title = paper.get("title") or "Untitled"

        if not doi:
            print(f"[{tag}] SKIP | DOI unavailable | {title}")
            continue

        r = requests.get(f"https://api.openalex.org/works/{doi}", timeout=20)
        if r.status_code != 200:
            print(f"[{tag}] FAIL | {doi} | status: {r.status_code}")
            continue

        data = r.json()
        year = data.get("publication_year")
        api_title = data.get("title")
        abstract = reconstruct_abstract(data.get("abstract_inverted_index"))
        abs_lower = abstract.lower()
        hits = [k for k in KEYWORDS if re.search(rf"\b{re.escape(k)}\b", abs_lower)]

        print(f"[{tag}] OK | {year} | {api_title}")
        print(f"     Abstract len: {len(abstract)} | Keyword hits: {hits or 'NONE'}")


if __name__ == "__main__":
    main()