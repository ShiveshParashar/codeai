from app.services.repository_service import get_repository_path
from app.graph.neo4j_service import driver


def get_dependency_graph(repository_id: str):
    # Verify that the repository exists locally.
    get_repository_path(repository_id)

    nodes = []
    edges = []
    nodes.append({
    "id": repository_id,
    "label": "Repository",
    "group": "Repository",
    "title": f"Repository: {repository_id}"
})

    if driver is None:
        return build_static_dependency_graph(repository_id)

    with driver.session() as session:

        # 1. Fetch File nodes.
        file_records = session.run(
            """
            MATCH (r:Repository {id: $repo_id})-[:CONTAINS]->(f:File)
            RETURN DISTINCT f.id AS id, f.path AS path
            """,
            repo_id=repository_id
        )

        for record in file_records:
            nodes.append({
                "id": record["id"],
                "label": record["path"] or "Unknown file",
                "group": "File",
                "title": record["path"] or "Unknown file"
            })

        # 2. Fetch Symbol nodes.
        symbol_records = session.run(
            """
            MATCH (r:Repository {id: $repo_id})
                  -[:CONTAINS]->(:File)
                  -[:DEFINES]->(s:Symbol)
            RETURN DISTINCT
                s.id AS id,
                s.name AS name,
                s.type AS type,
                s.start_line AS start_line,
                s.end_line AS end_line
            """,
            repo_id=repository_id
        )

        for record in symbol_records:
            nodes.append({
                "id": record["id"],
                "label": record["name"] or "Unknown symbol",
                "group": "Symbol",
                "title": (
                    f"Type: {record['type']}\n"
                    f"Lines: {record['start_line']}-"
                    f"{record['end_line']}"
                )
            })

        # 3. Fetch Repository -> File relationships.
        contains_records = session.run(
            """
            MATCH (r:Repository {id: $repo_id})-[rel:CONTAINS]->(f:File)
            RETURN DISTINCT r.id AS source, f.id AS target
            """,
            repo_id=repository_id
        )

        for record in contains_records:
            edges.append({
                "from": record["source"],
                "to": record["target"],
                "label": "CONTAINS"
            })

        # 4. Fetch File -> Symbol relationships.
        defines_records = session.run(
            """
            MATCH (r:Repository {id: $repo_id})
                  -[:CONTAINS]->(f:File)
                  -[:DEFINES]->(s:Symbol)
            RETURN DISTINCT f.id AS source, s.id AS target
            """,
            repo_id=repository_id
        )

        for record in defines_records:
            edges.append({
                "from": record["source"],
                "to": record["target"],
                "label": "DEFINES"
            })

        # 5. Fetch Symbol -> Symbol CALLS relationships.
        calls_records = session.run(
            """
            MATCH (r:Repository {id: $repo_id})
                  -[:CONTAINS]->(:File)
                  -[:DEFINES]->(source:Symbol)

            MATCH (r)-[:CONTAINS]->(:File)
                  -[:DEFINES]->(target:Symbol)

            MATCH (source)-[:CALLS]->(target)

            RETURN DISTINCT
                source.id AS source,
                target.id AS target
            """,
            repo_id=repository_id
        )

        for record in calls_records:
            edges.append({
                "from": record["source"],
                "to": record["target"],
                "label": "CALLS"
            })

    if len(nodes) <= 1:
        return build_static_dependency_graph(repository_id)

    return {
        "repository_id": repository_id,
        "total_nodes": len(nodes),
        "total_edges": len(edges),
        "nodes": nodes,
        "edges": edges,
        "status": "neo4j",
        "message": "Dependency graph loaded from Neo4j."
    }


def build_static_dependency_graph(repository_id: str):
    from app.intelligence.dependency_engine import analyze_repository

    analysis = analyze_repository(repository_id)
    nodes_by_id = {
        repository_id: {
            "id": repository_id,
            "label": "Repository",
            "group": "Repository",
            "title": f"Repository: {repository_id}"
        }
    }
    edges_by_key = set()
    edges = []

    def add_edge(source, target, label):
        key = (source, target, label)
        if key not in edges_by_key:
            edges_by_key.add(key)
            edges.append({"from": source, "to": target, "label": label})

    all_symbols = []

    for file_result in analysis:
        relative_path = file_result["file_path"]
        file_id = f"file:{repository_id}:{relative_path}"

        if file_id not in nodes_by_id:
            nodes_by_id[file_id] = {
                "id": file_id,
                "label": relative_path,
                "group": "File",
                "title": relative_path
            }
            add_edge(repository_id, file_id, "CONTAINS")

        for symbol in file_result["symbols"]:
            all_symbols.append(symbol)
            symbol_id = f"{repository_id}:{symbol['id']}"

            if symbol_id not in nodes_by_id:
                nodes_by_id[symbol_id] = {
                    "id": symbol_id,
                    "label": symbol["name"],
                    "group": "Symbol",
                    "title": (
                        f"{symbol['name']}\n"
                        f"Type: {symbol['type']}\n"
                        f"File: {relative_path}\n"
                        f"Lines: {symbol['start_line']}-{symbol['end_line']}"
                    )
                }

            add_edge(file_id, symbol_id, "DEFINES")

    symbol_lookup = {}
    for symbol in all_symbols:
        symbol_lookup.setdefault(symbol["name"], []).append(symbol)

    for file_result in analysis:
        imported_modules = {item["module"] for item in file_result["imports"]}

        for call in file_result["calls"]:
            for candidate in symbol_lookup.get(call["target_name"], []):
                same_file = candidate["file_path"] == call["file_path"]
                candidate_module = candidate["file_path"].replace("/", ".").removesuffix(".py")
                imported_candidate = any(
                    candidate_module == module
                    or candidate_module.endswith(f".{module}")
                    or module.endswith(f".{candidate_module.rsplit('.', 1)[-1]}")
                    for module in imported_modules
                )

                if same_file or imported_candidate:
                    add_edge(
                        f"{repository_id}:{call['source_id']}",
                        f"{repository_id}:{candidate['id']}",
                        "CALLS"
                    )

    nodes = list(nodes_by_id.values())
    return {
        "repository_id": repository_id,
        "total_nodes": len(nodes),
        "total_edges": len(edges),
        "nodes": nodes,
        "edges": edges,
        "status": "static_ast",
        "message": "Dependency graph generated from Python AST analysis."
    }
