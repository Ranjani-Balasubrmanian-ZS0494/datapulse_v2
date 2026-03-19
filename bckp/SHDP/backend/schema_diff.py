"""
schema_diff.py
--------------
Compares the column lists of the `sales` table between the source and target
Azure SQL databases using INFORMATION_SCHEMA.COLUMNS.
"""

from __future__ import annotations

from sqlalchemy import create_engine, text

from config import settings


def get_schema_diff() -> dict:
    """
    Query both databases and return a structured column diff for the sales
    table.

    Returns
    -------
    {
        "source_columns": [...],          # ordered list from source
        "target_columns": [...],          # ordered list from target
        "missing_in_source": [...],       # columns target has but source lacks
        "new_in_source": [...]            # columns source has that target lacks
    }
    """
    column_query = text(
        """
        SELECT COLUMN_NAME
        FROM   INFORMATION_SCHEMA.COLUMNS
        WHERE  TABLE_NAME = 'sales'
        ORDER  BY ORDINAL_POSITION
        """
    )

    source_engine = create_engine(settings.SOURCE_DB_CONN)
    target_engine = create_engine(settings.TARGET_DB_CONN)

    with source_engine.connect() as conn:
        source_columns: list[str] = [row[0] for row in conn.execute(column_query)]

    with target_engine.connect() as conn:
        target_columns: list[str] = [row[0] for row in conn.execute(column_query)]

    source_set = set(source_columns)
    target_set = set(target_columns)

    return {
        "source_columns": source_columns,
        "target_columns": target_columns,
        "missing_in_source": sorted(target_set - source_set),
        "new_in_source": sorted(source_set - target_set),
    }
