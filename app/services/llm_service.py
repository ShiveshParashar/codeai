import logging
import os

from dotenv import load_dotenv

load_dotenv()

logger = logging.getLogger(__name__)

_client = None


def _get_client():
    global _client

    api_key = os.getenv("GROQ_API_KEY")
    if not api_key:
        raise RuntimeError("GROQ_API_KEY is missing from .env")

    if _client is None:
        try:
            from groq import Groq
        except ImportError:
            raise RuntimeError("The Groq Python package is not installed")

        _client = Groq(api_key=api_key)

    return _client


def _chat_completion(
    system_prompt: str,
    user_prompt: str,
    max_tokens: int = 1200
) -> str:
    """Send a prompt to the configured Groq model."""

    try:
        client = _get_client()
        model_name = os.getenv("GROQ_MODEL", "openai/gpt-oss-120b")
        response = client.chat.completions.create(
            model=model_name,
            messages=[
                {"role": "system", "content": system_prompt},
                {"role": "user", "content": user_prompt[:12000]}
            ],
            temperature=0.2,
            max_tokens=max_tokens
        )

        content = response.choices[0].message.content
        if not content:
            raise RuntimeError("Groq returned an empty response")

        return content

    except Exception:
        logger.exception("Groq chat completion failed")
        raise


def generate_answer(question: str, context: str) -> str:
    """Generate an evidence-based repository answer."""

    system_prompt = (
        "You are CodeMind AI, an evidence-based software engineering assistant. "
        "Answer only from the supplied repository evidence. "
        "Mention exact file paths and line ranges. "
        "Do not invent files, functions, classes, APIs, or dependencies. "
        "Clearly separate confirmed findings from assumptions. "
        "If the evidence is insufficient, say that the implementation is inconclusive."
    )

    user_prompt = (
        "Repository evidence:\n"
        f"{context[:12000]}\n\n"
        "Developer question:\n"
        f"{question}\n\n"
        "Return concise technical findings, relevant source references, "
        "how the code works, and any evidence gaps."
    )

    return _chat_completion(
        system_prompt=system_prompt,
        user_prompt=user_prompt,
        max_tokens=1000
    )


def generate_agent_response(system_prompt: str, user_prompt: str) -> str:
    """Generate an engineering investigation response."""

    return _chat_completion(
        system_prompt=system_prompt,
        user_prompt=user_prompt,
        max_tokens=1500
    )