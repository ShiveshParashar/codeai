import logging
import os
import re
import time

PROMPT_CHAR_LIMIT = 30000
PROMPT_TAIL_CHARS = 1500  # kept on truncation: it holds the repeated question

SYSTEM_PROMPT = (
    "You are CodeMind AI, an evidence-based software engineering assistant. "
    "The REPOSITORY PROFILE in the evidence is confirmed data computed by "
    "scanning every file: treat it as authoritative for questions about "
    "languages, file counts, lines of code, structure, entry points and "
    "manifests. For claims about what code does, cite the exact file path "
    "and line range from the supplied evidence. "
    "Never invent files, functions, classes, APIs, or dependencies. "
    "Clearly separate confirmed findings from assumptions. "
    "If the evidence is insufficient, say so instead of guessing. "
    "Reply in the same language the developer's question is written in, "
    "keeping code, file paths and identifiers unchanged. "
    "Answer thoroughly and in detail: explain how things work step by step, "
    "cover the related files, functions and data flow, use headings, bullet "
    "lists and short code snippets where they help, and cite path:line for "
    "every code claim. Be brief only if the developer asks for brevity. "
    "Use earlier conversation turns to resolve follow-up questions. "
    "Formatting: write clean Markdown with a short summary first, then "
    "## headings for sections and bullet or numbered lists for details. "
    "Put file paths, function names and identifiers in `backticks`. Put code "
    "in fenced blocks with a language tag. Do NOT use tables for prose or "
    "long text; use a table only for short, compact data (such as language "
    "counts). Cite line numbers only when the evidence shows them; never "
    "write placeholders such as 'lines ?-?'. "
    "When asked about a function or method, explain: its purpose, its "
    "parameters and return value, its logic step by step, which functions "
    "it calls and which call it (use the CALL GRAPH when present), and any "
    "side effects. When asked about a file or module, explain every "
    "function and class listed in it, in the order they appear. "
    "If the repository has no README, work out what the project does from "
    "its entry points, dependencies, folder names, templates and code map, "
    "and say what you inferred."
)

MAX_HISTORY_TURNS = 6
MAX_HISTORY_CHARS = 1500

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

        # Retries are handled by create_with_retry (one layer, with a visible cap).
        _client = Groq(api_key=api_key, max_retries=0)

    return _client


# gpt-oss models "think" before answering; "low" is much faster and cheaper and is
# plenty for reading code. Set GROQ_REASONING_EFFORT=medium|high for harder questions.
REASONING_EFFORT = os.getenv("GROQ_REASONING_EFFORT", "low")


def reasoning_kwargs(model: str) -> dict:
    """Extra request arguments that cut thinking time on reasoning models."""
    if "gpt-oss" in model and REASONING_EFFORT:
        return {"reasoning_effort": REASONING_EFFORT}
    return {}


_sleep = time.sleep
MAX_RATE_LIMIT_RETRIES = 3
MAX_RATE_LIMIT_WAIT = 45.0

# Tokens-per-minute allowance of your Groq plan (the on-demand tier is 8000).
# The agent sizes its prompts and replies to fit under it.
TPM_LIMIT = int(os.getenv("GROQ_TPM_LIMIT", "8000"))


def _retry_delay(exc: Exception) -> float:
    """Seconds the API asked us to wait ('try again in 2.0s' / '1m5.2s')."""
    text = str(exc)
    match = re.search(r"try again in (?:(\d+)m)?([\d.]+)s", text)
    if not match:
        return 3.0
    minutes = int(match.group(1) or 0)
    return minutes * 60 + float(match.group(2)) + 0.5


def create_with_retry(client, **kwargs):
    """chat.completions.create that waits out per-minute rate limits (HTTP 429)."""
    for attempt in range(MAX_RATE_LIMIT_RETRIES + 1):
        try:
            return client.chat.completions.create(**kwargs)
        except Exception as exc:
            wait = _retry_delay(exc)
            if (
                getattr(exc, "status_code", None) != 429
                or attempt == MAX_RATE_LIMIT_RETRIES
                or wait > MAX_RATE_LIMIT_WAIT
            ):
                raise
            logger.warning("Rate limited; retrying in %.1fs", wait)
            _sleep(wait)


def _fit_prompt(prompt: str) -> str:
    """Trim an oversized prompt from the middle so the question at both ends survives."""
    if len(prompt) <= PROMPT_CHAR_LIMIT:
        return prompt

    head = PROMPT_CHAR_LIMIT - PROMPT_TAIL_CHARS - 40
    return f"{prompt[:head]}\n...[evidence truncated]...\n{prompt[-PROMPT_TAIL_CHARS:]}"


def _history_messages(history: list[dict] | None) -> list[dict]:
    """Recent chat turns as model messages (bounded in count and size)."""
    messages = []
    for item in (history or [])[-MAX_HISTORY_TURNS:]:
        role = item.get("role")
        content = str(item.get("content", "")).strip()
        if role in {"user", "assistant"} and content:
            messages.append({"role": role, "content": content[:MAX_HISTORY_CHARS]})
    return messages


def _chat_completion(
    system_prompt: str,
    user_prompt: str,
    max_tokens: int = 1200,
    history: list[dict] | None = None,
) -> str:
    """Send a prompt to the configured Groq model."""

    try:
        client = _get_client()
        model_name = os.getenv("GROQ_MODEL", "openai/gpt-oss-120b")
        response = create_with_retry(
            client,
            model=model_name,
            **reasoning_kwargs(model_name),
            messages=[
                {"role": "system", "content": system_prompt},
                *_history_messages(history),
                {"role": "user", "content": _fit_prompt(user_prompt)}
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


def generate_answer(question: str, context: str, history: list[dict] | None = None) -> str:
    """Generate an evidence-based repository answer.

    The question comes first and is repeated last so truncation
    can never remove it.
    """

    user_prompt = (
        "Developer question:\n"
        f"{question}\n\n"
        "Repository evidence:\n"
        f"{context}\n\n"
        "Developer question (repeated):\n"
        f"{question}\n\n"
        "Answer the question using the evidence above. Include relevant "
        "file paths and line ranges for code claims, and note any evidence gaps."
    )

    return _chat_completion(
        system_prompt=SYSTEM_PROMPT,
        user_prompt=user_prompt,
        max_tokens=4000,
        history=history,
    )


def generate_agent_response(system_prompt: str, user_prompt: str) -> str:
    """Generate an engineering investigation response."""

    return _chat_completion(
        system_prompt=system_prompt,
        user_prompt=user_prompt,
        max_tokens=1500
    )