from neo4j import Driver, GraphDatabase, Query
from neo4j.exceptions import ConfigurationError, DriverError, Neo4jError

from soc_graphrag.core.config import Settings


def open_driver(settings: Settings) -> Driver:
    return GraphDatabase.driver(
        settings.neo4j_uri,
        auth=(settings.neo4j_username, settings.neo4j_password.get_secret_value()),
        connection_timeout=2.0,
        connection_acquisition_timeout=3.0,
    )


class Neo4jDatabase:
    def __init__(self, settings: Settings) -> None:
        self._driver: Driver | None = None
        if settings.neo4j_password.get_secret_value():
            try:
                self._driver = open_driver(settings)
            except ConfigurationError:
                # Keep the API live so readiness can report the dependency as unavailable.
                pass

    def is_available(self) -> bool:
        if self._driver is None:
            return False
        try:
            with self._driver.session(database="neo4j") as session:
                record = session.run(Query("RETURN 1 AS ok", timeout=2.0)).single(strict=True)
                return record["ok"] == 1
        except (DriverError, Neo4jError, OSError):
            return False

    def close(self) -> None:
        if self._driver is not None:
            self._driver.close()
