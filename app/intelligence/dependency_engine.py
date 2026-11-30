import ast
import uuid
from pathlib import Path

from app.services.repository_service import (
    get_repository_path
)


class DependencyExtractor(ast.NodeVisitor):

    def __init__(self, file_path):
        self.file_path = file_path
        self.symbols = []
        self.calls = []
        self.imports = []
        self.current_symbol = None

    def visit_ClassDef(self, node):

        class_id = str(uuid.uuid5(
            uuid.NAMESPACE_URL,
            f"{self.file_path}:{node.name}:{node.lineno}"
        ))

        self.symbols.append({
            "id": class_id,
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
        self.current_symbol = class_id

        self.generic_visit(node)

        self.current_symbol = previous

    def visit_FunctionDef(self, node):
        self._visit_function(node)

    def visit_AsyncFunctionDef(self, node):
        self._visit_function(node)

    def _visit_function(self, node):

        symbol_id = str(uuid.uuid5(
            uuid.NAMESPACE_URL,
            f"{self.file_path}:{node.name}:{node.lineno}"
        ))

        is_async = isinstance(node, ast.AsyncFunctionDef)
        signature = ast.unparse(node.args) if hasattr(ast, "unparse") else node.name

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
            "signature": signature,
        })

        previous = self.current_symbol
        self.current_symbol = symbol_id

        self.generic_visit(node)

        self.current_symbol = previous

    def visit_Await(self, node):
        if self.current_symbol:
            await_name = None
            if isinstance(node.value, ast.Call):
                if isinstance(node.value.func, ast.Name):
                    await_name = node.value.func.id
                elif isinstance(node.value.func, ast.Attribute):
                    await_name = node.value.func.attr
            if await_name:
                self.calls.append({
                    "source_id": self.current_symbol,
                    "target_name": await_name,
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
                "file_path": self.file_path
            })

    def visit_ImportFrom(self, node):

        if node.module:
            self.imports.append({
                "module": node.module,
                "file_path": self.file_path
            })


def analyze_python_file(file_path, content):

    try:
        tree = ast.parse(content)
    except SyntaxError:
        return {
            "file_path": file_path,
            "symbols": [],
            "calls": [],
            "imports": []
        }

    extractor = DependencyExtractor(file_path)
    extractor.visit(tree)

    return {
        "file_path": file_path,
        "symbols": extractor.symbols,
        "calls": extractor.calls,
        "imports": extractor.imports
    }


def analyze_repository(repository_id):

    root = Path(
        get_repository_path(repository_id)
    )

    results = []

    from app.intelligence.cross_language_analyzer import analyze_cross_language_file

    supported_extensions = {
        ".py", ".js", ".jsx", ".ts", ".tsx", ".java", ".c",
        ".h", ".cpp", ".hpp", ".go", ".rs", ".php", ".rb",
    }

    for file_path in root.rglob("*"):

        if not file_path.is_file() or file_path.suffix.lower() not in supported_extensions:
            continue

        if any(
            part in {
                ".git", "venv", ".venv",
                "__pycache__", "node_modules"
            }
            for part in file_path.parts
        ):
            continue

        try:
            relative_path = str(
                file_path.relative_to(root)
            )

            content = file_path.read_text(
                encoding="utf-8",
                errors="ignore"
            )

            if file_path.suffix.lower() == ".py":
                result = analyze_python_file(
                    relative_path,
                    content
                )
                result["language"] = "python"
            else:
                result = analyze_cross_language_file(
                    relative_path,
                    content
                )

            results.append(result)

        except OSError:
            continue

    return results

from app.graph.neo4j_service import driver


def store_dependency_graph(repository_id, analysis):

    if driver is None:
        total_symbols = sum(
            len(file_result["symbols"])
            for file_result in analysis
        )
        return {
            "status": "graph_unavailable",
            "message": "Neo4j is not configured. Static dependency analysis was completed, but graph storage is unavailable.",
            "total_symbols": total_symbols
        }

    with driver.session() as session:

        session.run(
            """
            MATCH (r:Repository {id: $repo_id})-[:CONTAINS]->(f:File)
            OPTIONAL MATCH (f)-[:DEFINES]->(s:Symbol)
            DETACH DELETE s, f
            """,
            repo_id=repository_id,
        )

        session.run(
            """
            MERGE (r:Repository {id: $repo_id})
            """,
            repo_id=repository_id
        )

        all_symbols = []

        for file_result in analysis:

            if not file_result["symbols"]:
                continue

            for symbol in file_result["symbols"]:
                all_symbols.append(symbol)

                session.run(
                    """
                    MERGE (f:File {
                        id: $file_id
                    })
                    ON CREATE SET f.path = $file_path

                    MERGE (s:Symbol {
                        id: $symbol_id
                    })
                    SET s.name = $name,
                        s.type = $type,
                        s.start_line = $start_line,
                        s.end_line = $end_line

                    MERGE (r:Repository {id: $repo_id})
                    MERGE (r)-[:CONTAINS]->(f)
                    MERGE (f)-[:DEFINES]->(s)
                    """,
                    repo_id=repository_id,
                    file_id=f"file:{repository_id}:{symbol['file_path']}",
                    file_path=symbol["file_path"],
                    symbol_id=f"{repository_id}:{symbol['id']}",
                    name=symbol["name"],
                    type=symbol["type"],
                    start_line=symbol["start_line"],
                    end_line=symbol["end_line"]
                )

        symbol_lookup = {}

        for symbol in all_symbols:
            symbol_lookup.setdefault(
                symbol["name"], []
            ).append(symbol)

        for file_result in analysis:

            for call in file_result["calls"]:

                candidates = symbol_lookup.get(
                    call["target_name"], []
                )

                imported_modules = {
                    item["module"]
                    for item in file_result["imports"]
                }

                for candidate in candidates:

                    same_file = (
                        candidate["file_path"] == call["file_path"]
                    )

                    candidate_module = candidate["file_path"].replace("/", ".").removesuffix(".py")
                    imported_candidate = any(
                        candidate_module == module
                        or candidate_module.endswith(f".{module}")
                        or module.endswith(f".{candidate_module.rsplit('.', 1)[-1]}")
                        for module in imported_modules
                    )

                    if not same_file and not imported_candidate:
                        continue

                    session.run(
                        """
                        MATCH (source:Symbol {
                            id: $source_id
                        })
                        MATCH (target:Symbol {
                            id: $target_id
                        })
                        MERGE (source)-[:CALLS]->(target)
                        """,
                        source_id=(
                            f"{repository_id}:{call['source_id']}"
                        ),
                        target_id=(
                            f"{repository_id}:{candidate['id']}"
                        )
                    )

    return {
        "message": "Dependency graph stored successfully",
        "total_symbols": len(all_symbols)
    }
