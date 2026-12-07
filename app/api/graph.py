from fastapi import APIRouter, HTTPException

from app.graph.neo4j_service import driver
from app.dashboard.dependency_graph_service import get_dependency_graph

router = APIRouter(
    prefix="/repositories",
    tags=["Graph Intelligence"]
)


@router.get("/{repository_id}/dependencies")
def get_dependencies(repository_id: str):

    query = """
    MATCH (r:Repository {id: $repo_id})
          -[:CONTAINS]->(f:File)
          -[:DEFINES]->(source:Symbol)

    OPTIONAL MATCH (source)-[:CALLS]->(target:Symbol)

    RETURN
        source.name AS source,
        source.type AS source_type,
        f.path AS file,
        target.name AS target,
        target.type AS target_type

    ORDER BY source.name
    """

    try:

        if driver is None:
            return {
                "repository_id": repository_id,
                "total": 0,
                "dependencies": [],
                "status": "graph_unavailable",
                "message": "Neo4j is not configured."
            }

        with driver.session() as session:

            records = session.run(
                query,
                repo_id=repository_id
            )

            dependencies = [
                record.data()
                for record in records
            ]

        return {
            "repository_id": repository_id,
            "total": len(dependencies),
            "dependencies": dependencies
        }

    except Exception as exc:
        raise HTTPException(
            status_code=500,
            detail=str(exc)
        )


@router.get("/api/repo/graph")
def get_full_repository_graph(repo_id: str):
    graph = get_dependency_graph(repo_id)
    return {
        **graph,
        "repo_id": repo_id,
        "number_of_files": sum(1 for node in graph["nodes"] if node["group"] == "File"),
        "number_of_dependencies": graph["total_edges"],
    }


@router.get("/api/graph/filter")
def filter_repository_graph(repo_id: str, query: str):
    graph = get_dependency_graph(repo_id)
    normalized = query.strip().lower()

    if not normalized:
        raise HTTPException(status_code=422, detail="Query cannot be empty")

    nodes = graph["nodes"]
    edges = graph["edges"]

    matches = [
        node for node in nodes
        if normalized in str(node.get("label", "")).lower()
        or normalized in str(node.get("title", "")).lower()
    ]

    if not matches:
        return {
            "repo_id": repo_id,
            "query": query,
            "nodes": [],
            "edges": [],
            "total_matches": 0,
            "status": "no_results",
        }

    keep_ids = {node["id"] for node in nodes if node["group"] == "Repository"}
    keep_ids.update(node["id"] for node in matches)

    for match in matches:
        for edge in edges:
            if edge["from"] == match["id"] or edge["to"] == match["id"]:
                keep_ids.update((edge["from"], edge["to"]))

    filtered_nodes = [{**node, "isTarget": node["id"] in {match["id"] for match in matches}} for node in nodes if node["id"] in keep_ids]
    filtered_edges = [edge for edge in edges if edge["from"] in keep_ids and edge["to"] in keep_ids]

    return {
        "repo_id": repo_id,
        "query": query,
        "nodes": filtered_nodes,
        "edges": filtered_edges,
        "total_matches": len(matches),
        "status": "ok",
    }
