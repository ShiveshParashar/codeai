"""Guided tour: an ordered walk through a repository for a new developer.

The stops are chosen from facts, not by the LLM: the entry points, the import graph
(who imports whom) and the shape of the folders. The LLM only phrases the
explanations, from the same facts, and a rule-based version is always ready so the
tour works without it. Each stop is a graph node id plus text with path:line
citations that come from real symbol line ranges.
"""

import json
import re
import threading
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path, PurePosixPath

MIN_STOPS = 6
MAX_STOPS = 10
TARGET_STOPS = 8
MAX_CONTEXT_NODES = 28          # neighbours drawn around the stops
HEAD_CHARS = 900                # code excerpt per stop given to the LLM
AI_TOUR_WAIT_SECONDS = 25

CODE_SUFFIXES = {
    ".py", ".js", ".jsx", ".ts", ".tsx", ".java", ".go", ".rb", ".php", ".rs", ".cs",
    ".kt", ".swift", ".cpp", ".cc", ".c", ".h", ".hpp", ".scala", ".vue", ".dart",
}
SKIP_PATH = re.compile(
    r"(^|/)(tests?|__tests__|spec|specs|docs?|examples?|migrations?|node_modules|vendor|dist|build|"
    r"\.github|scripts?)/|(^|/)(test_[^/]*|tests?\.[a-z]+|conftest\.py|setup\.py)$|_test\.[a-z]+$|\.(test|spec)\.[a-z]+$|\.d\.ts$",
    re.IGNORECASE,
)
ENTRY_STEMS = {"main", "app", "index", "server", "manage", "cli", "run", "wsgi", "asgi", "__main__"}

ROLE_PATTERNS = [   # first match wins
    ("routing", r"(^|/)(routes?|routers?|api|apis|views?|urls?|controllers?|handlers?|endpoints?|pages|resolvers?)(/|\.|_|$)"),
    ("data", r"(^|/)(models?|db|database|schemas?|repositor(y|ies)|orm|entit(y|ies)|stores?|dao|persistence|"
             r"vector_service|storage)(/|\.|_|$)"),
    ("config", r"(^|/)(config|configs|settings|constants|env)(/|\.|_|$)"),
    ("ui", r"(^|/)(frontend|client|components?|templates?|static|ui|web)(/|$)|\.(tsx|jsx|vue|html)$"),
    ("core", r"(^|/)(services?|core|domain|logic|engine|lib|intelligence|analysis|agent|workflows?|usecases?)(/|\.|_|$)"),
]

ROLE_LABEL = {
    "entry": "Entry point",
    "setup": "Application setup",
    "routing": "Routing and API layer",
    "core": "Core logic",
    "data": "Data layer",
    "ui": "User interface",
    "config": "Configuration",
    "support": "Shared helpers",
}
ROLE_ORDER = ["entry", "setup", "routing", "core", "data", "ui", "config", "support"]

ROLE_INTRO = {
    "entry": "This is where the app starts.",
    "setup": "This builds and wires up the application: it connects the pieces the entry point starts.",
    "routing": "This layer receives incoming requests or events and hands them to the code that does the work.",
    "core": "This is core logic: the code that does the real work of the app.",
    "data": "This is the data layer: it defines, stores or loads the information the app works with.",
    "ui": "This is part of the user interface the person using the app sees.",
    "config": "This holds configuration: settings the rest of the app reads.",
    "support": "This is a shared helper that many parts of the app rely on.",
}

CITATION = re.compile(r"([\w./@-]+\.[A-Za-z0-9]+):(\d+)(?:-(\d+))?")


class TourError(ValueError):
    """The tour cannot be built for this repository."""


_cache: dict[str, dict] = {}
_lock = threading.Lock()


def invalidate_tour(repository_id: str | None = None) -> None:
    with _lock:
        if repository_id is None:
            _cache.clear()
        else:
            _cache.pop(repository_id, None)


# ---------------------------------------------------------------- choosing stops

def _role_of(path: str, entry_points: set[str]) -> str:
    stem = PurePosixPath(path).stem.lower()
    depth = path.count("/")
    if path in entry_points or (stem in ENTRY_STEMS and depth <= (0 if stem == "cli" else 1)):
        return "entry"
    if PurePosixPath(path).name == "__init__.py":
        return "setup"          # only code-bearing __init__ files reach here: the app factory
    lowered = path.lower()
    for role, pattern in ROLE_PATTERNS:
        if re.search(pattern, lowered):
            return role
    return "support"


def _line_range(node: dict) -> tuple[int, int]:
    match = re.search(r"Lines:\s*(\d+)-(\d+)", node.get("title") or "")
    return (int(match.group(1)), int(match.group(2))) if match else (1, 1)


def choose_stops(graph: dict, entry_points: set[str]) -> list[dict]:
    """Pick 6 to 10 files in the order a newcomer should read them."""
    nodes = {str(n["id"]): n for n in graph["nodes"]}
    defining = {str(e["from"]) for e in graph["edges"] if e.get("label") == "DEFINES"}
    files = {
        nid: n for nid, n in nodes.items()
        if n.get("type") == "file" and n.get("path")
        and PurePosixPath(n["path"]).suffix.lower() in CODE_SUFFIXES
        and not SKIP_PATH.search(n["path"])
        # empty package markers are noise, but an __init__.py with code (an app factory) matters
        and (PurePosixPath(n["path"]).name != "__init__.py" or nid in defining)
    }
    if not files:
        raise TourError("No source files were found to build a tour from.")

    imports_out: dict[str, set[str]] = {}
    imports_in: dict[str, set[str]] = {}
    symbol_count: dict[str, int] = {}
    for edge in graph["edges"]:
        source, target = str(edge["from"]), str(edge["to"])
        label = edge.get("label")
        if label == "IMPORTS" and source in files and target in files and source != target:
            imports_out.setdefault(source, set()).add(target)
            imports_in.setdefault(target, set()).add(source)
        elif label == "DEFINES" and source in files:
            symbol_count[source] = symbol_count.get(source, 0) + 1

    def score(nid: str) -> float:
        return (3 * len(imports_in.get(nid, ())) + len(imports_out.get(nid, ()))
                + 0.5 * min(symbol_count.get(nid, 0), 20))

    roles = {nid: _role_of(n["path"], entry_points) for nid, n in files.items()}
    by_score = sorted(files, key=lambda nid: (-score(nid), files[nid]["path"]))

    chosen: list[str] = []

    def take(nid: str | None) -> bool:
        if nid and nid not in chosen and len(chosen) < MAX_STOPS:
            chosen.append(nid)
            return True
        return False

    # 1. the entry point: a declared one, else a root-level script that wires the app together
    #    (nothing imports it, it imports others), else a conventionally named file, else any root
    declared = [nid for nid in by_score if files[nid]["path"] in entry_points]
    scripts = [nid for nid in by_score if "/" not in files[nid]["path"]
               and not imports_in.get(nid) and imports_out.get(nid)]
    named = [nid for nid in by_score if roles[nid] == "entry"]
    roots = [nid for nid in by_score if not imports_in.get(nid)]
    for group in (declared, scripts, named, roots, by_score):
        if group:
            take(max(group, key=lambda nid: (len(imports_out.get(nid, ())), score(nid))))
            break
    entry_id = chosen[0]
    roles[entry_id] = "entry"

    # 2. one or two of each layer, best connected first
    quota = {"setup": 1, "routing": 1, "core": 2, "data": 1, "ui": 1, "config": 1}
    for role, count in quota.items():
        taken = 0
        for nid in by_score:
            if roles[nid] == role and take(nid):
                taken += 1
                if taken >= count:
                    break

    # 3. the most-imported file is almost always worth a stop (the real hub of the code)
    for nid in sorted(files, key=lambda n: -len(imports_in.get(n, ()))):
        if imports_in.get(nid):
            take(nid)
            break

    # 4. fill up to the target with the best remaining files
    for nid in by_score:
        if len(chosen) >= TARGET_STOPS:
            break
        take(nid)

    # distance from the entry point along imports, to order stops within a layer
    distance = {entry_id: 0}
    queue = [entry_id]
    for current in queue:
        for other in sorted(imports_out.get(current, ())):
            if other not in distance:
                distance[other] = distance[current] + 1
                queue.append(other)

    def order(nid: str):
        role = roles[nid]
        return (ROLE_ORDER.index(role), distance.get(nid, 99), -score(nid), files[nid]["path"])

    chosen.sort(key=order)
    chosen.remove(entry_id)
    chosen.insert(0, entry_id)

    stops = []
    for nid in chosen:
        symbols = sorted(
            (n for n in nodes.values() if n.get("type") in ("function", "class") and n.get("path") == files[nid]["path"]),
            key=lambda n: -(_line_range(n)[1] - _line_range(n)[0]),
        )[:3]
        stops.append({
            "id": nid,
            "path": files[nid]["path"],
            "role": roles[nid],
            "imports": sorted(files[o]["path"] for o in imports_out.get(nid, ())),
            "imported_by": sorted(files[i]["path"] for i in imports_in.get(nid, ())),
            "symbols": [
                {"name": s.get("label"), "type": s.get("type"), "start": _line_range(s)[0], "end": _line_range(s)[1]}
                for s in sorted(symbols, key=lambda n: _line_range(n)[0])
            ],
            "score": score(nid),
        })
    return stops


# ---------------------------------------------------------------- explanations

def _names(paths: list[str], limit: int = 3) -> str:
    shown = [PurePosixPath(p).name for p in paths[:limit]]
    extra = len(paths) - len(shown)
    return ", ".join(shown) + (f" and {extra} more" if extra > 0 else "")


def _citations(stop: dict) -> list[dict]:
    if stop["symbols"]:
        return [{"path": stop["path"], "line": s["start"], "label": f"{s['name']}()" if s["type"] == "function" else str(s["name"])}
                for s in stop["symbols"]]
    return [{"path": stop["path"], "line": 1, "label": PurePosixPath(stop["path"]).name}]


def rule_based_text(stop: dict) -> str:
    sentences = [ROLE_INTRO[stop["role"]]]
    name = PurePosixPath(stop["path"]).name

    if stop["symbols"]:
        parts = [f"`{s['name']}{'()' if s['type'] == 'function' else ''}` (`{stop['path']}:{s['start']}`)" for s in stop["symbols"]]
        sentences.append(f"`{name}` is built around " + ", ".join(parts) + ".")
    else:
        sentences.append(f"`{name}` (`{stop['path']}:1`) has no top-level functions or classes, so it mostly wires other code together.")

    if stop["imports"]:
        sentences.append(f"It pulls in {_names(stop['imports'])}.")
    if stop["imported_by"]:
        count = len(stop["imported_by"])
        sentences.append(f"{count} other file{'s' if count != 1 else ''} import it, including {_names(stop['imported_by'])}.")
    return " ".join(sentences)


def _read_head(root: Path, path: str) -> str:
    try:
        text = (root / path).read_text(encoding="utf-8", errors="ignore")
    except OSError:
        return ""
    return text[:HEAD_CHARS]


def ai_explanations(stops: list[dict], repo_name: str, root: Path) -> dict[int, dict] | None:
    """One LLM call for the whole tour. Returns {index: {"title", "text"}} or None."""
    from app.services.llm_service import _chat_completion

    facts = []
    for index, stop in enumerate(stops, 1):
        facts.append({
            "index": index,
            "path": stop["path"],
            "layer": ROLE_LABEL[stop["role"]],
            "defines": [f"{s['name']} ({s['type']}) at {stop['path']}:{s['start']}" for s in stop["symbols"]],
            "imports": [PurePosixPath(p).name for p in stop["imports"][:5]],
            "imported_by_count": len(stop["imported_by"]),
            "imported_by": [PurePosixPath(p).name for p in stop["imported_by"][:4]],
            "code_start": _read_head(root, stop["path"]),
        })
    system = (
        "You are a friendly guide showing a new developer around a codebase, one stop at a time. "
        "Return ONLY JSON: {\"stops\": [{\"index\": 1, \"title\": \"...\", \"text\": \"...\"}, ...]} with one object per stop, in order. "
        "title: 2 to 5 words. text: 2 to 3 plain-language sentences saying what this part does and how it connects to the stops "
        "around it; the first stop should say it is where the app starts. "
        "Cite code only as path:line using exactly the paths and line numbers listed under 'defines'. "
        "Use only the facts given. Do not invent files, functions or behaviour."
    )
    user = f"Repository: {repo_name}\nStops:\n" + json.dumps(facts, ensure_ascii=False)
    try:
        raw = _chat_completion(system, user, max_tokens=1800)
        raw = re.sub(r"^```(?:json)?|```$", "", (raw or "").strip(), flags=re.MULTILINE).strip()
        data = json.loads(raw)
        items = data["stops"]
    except Exception:
        return None

    out: dict[int, dict] = {}
    for item in items:
        try:
            out[int(item["index"])] = {"title": str(item["title"]).strip(), "text": str(item["text"]).strip()}
        except (KeyError, TypeError, ValueError):
            continue
    return out or None


def _citations_are_real(text: str, known_paths: set[str]) -> bool:
    return all(match.group(1) in known_paths for match in CITATION.finditer(text))


def text_fits_stop(text: str, stop: dict) -> bool:
    """Guard against an explanation attached to the wrong stop.

    It may cite only this stop's file and its direct neighbours, and it must actually
    talk about this stop: name its file or one of its functions.
    """
    allowed = {stop["path"], *stop.get("imports", []), *stop.get("imported_by", [])}
    if not _citations_are_real(text, allowed):
        return False
    lowered = text.lower()
    names = [stop["path"], PurePosixPath(stop["path"]).name] + [str(s["name"]) for s in stop.get("symbols", [])]
    return any(name and name.lower() in lowered for name in names)


def _ai_within(stops, repo_name, root, seconds):
    pool = ThreadPoolExecutor(max_workers=1)
    future = pool.submit(ai_explanations, stops, repo_name, root)
    try:
        return future.result(timeout=seconds)
    except Exception:  # timeout or any LLM failure
        return None
    finally:
        pool.shutdown(wait=False)


# ---------------------------------------------------------------- graph + assembly

GENERIC_NAMES = {"__init__.py", "index.js", "index.jsx", "index.ts", "index.tsx", "mod.rs", "main.go", "page.tsx"}


def display_name(path: str) -> str:
    """File name for the map; generic names get their folder so they can be told apart."""
    pure = PurePosixPath(path)
    return f"{pure.parent.name}/{pure.name}" if pure.name in GENERIC_NAMES and pure.parent.name else pure.name


def _tour_graph(graph: dict, stops: list[dict]) -> dict:
    nodes = {str(n["id"]): n for n in graph["nodes"]}
    stop_ids = [s["id"] for s in stops]
    included: dict[str, dict] = {}

    for number, stop in enumerate(stops, 1):
        node = dict(nodes[stop["id"]])
        node.update(tour="stop", label=f"{number}. {display_name(stop['path'])}")
        included[stop["id"]] = node

    # Neighbours give the camera somewhere to travel and show how the stops connect.
    neighbours: dict[str, int] = {}
    stop_set = set(stop_ids)
    for edge in graph["edges"]:
        if edge.get("label") != "IMPORTS":
            continue
        source, target = str(edge["from"]), str(edge["to"])
        if source in stop_set and target not in stop_set:
            neighbours[target] = neighbours.get(target, 0) + 1
        elif target in stop_set and source not in stop_set:
            neighbours[source] = neighbours.get(source, 0) + 1
    for nid, _ in sorted(neighbours.items(), key=lambda kv: (-kv[1], nodes[kv[0]].get("path", "")))[:MAX_CONTEXT_NODES]:
        node = dict(nodes[nid])
        node["tour"] = "context"
        node["label"] = display_name(node.get("path", "")) or node.get("label")
        included[nid] = node

    edges, seen = [], set()
    for edge in graph["edges"]:
        source, target = str(edge["from"]), str(edge["to"])
        if edge.get("label") == "IMPORTS" and source in included and target in included and (source, target) not in seen:
            seen.add((source, target))
            edges.append({"from": source, "to": target, "label": "IMPORTS", "lazy": bool(edge.get("lazy"))})
    return {"nodes": list(included.values()), "edges": edges}


def generate_tour(repository_id: str, use_ai: bool = True, refresh: bool = False) -> dict:
    with _lock:
        if not refresh and repository_id in _cache:
            return _cache[repository_id]

    from app.dashboard.dependency_graph_service import load_full_graph
    from app.services.repo_profile_service import ensure_profile
    from app.services.repository_service import get_repository_path

    root = Path(get_repository_path(repository_id)).resolve()
    profile = ensure_profile(repository_id) or {}
    graph = load_full_graph(repository_id)
    stops = choose_stops(graph, set(profile.get("entry_points", [])))
    repo_name = root.name

    ai = _ai_within(stops, repo_name, root, AI_TOUR_WAIT_SECONDS) if use_ai else None

    out_stops, ai_used = [], 0
    for number, stop in enumerate(stops, 1):
        fallback_title = ROLE_LABEL[stop["role"]]
        text, title = rule_based_text(stop), fallback_title
        item = (ai or {}).get(number)
        if item and item["text"] and text_fits_stop(item["text"], stop):
            text, title = item["text"], item["title"] or fallback_title
            ai_used += 1
        out_stops.append({
            "id": stop["id"],
            "number": number,
            "path": stop["path"],
            "role": stop["role"],
            "layer": ROLE_LABEL[stop["role"]],
            "title": title,
            "text": text,
            "citations": _citations(stop),
            "imports": len(stop["imports"]),
            "imported_by": len(stop["imported_by"]),
        })

    result = {
        "repository": repo_name,
        "stops": out_stops,
        "graph": _tour_graph(graph, stops),
        "source": "ai" if ai_used == len(stops) else "ai+rules" if ai_used else "rule-based",
    }
    with _lock:
        _cache[repository_id] = result
    return result
