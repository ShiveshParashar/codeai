from fastapi import APIRouter, HTTPException

from app.graph.neo4j_service import driver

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
