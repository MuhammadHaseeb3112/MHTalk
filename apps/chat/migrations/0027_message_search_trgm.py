"""
Trigram index for chat search on PostgreSQL.

Django's ``icontains`` becomes ``UPPER(content) LIKE UPPER('%word%')``; a
normal B-tree index cannot help with a leading %, a pg_trgm GIN index on
UPPER(content) can. Built CONCURRENTLY so a big messages table stays
writable while it is created. Skipped on other databases (SQLite tests).
"""

from django.db import migrations

CREATE = [
    "CREATE EXTENSION IF NOT EXISTS pg_trgm",
    'CREATE INDEX CONCURRENTLY IF NOT EXISTS msg_content_trgm_idx ON messages USING gin (UPPER("content") gin_trgm_ops)',
]
DROP = ["DROP INDEX CONCURRENTLY IF EXISTS msg_content_trgm_idx"]


def run(statements):
    def apply(apps, schema_editor):
        if schema_editor.connection.vendor != "postgresql":
            return
        with schema_editor.connection.cursor() as cursor:
            for sql in statements:
                cursor.execute(sql)

    return apply


class Migration(migrations.Migration):
    # CREATE INDEX CONCURRENTLY cannot run inside a transaction.
    atomic = False

    dependencies = [("chat", "0026_perf_indexes")]

    operations = [migrations.RunPython(run(CREATE), run(DROP))]
