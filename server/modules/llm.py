import os
from functools import lru_cache
from dotenv import load_dotenv

from langchain_core.prompts import ChatPromptTemplate
from langchain_core.output_parsers import StrOutputParser
from langchain_core.runnables import RunnableLambda

from langchain_groq import ChatGroq

load_dotenv()


# ---------------------------------------------------------------------------
# Internal helpers
# ---------------------------------------------------------------------------

_EMPTY_CONTEXT_FALLBACK = (
    "I'm sorry, but I couldn't find relevant information in the provided documents."
)


def _get_groq_api_key() -> str:
    """Read GROQ_API_KEY from environment with clear error on missing key."""
    key = os.getenv("GROQ_API_KEY")
    if not key:
        raise ValueError(
            "GROQ_API_KEY is not set. "
            "Please add it to your .env file or environment variables."
        )
    return key


@lru_cache(maxsize=1)
def _get_llm() -> ChatGroq:
    """Cached Groq LLM instance — reduces object churn and improves latency."""
    return ChatGroq(
        groq_api_key=_get_groq_api_key(),
        model_name="llama-3.3-70b-versatile",
        temperature=0.3,
    )


# ---------------------------------------------------------------------------
# Public API — signature unchanged
# ---------------------------------------------------------------------------


def get_llm_chain():
    """
    Returns a modern LCEL chain (no retriever dependency).
    Context will be passed dynamically.
    """

    llm = _get_llm()

    prompt = ChatPromptTemplate.from_template("""
You are **MediBot**, an AI-powered assistant helping users understand medical information.

Answer ONLY using the provided context.

---------------------
Context:
{context}
---------------------

User Question:
{question}

---------------------

Instructions:
- Be clear and simple
- Do NOT hallucinate
- If answer not in context, say:
  "I'm sorry, but I couldn't find relevant information in the provided documents."
- Do NOT give diagnosis or medical advice
""")

    # Draft-answer generation only.
    # Final medical safety enforcement happens in verifier.py
    core_chain = prompt | llm | StrOutputParser()

    # Fix #4: empty-context fast fail — skip LLM when context is missing/blank
    def _chain_with_empty_guard(inputs: dict) -> str:
        context = inputs.get("context", "")
        if not context or not str(context).strip():
            return _EMPTY_CONTEXT_FALLBACK
        return core_chain.invoke(inputs)

    chain = RunnableLambda(_chain_with_empty_guard)

    return chain