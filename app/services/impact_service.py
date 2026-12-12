"""Change impact analysis: what does a pull request or a branch/commit diff touch,
and what depends on it?

The diff comes from the GitHub API (so it works on the shallow clone and needs no
git history). Changed lines are mapped to functions using the head version of each
changed file. Dependents come from the repository's import and call graph, so the
answer is as good as that static graph: Python and JS/TS imports, name-based calls.
"""

import re
from collections import deque
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from urllib.parse import quote

import requests

GITHUB_API = "https://api.github.com"
GITHUB_RAW = "https://raw.githubusercontent.com"
HTTP_TIMEOUT = 20
MAX_DIFF_FILES = 500            # files read from a PR / comparison
MAX_HEAD_FETCHES = 40           # changed files whose head content is fetched
MAX_HEAD_BYTES = 300_000
MAX_DEPTH = 8                   # import hops followed from a changed file
MAX_IMPACTED = 500              # dependents counted in the statistics
MAX_GRAPH_FILES = 24            # impacted files drawn
MAX_GRAPH_CHANGED_FILES = 15    # changed files drawn (most connected first)
MAX_GRAPH_NEW_FILES = 8
MAX_GRAPH_CHANGED_FUNCTIONS = 14
MAX_GRAPH_IMPACTED_FUNCTIONS = 10
MAX_TEST_SCAN_FILES = 300
AI_SUMMARY_WAIT_SECONDS = 12    # then fall back to the rule-based summary

TEST_PATH = re.compile(
    r"(^|/)(tests?|__tests__|spec|specs)/|(^|/)test_[^/]*$|_test\.[a-z]+$|\.(test|spec)\.[a-z]+$",
    re.IGNORECASE,
)

PR_URL = re.compile(
    r"^https://github\.com/([A-Za-z0-9_.-]+)/([A-Za-z0-9_.-]+)/pull/(\d+)(?:[/?#].*)?$"
)
ORIGIN_URL = re.compile(r"github\.com[:/]([A-Za-z0-9_.-]+)/([A-Za-z0-9_.-]+?)(?:\.git)?/?$")


class ImpactError(ValueError):
    """A problem the user can act on (bad URL, private repo, rate limit...)."""


# ---------------------------------------------------------------- parsing

def parse_pr_url(url: str):
    match = PR_URL.match((url or "").strip())
    if not match:
        raise ImpactError("That does not look like a GitHub pull request URL "
                          "(expected https://github.com/<owner>/<repo>/pull/<number>).")
    return match.group(1), match.group(2), int(match.group(3))


def changed_lines(patch: str | None) -> set[int]:
    """Line numbers (in the new version of the file) touched by a unified diff patch.

    Added lines are exact. A deletion is attributed to the line where it happened,
    so a function that only lost lines still counts as changed.
    """
    lines: set[int] = set()
    new = 0
    for raw in (patch or "").splitlines():
        if raw.startswith("@@"):
            match = re.search(r"\+(\d+)", raw)
            new = int(match.group(1)) if match else 0
        elif raw.startswith("+"):
            lines.add(new)
            new += 1
        elif raw.startswith("-"):
            lines.add(max(new, 1))
        elif raw.startswith("\\"):
            continue
        else:
            new += 1
    return lines


def innermost_symbols(symbols: list[dict], lines: set[int]) -> list[dict]:
    """The smallest symbol containing each changed line (a method, not its class)."""
    picked: dict[str, dict] = {}
    for line in lines:
        containing = [s for s in symbols if s.get("start_line", 0) <= line <= s.get("end_line", 0)]
        if not containing:
            continue
        best = min(containing, key=lambda s: s["end_line"] - s["start_line"])
        picked[best["id"]] = best
    return sorted(picked.values(), key=lambda s: s.get("start_line", 0))


# ---------------------------------------------------------------- GitHub

def _headers(token: str | None, raw: bool = False) -> dict:
    headers = {"User-Agent": "repo-impact-analyzer"}
    if not raw:
        headers["Accept"] = "application/vnd.github+json"
    if token:
        headers["Authorization"] = f"Bearer {token}"
    return headers


def _get_json(url: str, token: str | None, params: dict | None = None):
    try:
        response = requests.get(url, headers=_headers(token), params=params, timeout=HTTP_TIMEOUT)
    except requests.RequestException as exc:
        raise ImpactError(f"Could not reach GitHub: {exc.__class__.__name__}")

    if response.status_code == 404:
        raise ImpactError("GitHub could not find that pull request, branch or commit. "
                          "If the repository is private, add an access token.")
    if response.status_code in (401, 403):
        if response.headers.get("X-RateLimit-Remaining") == "0":
            raise ImpactError("GitHub's rate limit for anonymous requests is used up. "
                              "Add an access token or try again later.")
        raise ImpactError("GitHub refused the request. Check the access token.")
    if response.status_code >= 400:
        raise ImpactError(f"GitHub returned an error ({response.status_code}).")
    return response.json()


def _file_entry(item: dict) -> dict:
    return {
        "path": item.get("filename", ""),
        "status": item.get("status", "modified"),
        "additions": item.get("additions", 0),
        "deletions": item.get("deletions", 0),
        "previous_path": item.get("previous_filename"),
        "patch": item.get("patch"),
    }


def fetch_pull_request(owner: str, repo: str, number: int, token: str | None = None) -> dict:
    base = f"{GITHUB_API}/repos/{owner}/{repo}/pulls/{number}"
    pull = _get_json(base, token)

    files, page = [], 1
    while len(files) < MAX_DIFF_FILES:
        batch = _get_json(f"{base}/files", token, {"per_page": 100, "page": page})
        files.extend(_file_entry(item) for item in batch)
        if len(batch) < 100:
            break
        page += 1

    return {
        "kind": "pull_request",
        "title": pull.get("title") or f"Pull request #{number}",
        "base_label": pull["base"]["ref"],
        "head_label": pull["head"]["ref"],
        "head_sha": pull["head"]["sha"],
        "files": files[:MAX_DIFF_FILES],
    }


def fetch_comparison(owner: str, repo: str, base: str, head: str, token: str | None = None) -> dict:
    spec = f"{quote(base, safe='/')}...{quote(head, safe='/')}"
    data = _get_json(f"{GITHUB_API}/repos/{owner}/{repo}/compare/{spec}", token)
    commits = data.get("commits") or []
    return {
        "kind": "comparison",
        "title": f"{base} ... {head}",
        "base_label": base,
        "head_label": head,
        "head_sha": (commits[-1]["sha"] if commits else None) or head,
        "files": [_file_entry(item) for item in data.get("files", [])][:MAX_DIFF_FILES],
        "commits": len(commits),
    }


def fetch_head_source(owner: str, repo: str, sha: str, path: str, token: str | None = None) -> str | None:
    """File content at the head commit, or None if it cannot be read."""
    url = f"{GITHUB_RAW}/{owner}/{repo}/{sha}/{quote(path)}"
    try:
        response = requests.get(url, headers=_headers(token, raw=True), timeout=HTTP_TIMEOUT)
    except requests.RequestException:
        return None
    if response.status_code != 200 or len(response.content) > MAX_HEAD_BYTES:
        return None
    return response.text


def origin_of(repository_path: str) -> tuple[str, str]:
    """(owner, repo) of the connected clone, from its git remote."""
    from git import Repo

    try:
        url = Repo(repository_path).remotes.origin.url
    except Exception:
        raise ImpactError("The connected repository has no GitHub remote.")
    match = ORIGIN_URL.search(re.sub(r"//[^@/]+@", "//", url))
    if not match:
        raise ImpactError("The connected repository is not hosted on GitHub.")
    return match.group(1), match.group(2)


def default_base(repository_path: str) -> str | None:
    from git import Repo

    try:
        return Repo(repository_path).active_branch.name
    except Exception:
        return None


# ---------------------------------------------------------------- analysis

def _symbols_of(path: str, content: str) -> list[dict]:
    from app.intelligence.cross_language_analyzer import analyze_cross_language_file
    from app.intelligence.dependency_engine import analyze_python_file

    try:
        result = (analyze_python_file(path, content) if path.endswith(".py")
                  else analyze_cross_language_file(path, content))
    except Exception:
        return []
    return result.get("symbols", [])


def _line_range(node: dict) -> tuple[int, int]:
    match = re.search(r"Lines:\s*(\d+)-(\d+)", node.get("title") or "")
    return (int(match.group(1)), int(match.group(2))) if match else (0, 0)


def _bfs(start: set[str], adjacency: dict[str, set[str]], depth: int, cap: int) -> dict[str, int]:
    """Distance to every node reachable from ``start`` (excluding start itself)."""
    seen = {node: 0 for node in start}
    queue = deque(start)
    found: dict[str, int] = {}
    while queue and len(found) < cap:
        node = queue.popleft()
        if seen[node] >= depth:
            continue
        for other in sorted(adjacency.get(node, ())):
            if other not in seen:
                seen[other] = seen[node] + 1
                found[other] = seen[other]
                queue.append(other)
    return found


def analyze_changes(repository_id: str, change: dict, owner: str, repo: str, token: str | None = None) -> dict:
    """Turn a fetched diff into changed / impacted files and functions plus a subgraph."""
    from app.dashboard.dependency_graph_service import load_full_graph
    from app.services.repo_profile_service import ensure_profile

    graph = load_full_graph(repository_id)
    nodes = {str(n["id"]): n for n in graph["nodes"]}
    file_by_path = {n["path"]: nid for nid, n in nodes.items() if n.get("type") == "file" and n.get("path")}

    symbols_by_file: dict[str, list[str]] = {}
    for nid, node in nodes.items():
        if node.get("type") in ("function", "class") and node.get("path"):
            symbols_by_file.setdefault(node["path"], []).append(nid)

    imports_in: dict[str, set[str]] = {}      # file -> files that import it
    calls_in: dict[str, set[str]] = {}        # function -> functions that call it
    for edge in graph["edges"]:
        source, target = str(edge["from"]), str(edge["to"])
        if edge.get("label") == "IMPORTS" and not edge.get("lazy") and source != target:
            imports_in.setdefault(target, set()).add(source)
        elif edge.get("label") == "CALLS" and source != target:
            calls_in.setdefault(target, set()).add(source)

    head_sha = change.get("head_sha")
    changed_files, changed_fn_ids, extra_fn = [], set(), []
    fetched = 0

    for entry in change["files"]:
        path = entry["path"]
        status = entry["status"]
        record = {
            "path": path, "status": status,
            "additions": entry["additions"], "deletions": entry["deletions"],
            "in_graph": path in file_by_path, "functions": [],
        }

        if status != "removed" and head_sha and fetched < MAX_HEAD_FETCHES and Path(path).suffix:
            content = fetch_head_source(owner, repo, head_sha, path, token)
            fetched += 1
            if content is not None:
                lines = changed_lines(entry.get("patch")) or set(range(1, content.count("\n") + 2))
                for symbol in innermost_symbols(_symbols_of(path, content), lines):
                    name = symbol["name"]
                    record["functions"].append(name)
                    candidates = [nid for nid in symbols_by_file.get(path, []) if nodes[nid].get("label") == name]
                    if candidates:
                        start = symbol.get("start_line", 0)
                        best = min(candidates, key=lambda nid: abs(_line_range(nodes[nid])[0] - start))
                        changed_fn_ids.add(best)
                    else:
                        extra_fn.append({"path": path, "name": name, "type": symbol.get("type", "function")})
        changed_files.append(record)

    changed_file_ids = {file_by_path[f["path"]] for f in changed_files if f["path"] in file_by_path}

    impacted_files = _bfs(changed_file_ids, imports_in, MAX_DEPTH, MAX_IMPACTED)
    caller_fns = _bfs(changed_fn_ids, calls_in, 3, 200)
    # Functions that call a changed function also pull their file into the blast radius.
    for fn_id in caller_fns:
        path = nodes[fn_id].get("path")
        file_id = file_by_path.get(path)
        if file_id and file_id not in changed_file_ids and file_id not in impacted_files:
            impacted_files[file_id] = 1
    impacted_files = dict(sorted(impacted_files.items(), key=lambda kv: (kv[1], nodes[kv[0]].get("path", ""))))

    path_of = lambda nid: nodes[nid].get("path", "")
    impacted_paths = [path_of(nid) for nid in impacted_files]
    changed_paths = {f["path"] for f in changed_files}

    profile = ensure_profile(repository_id) or {}
    entry_points = set(profile.get("entry_points", []))
    entry_hit = sorted((set(impacted_paths) | changed_paths) & entry_points)

    fn_names = {nodes[nid].get("label") for nid in changed_fn_ids} | {f["name"] for f in extra_fn}
    tests = _tests_referencing(repository_id, profile, impacted_paths, changed_paths, fn_names)

    result = {
        "title": change["title"], "kind": change["kind"],
        "base": change["base_label"], "head": change["head_label"],
        "changed_files": changed_files,
        "changed_functions": [
            {"name": nodes[nid].get("label"), "path": nodes[nid].get("path")} for nid in sorted(changed_fn_ids)
        ] + [{"name": f["name"], "path": f["path"]} for f in extra_fn],
        "impacted_files": [
            {"path": path_of(nid), "distance": dist, "entry_point": path_of(nid) in entry_points,
             "test": bool(TEST_PATH.search(path_of(nid)))}
            for nid, dist in impacted_files.items()
        ],
        "impacted_functions": [
            {"name": nodes[nid].get("label"), "path": nodes[nid].get("path"), "distance": dist}
            for nid, dist in caller_fns.items()
        ],
        "entry_points": entry_hit,
        "tests": tests,
        "stats": {
            "changed_files": len(changed_files),
            "changed_functions": len(changed_fn_ids) + len(extra_fn),
            "impacted_files": len(impacted_files),
            "direct_dependents": sum(1 for d in impacted_files.values() if d == 1),
            "entry_points": len(entry_hit),
            "test_files": len(tests),
            "files_not_in_graph": sum(1 for f in changed_files if not f["in_graph"]),
        },
    }
    result["graph"] = _subgraph(nodes, graph["edges"], changed_file_ids, changed_fn_ids, impacted_files,
                                caller_fns, changed_files, imports_in)
    result["summary"] = rule_based_summary(result)
    result["summary_source"] = "rule-based"
    return result


def _tests_referencing(repository_id, profile, impacted_paths, changed_paths, fn_names) -> list[str]:
    """Test files that import an impacted file or mention a changed function."""
    tests = {p for p in impacted_paths if TEST_PATH.search(p)}
    names = {n for n in fn_names if n and len(n) > 3 and not n.startswith("__")}
    if names:
        from app.services.repository_service import get_repository_path

        root = Path(get_repository_path(repository_id)).resolve()
        scanned = 0
        for path in profile.get("files", []):
            if not TEST_PATH.search(path) or path in changed_paths or path in tests:
                continue
            if scanned >= MAX_TEST_SCAN_FILES:
                break
            scanned += 1
            try:
                text = (root / path).read_text(encoding="utf-8", errors="ignore")
            except OSError:
                continue
            if any(re.search(rf"\b{re.escape(name)}\b", text) for name in names):
                tests.add(path)
    return sorted(tests)


def _subgraph(nodes, edges, changed_file_ids, changed_fn_ids, impacted_files, caller_fns, changed_files, imports_in):
    """The part of the graph worth drawing: changed code in red, what depends on it in orange.

    Changed files with no changed functions and no dependents (docs, configs...) are
    left out first when there are too many to draw; ``truncated`` says what was cut.
    """
    out: dict[str, dict] = {}
    extra: list[dict] = []

    def add(nid, impact):
        node = dict(nodes[nid])
        node["impact"] = impact
        out[nid] = node

    file_id_by_path = {n["path"]: nid for nid, n in nodes.items() if n.get("type") == "file" and n.get("path")}
    files_with_changed_fn = {file_id_by_path[nodes[nid]["path"]] for nid in changed_fn_ids
                             if nodes[nid].get("path") in file_id_by_path}

    def relevance(nid):
        return (nid in files_with_changed_fn, bool(imports_in.get(nid)))

    ranked = sorted(changed_file_ids, key=lambda nid: (relevance(nid), nodes[nid].get("path", "")), reverse=True)
    drawn_changed = ranked[:MAX_GRAPH_CHANGED_FILES]
    for nid in drawn_changed:
        add(nid, "changed")
    for nid in list(impacted_files)[:MAX_GRAPH_FILES]:
        add(nid, "impacted")

    drawn_fns = sorted(changed_fn_ids, key=lambda nid: (nodes[nid].get("path", ""), nodes[nid].get("label", "")))
    drawn_paths = {nodes[nid].get("path") for nid in drawn_changed}
    drawn_fns = [nid for nid in drawn_fns if nodes[nid].get("path") in drawn_paths][:MAX_GRAPH_CHANGED_FUNCTIONS]
    for nid in drawn_fns:
        add(nid, "changed")
    for nid in list(caller_fns)[:MAX_GRAPH_IMPACTED_FUNCTIONS]:
        if nid not in out:
            add(nid, "impacted")

    # Files added by the diff are not in the cloned graph: draw the code ones as changed nodes.
    new_files = [r for r in changed_files if not r["in_graph"] and r["status"] != "removed" and r["functions"]]
    for record in new_files[:MAX_GRAPH_NEW_FILES]:
        nid = f"new:{record['path']}"
        out[nid] = {"id": nid, "label": Path(record["path"]).name, "group": "File", "type": "file",
                    "path": record["path"], "title": record["path"], "impact": "changed"}
        for fn in record["functions"][:10]:
            fid = f"new:{record['path']}:{fn}"
            out[fid] = {"id": fid, "label": fn, "group": "Symbol", "type": "function",
                        "path": record["path"], "impact": "changed"}
            extra.append({"from": nid, "to": fid, "label": "DEFINES"})

    kept = []
    seen = set()
    for edge in list(edges) + extra:
        source, target = str(edge["from"]), str(edge["to"])
        label = edge.get("label")
        if source in out and target in out and label in ("IMPORTS", "CALLS", "DEFINES") and source != target:
            key = (source, target, label)
            if key not in seen:
                seen.add(key)
                kept.append({"from": source, "to": target, "label": label, "lazy": bool(edge.get("lazy"))})

    truncated = []
    if len(drawn_changed) < len(changed_file_ids):
        truncated.append(f"{len(drawn_changed)} of {len(changed_file_ids)} changed files "
                         "(those with changed functions or dependents come first)")
    if len(impacted_files) > MAX_GRAPH_FILES:
        truncated.append(f"the {MAX_GRAPH_FILES} nearest of {len(impacted_files)} affected files")
    return {"nodes": list(out.values()), "edges": kept, "note": "Showing " + " and ".join(truncated) + "." if truncated else ""}


# ---------------------------------------------------------------- summary

def _plural(count: int, word: str) -> str:
    return f"{count} {word}" if count == 1 else f"{count} {word}s"


def rule_based_summary(result: dict) -> str:
    stats = result["stats"]
    functions = result["changed_functions"]
    touched = [f"{Path(f['path']).name}:{f['name']}()" for f in functions[:3]]
    files = [Path(f["path"]).name for f in result["changed_files"][:3]]

    if touched:
        extra = len(functions) - len(touched)
        what = ", ".join(touched) + (f" and {extra} more" if extra > 0 else "")
    else:
        extra = len(result["changed_files"]) - len(files)
        what = ", ".join(files) + (f" and {extra} more" if extra > 0 else "")
    sentence = f"This change touches {what}."

    impacted = stats["impacted_files"]
    if impacted:
        sentence += f" {_plural(impacted, 'file')} depend on it"
        sentence += f" ({stats['direct_dependents']} directly)" if impacted != stats["direct_dependents"] else ""
        if stats["entry_points"]:
            sentence += f", including {_plural(stats['entry_points'], 'entry point')}"
        sentence += "."
    else:
        sentence += " No other files depend on it."

    if stats["test_files"]:
        sentence += f" {_plural(stats['test_files'], 'test file')} reference it."
    else:
        sentence += " No tests reference it."
    return sentence


def ai_summary(result: dict) -> str | None:
    """A short plain-language summary from the LLM, grounded in the computed facts only."""
    from app.services.llm_service import _chat_completion

    stats = result["stats"]
    facts = [
        f"Change: {result['title']} ({result['base']} -> {result['head']})",
        f"Changed files ({stats['changed_files']}): " + ", ".join(f["path"] for f in result["changed_files"][:15]),
        "Changed functions: " + (", ".join(f"{f['path']}:{f['name']}()" for f in result["changed_functions"][:15]) or "none identified"),
        f"Files that depend on the change: {stats['impacted_files']} ({stats['direct_dependents']} directly)",
        "Dependent files (nearest first): " + ", ".join(f["path"] for f in result["impacted_files"][:12]),
        "Entry points affected: " + (", ".join(result["entry_points"]) or "none"),
        "Test files referencing it: " + (", ".join(result["tests"][:8]) or "none"),
    ]
    system = ("You summarise the blast radius of a code change for a reviewer. Use ONLY the facts given. "
              "Write 2 to 3 short sentences: what is touched, how many files depend on it (mention entry points), "
              "and whether tests reference it. Do not invent files, risks or numbers. No headings or bullet points.")
    try:
        text = _chat_completion(system, "\n".join(facts), max_tokens=250)
    except Exception:
        return None
    text = (text or "").strip()
    return text or None


def analyze(repository_id: str, pr_url: str | None = None, base: str | None = None,
            head: str | None = None, token: str | None = None, use_ai: bool = True) -> dict:
    from app.services.repository_service import get_repository_path

    token = (token or "").strip() or None
    repository_path = get_repository_path(repository_id)
    owner, repo = origin_of(repository_path)

    if (pr_url or "").strip():
        pr_owner, pr_repo, number = parse_pr_url(pr_url)
        if (pr_owner.lower(), pr_repo.lower()) != (owner.lower(), repo.lower()):
            raise ImpactError(f"That pull request belongs to {pr_owner}/{pr_repo}, but the connected "
                              f"repository is {owner}/{repo}. Connect {pr_owner}/{pr_repo} first.")
        change = fetch_pull_request(owner, repo, number, token)
    else:
        head = (head or "").strip()
        base = (base or "").strip() or default_base(repository_path) or ""
        if not head:
            raise ImpactError("Enter a pull request URL, or a head branch or commit to compare.")
        if not base:
            raise ImpactError("Enter a base branch or commit to compare against.")
        change = fetch_comparison(owner, repo, base, head, token)

    if not change["files"]:
        raise ImpactError("This change has no changed files.")

    result = analyze_changes(repository_id, change, owner, repo, token)
    if use_ai:
        text = _ai_summary_within(result, AI_SUMMARY_WAIT_SECONDS)
        if text:
            result["summary"], result["summary_source"] = text, "ai"
    return result


def _ai_summary_within(result: dict, seconds: float) -> str | None:
    """The AI summary, or None if it is slow (rate limits, outage): the rule-based
    summary is always ready, so the analysis never waits on the LLM for long."""
    pool = ThreadPoolExecutor(max_workers=1)
    future = pool.submit(ai_summary, result)
    try:
        return future.result(timeout=seconds)
    except Exception:  # timeout or any LLM failure
        return None
    finally:
        pool.shutdown(wait=False)
