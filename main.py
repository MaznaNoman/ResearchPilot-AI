import json
from datetime import datetime, timezone
from pathlib import Path

from app.graph import research_graph


def main():
    topic = input("Enter research topic: ").strip()

    if not topic:
        print("Please enter a research topic.")
        return

    initial_state = {
        "topic": topic,
        "papers": [],
        "research_result": "",
        "analysis_result": "",
        "final_report": "",
        "next_agent": "",
    }

    result = research_graph.invoke(
        initial_state,
        config={"recursion_limit": 15},
    )

    final_report = result.get("final_report", "")
    papers = result.get("papers", [])

    output_dir = Path(__file__).resolve().parent / "outputs"
    output_dir.mkdir(parents=True, exist_ok=True)

    papers_payload = {
        "topic": topic,
        "generated_at": datetime.now(timezone.utc).isoformat(),
        "paper_count": len(papers),
        "papers": papers,
    }

    papers_path = output_dir / "last_run_papers.json"
    report_path = output_dir / "report.md"

    papers_path.write_text(
        json.dumps(papers_payload, indent=2, ensure_ascii=False),
        encoding="utf-8",
    )
    report_path.write_text(final_report, encoding="utf-8")

    print("\n===== FINAL RESEARCH REPORT =====\n")
    print(final_report)
    print(f"\n[Saved] Papers JSON: {papers_path}")
    print(f"[Saved] Report MD:   {report_path}")


if __name__ == "__main__":
    main()