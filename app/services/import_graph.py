import ast
import posixpath
import re
from collections import deque
from pathlib import Path, PurePosixPath

MAX_FILE_BYTES = 500_000
JS_SUFFIXES = (".ts", ".tsx", ".js", ".jsx", ".mjs", ".cjs")
_JS_IMPORT = re.compile(
    r"""(?:import|export)\s[^'"`;]*?\bfrom\s*['"]([^'"]+)['"]"""
    r"""|import\s*['"]([^'"]+)['"]"""
    r"""|require\(\s*['"]([^'"]+)['"]\s*\)"""
    r"""|import\(\s*['"]([^'"]+)['"]\s*\)"""
)


# ---------------------------------------------------------
# PYTHON
# ---------------------------------------------------------

def _is_type_checking(test: ast.AST) -> bool:
    return (isinstance(test, ast.Name) and test.id == "TYPE_CHECKING") or (
        isinstance(test, ast.Attribute) and test.attr == "TYPE_CHECKING"
    )


def _walk_imports(nodes, in_function=False):
    """Yield (import_node, inside_function). Skips `if TYPE_CHECKING:` bodies."""
    for node in nodes:
        if isinstance(node, (ast.Import, ast.ImportFrom)):
            yield node, in_function
            continue
        if isinstance(node, ast.If) and _is_type_checking(node.test):
            yield from _walk_imports(node.orelse, in_function)
            continue
        inside = in_function or isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef))
        yield from _walk_imports(ast.iter_child_nodes(node), inside)


class PythonResolver:
    """Resolves Python imports to files in the repository.

    Absolute imports follow Python's rules: they resolve from a source root
    (the repo root, or the folder that holds a top-level package such as
    ``src/``), or from the importer's own folder when that folder is not a
    package. So ``import types`` inside a package never matches a sibling
    ``types.py``.
    """

    def __init__(self, files: set[str]):
        self.files = files
        packages = {
            PurePosixPath(p).parent.as_posix()
            for p in files if PurePosixPath(p).name == "__init__.py"
        }
        self.packages = {"" if d == "." else d for d in packages}
        self.roots = {""} | {
            self._parent(d) for d in self.packages if self._parent(d) not in self.packages
        }

    @staticmethod
    def _parent(directory: str) -> str:
        parent = PurePosixPath(directory).parent.as_posix()
        return "" if parent == "." else parent

    def _package_init(self, base: str) -> str | None:
        candidate = f"{base}/__init__.py" if base else "__init__.py"
        return candidate if candidate in self.files else None

    def _module_file(self, base: str, parts: tuple[str, ...]) -> str | None:
        """File for module ``parts`` under folder ``base`` (a module or a package)."""
        if not parts:
            return self._package_init(base)
        stem = "/".join(p for p in (base, *parts) if p)
        for candidate in (f"{stem}.py", f"{stem}/__init__.py"):
            if candidate in self.files:
                return candidate
        return None

    def _absolute(self, importer: str, parts: tuple[str, ...]) -> str | None:
        importer_dir = self._parent(importer)
        roots = set(self.roots)
        if importer_dir not in self.packages:   # script-style: sibling imports work
            roots.add(importer_dir)
        for root in sorted(roots, key=len):
            found = self._module_file(root, parts)
            if found:
                return found
        return None

    def resolve(self, importer: str, source: str) -> list[tuple[str, bool]]:
        """Return [(target_file, lazy)] for every resolvable import in ``source``."""
        try:
            tree = ast.parse(source)
        except (SyntaxError, ValueError):
            return []

        importer_dir = self._parent(importer)
        found: dict[str, bool] = {}

        def add(target: str | None, lazy: bool) -> None:
            if target and target != importer:
                found[target] = found.get(target, True) and lazy

        for node, lazy in _walk_imports(ast.iter_child_nodes(tree)):
            if isinstance(node, ast.Import):
                for alias in node.names:
                    add(self._absolute(importer, tuple(alias.name.split("."))), lazy)
                continue

            module = tuple(node.module.split(".")) if node.module else ()
            if node.level:
                base = importer_dir
                for _ in range(node.level - 1):
                    base = self._parent(base)
                locate = lambda parts, base=base: self._module_file(base, parts)
            else:
                locate = lambda parts: self._absolute(importer, parts)

            for alias in node.names:
                # `from pkg import name`: `name` may be a submodule; otherwise the
                # dependency is on the package/module `pkg` itself.
                submodule = locate((*module, alias.name)) if alias.name != "*" else None
                add(submodule or locate(module), lazy)

        return sorted(found.items())


# ---------------------------------------------------------
# JAVASCRIPT / TYPESCRIPT
# ---------------------------------------------------------

def resolve_js_imports(importer: str, source: str, files: set[str]) -> list[tuple[str, bool]]:
    """Relative imports in JS/TS files. Package imports (npm) are ignored."""
    importer_dir = PurePosixPath(importer).parent.as_posix()
    found: dict[str, bool] = {}

    for match in _JS_IMPORT.finditer(source):
        spec = next((g for g in match.groups() if g), None)
        if not spec or not spec.startswith("."):
            continue
        lazy = bool(match.group(4))
        joined = posixpath.normpath(posixpath.join(importer_dir, spec))
        if joined.startswith(".."):
            continue
        joined = "" if joined == "." else joined

        stem = joined
        for suffix in JS_SUFFIXES:                    # `./x.js` may really be x.ts
            if stem.endswith(suffix):
                stem = stem[: -len(suffix)]
                break

        candidates = [joined] + [stem + s for s in JS_SUFFIXES] + [f"{stem}/index{s}" for s in JS_SUFFIXES]
        target = next((c for c in candidates if c in files), None)
        if target and target != importer:
            found[target] = found.get(target, True) and lazy

    return sorted(found.items())


# ---------------------------------------------------------
# EDGES + CYCLES
# ---------------------------------------------------------

def build_import_edges(root: Path, file_ids: dict[str, str]) -> list[dict]:
    """IMPORTS edges between file nodes. ``file_ids`` maps path -> node id."""
    files = set(file_ids)
    python = PythonResolver({p for p in files if p.endswith(".py")})
    edges = []

    for path, node_id in file_ids.items():
        suffix = PurePosixPath(path).suffix.lower()
        if suffix != ".py" and suffix not in JS_SUFFIXES:
            continue
        try:
            file = root / path
            if file.stat().st_size > MAX_FILE_BYTES:
                continue
            source = file.read_text(encoding="utf-8", errors="ignore")
        except OSError:
            continue

        resolved = python.resolve(path, source) if suffix == ".py" else resolve_js_imports(path, source, files)
        for target, lazy in resolved:
            edges.append({"from": node_id, "to": file_ids[target], "label": "IMPORTS", "lazy": lazy})

    return edges


def strongly_connected_components(adjacency: dict[str, set[str]]) -> list[list[str]]:
    """Tarjan's algorithm, iterative (safe for very deep graphs). Returns SCCs of size > 1."""
    index_of: dict[str, int] = {}
    lowlink: dict[str, int] = {}
    on_stack: set[str] = set()
    stack: list[str] = []
    components: list[list[str]] = []
    counter = 0

    for start in adjacency:
        if start in index_of:
            continue
        work = [(start, iter(sorted(adjacency.get(start, ()))))]
        index_of[start] = lowlink[start] = counter
        counter += 1
        stack.append(start)
        on_stack.add(start)

        while work:
            node, neighbours = work[-1]
            advanced = False
            for neighbour in neighbours:
                if neighbour not in index_of:
                    index_of[neighbour] = lowlink[neighbour] = counter
                    counter += 1
                    stack.append(neighbour)
                    on_stack.add(neighbour)
                    work.append((neighbour, iter(sorted(adjacency.get(neighbour, ())))))
                    advanced = True
                    break
                if neighbour in on_stack:
                    lowlink[node] = min(lowlink[node], index_of[neighbour])
            if advanced:
                continue

            work.pop()
            if work:
                parent = work[-1][0]
                lowlink[parent] = min(lowlink[parent], lowlink[node])
            if lowlink[node] == index_of[node]:
                component = []
                while True:
                    member = stack.pop()
                    on_stack.discard(member)
                    component.append(member)
                    if member == node:
                        break
                if len(component) > 1:
                    components.append(component)

    return components


def example_cycle(members: list[str], adjacency: dict[str, set[str]]) -> list[str]:
    """One concrete loop through a component, e.g. [a, b, c, a] (shortest from its first member)."""
    inside = set(members)
    start = sorted(members)[0]
    previous: dict[str, str | None] = {start: None}
    queue = deque([start])

    while queue:
        node = queue.popleft()
        for neighbour in sorted(adjacency.get(node, ()) & inside):
            if neighbour == start:
                chain = [node]
                while previous[chain[-1]] is not None:
                    chain.append(previous[chain[-1]])
                return [*reversed(chain), start]
            if neighbour not in previous:
                previous[neighbour] = node
                queue.append(neighbour)

    return [start, start]
