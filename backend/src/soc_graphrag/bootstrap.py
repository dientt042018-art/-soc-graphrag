from collections.abc import Iterator
from contextlib import contextmanager
from dataclasses import dataclass

from soc_graphrag.core.config import Settings
from soc_graphrag.infrastructure.neo4j import Neo4jDatabase
from soc_graphrag.infrastructure.sqlite import SQLiteDatabase


@dataclass(frozen=True)
class Infrastructure:
    sqlite: SQLiteDatabase
    neo4j: Neo4jDatabase


@contextmanager
def open_infrastructure(settings: Settings) -> Iterator[Infrastructure]:
    sqlite = SQLiteDatabase(settings.sqlite_database)
    neo4j = Neo4jDatabase(settings)
    try:
        yield Infrastructure(sqlite=sqlite, neo4j=neo4j)
    finally:
        neo4j.close()
