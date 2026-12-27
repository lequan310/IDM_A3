"""Calls to the LLM on DeepInfra, configured in .env."""

import os
from functools import cache

from dotenv import load_dotenv
from langchain_openai import ChatOpenAI

from src.mac_sql_langgraph.models import LLMCall

# Loaded on import, so LangSmith tracing is on before the graph starts.
load_dotenv()


@cache
def get_model() -> ChatOpenAI:
    return ChatOpenAI(
        model=os.environ["MODEL_NAME"],
        base_url=os.environ["DEEPINFRA_API_BASE"],
        api_key=os.environ["DEEPINFRA_API_KEY"],
        temperature=0.1,  # as in MAC-SQL
        reasoning_effort="none",  # all experiments run with reasoning off
        timeout=180,
        max_retries=5,
    )


def ask(agent: str, prompt: str) -> tuple[str, LLMCall]:
    """Return the reply and a record of what it cost."""
    reply = get_model().invoke(prompt)
    usage = reply.usage_metadata or {}
    call = LLMCall(
        agent=agent,
        input_tokens=usage.get("input_tokens", 0),
        output_tokens=usage.get("output_tokens", 0),
    )
    return reply.text, call
