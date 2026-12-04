from neo4j import Query
from neo4j.exceptions import DriverError, Neo4jError
from soc_graphrag.core.config import Settings
from soc_graphrag.infrastructure.neo4j import open_driver


def main() -> int:
    settings = Settings()
    if not settings.neo4j_password.get_secret_value():
        print("Set SOC_NEO4J_PASSWORD before checking Neo4j.")
        return 1

    try:
        with open_driver(settings) as driver:
            driver.verify_connectivity()
            with driver.session(database="neo4j") as session:
                components = session.run(
                    Query(
                        "CALL dbms.components() YIELD versions, edition RETURN versions, edition",
                        timeout=2.0,
                    )
                ).single(strict=True)
                result = session.run(Query("RETURN 1 AS ok", timeout=2.0)).single(strict=True)
        version = components["versions"][0]
        edition = components["edition"]
        print(f"Neo4j {version} {edition}, RETURN 1 AS ok => {result['ok']}")
        return int(not version.startswith("5.26.") or edition != "community" or result["ok"] != 1)
    except (DriverError, Neo4jError, OSError):
        print("Neo4j driver verification failed. Check the service and local credentials.")
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
