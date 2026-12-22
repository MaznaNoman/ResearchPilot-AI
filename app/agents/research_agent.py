from langchain.agents import create_agent
from app.llm import llm
from app.tools.research_search import search_research_papers

research_agent = create_agent(
    model=llm,
    tools=[search_research_papers],
    system_prompt="""
    You are an academic Research Agent.

    You MUST use the search_research_papers tool
    for every research request.

    First, search OpenAlex for relevant academic papers.
    Then analyze the retrieved papers and prepare
    a research summary based on their information.

    Never invent paper titles, publication years,
    citations, or DOIs.
    """
)