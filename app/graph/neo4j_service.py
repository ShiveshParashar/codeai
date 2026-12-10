import os
import time
from dotenv import load_dotenv

try:
    from neo4j import GraphDatabase
except ImportError:
    GraphDatabase = None

load_dotenv()

NEO4J_URI = os.getenv("NEO4J_URI")
NEO4J_USERNAME = os.getenv("NEO4J_USERNAME")
NEO4J_PASSWORD = os.getenv("NEO4J_PASSWORD")

driver = None

if GraphDatabase is not None and all([
    NEO4J_URI,
    NEO4J_USERNAME,
    NEO4J_PASSWORD
]):
    driver = GraphDatabase.driver(
        NEO4J_URI,
        auth=(NEO4J_USERNAME, NEO4J_PASSWORD)
    )


_connection_cache = {"checked_at": 0.0, "connected": False}


def verify_connection():
    if driver is None:
        return False

    now = time.monotonic()
    if now - _connection_cache["checked_at"] < 30:
        return bool(_connection_cache["connected"])

    try:
        driver.verify_connectivity()
        _connection_cache.update(checked_at=now, connected=True)
        return True
    except Exception:
        _connection_cache.update(checked_at=now, connected=False)
        return False


def create_constraints():
    if driver is None:
        return

    queries = [
        """
        CREATE CONSTRAINT repository_id IF NOT EXISTS
        FOR (r:Repository)
        REQUIRE r.id IS UNIQUE
        """,
        """
        CREATE CONSTRAINT folder_id IF NOT EXISTS
        FOR (d:Folder)
        REQUIRE d.id IS UNIQUE
        """,
        """
        CREATE CONSTRAINT file_id IF NOT EXISTS
        FOR (f:File)
        REQUIRE f.id IS UNIQUE
        """,
        """
        CREATE CONSTRAINT symbol_id IF NOT EXISTS
        FOR (s:Symbol)
        REQUIRE s.id IS UNIQUE
        """
    ]

    with driver.session() as session:
        for query in queries:
            session.run(query)


def is_configured():
    return driver is not None


def delete_repository_graph(repository_id):
    """Remove everything stored for one repository. Returns True on success."""
    if driver is None or not verify_connection():
        return False
    try:
        with driver.session() as session:
            session.run(
                """
                MATCH (n)
                WHERE n.repository_id = $repo_id OR n.id = $repo_id
                DETACH DELETE n
                """,
                repo_id=repository_id,
            )
        return True
    except Exception as exc:
        print("Neo4j cleanup failed:", exc)
        return False


def store_import_edges(repository_id, edges):
    """Write file-to-file IMPORTS relationships. ``edges`` use File node ids."""
    if driver is None or not edges:
        return 0
    rows = [
        {"source": e["from"], "target": e["to"], "lazy": bool(e.get("lazy"))}
        for e in edges
    ]
    with driver.session() as session:
        session.run(
            """
            UNWIND $rows AS row
            MATCH (a:File {id: row.source})
            MATCH (b:File {id: row.target})
            MERGE (a)-[r:IMPORTS]->(b)
            SET r.lazy = row.lazy
            """,
            rows=rows,
        )
    return len(rows)


def graph_counts(repository_id):
    """Node/relationship counts stored for a repository, or None if unavailable."""
    if driver is None or not verify_connection():
        return None
    try:
        with driver.session() as session:
            record = session.run(
                """
                MATCH (r:Repository {id: $repo_id})
                OPTIONAL MATCH (r)-[:CONTAINS*1..]->(f:File)
                WITH r, count(DISTINCT f) AS files
                OPTIONAL MATCH (s:Symbol {repository_id: $repo_id})
                WITH r, files, count(DISTINCT s) AS symbols
                OPTIONAL MATCH (:File {repository_id: $repo_id})-[i:IMPORTS]->()
                RETURN files, symbols, count(i) AS imports
                """,
                repo_id=repository_id,
            ).single()
        if record is None:
            return None
        return {
            "files": record["files"],
            "symbols": record["symbols"],
            "imports": record["imports"],
        }
    except Exception:
        return None


def query_file_relations(repository_id, path, direction="imported_by", depth=3, limit=40):
    """Transitive file import relations straight from Neo4j.

    direction "imports": what the file depends on; "imported_by": what depends on it.
    Returns a list of {"path", "distance"} or None when Neo4j cannot answer.
    """
    if driver is None or not verify_connection():
        return None
    depth = max(1, min(int(depth or 3), 6))
    pattern = (
        "(start)-[:IMPORTS*1..%d]->(other)" if direction == "imports"
        else "(start)<-[:IMPORTS*1..%d]-(other)"
    ) % depth
    try:
        with driver.session() as session:
            rows = session.run(
                f"""
                MATCH (start:File {{repository_id: $repo_id}})
                WHERE start.path = $path
                MATCH p = {pattern}
                WHERE other.repository_id = $repo_id AND other <> start
                RETURN other.path AS path, min(length(p)) AS distance
                ORDER BY distance, path
                LIMIT $limit
                """,
                repo_id=repository_id,
                path=path,
                limit=int(limit),
            )
            return [{"path": r["path"], "distance": r["distance"]} for r in rows]
    except Exception as exc:
        print("Neo4j relation query failed:", exc)
        return None


def close_connection():
    if driver is not None:
        driver.close()