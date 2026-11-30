
import os
from dotenv import load_dotenv
from neo4j import GraphDatabase

load_dotenv()

URI = os.getenv("NEO4J_URI")
USERNAME = os.getenv("NEO4J_USERNAME")
PASSWORD = os.getenv("NEO4J_PASSWORD")

if not all([URI, USERNAME, PASSWORD]):
    raise ValueError("Neo4j credentials missing from .env")

driver = GraphDatabase.driver(
    URI,
    auth=(USERNAME, PASSWORD)
)

try:
    driver.verify_connectivity()
    print("Neo4j connected successfully!")

    with driver.session() as session:
        result = session.run("RETURN 'CodeMind AI' AS project")
        print(result.single()["project"])

except Exception as e:
    print("Connection failed:", e)

finally:
    driver.close()
