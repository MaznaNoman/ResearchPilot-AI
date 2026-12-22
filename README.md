# ResearchPilot-AI

Evidence-based multi-agent academic research assistant built with **Python**, **LangGraph**, **Google Gemini (`gemini-2.5-flash`)**, and a custom **OpenAlex MCP server**. It retrieves live papers, filters out weak or off-domain results, tracks inline claims (`[P1]`–`[P8]`), strips unverified citation IDs, exports markdown reports + JSON artifacts, and audits DOIs/abstracts against OpenAlex.

## Architecture

Workflow (`app/graph.py`):

```text
Supervisor -> Research -> Analysis -> Writer -> End
```

- **Custom MCP Server (`app/tools/openalex_mcp_server.py`):** Queries `https://api.openalex.org/works`, normalizes DOIs, reconstructs abstracts from inverted indices, and collects authors, venues, and citation counts.
- **Research Quality Layer (`app/quality/research_quality.py`):** Expands ambiguous queries (e.g., `AV` -> autonomous vehicles), deduplicates by DOI/title+year, validates metadata, and applies Gemini relevance scoring with a fallback floor.
- **Citation Guard (`app/graph.py`):** Regex post-processor that removes unverified `[P#]` tags from the generated report.
- **Verification Utility (`check_refs.py`):** Audits live OpenAlex DOI resolution and abstract keyword coverage from `outputs/last_run_papers.json`.

## Project Structure

```text
ResearchLens-AI/
├── main.py
├── check_refs.py
├── requirements.txt
├── .env.example
├── .gitignore
└── app/
    ├── graph.py
    ├── tools/
    │   └── openalex_mcp_server.py
    └── quality/
        └── research_quality.py
```

## Setup

1. Create and activate a virtual environment:
   ```bash
   python -m venv venv
   venv\Scripts\activate
   ```
2. Install dependencies:
   ```bash
   pip install -r requirements.txt
   ```
3. Configure environment variables:
   ```bash
   copy .env.example .env
   ```
   Add your `GOOGLE_API_KEY` and `OPENALEX_API_KEY` to `.env`.

## Run & Verify

1. Generate the research report and paper artifacts:
   ```bash
   python main.py
   ```
   Outputs are saved to `outputs/last_run_papers.json` and `outputs/report.md`.
2. Verify references against OpenAlex:
   ```bash
   python check_refs.py
   ```
