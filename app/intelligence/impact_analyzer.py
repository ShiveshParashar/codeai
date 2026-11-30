import ast
from pathlib import Path

from app.graph.neo4j_service import driver
from app.services.repository_service import get_repository_path


def _ast_impact_fallback(repository_id: str, symbol_name: str):
    root = Path(get_repository_path(repository_id))
    affected = []

    for path in root.rglob("*.py"):
        if any(part in {".git", "venv", ".venv", "node_modules", "__pycache__"} for part in path.parts):
            continue

        try:
            source = path.read_text(encoding="utf-8", errors="ignore")
            tree = ast.parse(source)
        except (OSError, SyntaxError):
            continue

        relative_path = str(path.relative_to(root))

        for node in ast.walk(tree):
            if not isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)):
                continue

            calls_target = any(
                isinstance(call, ast.Call)
                and (
                    (isinstance(call.func, ast.Name) and call.func.id == symbol_name)
                    or (isinstance(call.func, ast.Attribute) and call.func.attr == symbol_name)
                )
                for call in ast.walk(node)
            )

            defines_target = node.name == symbol_name

            if calls_target:
                affected.append({
                    "dependent_symbol": node.name,
                    "dependent_file": relative_path,
                    "dependency_depth": 1,
                    "source_type": "ast",
                })
            elif defines_target:
                affected.append({
                    "dependent_symbol": node.name,
                    "dependent_file": relative_path,
                    "dependency_depth": 0,
                    "source_type": "ast",
                })

    unique = {}
    for item in affected:
        key = (item["dependent_file"], item["dependent_symbol"])
        unique[key] = item

    return {
        "target": symbol_name,
        "affected_components": list(unique.values()),
        "total_affected": len(unique),
        "status": "static_ast_fallback",
        "message": "Neo4j is unavailable; results were derived from Python AST call analysis.",
    }


def analyze_impact(repository_id: str, symbol_name: str):

    if driver is None:
        return _ast_impact_fallback(repository_id, symbol_name)

    query = """
    MATCH (target:Symbol {name: $symbol_name})

    MATCH (r:Repository {id: $repo_id})
          -[:CONTAINS]->(:File)
          -[:DEFINES]->(target)

    OPTIONAL MATCH path =
        (dependent:Symbol)-[:CALLS*1..5]->(target)

    WITH target, collect(path) AS paths

    UNWIND paths AS p

    WITH target, p
    WHERE p IS NOT NULL

    RETURN DISTINCT
        target.name AS target_symbol,
        nodes(p)[0].name AS dependent_symbol,
        length(p) AS dependency_depth

    ORDER BY dependency_depth
    """

    with driver.session() as session:

        records = session.run(
            query,
            repo_id=repository_id,
            symbol_name=symbol_name
        )

        results = [
            record.data()
            for record in records
        ]

    return {
        "target": symbol_name,
        "affected_components": results,
        "total_affected": len(results)
    }
