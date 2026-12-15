import re
import time
from collections import OrderedDict
from pathlib import Path, PurePosixPath

from app.services.repo_profile_service import ensure_profile, profile_to_text
from app.services.vector_service import (
    find_chunks_containing,
    get_file_chunks,
    get_repo_map,
    search_code,
)

CONTEXT_CHAR_BUDGET = 22000


def _agent_context_budget() -> int:
    """Starting evidence for the agent, sized to the plan's per-minute token limit.

    The agent fetches whatever else it needs with tools, so this stays small.
    """
    from app.services.llm_service import TPM_LIMIT

    return max(5000, min(CONTEXT_CHAR_BUDGET, int(TPM_LIMIT * 0.6)))

PROFILE_CHAR_BUDGET = 5000
FILE_CHAR_BUDGET = 9000
VECTOR_RESULTS = 15
MAX_FILE_MATCHES = 3
MAX_IDENTIFIERS = 5
MAX_RELATION_LINES = 40

_FUNCTION_WORDS = (
    "explain the function", "explain function", "explain the method",
    "explain the class", "functions in", "functions inside", "functions of",
    "functions are", "functions does", "list of functions", "all functions",
    "all the functions", "each function", "every function", "what functions",
    "which functions", "methods in", "methods of", "explain all",
    "explain every", "explain each", "explain the functions",
    "what does the function", "what does the method", "how does the function",
)
_RELATION_WORDS = (
    "who calls", "called by", "callers", "what calls", "calls what",
    "depends on", "depend on", "dependents", "imported by",
    "impact", "affected", "call graph", "used by", "usages",
    "references to", "where is it used", "where is it called",
)
_STATS_WORDS = (
    "language", "tech stack", "technolog", "how many", "lines of code",
    "loc", "number of", "file count", "count of", "how big", "size of",
    "framework", "written in", "built with", "built using",
    "folders", "directories",
)
_SETUP_WORDS = (
    "install", "run ", "run?", "how to run", "how do i run", "setup", "set up",
    "dependenc", "docker", "env", "requirement", "getting started",
    "deploy", "start the", "configure", "configuration",
)
_OVERVIEW_WORDS = (
    "structure", "architecture", "purpose", "entry point", "entrypoint",
    "overview", "what does this", "what is this", "summar", "folder",
    "director", "readme", "about this", "explain the project",
    "explain this project", "explain the repo", "how is the project",
    "main file", "organized", "organised", "flow", "workflow", "how does it work",
    "how it works", "what does it do", "what it does", "what do they do",
    "tell me about", "describe the project", "describe this", "main features",
    "key features", "features of", "components", "modules", "what is it for",
    "what is the use", "use case", "what problem",
)

_SETUP_FILES = {
    "requirements.txt", "package.json", "pyproject.toml", "setup.py",
    "dockerfile", "docker-compose.yml", "docker-compose.yaml",
    ".env.example", "makefile", "pom.xml", "go.mod", "cargo.toml",
}

_STOPWORDS = {
    "the", "and", "for", "with", "this", "that", "what", "which", "where",
    "when", "how", "does", "did", "are", "is", "was", "were", "who", "why",
    "can", "you", "tell", "me", "explain", "show", "give", "list", "about",
    "from", "into", "file", "files", "function", "functions", "class",
    "classes", "method", "code", "repo", "repository", "project", "used",
    "use", "uses", "work", "works", "handled", "handle", "detail", "details",
    "detailed", "please", "all", "any", "there", "their", "its", "these",
    "those", "have", "has", "had", "not", "but", "also", "more", "than",
    "calls", "call", "called", "implemented", "implementation", "defined",
}


def _find_mentioned_files(question: str, profile: dict | None) -> list[str]:
    """Paths from the profile that the question names (full path or file name)."""
    if not profile:
        return []

    files = profile.get("files", [])
    lowered = question.lower()
    tokens = {
        token.strip(".,;:!?()[]'\"`").lower()
        for token in re.findall(r"[\w./\\-]+\.\w{1,8}|\bDockerfile\b|\bMakefile\b", question)
    }
    tokens = {token.replace("\\", "/") for token in tokens if token}

    exact = [path for path in files if path.lower() in lowered]
    if exact:
        # Prefer the most specific (longest) paths.
        return sorted(exact, key=len, reverse=True)[:MAX_FILE_MATCHES]

    matches = [
        path for path in files
        if PurePosixPath(path).name.lower() in tokens
    ]
    return matches[:MAX_FILE_MATCHES]


_DIR_CONTEXT_WORDS = (
    "folder", "directory", "dir ", "package", "module", "subpackage",
    "component", "section", "part of",
)


def _find_mentioned_dirs(question: str, profile: dict | None) -> list[str]:
    """Folders from the profile that the question names (full path or folder name)."""
    if not profile or not profile.get("files"):
        return []

    from app.services.path_summary import directories_of

    folders = directories_of(profile["files"])
    lowered = f" {question.lower()} "
    tokens = {
        token.strip(".,;:!?()[]'\"`/").lower().replace("\\", "/")
        for token in re.findall(r"[\w./\\-]+", question)
    }
    tokens.discard("")
    has_context = any(word in lowered for word in _DIR_CONTEXT_WORDS)

    exact = [d for d in folders if d.lower() in tokens or f"{d.lower()}/" in lowered]
    if exact:
        # "pkg/sub" also contains "pkg/": keep only the most specific folders.
        exact = [d for d in exact if not any(o != d and o.startswith(d + "/") for o in exact)]
        return sorted(exact, key=len, reverse=True)[:MAX_FILE_MATCHES]

    by_name = [
        d for d in folders
        if PurePosixPath(d).name.lower() in tokens
        and len(PurePosixPath(d).name) >= 4
        and PurePosixPath(d).name.lower() not in _STOPWORDS
    ]
    # A bare folder name is only trusted with folder-ish wording or when it is unambiguous.
    if by_name and (has_context or len(by_name) == 1):
        return sorted(by_name, key=lambda d: (d.count("/"), d))[:MAX_FILE_MATCHES]
    return []


def extract_identifiers(question: str) -> list[str]:
    """Code-like names in a question (snake_case, CamelCase, dotted), best first."""
    words = re.findall(r"[A-Za-z_][\w]*(?:\.[A-Za-z_]\w*)*", question)
    scored = []
    seen = set()

    for word in words:
        key = word.lower()
        if key in _STOPWORDS or len(word) < 3 or key in seen:
            continue
        seen.add(key)
        code_like = "_" in word or "." in word or (word != word.lower() and word != word.capitalize())
        scored.append((0 if code_like else 1, word))

    scored.sort(key=lambda item: item[0])
    return [word for _, word in scored[:MAX_IDENTIFIERS]]


def classify_question(question: str, profile: dict | None = None) -> str:
    """Return "file", "path", "functions", "relations", "stats", "setup", "overview" or "code"."""
    if _find_mentioned_files(question, profile):
        return "file"

    text = f" {question.lower()} "
    if _find_mentioned_dirs(question, profile) and not any(w in text for w in _RELATION_WORDS):
        return "path"

    text = f" {question.lower()} "

    for intent, words in (
        ("functions", _FUNCTION_WORDS),
        ("relations", _RELATION_WORDS),
        ("stats", _STATS_WORDS),
        ("setup", _SETUP_WORDS),
        ("overview", _OVERVIEW_WORDS),
    ):
        if any(word in text for word in words):
            return intent

    return "code"


def _format_chunk(chunk: dict) -> str:
    meta = chunk.get("metadata", {})
    return (
        f"[{meta.get('file_path', 'unknown')}:{meta.get('start_line')}-"
        f"{meta.get('end_line')}] {meta.get('symbol_name', '')} "
        f"({meta.get('symbol_type', '')})\n{chunk.get('content', '')}"
    )


def _doc_paths(profile: dict | None, intent: str) -> list[str]:
    """README (and, for setup, build/run manifests) found by the scan."""
    if not profile:
        return []

    paths = []
    for path in profile.get("files", []):
        name = PurePosixPath(path).name.lower()
        if name.startswith("readme"):
            paths.append(path)
        elif intent == "setup" and name in _SETUP_FILES:
            paths.append(path)

    # Shallowest first: the root README matters most.
    return sorted(paths, key=lambda p: (p.count("/"), p))[:8]


def _read_file(repository_id: str, path: str, limit: int = FILE_CHAR_BUDGET) -> str:
    """Full text of a repository file from disk (not just indexed chunks)."""
    try:
        from app.services.repository_service import get_repository_path

        root = Path(get_repository_path(repository_id)).resolve()
        target = (root / path).resolve()
        if root not in target.parents:
            return ""
        text = target.read_text(encoding="utf-8", errors="ignore")
    except Exception:
        return ""

    if len(text) > limit:
        text = text[:limit] + "\n...[file truncated]"
    return f"FULL FILE {path}:\n{text}"


_CODE_SYMBOL_TYPES = {"function", "async_function", "class", "method"}


def _file_outline(chunks: list[dict]) -> tuple[str, list[str]]:
    """Outline of the functions/classes in a file, plus their names."""
    rows = []
    names = []
    for chunk in chunks:
        meta = chunk.get("metadata", {})
        if meta.get("symbol_type") not in _CODE_SYMBOL_TYPES:
            continue
        names.append(meta["symbol_name"])
        rows.append(
            f"- {meta['symbol_name']} ({meta['symbol_type']}), "
            f"lines {meta.get('start_line')}-{meta.get('end_line')}"
        )
    if not rows:
        return "", []
    return "FUNCTIONS AND CLASSES IN THIS FILE (explain each one)\n" + "\n".join(rows), names


def _scan_definitions(repository_id: str, identifiers: list[str]) -> str:
    """Definitions of named symbols found by scanning files (no index needed)."""
    try:
        from app.services.agent_tools import RepoTools

        tools = RepoTools(repository_id)
        blocks = [tools._definitions_from_text(name) for name in identifiers]
    except Exception:
        return ""
    return "\n\n".join(block for block in blocks if block)[:6000]


def _relation_text(repository_id: str, identifiers: list[str]) -> str:
    """Callers and callees of named symbols, from the dependency graph."""
    if not identifiers:
        return ""

    try:
        from app.dashboard.dependency_graph_service import load_full_graph

        graph = load_full_graph(repository_id)
    except Exception:
        return ""

    nodes = {str(n["id"]): n for n in graph.get("nodes", [])}
    calls = [e for e in graph.get("edges", []) if e.get("label") == "CALLS"]

    def describe(node_id: str) -> str:
        node = nodes.get(node_id, {})
        path = node.get("path") or ""
        return f"{node.get('label', node_id)}" + (f" ({path})" if path else "")

    lines = []
    for identifier in identifiers:
        needle = identifier.lower()
        targets = [
            node_id for node_id, node in nodes.items()
            if node.get("group") == "Symbol"
            and (str(node.get("label", "")).lower() == needle
                 or str(node.get("label", "")).lower().endswith("." + needle))
        ]
        for node_id in targets[:5]:
            callers = sorted({describe(str(e["from"])) for e in calls if str(e["to"]) == node_id})
            callees = sorted({describe(str(e["to"])) for e in calls if str(e["from"]) == node_id})
            lines.append(f"{describe(node_id)}:")
            lines.append("  called by: " + (", ".join(callers[:15]) or "none found"))
            lines.append("  calls: " + (", ".join(callees[:15]) or "none found"))

    if not lines:
        return ""

    header = "CALL GRAPH (static analysis; may miss dynamic calls)"
    return header + "\n" + "\n".join(lines[:MAX_RELATION_LINES])


def build_context(
    repository_id: str,
    question: str,
    history: list[dict] | None = None,
    budget: int = CONTEXT_CHAR_BUDGET,
) -> tuple[str, list[dict], str]:
    """Assemble prompt context. Returns (context, sources, intent)."""
    profile = ensure_profile(repository_id)
    intent = classify_question(question, profile)

    # Short follow-ups ("explain more") borrow the previous user question.
    search_query = question
    if history and len(question) < 60:
        previous = [m["content"] for m in history if m.get("role") == "user"]
        if previous:
            search_query = f"{previous[-1]}\n{question}"

    identifiers = extract_identifiers(search_query)

    # The agent gets a file list up front so it does not waste steps browsing folders.
    profile_text = profile_to_text(
        profile,
        detailed=intent in {"stats", "overview", "setup"} or budget < CONTEXT_CHAR_BUDGET,
    )
    parts = [profile_text[:PROFILE_CHAR_BUDGET]]
    used = len(parts[0])

    candidates: list[dict] = []
    path_sources: list[dict] = []
    relation_names = list(identifiers)

    if intent == "file":
        # Outline first, so every function in the file gets explained.
        for path in _find_mentioned_files(question, profile):
            file_chunks = get_file_chunks(repository_id, path)
            outline, names = _file_outline(file_chunks)
            if outline:
                parts.append(f"{path}\n{outline}")
                used += len(parts[-1]) + 2
                relation_names.extend(names[:15])

    if intent in {"relations", "code", "file", "functions"}:
        relations = _relation_text(repository_id, relation_names)
        if relations:
            parts.append(relations)
            used += len(relations) + 2

    if intent == "functions":
        # Broad "which/all functions" questions get the whole code map.
        code_map = get_repo_map(repository_id)
        if code_map:
            parts.append(code_map)
            used += len(code_map) + 2

    if intent == "file":
        for path in _find_mentioned_files(question, profile):
            full = _read_file(repository_id, path)
            if full and used + len(full) < budget - 4000:
                parts.append(full)
                used += len(full) + 2
            else:
                candidates.extend(get_file_chunks(repository_id, path))

    if intent == "path":
        from app.services.path_summary import summarize_path
        from app.services.repository_service import get_repository_path

        root = Path(get_repository_path(repository_id)).resolve()
        for folder in _find_mentioned_dirs(question, profile):
            digest = summarize_path(root, (profile or {}).get("files", []), folder)
            parts.append(digest)
            used += len(digest) + 2
            path_sources.append({"file_path": folder, "symbol_name": None, "start_line": None, "end_line": None})

    if intent in {"overview", "setup"}:
        for path in _doc_paths(profile, intent):
            candidates.extend(get_file_chunks(repository_id, path))

    if intent == "overview":
        # Works without a README: show what the code is made of and where it starts.
        code_map = get_repo_map(repository_id)
        if code_map:
            parts.append(code_map)
            used += len(code_map) + 2
        for path in (profile or {}).get("entry_points", [])[:3]:
            entry = _read_file(repository_id, path, limit=3500)
            if entry:
                parts.append(entry)
                used += len(entry) + 2

    # Named symbols: show their definitions even when the repository is not
    # indexed (yet) by scanning the files directly.
    if intent in {"code", "functions", "relations", "file"} and identifiers:
        scanned = _scan_definitions(repository_id, identifiers[:3])
        if scanned and used + len(scanned) < budget - 2000:
            parts.append("DEFINITIONS FOUND BY SCANNING FILES\n" + scanned)
            used += len(scanned) + 40

    # Exact matches for named symbols beat fuzzy similarity.
    for identifier in identifiers:
        try:
            candidates.extend(find_chunks_containing(repository_id, identifier, limit=4))
        except Exception:
            pass

    try:
        candidates.extend(search_code(repository_id, search_query, limit=VECTOR_RESULTS))
    except Exception:
        # Missing embeddings/Chroma must not break profile-based answers.
        pass

    seen_ids: set = set()
    sources: list[dict] = list(path_sources)
    seen_sources: set[tuple] = set()

    for chunk in candidates:
        meta = chunk.get("metadata", {})
        chunk_id = chunk.get("id") or (
            meta.get("file_path"), meta.get("start_line"), meta.get("symbol_name"),
        )
        if chunk_id in seen_ids:
            continue
        seen_ids.add(chunk_id)

        text = _format_chunk(chunk)
        remaining = budget - used - 2
        if remaining < 300:
            break
        if len(text) > remaining:
            text = text[:remaining] + "\n...[truncated]"

        parts.append(text)
        used += len(text) + 2

        source_key = (
            meta.get("file_path"), meta.get("symbol_name"),
            meta.get("start_line"), meta.get("end_line"),
        )
        if source_key not in seen_sources:
            seen_sources.add(source_key)
            sources.append({
                "file_path": meta.get("file_path"),
                "symbol_name": meta.get("symbol_name"),
                "start_line": meta.get("start_line"),
                "end_line": meta.get("end_line"),
            })

    # Whole files read from disk are sources too.
    for part in parts:
        if part.startswith("FULL FILE "):
            path = part.split("\n", 1)[0][len("FULL FILE "):-1]
            sources.insert(0, {"file_path": path, "symbol_name": None, "start_line": None, "end_line": None})

    return "\n\n".join(parts), sources, intent


_ONE_SHOT_INTENTS = {"stats", "overview", "setup"}
_DEPTH_WORDS = ("every file", "each file", "all files", "line by line", "in detail", "step by step", "deep dive")


def _evidence_is_complete(intent: str, context: str) -> bool:
    """True when the gathered evidence already answers the question on its own.

    Overview/setup/stats questions are answered from the profile, docs and code
    map. A file question qualifies only if the whole file was included.
    """
    if intent in _ONE_SHOT_INTENTS:
        return True
    if intent == "path":
        # The folder digest lists every file; skip the investigation unless it was cut short.
        return "FOLDER SUMMARY" in context and "more source files" not in context
    if intent == "file":
        return "FULL FILE " in context and "[file truncated]" not in context
    return False


def _merge_sources(*groups: list[dict], limit: int = 14) -> list[dict]:
    seen = set()
    merged = []
    for group in groups:
        for source in group:
            key = (source.get("file_path"), source.get("symbol_name"),
                   source.get("start_line"), source.get("end_line"))
            if key not in seen:
                seen.add(key)
                merged.append(source)
    return merged[:limit]


def _answer_question_raw(
    repository_id: str,
    question: str,
    history: list[dict] | None = None,
) -> dict:
    """Answer any question about a repository in detail, with conversation memory.

    Runs the investigating agent (tools: read, grep, symbols, call graph,
    search) and falls back to a single-shot answer if tool use fails.
    """
    import logging
    import os

    from app.services.llm_service import generate_answer

    agent_enabled = os.getenv("AGENT_TOOLS", "1") != "0"
    fast_path = os.getenv("AGENT_FAST_PATH", "1") != "0"

    # Questions whose evidence is fully gathered up front need ONE model call,
    # not an investigation loop: stats, overview, setup, and whole-file questions.
    profile = ensure_profile(repository_id)
    planned_intent = classify_question(question, profile)

    wants_depth = any(w in question.lower() for w in _DEPTH_WORDS)
    if planned_intent == "path" and wants_depth:
        planned_intent = "code"  # "explain every file in X" deserves the full investigation

    if agent_enabled and fast_path and planned_intent in _ONE_SHOT_INTENTS | {"file", "path"}:
        context, sources, intent = build_context(repository_id, question, history)
        if _evidence_is_complete(intent, context):
            answer = generate_answer(question, context, history=history)
            return {"answer": answer, "sources": sources, "intent": intent, "steps": []}

    context, sources, intent = build_context(
        repository_id, question, history,
        budget=_agent_context_budget() if agent_enabled else CONTEXT_CHAR_BUDGET,
    )

    # Profile-only questions (languages, counts) are answered directly.
    if agent_enabled and intent != "stats":
        try:
            from app.services.agent_loop import run_agent

            result = run_agent(repository_id, question, context, history)
            return {
                "answer": result["answer"],
                "sources": _merge_sources(result["sources"], sources),
                "intent": intent,
                "steps": result["steps"],
            }
        except Exception:
            logging.getLogger(__name__).exception("Agent loop failed; using single-shot answer")
            context, sources, intent = build_context(repository_id, question, history)

    answer = generate_answer(question, context, history=history)
    return {"answer": answer, "sources": sources, "intent": intent, "steps": []}


# Repeat questions (for example the starter buttons) are answered instantly.
_CACHE_TTL_SECONDS = 1800
_CACHE_MAX_ENTRIES = 200
_answer_cache: "OrderedDict[tuple, tuple[float, dict]]" = OrderedDict()


def _cache_key(repository_id: str, question: str, history: list[dict] | None) -> tuple:
    recent = tuple(str(m.get("content", ""))[:200] for m in (history or [])[-2:])
    return (repository_id, " ".join(question.lower().split()), recent)


def _cache_get(key: tuple) -> dict | None:
    entry = _answer_cache.get(key)
    if entry is None:
        return None
    stored_at, result = entry
    if time.monotonic() - stored_at > _CACHE_TTL_SECONDS:
        _answer_cache.pop(key, None)
        return None
    _answer_cache.move_to_end(key)
    return {**result, "cached": True}


def _cache_put(key: tuple, result: dict) -> None:
    _answer_cache[key] = (time.monotonic(), result)
    _answer_cache.move_to_end(key)
    while len(_answer_cache) > _CACHE_MAX_ENTRIES:
        _answer_cache.popitem(last=False)


def answer_question(
    repository_id: str,
    question: str,
    history: list[dict] | None = None,
) -> dict:
    """Answer a question, then verify the citations and add follow-up suggestions."""
    from app.services.answer_checks import suggest_followups, with_citation_warning
    from app.services.repository_service import get_repository_path

    key = _cache_key(repository_id, question, history)
    cached = _cache_get(key)
    if cached is not None:
        return cached

    result = _answer_question_raw(repository_id, question, history)
    files = (ensure_profile(repository_id) or {}).get("files", [])

    try:
        root = Path(get_repository_path(repository_id)).resolve()
        result["answer"] = with_citation_warning(result["answer"], files, root)
    except Exception:
        pass  # a failed check must never lose the answer

    result["suggestions"] = suggest_followups(result.get("intent", ""), result.get("sources", []), files)
    _cache_put(key, result)
    return result
