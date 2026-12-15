"""Text prepared for embedding and for query-time keyword scoring.

The ONNX MiniLM model reads roughly the first 256 tokens, so what comes first
matters: a natural-language description of the chunk (symbol and path split
into words), then compacted code. Whitespace and blank lines are dropped so
more code fits into the same window and tokenizing is faster.
"""
import re

EMBED_CODE_CHARS = 1000
_CAMEL = re.compile(r"(?<=[a-z0-9])(?=[A-Z])|(?<=[A-Z])(?=[A-Z][a-z])")
_NON_WORD = re.compile(r"[^A-Za-z0-9]+")

QUERY_STOPWORDS = {
    "the", "and", "for", "with", "this", "that", "what", "which", "where", "when",
    "how", "does", "did", "are", "is", "was", "were", "who", "why", "can", "you",
    "tell", "me", "explain", "show", "give", "list", "about", "from", "into",
    "file", "files", "function", "functions", "class", "code", "repo", "repository",
    "project", "used", "use", "uses", "work", "works", "please", "all", "any",
    "there", "their", "its", "these", "those", "have", "has", "not", "but",
}


def split_identifier(text: str) -> list[str]:
    """'getUserByID' / 'get_user_by_id' / 'app/api/auth.py' -> lowercase words."""
    words = []
    for part in _NON_WORD.split(text or ""):
        if part:
            words.extend(w.lower() for w in _CAMEL.split(part) if w)
    return words


def compact_code(code: str, limit: int = EMBED_CODE_CHARS) -> str:
    """Code with blank lines and repeated spaces removed, cut to ``limit`` characters."""
    lines = (re.sub(r"[ \t]+", " ", line).strip() for line in (code or "").splitlines())
    return "\n".join(line for line in lines if line)[:limit]


def build_embedding_text(chunk: dict) -> str:
    symbol = chunk.get("symbol_name") or ""
    kind = chunk.get("symbol_type") or "code"
    path = chunk.get("file_path") or ""
    description = (
        f"{kind} {' '.join(split_identifier(symbol))} "
        f"in {' '.join(split_identifier(path))}"
    ).strip()
    return (
        f"{description}\n"
        f"Path: {path}\n"
        f"Symbol: {symbol}\n"
        f"{compact_code(chunk.get('content', ''))}"
    )


def query_keywords(query: str) -> list[str]:
    """Meaningful lowercase words of a question (identifiers split into their parts)."""
    seen: dict[str, None] = {}
    for word in split_identifier(query):
        if len(word) >= 3 and word not in QUERY_STOPWORDS:
            seen.setdefault(word)
    return list(seen)


_CODE_TOKEN = re.compile(r"[A-Za-z_]\w*(?:\.\w+)*")


def expand_query(query: str) -> str:
    """The question plus each code-like name spelled out as words ("get_user" -> "get user").

    Indexed text describes symbols in words, so this lets a question that
    names an identifier match it.
    """
    spelled = []
    for token in _CODE_TOKEN.findall(query or ""):
        code_like = "_" in token or "." in token or (token != token.lower() and token != token.capitalize())
        if code_like:
            spelled.append(" ".join(split_identifier(token)))
    return f"{query}\n{' '.join(spelled)}" if spelled else query


def keyword_score(keywords: list[str], metadata: dict, content: str) -> float:
    """0..1: how many query words appear in the symbol/path (strong) or the code (weak)."""
    if not keywords:
        return 0.0
    name_words = set(split_identifier(f"{metadata.get('symbol_name', '')} {metadata.get('file_path', '')}"))
    lowered = (content or "").lower()
    score = 0.0
    for word in keywords:
        if word in name_words:
            score += 1.0
        elif word in lowered:
            score += 0.4
    return min(1.0, score / len(keywords))
