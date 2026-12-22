import json
import os
import sys
import requests

from dotenv import load_dotenv
from mcp.server import MCPServer

load_dotenv()

API_KEY = os.getenv("OPENALEX_API_KEY")

mcp = MCPServer("ResearchLens OpenAlex Server")


def reconstruct_abstract(inverted_index: dict | None) -> str:
    """Reconstruct plain-text abstract from OpenAlex abstract_inverted_index."""
    if not inverted_index or not isinstance(inverted_index, dict):
        return ""

    positions = {}
    for word, pos_list in inverted_index.items():
        for pos in pos_list:
            positions[pos] = word

    if not positions:
        return ""

    return " ".join(positions[i] for i in sorted(positions.keys()))


def normalize_doi(doi: str | None) -> str | None:
    if not doi:
        return None
    doi = doi.strip()
    if doi.startswith("https://doi.org/"):
        return doi
    if doi.startswith("http://doi.org/"):
        return doi.replace("http://", "https://", 1)
    if doi.startswith("10."):
        return f"https://doi.org/{doi}"
    return doi


@mcp.tool()
def search_research_papers(query: str, per_page: int = 15) -> str:
    """Search academic research papers on OpenAlex and return structured JSON."""

    print(
        f"\n[OPENALEX MCP] TOOL CALLED! Query: {query} | per_page: {per_page}",
        file=sys.stderr,
        flush=True,
    )

    if not API_KEY:
        print("[OPENALEX MCP] API KEY MISSING!", file=sys.stderr, flush=True)
        return json.dumps({"error": "OPENALEX_API_KEY not configured."})

    url = "https://api.openalex.org/works"
    headers = {"Authorization": f"Bearer {API_KEY}"}
    params = {
        "search": query,
        "per_page": min(max(per_page, 5), 25),
        "select": (
            "id,title,publication_year,cited_by_count,doi,"
            "authorships,primary_location,abstract_inverted_index"
        ),
    }

    try:
        response = requests.get(url, headers=headers, params=params, timeout=20)
        response.raise_for_status()
        raw_papers = response.json().get("results", [])

        print(
            f"[OPENALEX MCP] Papers retrieved: {len(raw_papers)}",
            file=sys.stderr,
            flush=True,
        )

        cleaned = []
        for p in raw_papers:
            authors = [
                a.get("author", {}).get("display_name")
                for a in (p.get("authorships") or [])[:6]
                if a.get("author", {}).get("display_name")
            ]
            source = (p.get("primary_location") or {}).get("source") or {}
            venue = source.get("display_name") or "Unknown venue"

            cleaned.append({
                "openalex_id": p.get("id"),
                "title": (p.get("title") or "").strip(),
                "year": p.get("publication_year"),
                "authors": authors,
                "venue": venue,
                "cited_by_count": p.get("cited_by_count") or 0,
                "doi": normalize_doi(p.get("doi")),
                "abstract": reconstruct_abstract(p.get("abstract_inverted_index")),
            })

        return json.dumps({"query": query, "papers": cleaned}, ensure_ascii=False)

    except requests.RequestException as error:
        print(f"[OPENALEX MCP] API ERROR: {error}", file=sys.stderr, flush=True)
        return json.dumps({"error": f"OpenAlex API Error: {error}"})


if __name__ == "__main__":
    print("[OPENALEX MCP] Server starting...", file=sys.stderr, flush=True)
    mcp.run(transport="stdio")