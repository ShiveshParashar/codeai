
import ast
import uuid
from pathlib import Path

from app.graph.neo4j_service import driver
from app.services.repository_service import get_repository_path


IGNORED_DIRECTORIES = {
    ".git",
    ".venv",
    "venv",
    "__pycache__",
    "node_modules",
    ".idea",
    ".vscode",
    "dist",
    "build",
    ".pytest_cache",
    ".mypy_cache",
    ".next",
}

SUPPORTED_EXTENSIONS = {
    ".py", ".js", ".jsx", ".ts", ".tsx",
    ".java", ".c", ".h", ".cpp", ".hpp",
    ".go", ".rs", ".php", ".rb",
}


def stable_id(value):
    return str(uuid.uuid5(uuid.NAMESPACE_URL, value))


def should_ignore(path):
    return any(part in IGNORED_DIRECTORIES for part in path.parts)


class DependencyExtractor(ast.NodeVisitor):

    def __init__(self, file_path):
        self.file_path = file_path
        self.symbols = []
        self.calls = []
        self.imports = []
        self.current_symbol = None

    def visit_ClassDef(self, node):
        symbol_id = stable_id(
            f"{self.file_path}:{node.name}:{node.lineno}"
        )

        self.symbols.append({
            "id": symbol_id,
            "name": node.name,
            "qualified_name": f"{self.file_path}:{node.name}",
            "type": "class",
            "kind": "class",
            "execution_mode": "sync",
            "language": "python",
            "file_path": self.file_path,
            "start_line": node.lineno,
            "end_line": node.end_lineno,
            "signature": f"class {node.name}",
        })

        previous = self.current_symbol
        self.current_symbol = symbol_id

        self.generic_visit(node)
        self.current_symbol = previous

    def visit_FunctionDef(self, node):
        self._visit_function(node)

    def visit_AsyncFunctionDef(self, node):
        self._visit_function(node)

    def _visit_function(self, node):
        symbol_id = stable_id(
            f"{self.file_path}:{node.name}:{node.lineno}"
        )

        is_async = isinstance(node, ast.AsyncFunctionDef)

        self.symbols.append({
            "id": symbol_id,
            "name": node.name,
            "qualified_name": f"{self.file_path}:{node.name}",
            "type": "function",
            "kind": "async_function" if is_async else "function",
            "execution_mode": "async" if is_async else "sync",
            "language": "python",
            "file_path": self.file_path,
            "start_line": node.lineno,
            "end_line": node.end_lineno,
            "signature": (
                ast.unparse(node.args)
                if hasattr(ast, "unparse")
                else node.name
            ),
        })

        previous = self.current_symbol
        self.current_symbol = symbol_id

        self.generic_visit(node)
        self.current_symbol = previous

    def visit_Await(self, node):
        if self.current_symbol and isinstance(node.value, ast.Call):
            func = node.value.func

            if isinstance(func, ast.Name):
                name = func.id
            elif isinstance(func, ast.Attribute):
                name = func.attr
            else:
                name = None

            if name:
                self.calls.append({
                    "source_id": self.current_symbol,
                    "target_name": name,
                    "file_path": self.file_path,
                    "execution_mode": "async",
                    "call_type": "await",
                })

        self.generic_visit(node)

    def visit_Call(self, node):
        if self.current_symbol:
            if isinstance(node.func, ast.Name):
                name = node.func.id
            elif isinstance(node.func, ast.Attribute):
                name = node.func.attr
            else:
                name = None

            if name:
                self.calls.append({
                    "source_id": self.current_symbol,
                    "target_name": name,
                    "file_path": self.file_path,
                    "execution_mode": "sync",
                    "call_type": "call",
                })

        self.generic_visit(node)

    def visit_Import(self, node):
        for alias in node.names:
            self.imports.append({
                "module": alias.name,
                "file_path": self.file_path,
            })

    def visit_ImportFrom(self, node):
        if node.module:
            self.imports.append({
                "module": node.module,
                "file_path": self.file_path,
            })


def analyze_python_file(file_path, content):
    try:
        tree = ast.parse(content)
    except SyntaxError:
        return {
            "file_path": file_path,
            "symbols": [],
            "calls": [],
            "imports": [],
            "language": "python",
        }

    extractor = DependencyExtractor(file_path)
    extractor.visit(tree)

    return {
        "file_path": file_path,
        "symbols": extractor.symbols,
        "calls": extractor.calls,
        "imports": extractor.imports,
        "language": "python",
    }


def analyze_repository(repository_id):
    root = Path(get_repository_path(repository_id)).resolve()

    if not root.exists() or not root.is_dir():
        raise FileNotFoundError(
            f"Repository directory not found: {root}"
        )

    results = []

    from app.intelligence.cross_language_analyzer import (
        analyze_cross_language_file
    )

    for file_path in root.rglob("*"):
        if not file_path.is_file():
            continue

        if should_ignore(file_path.relative_to(root)):
            continue

        if file_path.suffix.lower() not in SUPPORTED_EXTENSIONS:
            continue

        try:
            relative_path = file_path.relative_to(root).as_posix()

            if file_path.stat().st_size > 500_000:
                continue

            content = file_path.read_text(
                encoding="utf-8",
                errors="ignore"
            )

            if file_path.suffix.lower() == ".py":
                result = analyze_python_file(
                    relative_path,
                    content
                )
            else:
                result = analyze_cross_language_file(
                    relative_path,
                    content
                )

                result["file_path"] = relative_path

            result.setdefault("symbols", [])
            result.setdefault("calls", [])
            result.setdefault("imports", [])
            result.setdefault("language", "unknown")

            results.append(result)

        except (OSError, UnicodeError):
            continue

    return results


def create_folder(session, repository_id, folder_path):
    parts = folder_path.split("/")

    parent_id = repository_id
    parent_is_repository = True

    for index in range(len(parts)):
        current_path = "/".join(parts[:index + 1])

        folder_id = (
            f"folder:{repository_id}:{current_path}"
        )

        if parent_is_repository:
            session.run(
                """
                MATCH (p:Repository {id: $parent_id})
                MERGE (f:Folder {id: $folder_id})
                SET f.name = $name,
                    f.path = $path,
                    f.repository_id = $repo_id
                MERGE (p)-[:CONTAINS]->(f)
                """,
                parent_id=parent_id,
                folder_id=folder_id,
                name=parts[index],
                path=current_path,
                repo_id=repository_id,
            )
        else:
            session.run(
                """
                MATCH (p:Folder {id: $parent_id})
                MERGE (f:Folder {id: $folder_id})
                SET f.name = $name,
                    f.path = $path,
                    f.repository_id = $repo_id
                MERGE (p)-[:CONTAINS]->(f)
                """,
                parent_id=parent_id,
                folder_id=folder_id,
                name=parts[index],
                path=current_path,
                repo_id=repository_id,
            )

        parent_id = folder_id
        parent_is_repository = False

    return parent_id


def store_dependency_graph(repository_id, analysis):
    if driver is None:
        return {
            "status": "graph_unavailable",
            "message": "Neo4j is not configured.",
        }

    root = Path(get_repository_path(repository_id)).resolve()

    if not root.exists() or not root.is_dir():
        raise FileNotFoundError(
            f"Repository directory not found: {root}"
        )

    analysis_by_path = {
        item["file_path"].replace("\\", "/"): item
        for item in analysis
    }

    total_folders = 0
    total_files = 0
    total_symbols = 0

    def write(session, query, rows, size=1000):
        """Send rows in a few large UNWIND batches instead of one call per row."""
        for start in range(0, len(rows), size):
            session.run(query, rows=rows[start:start + size], repo_id=repository_id)

    def parent_of(parts):
        if len(parts) <= 1:
            return repository_id, "Repository"
        return f"folder:{repository_id}:{'/'.join(parts[:-1])}", "Folder"

    with driver.session() as session:

        # Remove the old graph and all its connected symbols.
        session.run(
            """
            MATCH (r:Repository {id: $repo_id})
                  -[:CONTAINS*1..]->(n)
            OPTIONAL MATCH (n)-[:DEFINES]->(s:Symbol)
            WITH collect(DISTINCT n) +
                 collect(DISTINCT s) AS old_nodes
            UNWIND old_nodes AS old_node
            DETACH DELETE old_node
            """,
            repo_id=repository_id,
        )

        session.run(
            """
            MERGE (r:Repository {id: $repo_id})
            SET r.name = $name,
                r.path = $path
            """,
            repo_id=repository_id,
            name=root.name,
            path=str(root),
        )

        # Folders are built independently of supported source files so empty
        # folders and folders holding HTML, CSS, images, CSV... are included.
        folder_rows = {"Repository": [], "Folder": []}

        for directory in root.rglob("*"):
            if not directory.is_dir():
                continue
            relative = directory.relative_to(root)
            if should_ignore(relative):
                continue
            parts = list(relative.parts)
            parent_id, parent_label = parent_of(parts)
            folder_rows[parent_label].append({
                "id": f"folder:{repository_id}:{relative.as_posix()}",
                "parent_id": parent_id,
                "name": parts[-1],
                "path": relative.as_posix(),
            })
            total_folders += 1

        # Parents before children, so every parent exists when linked.
        for label in ("Repository", "Folder"):
            folder_rows[label].sort(key=lambda row: row["path"].count("/"))

        for label in ("Repository", "Folder"):
            write(
                session,
                f"""
                UNWIND $rows AS row
                MATCH (p:{label} {{id: row.parent_id}})
                MERGE (f:Folder {{id: row.id}})
                SET f.name = row.name, f.path = row.path,
                    f.repository_id = $repo_id
                MERGE (p)-[:CONTAINS]->(f)
                """,
                folder_rows[label],
            )

        # Every file node, not only source files.
        file_rows = {"Repository": [], "Folder": []}

        for file_path in root.rglob("*"):
            if not file_path.is_file():
                continue
            relative = file_path.relative_to(root)
            if should_ignore(relative):
                continue

            relative_path = relative.as_posix()
            parent_id, parent_label = parent_of(list(relative.parts))

            try:
                size = file_path.stat().st_size
            except OSError:
                size = 0

            file_rows[parent_label].append({
                "id": f"file:{repository_id}:{relative_path}",
                "parent_id": parent_id,
                "name": file_path.name,
                "path": relative_path,
                "extension": file_path.suffix.lower(),
                "size": size,
            })
            total_files += 1

        for label in ("Repository", "Folder"):
            write(
                session,
                f"""
                UNWIND $rows AS row
                MATCH (p:{label} {{id: row.parent_id}})
                MERGE (f:File {{id: row.id}})
                SET f.name = row.name, f.path = row.path,
                    f.extension = row.extension, f.size = row.size,
                    f.repository_id = $repo_id
                MERGE (p)-[:CONTAINS]->(f)
                """,
                file_rows[label],
            )

        # Symbols belonging to analyzed source files.
        all_symbols = []
        symbol_rows = []

        for file_result in analysis:
            relative_path = file_result["file_path"].replace("\\", "/")
            file_id = f"file:{repository_id}:{relative_path}"

            for symbol in file_result.get("symbols", []):
                all_symbols.append(symbol)
                symbol_rows.append({
                    "file_id": file_id,
                    "id": f"{repository_id}:{symbol['id']}",
                    "name": symbol["name"],
                    "type": symbol.get("type", "unknown"),
                    "kind": symbol.get("kind", "unknown"),
                    "start_line": symbol.get("start_line", 0),
                    "end_line": symbol.get("end_line", 0),
                    "file_path": relative_path,
                })

        write(
            session,
            """
            UNWIND $rows AS row
            MATCH (f:File {id: row.file_id})
            MERGE (s:Symbol {id: row.id})
            SET s.name = row.name, s.type = row.type, s.kind = row.kind,
                s.start_line = row.start_line, s.end_line = row.end_line,
                s.file_path = row.file_path, s.repository_id = $repo_id
            MERGE (f)-[:DEFINES]->(s)
            """,
            symbol_rows,
        )

        total_symbols = len(all_symbols)

        # Resolve function and method calls.
        symbol_lookup = {}

        for symbol in all_symbols:
            symbol_lookup.setdefault(symbol["name"], []).append(symbol)

        call_pairs = set()

        for file_result in analysis:
            imported_modules = {
                item["module"] for item in file_result.get("imports", [])
            }

            for call in file_result.get("calls", []):
                for candidate in symbol_lookup.get(call["target_name"], []):
                    same_file = candidate["file_path"] == call["file_path"]

                    candidate_module = (
                        candidate["file_path"]
                        .replace("/", ".")
                        .removesuffix(".py")
                    )

                    imported_candidate = any(
                        candidate_module == module
                        or candidate_module.endswith(f".{module}")
                        or module.endswith(
                            f".{candidate_module.rsplit('.', 1)[-1]}"
                        )
                        for module in imported_modules
                    )

                    if not same_file and not imported_candidate:
                        continue

                    call_pairs.add((
                        f"{repository_id}:{call['source_id']}",
                        f"{repository_id}:{candidate['id']}",
                    ))

        write(
            session,
            """
            UNWIND $rows AS row
            MATCH (source:Symbol {id: row.source})
            MATCH (target:Symbol {id: row.target})
            MERGE (source)-[:CALLS]->(target)
            """,
            [{"source": source, "target": target} for source, target in sorted(call_pairs)],
        )

    # Invalidate cached dependency graph.
    try:
        from app.dashboard.dependency_graph_service import (
            invalidate_graph_cache
        )
        invalidate_graph_cache(repository_id)
    except ImportError:
        pass

    return {
        "status": "success",
        "message": "Repository hierarchy and dependency graph stored successfully.",
        "repository_id": repository_id,
        "total_folders": total_folders,
        "total_files": total_files,
        "total_symbols": total_symbols,
    }
