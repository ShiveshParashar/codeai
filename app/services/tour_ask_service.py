"""Ask-the-tour: "show me how payments work" becomes a short custom tour.

Relevant code is found with three signals (semantic search over the index, word
matches on file paths and symbol names, and a content scan when those are thin),
then ordered as a flow along the import graph: where a request enters first, where
the data ends up last. The LLM only explains each stop in terms of the question; the
stops, their order and the line citations come from the code.
"""

import json
import re
from collections import OrderedDict
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path, PurePosixPath

from app.services import tour_service as tour

MAX_QUESTION_CHARS = 300
MAX_ASK_STOPS = 7
MAX_SEEDS = 5
MIN_SEED_SCORE = 2.0
HUB_IMPORTERS = 4              # a file this many others import is a utility, not part of one flow
SEMANTIC_RESULTS = 14
CONTENT_SCAN_FILES = 300
CONTENT_SCAN_BYTES = 150_000
AI_ASK_WAIT_SECONDS = 20
CACHE_SIZE = 24

STOPWORDS = {
    "show", "me", "how", "the", "does", "do", "is", "are", "what", "where", "which", "who", "why", "when",
    "work", "works", "working", "explain", "take", "walk", "through", "tour", "about", "into", "from", "with",
    "this", "that", "these", "those", "and", "for", "can", "you", "your", "our", "its", "get", "gets", "use",
    "used", "uses", "using", "code", "app", "application", "project", "repo", "repository", "all", "any", "work",
    "happens", "happen", "flow", "part", "parts", "thing", "things", "please", "tell", "give", "see", "find",
}

_cache: "OrderedDict[tuple[str, str], dict]" = OrderedDict()


def _words(text: str) -> list[str]:
    """Lower-case word pieces of a name: snake_case, kebab-case, camelCase and paths."""
    spaced = re.sub(r"([a-z0-9])([A-Z])", r"\1 \2", text)
    return [w for w in re.split(r"[^A-Za-z0-9]+", spaced.lower()) if w]


def _stem(word: str) -> str:
    for suffix in ("ing", "ies", "es", "s", "ed"):
        if word.endswith(suffix) and len(word) - len(suffix) >= 4:
            return word[: -len(suffix)] + ("y" if suffix == "ies" else "")
    return word


def question_terms(question: str) -> list[str]:
    seen, terms = set(), []
    for word in _words(question):
        if len(word) < 3 or word in STOPWORDS:
            continue
        stem = _stem(word)
        if stem not in seen:
            seen.add(stem)
            terms.append(stem)
    return terms


def _matches(term: str, words: list[str]) -> bool:
    return any(
        w == term or (len(term) >= 4 and (w.startswith(term) or (len(w) >= 4 and term.startswith(w))))
        for w in words
    )


# ---------------------------------------------------------------- finding relevant code

def _semantic_hits(repository_id: str, question: str) -> list[dict]:
    try:
        from app.services.vector_service import search_code

        return search_code(repository_id, question, limit=SEMANTIC_RESULTS)
    except Exception:
        return []        # not indexed yet, or the embedding model is unavailable


def _content_scores(root: Path, candidates: list[str], terms: list[str]) -> dict[str, float]:
    scores: dict[str, float] = {}
    # Whole words only (with a short ending like -s or -ing): "login" must not match login_required.
    patterns = [re.compile(rf"\b{re.escape(t)}[a-z]{{0,3}}\b", re.IGNORECASE) for t in terms]
    for path in candidates[:CONTENT_SCAN_FILES]:
        try:
            file = root / path
            if file.stat().st_size > CONTENT_SCAN_BYTES:
                continue
            text = file.read_text(encoding="utf-8", errors="ignore")
        except OSError:
            continue
        hits = sum(len(p.findall(text)) for p in patterns)
        if hits >= 2:                       # one passing mention is not evidence
            scores[path] = min(4.0, 1.0 * hits)
    return scores


def find_relevant(graph: dict, repository_id: str, question: str, root: Path) -> dict:
    """Score files and symbols for a question. Returns the scored files plus graph facts."""
    nodes = {str(n["id"]): n for n in graph["nodes"]}
    files = {
        nid: n for nid, n in nodes.items()
        if n.get("type") == "file" and n.get("path")
        and PurePosixPath(n["path"]).suffix.lower() in tour.CODE_SUFFIXES
        and not tour.SKIP_PATH.search(n["path"])
    }
    by_path = {n["path"]: nid for nid, n in files.items()}
    terms = question_terms(question)
    if not terms:
        raise tour.TourError("Say what you want to see, for example: show me how payments work.")

    symbols: dict[str, list[dict]] = {}
    for node in nodes.values():
        if node.get("type") in ("function", "class") and node.get("path") in by_path:
            start, end = tour._line_range(node)
            symbols.setdefault(node["path"], []).append(
                {"name": node.get("label") or "", "type": node.get("type"), "start": start, "end": end, "score": 0.0})

    score: dict[str, float] = {}
    for path, nid in by_path.items():
        path_words = _words(path)
        value = 3.0 * sum(1 for t in terms if _matches(t, path_words))
        for symbol in symbols.get(path, []):
            hit = sum(1 for t in terms if _matches(t, _words(symbol["name"])))
            if hit:
                symbol["score"] += 2.5 * hit
                value += 2.5 * min(hit, 2)
        if value:
            score[path] = value

    for rank, item in enumerate(_semantic_hits(repository_id, question)):
        meta = item.get("metadata") or {}
        path = meta.get("file_path")
        if path not in by_path:
            continue
        score[path] = score.get(path, 0.0) + max(0.5, 4.0 - 0.3 * rank)
        for symbol in symbols.get(path, []):
            if symbol["name"] == meta.get("symbol_name") or (
                    meta.get("start_line") and symbol["start"] <= int(meta["start_line"]) <= symbol["end"]):
                symbol["score"] += max(1.0, 3.0 - 0.2 * rank)

    seeds_so_far = [p for p, v in score.items() if v >= MIN_SEED_SCORE]
    if len(seeds_so_far) < 3:
        ranked = sorted(by_path, key=lambda p: (-score.get(p, 0), p))
        for path, extra in _content_scores(root, ranked, terms).items():
            score[path] = score.get(path, 0.0) + extra

    return {"nodes": nodes, "files": files, "by_path": by_path, "symbols": symbols, "score": score, "terms": terms}


def choose_ask_stops(graph: dict, facts: dict, entry_points: set[str]) -> list[dict]:
    files, by_path, symbols, score = facts["files"], facts["by_path"], facts["symbols"], facts["score"]

    imports_out: dict[str, set[str]] = {}
    imports_in: dict[str, set[str]] = {}
    for edge in graph["edges"]:
        source, target = str(edge["from"]), str(edge["to"])
        if edge.get("label") == "IMPORTS" and source in files and target in files and source != target:
            imports_out.setdefault(source, set()).add(target)
            imports_in.setdefault(target, set()).add(source)

    ranked = sorted((p for p, v in score.items() if v >= MIN_SEED_SCORE), key=lambda p: (-score[p], p))
    if not ranked:
        raise tour.TourError("I could not find code related to that. Try other words, or a name from the code.")
    chosen = [by_path[p] for p in ranked[:MAX_SEEDS]]

    # A file that sits between relevant files explains how the flow connects, but only with some
    # evidence of its own (or links to three or more): otherwise any busy file would qualify.
    bridges: dict[str, int] = {}
    for nid in chosen:
        for other in imports_out.get(nid, set()) | imports_in.get(nid, set()):
            if other not in chosen:
                links = len((imports_out.get(other, set()) | imports_in.get(other, set())) & set(chosen))
                if links >= 3 or (links >= 2 and score.get(files[other]["path"], 0) > 0):
                    bridges[other] = links
    for nid, _ in sorted(bridges.items(), key=lambda kv: (-kv[1], files[kv[0]]["path"])):
        if len(chosen) >= MAX_ASK_STOPS:
            break
        chosen.append(nid)

    # Few direct matches: the flow continues in what the matched code calls into, so follow
    # its imports downstream (shared utilities that half the repo imports are skipped).
    if len(chosen) < MAX_SEEDS - 1:
        budget = min(MAX_ASK_STOPS, len(chosen) + 3)
        distance = {nid: 0 for nid in chosen}
        queue = list(chosen)
        for current in queue:
            for other in sorted(imports_out.get(current, ()), key=lambda o: files[o]["path"]):
                if other not in distance and len(imports_in.get(other, ())) < HUB_IMPORTERS:
                    distance[other] = distance[current] + 1
                    queue.append(other)
        downstream = sorted((n for n in distance if n not in chosen),
                            key=lambda n: (distance[n], -score.get(files[n]["path"], 0),
                                           -len(imports_out.get(n, ())), files[n]["path"]))
        for nid in downstream:
            if len(chosen) >= budget:
                break
            chosen.append(nid)

    # Flow order: importers before the files they import (request in -> data out).
    members = set(chosen)
    roles = {nid: tour._role_of(files[nid]["path"], entry_points) for nid in chosen}
    remaining = {nid: {s for s in imports_in.get(nid, set()) if s in members} for nid in chosen}
    ordered: list[str] = []
    while remaining:
        ready = [nid for nid, deps in remaining.items() if not deps]
        if not ready:                      # an import cycle: break it by layer order
            ready = [min(remaining, key=lambda n: (tour.ROLE_ORDER.index(roles[n]), -score.get(files[n]["path"], 0)))]
        nid = min(ready, key=lambda n: (tour.ROLE_ORDER.index(roles[n]), -score.get(files[n]["path"], 0), files[n]["path"]))
        ordered.append(nid)
        del remaining[nid]
        for deps in remaining.values():
            deps.discard(nid)

    stops = []
    for nid in ordered:
        path = files[nid]["path"]
        file_symbols = sorted(symbols.get(path, []), key=lambda s: (-s["score"], -(s["end"] - s["start"])))
        relevant = [s for s in file_symbols if s["score"] > 0][:3]
        shown = relevant or file_symbols[:2]            # a supporting stop still cites its main code
        stops.append({
            "id": nid,
            "path": path,
            "role": roles[nid],
            "imports": sorted(files[o]["path"] for o in imports_out.get(nid, ())),
            "imported_by": sorted(files[i]["path"] for i in imports_in.get(nid, ())),
            "symbols": sorted(shown, key=lambda s: s["start"]),
            "score": score.get(path, 0.0),
            "supporting": not relevant and score.get(path, 0.0) < MIN_SEED_SCORE,
        })
    return stops


# ---------------------------------------------------------------- explanations

def rule_based_ask_text(stop: dict, question: str) -> str:
    name = PurePosixPath(stop["path"]).name
    if stop.get("supporting"):
        sentence = f"`{name}` (`{stop['path']}:1`) is a supporting step: it connects the code around it rather than answering \u201c{question}\u201d itself."
    elif stop["symbols"]:
        parts = [f"`{s['name']}{'()' if s['type'] == 'function' else ''}` (`{stop['path']}:{s['start']}`)" for s in stop["symbols"]]
        sentence = f"`{name}` is relevant to “{question}”: it contains " + ", ".join(parts) + "."
    else:
        sentence = f"`{name}` (`{stop['path']}:1`) is relevant to “{question}” because of what it is named and how it is used."
    if stop["imported_by"]:
        sentence += f" It is called from {tour._names(stop['imported_by'])}."
    if stop["imports"]:
        sentence += f" It relies on {tour._names(stop['imports'])}."
    return sentence


def rule_based_summary(stops: list[dict], question: str) -> str:
    path = " → ".join(PurePosixPath(s["path"]).name for s in stops[:5])
    more = f" and {len(stops) - 5} more" if len(stops) > 5 else ""
    return f"Code related to “{question}”: {path}{more}."


def _excerpt(root: Path, stop: dict, limit: int = 700) -> str:
    try:
        lines = (root / stop["path"]).read_text(encoding="utf-8", errors="ignore").splitlines()
    except OSError:
        return ""
    start = stop["symbols"][0]["start"] if stop["symbols"] else 1
    end = stop["symbols"][0]["end"] if stop["symbols"] else 30
    return "\n".join(lines[max(start - 1, 0):min(end, start + 24)])[:limit]


def ai_ask_explanations(stops: list[dict], question: str, repo_name: str, root: Path):
    """One LLM call: {"summary": str, "stops": {index: {"title", "text"}}} or None."""
    from app.services.llm_service import _chat_completion

    facts = [{
        "index": index,
        "path": stop["path"],
        "layer": tour.ROLE_LABEL[stop["role"]],
        "role_in_answer": "supporting step that connects its neighbours" if stop.get("supporting") else "directly relevant to the question",
        ("main_code" if stop.get("supporting") else "relevant_code"):
            [f"{s['name']} ({s['type']}) at {stop['path']}:{s['start']}" for s in stop["symbols"]],
        "calls_into": [PurePosixPath(p).name for p in stop["imports"][:4]],
        "called_from": [PurePosixPath(p).name for p in stop["imported_by"][:4]],
        "code": _excerpt(root, stop),
    } for index, stop in enumerate(stops, 1)]
    system = (
        "You are a friendly guide answering a developer's question by walking them through the code, one stop at a time. "
        "Return ONLY JSON: {\"summary\": \"...\", \"stops\": [{\"index\": 1, \"title\": \"...\", \"text\": \"...\"}, ...]}. "
        "summary: one or two sentences answering the question in plain language, naming the stops in order. "
        "For each stop: title of 2 to 5 words, and text of 2 to 3 sentences saying what this part does for THE QUESTION and how it "
        "hands off to the next stop. Cite code only as path:line using exactly the paths and line numbers under 'relevant_code' or 'main_code'. "
        "Use only the facts given; if the code shown does not answer the question, say so instead of guessing."
    )
    user = f"Repository: {repo_name}\nQuestion: {question}\nStops (in flow order):\n" + json.dumps(facts, ensure_ascii=False)
    try:
        raw = _chat_completion(system, user, max_tokens=1800)
        raw = re.sub(r"^```(?:json)?|```$", "", (raw or "").strip(), flags=re.MULTILINE).strip()
        data = json.loads(raw)
        items = data["stops"]
    except Exception:
        return None

    out = {}
    for item in items:
        try:
            out[int(item["index"])] = {"title": str(item["title"]).strip(), "text": str(item["text"]).strip()}
        except (KeyError, TypeError, ValueError):
            continue
    summary = str(data.get("summary") or "").strip()
    return {"summary": summary, "stops": out} if out else None


def _ai_within(stops, question, repo_name, root, seconds):
    pool = ThreadPoolExecutor(max_workers=1)
    future = pool.submit(ai_ask_explanations, stops, question, repo_name, root)
    try:
        return future.result(timeout=seconds)
    except Exception:  # timeout or any LLM failure
        return None
    finally:
        pool.shutdown(wait=False)


# ---------------------------------------------------------------- entry point

def invalidate_ask(repository_id: str | None = None) -> None:
    for key in [k for k in _cache if repository_id is None or k[0] == repository_id]:
        _cache.pop(key, None)


def ask_tour(repository_id: str, question: str, use_ai: bool = True) -> dict:
    question = " ".join((question or "").split())[:MAX_QUESTION_CHARS]
    if not question:
        raise tour.TourError("Say what you want to see, for example: show me how payments work.")
    key = (repository_id, question.lower())
    if key in _cache:
        _cache.move_to_end(key)
        return _cache[key]

    from app.dashboard.dependency_graph_service import load_full_graph
    from app.services.repo_profile_service import ensure_profile
    from app.services.repository_service import get_repository_path

    root = Path(get_repository_path(repository_id)).resolve()
    profile = ensure_profile(repository_id) or {}
    graph = load_full_graph(repository_id)

    facts = find_relevant(graph, repository_id, question, root)
    stops = choose_ask_stops(graph, facts, set(profile.get("entry_points", [])))

    known_paths = {n.get("path") for n in graph["nodes"] if n.get("type") == "file"}
    ai = _ai_within(stops, question, root.name, root, AI_ASK_WAIT_SECONDS) if use_ai else None

    out_stops, ai_used = [], 0
    for number, stop in enumerate(stops, 1):
        text, title = rule_based_ask_text(stop, question), tour.ROLE_LABEL[stop["role"]]
        item = ((ai or {}).get("stops") or {}).get(number)
        if item and item["text"] and tour.text_fits_stop(item["text"], stop):
            text, title = item["text"], item["title"] or title
            ai_used += 1
        out_stops.append({
            "id": stop["id"], "number": number, "path": stop["path"], "role": stop["role"],
            "layer": tour.ROLE_LABEL[stop["role"]], "title": title, "text": text,
            "citations": tour._citations(stop),
            "imports": len(stop["imports"]), "imported_by": len(stop["imported_by"]),
        })

    summary = (ai or {}).get("summary") or ""
    if not summary or not tour._citations_are_real(summary, known_paths):
        summary = rule_based_summary(stops, question)

    result = {
        "kind": "custom",
        "question": question,
        "summary": summary,
        "repository": root.name,
        "stops": out_stops,
        "graph": tour._tour_graph(graph, stops),
        "source": "ai" if ai_used == len(stops) else "ai+rules" if ai_used else "rule-based",
    }
    _cache[key] = result
    while len(_cache) > CACHE_SIZE:
        _cache.popitem(last=False)
    return result
