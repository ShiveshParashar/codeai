import json
import os
import re
from pathlib import Path

from app.services.repo_profile_service import SKIP_DIRS

MAX_TOOL_CHARS = 3500
MAX_READ_LINES = 300
DEFAULT_READ_LINES = 200
MAX_GREP_RESULTS = 40
MAX_GREP_FILES = 4000
MAX_GREP_FILE_BYTES = 1_000_000
MAX_LIST_ENTRIES = 200
MAX_FOUND_FILES = 60
MAX_ENDPOINTS = 60

_ENDPOINT_REGEX = re.compile(
    r"@\w+\.(?:get|post|put|patch|delete|route|api_route|websocket)\s*\("      # FastAPI / Flask
    r"|@(?:Get|Post|Put|Patch|Delete|Request)Mapping\s*\("                    # Spring
    r"|\b(?:app|router|api|server|r)\.(?:get|post|put|patch|delete|all|use)\s*\(\s*['\"`/]"  # Express / Gin
    r"|\b(?:path|re_path|url)\s*\(\s*r?['\"]"                                  # Django
    r"|\.(?:GET|POST|PUT|PATCH|DELETE|HandleFunc|Handle)\s*\(\s*\""            # Go
    r"|@click\.(?:command|group)|@\w+\.command\s*\(|add_parser\s*\("         # CLI
    r"|^\s*(?:get|post|put|patch|delete|resources?)\s+['\":]",                 # Rails
    re.IGNORECASE,
)
_ENDPOINT_SUFFIXES = (
    ".py", ".js", ".jsx", ".ts", ".tsx", ".mjs", ".java", ".kt", ".go", ".rb", ".php", ".cs",
)

# JSON schemas for native function calling.
TOOLS = [
    {
        "type": "function",
        "function": {
            "name": "list_dir",
            "description": "List the files and folders directly inside a repository folder. Use '' for the repository root.",
            "parameters": {
                "type": "object",
                "properties": {"path": {"type": "string", "description": "Folder path relative to the repo root."}},
                "required": [],
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "read_file",
            "description": "Read a file with line numbers. Returns at most 300 lines; pass start_line/end_line to read a specific range of a long file.",
            "parameters": {
                "type": "object",
                "properties": {
                    "path": {"type": "string", "description": "File path relative to the repo root."},
                    "start_line": {"type": "integer", "description": "First line to read (1-based). Default 1."},
                    "end_line": {"type": "integer", "description": "Last line to read. Default start_line+199."},
                },
                "required": ["path"],
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "grep",
            "description": "Search every text file for a regular expression (case-insensitive). Use it to find usages, routes, config keys, strings and anything by name.",
            "parameters": {
                "type": "object",
                "properties": {
                    "pattern": {"type": "string", "description": "Regular expression to search for."},
                    "path": {"type": "string", "description": "Optional file or folder to limit the search."},
                },
                "required": ["pattern"],
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "find_symbol",
            "description": "Find where a function, method or class is defined and show its code. Accepts 'name' or 'Class.method'.",
            "parameters": {
                "type": "object",
                "properties": {"name": {"type": "string"}},
                "required": ["name"],
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "call_graph",
            "description": "Show which functions call a given function and which functions it calls (static analysis).",
            "parameters": {
                "type": "object",
                "properties": {"name": {"type": "string"}},
                "required": ["name"],
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "summarize_path",
            "description": "Explain what a folder, package or file is for: its README, subfolders, and each source file's purpose and top-level symbols. Use first for any 'what does <folder/module> do' question.",
            "parameters": {
                "type": "object",
                "properties": {"path": {"type": "string", "description": "Folder or file path; empty for the repository root."}},
                "required": [],
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "file_dependencies",
            "description": "Import relationships of a file: what it imports and which files import it (Python and JS/TS). Use for 'what depends on X' and 'what does X use'.",
            "parameters": {
                "type": "object",
                "properties": {"path": {"type": "string"}},
                "required": ["path"],
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "find_files",
            "description": "Find files by name or glob (for example 'Dockerfile', '*.sql', 'test_*.py', 'auth'). Use to locate configs, tests, migrations or any file when you do not know its folder.",
            "parameters": {
                "type": "object",
                "properties": {"pattern": {"type": "string"}},
                "required": ["pattern"],
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "list_endpoints",
            "description": "List the HTTP routes / API endpoints / CLI commands declared in the code (FastAPI, Flask, Django, Express, Spring, Go, Rails...). Use for 'what endpoints/APIs/routes/commands does this expose'.",
            "parameters": {
                "type": "object",
                "properties": {"path": {"type": "string", "description": "Optional folder to limit the search."}},
                "required": [],
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "semantic_search",
            "description": "Search the indexed code by meaning when you do not know the exact names. Returns the most relevant code snippets.",
            "parameters": {
                "type": "object",
                "properties": {
                    "query": {"type": "string"},
                    "limit": {"type": "integer", "description": "Number of results, default 6."},
                },
                "required": ["query"],
            },
        },
    },
]


def _clip(text: str, limit: int = MAX_TOOL_CHARS) -> str:
    if len(text) <= limit:
        return text
    return text[:limit] + f"\n...[output truncated at {limit} characters]"


class RepoTools:
    """Read-only, sandboxed repository tools for the agent loop.

    Every path is resolved inside the cloned repository; nothing outside it
    can be read. Collects the steps taken and the sources consulted.
    """

    def __init__(self, repository_id: str):
        from app.services.repository_service import get_repository_path
        from app.services.repo_profile_service import ensure_profile

        self.repository_id = repository_id
        self.root = Path(get_repository_path(repository_id)).resolve()
        self.profile = ensure_profile(repository_id) or {}
        self.steps: list[dict] = []
        self.sources: list[dict] = []
        self._seen_calls: set[str] = set()
        self._import_edges: list[tuple[str, str]] | None = None

    # ---------- plumbing ----------

    def run(self, name: str, arguments: dict | str | None) -> str:
        """Execute one tool call; always returns text, never raises."""
        if isinstance(arguments, str):
            try:
                arguments = json.loads(arguments or "{}")
            except json.JSONDecodeError:
                return "Error: tool arguments were not valid JSON."
        arguments = arguments or {}

        handler = getattr(self, f"tool_{name}", None)
        if handler is None:
            return f"Error: unknown tool '{name}'."

        call_key = f"{name}:{json.dumps(arguments, sort_keys=True)}"
        if call_key in self._seen_calls:
            return ("You already made this exact call and have its result above. "
                    "Do not repeat it: use a different range, pattern or tool, or answer.")
        self._seen_calls.add(call_key)

        try:
            result = _clip(str(handler(**arguments)))
        except TypeError as exc:
            result = f"Error: bad arguments for {name}: {exc}"
        except Exception as exc:  # a tool failure must not end the investigation
            result = f"Error while running {name}: {exc}"

        self.steps.append({
            "tool": name,
            "input": ", ".join(f"{k}={v}" for k, v in arguments.items())[:160],
        })
        return result

    def _add_source(self, path: str, symbol=None, start=None, end=None) -> None:
        key = (path, symbol, start, end)
        if any((s["file_path"], s["symbol_name"], s["start_line"], s["end_line"]) == key for s in self.sources):
            return
        self.sources.append({
            "file_path": path, "symbol_name": symbol, "start_line": start, "end_line": end,
        })

    def _resolve(self, relative: str) -> Path | None:
        relative = (relative or "").strip().strip("/").replace("\\", "/")
        target = (self.root / relative).resolve()
        if target != self.root and self.root not in target.parents:
            return None
        return target

    def _match_file(self, relative: str) -> tuple[Path | None, str]:
        """Resolve a file path; tolerate a bare file name or a trailing path."""
        target = self._resolve(relative)
        if target is not None and target.is_file():
            return target, ""

        needle = (relative or "").strip().strip("/").replace("\\", "/")
        if needle:
            matches = [
                p for p in self.profile.get("files", [])
                if p == needle or p.endswith("/" + needle)
            ]
            if len(matches) == 1:
                return self.root / matches[0], ""
            if len(matches) > 1:
                return None, "Ambiguous path. Matches: " + ", ".join(matches[:10])

        return None, f"File not found: {relative}"

    # ---------- tools ----------

    def tool_list_dir(self, path: str = "") -> str:
        target = self._resolve(path)
        if target is None or not target.is_dir():
            return f"Folder not found: {path or '/'}"

        entries = sorted(
            (e for e in target.iterdir() if e.name not in SKIP_DIRS),
            key=lambda e: (not e.is_dir(), e.name.lower()),
        )
        lines = [
            f"{'[dir] ' if e.is_dir() else '      '}{e.name}"
            for e in entries[:MAX_LIST_ENTRIES]
        ]
        extra = len(entries) - MAX_LIST_ENTRIES
        if extra > 0:
            lines.append(f"... and {extra} more")
        return f"{path or '/'} ({len(entries)} entries)\n" + "\n".join(lines)

    def tool_read_file(self, path: str, start_line: int = 1, end_line: int | None = None) -> str:
        target, error = self._match_file(path)
        if target is None:
            return error

        try:
            raw = target.read_bytes()
        except OSError as exc:
            return f"Cannot read file: {exc}"
        if b"\0" in raw[:2048]:
            return "Binary file; cannot display."

        lines = raw.decode("utf-8", errors="ignore").splitlines()
        total = len(lines)
        start = max(1, int(start_line or 1))
        end = int(end_line) if end_line else start + DEFAULT_READ_LINES - 1
        end = min(end, start + MAX_READ_LINES - 1, total)
        if start > total:
            return f"File has only {total} lines."

        relative = target.relative_to(self.root).as_posix()
        self._add_source(relative, None, start, end)
        body = "\n".join(f"{n:>5}| {lines[n - 1]}" for n in range(start, end + 1))
        more = (
            f"\n[NOT THE WHOLE FILE: {total - end} more lines follow. Read the rest with "
            f"start_line={end + 1}, or grep for the part you need. Do not conclude anything "
            f"about lines you have not read.]"
            if end < total else ""
        )
        return f"{relative} lines {start}-{end} of {total}\n{body}{more}"

    def _scan(self, regex, base: Path, limit: int):
        """Yield (relative_path, line_number, line) for regex matches under ``base``."""
        if base.is_file():
            candidates = [base]
        else:
            candidates = []
            for current, dirs, names in os.walk(base):
                dirs[:] = [d for d in dirs if d not in SKIP_DIRS]
                candidates.extend(Path(current) / n for n in names)
                if len(candidates) >= MAX_GREP_FILES:
                    break

        found = 0
        for file in candidates[:MAX_GREP_FILES]:
            try:
                if file.stat().st_size > MAX_GREP_FILE_BYTES:
                    continue
                raw = file.read_bytes()
            except OSError:
                continue
            if b"\0" in raw[:1024]:
                continue
            relative = file.relative_to(self.root).as_posix()
            for number, line in enumerate(raw.decode("utf-8", errors="ignore").splitlines(), 1):
                if regex.search(line):
                    yield relative, number, line
                    found += 1
                    if found >= limit:
                        return

    def tool_grep(self, pattern: str, path: str = "") -> str:
        try:
            regex = re.compile(pattern, re.IGNORECASE)
        except re.error as exc:
            return f"Invalid regular expression: {exc}"

        base = self._resolve(path)
        if base is None or not base.exists():
            return f"Path not found: {path}"

        hits = list(self._scan(regex, base, MAX_GREP_RESULTS))
        if not hits:
            return f"No matches for /{pattern}/."

        first_hit_per_file = {}
        for relative, number, _ in hits:
            first_hit_per_file.setdefault(relative, number)
        for relative, number in list(first_hit_per_file.items())[:6]:
            self._add_source(relative, None, number, number)
        lines = [f"{relative}:{number}: {line.strip()[:200]}" for relative, number, line in hits]
        suffix = "\n(result limit reached; narrow the pattern or path)" if len(hits) >= MAX_GREP_RESULTS else ""
        return "\n".join(lines) + suffix

    def _definitions_from_text(self, name: str) -> str:
        """Find a definition by scanning files (works before/without an index)."""
        short = re.escape(name.split(".")[-1])
        regex = re.compile(
            rf"^\s*(?:export\s+)?(?:default\s+)?(?:async\s+)?(?:pub\s+)?"
            rf"(?:def|class|function\*?|func|fn|fun|interface|struct|type)\s+(?:\([^)]*\)\s*)?{short}\b"
            rf"|^\s*(?:export\s+)?(?:const|let|var)\s+{short}\s*=\s*(?:async\s*)?(?:function|\()"
            rf"|^\s*(?:public|private|protected|static|\s)*[\w<>\[\],.?]+\s+{short}\s*\([^;]*$"
        )
        hits = list(self._scan(regex, self.root, 4))
        if not hits:
            return ""

        blocks = []
        for relative, number, _ in hits[:3]:
            lines = (self.root / relative).read_text(encoding="utf-8", errors="ignore").splitlines()
            end = min(len(lines), number + 34)
            self._add_source(relative, name, number, end)
            body = "\n".join(f"{n:>5}| {lines[n - 1]}" for n in range(number, end + 1))
            blocks.append(f"{relative} lines {number}-{end}\n{body}")
        return "\n\n".join(blocks)

    def tool_find_symbol(self, name: str) -> str:
        from app.services.vector_service import find_chunks_containing

        hits = find_chunks_containing(self.repository_id, name, limit=6)
        exact = [
            h for h in hits
            if h["metadata"].get("symbol_name") == name
            or str(h["metadata"].get("symbol_name", "")).endswith("." + name)
        ]
        chosen = exact or hits[:3]
        if not exact:
            scanned = self._definitions_from_text(name)
            if scanned:
                return f"Definitions of '{name}' (found by scanning files):\n\n{scanned}"
        if not chosen:
            return f"No definition or mention of '{name}' was found. Try grep with a looser pattern."

        label = "Definitions" if exact else f"No definition named '{name}'; code that mentions it"
        blocks = []
        for hit in chosen[:3]:
            meta = hit["metadata"]
            self._add_source(meta["file_path"], meta.get("symbol_name"), meta.get("start_line"), meta.get("end_line"))
            code = "\n".join(hit["content"].splitlines()[:40])
            blocks.append(
                f"{meta['file_path']}:{meta.get('start_line')}-{meta.get('end_line')} "
                f"{meta.get('symbol_name')} ({meta.get('symbol_type')})\n{code}"
            )
        return f"{label}:\n\n" + "\n\n".join(blocks)

    def tool_call_graph(self, name: str) -> str:
        from app.services.agent_service import _relation_text

        text = _relation_text(self.repository_id, [name])
        if text:
            return text

        short = name.split(".")[-1]
        regex = re.compile(rf"\b{re.escape(short)}\s*\(", re.IGNORECASE)
        usages = [
            f"{relative}:{number}: {line.strip()[:160]}"
            for relative, number, line in self._scan(regex, self.root, 25)
        ]
        if not usages:
            return f"No call information found for '{name}'."
        return (f"The static call graph has nothing for '{name}'. Text matches for '{short}(' "
                f"(definition and call sites mixed):\n" + "\n".join(usages))

    def tool_summarize_path(self, path: str = "") -> str:
        from app.services.path_summary import summarize_path

        result = summarize_path(self.root, self.profile.get("files", []), path)
        clean = (path or "").strip().strip("/")
        if clean and not result.startswith("No folder"):
            self._add_source(clean)
        return result

    def _edges(self) -> list[tuple[str, str]]:
        if self._import_edges is None:
            from app.services.import_graph import build_import_edges

            files = self.profile.get("files", [])
            built = build_import_edges(self.root, {f: f for f in files})
            self._import_edges = [(e["from"], e["to"]) for e in built]
        return self._import_edges

    def tool_file_dependencies(self, path: str) -> str:
        target, error = self._match_file(path)
        if target is None:
            return error
        relative = target.relative_to(self.root).as_posix()
        if not relative.lower().endswith((".py", ".js", ".jsx", ".ts", ".tsx", ".mjs", ".cjs")):
            return f"Import analysis supports Python and JS/TS only; {relative} is neither. Use grep instead."

        edges = self._edges()
        imports = sorted({b for a, b in edges if a == relative})
        imported_by = sorted({a for a, b in edges if b == relative})
        self._add_source(relative)
        return (
            f"{relative}\n"
            f"Imports ({len(imports)}): {', '.join(imports) or 'no project files'}\n"
            f"Imported by ({len(imported_by)}): {', '.join(imported_by[:40]) or 'no project files'}"
            + (" ..." if len(imported_by) > 40 else "")
        )

    def tool_find_files(self, pattern: str) -> str:
        import fnmatch

        needle = (pattern or "").strip().replace("\\", "/").lower()
        if not needle:
            return "Give a file name, part of a name, or a glob such as '*.sql'."
        files = self.profile.get("files", [])
        glob = any(ch in needle for ch in "*?[")
        if glob:
            hits = [
                f for f in files
                if fnmatch.fnmatch(f.lower(), needle) or fnmatch.fnmatch(Path(f).name.lower(), needle)
            ]
        else:
            hits = [f for f in files if needle in f.lower()]
        if not hits:
            return f"No file matches '{pattern}'."
        for f in hits[:3]:
            self._add_source(f)
        extra = f"\n... and {len(hits) - MAX_FOUND_FILES} more" if len(hits) > MAX_FOUND_FILES else ""
        return f"{len(hits)} file(s) match '{pattern}':\n" + "\n".join(hits[:MAX_FOUND_FILES]) + extra

    def tool_list_endpoints(self, path: str = "") -> str:
        base = self._resolve(path)
        if base is None or not base.exists():
            return f"Path not found: {path}"

        rows = []
        for relative, number, line in self._scan(_ENDPOINT_REGEX, base, MAX_ENDPOINTS * 3):
            if not relative.lower().endswith(_ENDPOINT_SUFFIXES):
                continue
            rows.append(f"{relative}:{number}: {line.strip()[:150]}")
            if len(rows) >= MAX_ENDPOINTS:
                break
        if not rows:
            return "No route or command declarations were recognised. Try grep for the framework's router."
        for row in rows[:4]:
            file, number = row.split(":")[:2]
            self._add_source(file, None, int(number), int(number))
        note = f"\n(first {MAX_ENDPOINTS} shown; pass a folder to narrow)" if len(rows) >= MAX_ENDPOINTS else ""
        return f"{len(rows)} route/command declaration(s):\n" + "\n".join(rows) + note

    def tool_semantic_search(self, query: str, limit: int = 6) -> str:
        from app.services.vector_service import search_code

        results = search_code(self.repository_id, query, limit=max(1, min(int(limit or 6), 10)))
        if not results:
            return "No indexed results: the repository is not indexed (yet). Use grep, find_symbol or read_file instead."

        blocks = []
        for item in results:
            meta = item["metadata"]
            self._add_source(meta["file_path"], meta.get("symbol_name"), meta.get("start_line"), meta.get("end_line"))
            snippet = item["content"][:700]
            blocks.append(
                f"{meta['file_path']}:{meta.get('start_line')}-{meta.get('end_line')} "
                f"{meta.get('symbol_name')}\n{snippet}"
            )
        return "\n\n".join(blocks)
