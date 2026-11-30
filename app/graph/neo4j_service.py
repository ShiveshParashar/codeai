import os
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


def verify_connection():
    if driver is None:
        return False

    try:
        driver.verify_connectivity()
        return True
    except Exception:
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


def close_connection():
    if driver is not None:
        driver.close()
