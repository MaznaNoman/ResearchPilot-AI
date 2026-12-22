import ast
import asyncio
import json
import re
from pathlib import Path
from typing import Any, Literal, TypedDict

from langchain.mcp import MCPAdapter
from langgraph.graph import END, START, StateGraph
from pydantic import BaseModel

from app.agents.analysis_agent import analysis_agent
from app.agents.writer_agent import writer_agent
from app.llm import llm
from app.quality.research_quality import (
    deduplicate_papers,
    expand_search_query,
    filter_weak_metadata,
    format_papers_for_agents,
    score_and_filter_papers,
)


# ==========================================
# 1. SHARED RESEARCH STATE
# ==========================================

class ResearchState(TypedDict):
    topic: str
    papers: list[dict]
    research_result: str
    analysis_result: str
    final_report: str
    next_agent: str


# ==========================================
# 2. SUPERVISOR DECISION
# ==========================================

class SupervisorDecision(BaseModel):
    next_agent: Literal[
        "research",
        "analysis",
        "writer",
        "end",
    ]


supervisor_llm = llm.with_structured_output(SupervisorDecision)


# ==========================================
# 3. EXTRACT AGENT & MCP RESPONSE
# ==========================================

def get_text(response: Any) -> str:
    if isinstance(response, str):
        return response

    if hasattr(response, "content"):
        content = response.content

        if isinstance(content, str):
            return content

        if isinstance(content, list):
            parts = []
            for item in content:
                if isinstance(item, dict):
                    parts.append(str(item.get("text", item)))
                elif hasattr(item, "text"):
                    parts.append(str(item.text))
                else:
                    parts.append(str(item))
            return "\n".join(parts)

        return str(content)

    if isinstance(response, dict):
        messages = response.get("messages", [])
        if messages:
            return get_text(messages[-1])

    return str(response)


def _parse_json_or_literal(text: str) -> dict[str, Any] | None:
    cleaned = text.strip()
    if not cleaned:
        return None

    if cleaned.startswith("```"):
        lines = cleaned.splitlines()
        if lines and lines[0].startswith("```"):
            lines = lines[1:]
        if lines and lines[-1].strip() == "```":
            lines = lines[:-1]
        cleaned = "\n".join(lines).strip()

    try:
        parsed = json.loads(cleaned)
        if isinstance(parsed, dict):
            return parsed
    except Exception:
        pass

    try:
        parsed = ast.literal_eval(cleaned)
        if isinstance(parsed, dict):
            return parsed
    except Exception:
        pass

    match = re.search(r"\{.*\}", cleaned, flags=re.DOTALL)
    if match:
        block = match.group(0)
        for parser in (json.loads, ast.literal_eval):
            try:
                parsed = parser(block)
                if isinstance(parsed, dict):
                    return parsed
            except Exception:
                continue

    return None


def _extract_mcp_payload(raw_output: Any) -> dict[str, Any]:
    structured = getattr(raw_output, "structuredContent", None) or getattr(
        raw_output, "structured_content", None
    )
    if isinstance(structured, dict) and ("papers" in structured or "error" in structured):
        return structured

    if isinstance(raw_output, dict):
        if "papers" in raw_output or "error" in raw_output:
            return raw_output
        if "content" in raw_output:
            raw_output = raw_output["content"]

    if isinstance(raw_output, list):
        for item in raw_output:
            text_val = None
            if isinstance(item, dict):
                text_val = item.get("text")
            elif hasattr(item, "text"):
                text_val = item.text
            if isinstance(text_val, str):
                parsed = _parse_json_or_literal(text_val)
                if parsed is not None:
                    return parsed

    content = getattr(raw_output, "content", None)
    if isinstance(content, list):
        for item in content:
            text_val = item.get("text") if isinstance(item, dict) else getattr(item, "text", None)
            if isinstance(text_val, str):
                parsed = _parse_json_or_literal(text_val)
                if parsed is not None:
                    return parsed

    raw_text = get_text(raw_output)
    parsed = _parse_json_or_literal(raw_text)
    if parsed is not None:
        return parsed

    raise RuntimeError(
        f"Could not parse MCP tool payload as JSON/dict. Raw output preview: {raw_text[:500]}"
    )


def _guard_citations(report: str, papers: list[dict]) -> str:
    valid_ids = {
        str(p.get("citation_id", f"P{i}"))
        for i, p in enumerate(papers, start=1)
    }
    found_ids = set(re.findall(r"\bP\d+\b", report))
    invalid_ids = sorted(found_ids - valid_ids)
    if not invalid_ids:
        return report

    print(f"[Citation Guard] Stripping unverified tags: {invalid_ids}")
    pattern = r"\[?(?:" + "|".join(re.escape(tag) for tag in invalid_ids) + r")\]?"
    return re.sub(pattern, "", report)


# ==========================================
# 4. DYNAMIC SUPERVISOR
# ==========================================

def supervisor_node(state: ResearchState):
    prompt = f"""
    You are the Supervisor of ResearchLens AI.

    Available agents:
- research
- analysis
- writer
- end

    Research topic: {state['topic']}

    Research completed: {bool(state.get('research_result'))}
    Analysis completed: {bool(state.get('analysis_result'))}
    Report completed: {bool(state.get('final_report'))}

    Select the next agent according to:

    Research -> Analysis -> Writer -> End.

    Never skip an incomplete stage.
    """

    decision = supervisor_llm.invoke(prompt)
    next_agent = decision.next_agent

    if not state.get("research_result"):
        next_agent = "research"
    elif not state.get("analysis_result"):
        next_agent = "analysis"
    elif not state.get("final_report"):
        next_agent = "writer"
    else:
        next_agent = "end"

    print(f"\n[LLM Supervisor] Next Agent: {next_agent}")

    return {"next_agent": next_agent}


# ==========================================
# 5. MCP RESEARCH + QUALITY LAYER
# ==========================================

async def run_mcp_research(topic: str) -> tuple[list[dict], str]:
    server_path = (
        Path(__file__).resolve().parent
        / "tools"
        / "openalex_mcp_server.py"
    )

    if not server_path.exists():
        raise FileNotFoundError(f"MCP Server not found: {server_path}")

    async with MCPAdapter(server_path) as adapter:
        tools = await adapter.list_tools()

        print("\n[MCP Client] Connected successfully!")
        print("[MCP Client] Available tools:", [tool.name for tool in tools])

        search_tool = next(
            (tool for tool in tools if tool.name == "search_research_papers"),
            None,
        )

        if search_tool is None:
            raise RuntimeError("OpenAlex MCP tool not found!")

        search_query = expand_search_query(topic)
        print(f"[Quality Layer] Search query: {search_query}")

        print("\n[Research Agent] Calling OpenAlex MCP tool...")

        try:
            raw_output = await search_tool.ainvoke({
                "query": search_query,
                "per_page": 15,
            })
        except Exception:
            raw_output = await search_tool.ainvoke({"query": search_query})

        print("\n[Research Agent] MCP execution completed!")

        payload = _extract_mcp_payload(raw_output)
        if "error" in payload:
            raise RuntimeError(f"OpenAlex retrieval failed: {payload['error']}")

        raw_papers = payload.get("papers", [])
        deduped = deduplicate_papers(raw_papers)
        verified_meta, weak_meta = filter_weak_metadata(deduped)
        filtered = score_and_filter_papers(
            topic=topic,
            papers=verified_meta,
            min_score=0.45,
            min_papers=3,
            max_papers=8,
        )

        print(
            f"[Quality Layer] Raw: {len(raw_papers)} -> "
            f"Deduped: {len(deduped)} -> VerifiedMeta: {len(verified_meta)} -> "
            f"Relevant: {len(filtered)} (Weak excluded: {len(weak_meta)})"
        )

        formatted_evidence = format_papers_for_agents(filtered, weak_meta)
        return filtered, formatted_evidence


# ==========================================
# 6. RESEARCH NODE
# ==========================================

def research_node(state: ResearchState):
    print("\n========== RESEARCH AGENT ==========")

    papers, formatted_evidence = asyncio.run(run_mcp_research(state["topic"]))

    return {
        "papers": papers,
        "research_result": formatted_evidence,
    }


# ==========================================
# 7. ANALYSIS NODE
# ==========================================

def analysis_node(state: ResearchState):
    print("\n========== ANALYSIS AGENT ==========")

    response = analysis_agent.invoke({
        "messages": [
            {
                "role": "user",
                "content": f"""
                Research Topic:
                {state['topic']}

                Verified Research Papers (with citation IDs):
                {state['research_result']}

                Analyze the retrieved papers and produce evidence-based findings:
                1. Major research themes (attach [P1], [P2] IDs)
                2. Common challenges (attach paper IDs)
                3. Research gaps (only claim gaps supported by the retrieved abstracts/metadata)
                4. Future research directions

                Rules:
                - Use only the provided papers.
                - Do not invent papers, datasets, metrics, or DOIs.
                - Clearly note where abstracts or details are unavailable.
                """,
            }
        ]
    })

    result = get_text(response)
    print("\n[Analysis Agent] Analysis completed!")

    return {"analysis_result": result}


# ==========================================
# 8. WRITER NODE
# ==========================================

def writer_node(state: ResearchState):
    print("\n========== WRITER AGENT ==========")

    papers = state.get("papers", [])
    references_block = "\n".join(
        f"- [{p.get('citation_id', f'P{i}')}] {p.get('title')} "
        f"({p.get('year')}) | DOI: {p.get('doi') or 'Unavailable'}"
        for i, p in enumerate(papers, start=1)
    )

    response = writer_agent.invoke({
        "messages": [
            {
                "role": "user",
                "content": f"""
                Research Topic:
                {state['topic']}

                Verified Research Evidence:
                {state['research_result']}

                Evidence-Based Analysis:
                {state['analysis_result']}

                Verified Reference List:
                {references_block or 'No verified papers available.'}

                Generate a structured academic report containing:
                1. Title
                2. Introduction
                3. Literature Overview
                4. Major Research Themes
                5. Common Challenges
                6. Identified Research Gaps
                7. Future Research Directions
                8. Conclusion
                9. References (with DOIs)

                Requirements:
                - Attach inline citation IDs like [P1], [P2] to claims.
                - Never invent references, years, or DOIs.
                - Clearly mark limitations and missing abstracts.
                """,
            }
        ]
    })

    result = _guard_citations(get_text(response), papers)
    print("\n[Writer Agent] Report generated!")

    return {"final_report": result}


# ==========================================
# 9. BUILD LANGGRAPH WORKFLOW
# ==========================================

workflow = StateGraph(ResearchState)

workflow.add_node("supervisor", supervisor_node)
workflow.add_node("research", research_node)
workflow.add_node("analysis", analysis_node)
workflow.add_node("writer", writer_node)

workflow.add_edge(START, "supervisor")

workflow.add_conditional_edges(
    "supervisor",
    lambda state: state["next_agent"],
    {
        "research": "research",
        "analysis": "analysis",
        "writer": "writer",
        "end": END,
    },
)

workflow.add_edge("research", "supervisor")
workflow.add_edge("analysis", "supervisor")
workflow.add_edge("writer", "supervisor")

research_graph = workflow.compile()
graph = research_graph

print("[ResearchLens] LangGraph workflow compiled successfully!")