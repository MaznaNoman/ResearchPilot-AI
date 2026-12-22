import json
import re
from typing import List
from pydantic import BaseModel, Field

from app.llm import llm


class PaperRelevance(BaseModel):
    index: int = Field(description="0-based index of the paper in the input list")
    relevance_score: float = Field(ge=0.0, le=1.0, description="0.0 to 1.0 relevance to the topic")
    is_relevant: bool = Field(description="True if directly relevant to the research topic")
    reason: str = Field(description="One short sentence explaining why it is or isn't relevant")


class RelevanceBatch(BaseModel):
    evaluations: List[PaperRelevance]


def expand_search_query(topic: str) -> str:
    """Disambiguate ambiguous abbreviations like 'av' toward autonomous vehicles."""
    cleaned = " ".join((topic or "").strip().split())
    if not cleaned:
        return cleaned

    if re.search(r"\bav\b", cleaned, flags=re.IGNORECASE) and not re.search(
        r"\b(audiovisual|audio-visual|museum|archive|library)\b",
        cleaned,
        flags=re.IGNORECASE,
    ):
        return re.sub(
            r"\bav\b",
            "autonomous vehicles",
            cleaned,
            flags=re.IGNORECASE,
        )

    return cleaned


def _norm_title(title: str) -> str:
    return re.sub(r"[^a-z0-9]+", "", (title or "").lower())


def deduplicate_papers(papers: list[dict]) -> list[dict]:
    """Remove duplicate papers by normalized DOI first, then normalized title + year."""
    by_key: dict[str, dict] = {}

    for p in papers:
        title = (p.get("title") or "").strip()
        if not title:
            continue

        doi = (p.get("doi") or "").strip().lower()
        key = f"doi:{doi}" if doi else f"ty:{_norm_title(title)}:{p.get('year')}"

        existing = by_key.get(key)
        if not existing:
            by_key[key] = p
        else:
            p_score = (1 if p.get("abstract") else 0, p.get("cited_by_count") or 0)
            e_score = (1 if existing.get("abstract") else 0, existing.get("cited_by_count") or 0)
            if p_score > e_score:
                by_key[key] = p

    return list(by_key.values())


def filter_weak_metadata(papers: list[dict]) -> tuple[list[dict], list[dict]]:
    """Separate papers with DOI or abstract from metadata-only/unverified entries."""
    verified = []
    weak = []

    for p in papers:
        has_doi = bool((p.get("doi") or "").strip())
        has_abstract = bool((p.get("abstract") or "").strip())
        item = dict(p)

        if has_doi or has_abstract:
            item["evidence_tier"] = "verified_metadata" if has_doi else "abstract_only"
            verified.append(item)
        else:
            item["evidence_tier"] = "metadata_only_unverified"
            weak.append(item)

    return verified, weak


def score_and_filter_papers(
    topic: str,
    papers: list[dict],
    min_score: float = 0.45,
    min_papers: int = 3,
    max_papers: int = 8,
) -> list[dict]:
    """Use Gemini structured output to score relevance with a minimum paper floor."""
    if not papers:
        return []

    compact = [
        {
            "index": i,
            "title": p.get("title"),
            "year": p.get("year"),
            "venue": p.get("venue"),
            "abstract": (p.get("abstract") or "")[:500],
        }
        for i, p in enumerate(papers)
    ]

    scorer = llm.with_structured_output(RelevanceBatch)
    prompt = f"""
You are a strict academic relevance filter.

Research Topic:
{topic}

Evaluate each paper below against the research topic.
- Score 0.8-1.0: Directly about the topic.
- Score 0.45-0.79: Relevant supporting work in the same domain.
- Score < 0.45: Off-topic or unrelated domain.

Papers:
{json.dumps(compact, ensure_ascii=False)}
"""
    result = scorer.invoke(prompt)
    eval_map = {e.index: e for e in result.evaluations}

    scored_items = []
    for i, p in enumerate(papers):
        ev = eval_map.get(i)
        score = round(ev.relevance_score, 2) if ev else 0.0
        reason = ev.reason if ev else "No score returned"
        is_rel = bool(ev.is_relevant) if ev else False

        enriched = dict(p)
        enriched["relevance_score"] = score
        enriched["relevance_reason"] = reason
        enriched["_is_relevant"] = is_rel
        scored_items.append(enriched)

    kept = [
        item for item in scored_items
        if item["_is_relevant"] and item["relevance_score"] >= min_score
    ]

    kept.sort(
        key=lambda x: (
            1 if x.get("doi") else 0,
            x["relevance_score"],
            x.get("cited_by_count") or 0,
        ),
        reverse=True,
    )

    if len(kept) < min_papers:
        kept_ids = {id(x) for x in kept}
        fallback_pool = sorted(
            [x for x in scored_items if id(x) not in kept_ids],
            key=lambda x: (
                1 if x.get("doi") else 0,
                x["relevance_score"],
                x.get("cited_by_count") or 0,
            ),
            reverse=True,
        )
        for item in fallback_pool:
            item["evidence_tier"] = f"{item.get('evidence_tier', 'verified_metadata')}_fallback"
            kept.append(item)
            if len(kept) >= min_papers:
                break

    kept = kept[:max_papers]

    for idx, p in enumerate(kept, start=1):
        p.pop("_is_relevant", None)
        p["citation_id"] = f"P{idx}"

    return kept


def format_papers_for_agents(papers: list[dict], weak_papers: list[dict] | None = None) -> str:
    """Format verified papers with citation IDs for Analysis & Writer agents."""
    if not papers:
        return "No relevant papers passed the quality filter."

    blocks = []
    for p in papers:
        authors = ", ".join(p.get("authors") or []) or "Unknown authors"
        abstract = p.get("abstract") or "[Abstract unavailable in OpenAlex]"
        doi = p.get("doi") or "[DOI unavailable]"
        tier = p.get("evidence_tier") or "verified_metadata"

        blocks.append(
            f"[{p['citation_id']}] {p['title']}\n"
            f"Evidence Tier: {tier}\n"
            f"Authors: {authors}\n"
            f"Year: {p.get('year')} | Venue: {p.get('venue')} | Citations: {p.get('cited_by_count')}\n"
            f"DOI: {doi}\n"
            f"Relevance: {p.get('relevance_score')} ({p.get('relevance_reason')})\n"
            f"Abstract: {abstract}"
        )

    if weak_papers:
        weak_titles = ", ".join(
            f"{w.get('title')} ({w.get('year')})" for w in weak_papers[:5]
        )
        blocks.append(
            f"[EXCLUDED WEAK METADATA - DO NOT USE FOR STRONG CLAIMS]: {weak_titles}"
        )

    return "\n\n---\n\n".join(blocks)