"""Calls to the LLM on DeepInfra, configured in .env."""

import os
from functools import cache

from dotenv import load_dotenv
from langchain_openai import ChatOpenAI
from openai import LengthFinishReasonError
from pydantic import BaseModel

from src.mac_sql_langgraph.models import LLMCall

# Loaded on import, so LangSmith tracing is on before the graph starts.
load_dotenv()


@cache
def get_model(max_tokens: int = 8192) -> ChatOpenAI:
    return ChatOpenAI(
        model=os.environ["MODEL_NAME"],
        base_url=os.environ["DEEPINFRA_API_BASE"],
        api_key=os.environ["DEEPINFRA_API_KEY"],
        temperature=0.1,  # as in MAC-SQL
        reasoning_effort="none",  # all experiments run with reasoning off
        max_tokens=max_tokens,  # stops replies that never end; normal ones stay under 5000
        timeout=90,  # seconds per attempt
        max_retries=2,
    )


def ask(agent: str, prompt: str, max_tokens: int = 8192) -> tuple[str, LLMCall]:
    """Return the reply and a record of what it cost."""
    reply = get_model(max_tokens).invoke(prompt)
    return reply.text, _record(agent, reply)


def ask_structured[T: BaseModel](
    agent: str, prompt: str, schema: type[T], max_tokens: int = 2048
) -> tuple[T | None, LLMCall]:
    """Like ask, but the reply is parsed into schema. None if it doesn't fit or is cut off."""
    model = get_model(max_tokens).with_structured_output(schema, method="json_schema", include_raw=True)
    try:
        output = model.invoke(prompt)
    except LengthFinishReasonError as error:  # cut off at max_tokens, so the JSON is incomplete
        usage = error.completion.usage
        return None, LLMCall(agent=agent, input_tokens=usage.prompt_tokens, output_tokens=usage.completion_tokens)
    return output["parsed"], _record(agent, output["raw"])


def _record(agent: str, reply) -> LLMCall:
    usage = reply.usage_metadata or {}
    return LLMCall(
        agent=agent,
        input_tokens=usage.get("input_tokens", 0),
        output_tokens=usage.get("output_tokens", 0),
    )
