"""Store KB chunk embeddings as a real pgvector column with an HNSW index.

The jsonb ``embedding`` column forced a per-row ``jsonb -> text -> vector`` cast
on every retrieval (~0.9s seq scan over a few thousand chunks). A stored
generated column materialises the vector once and lets PostgreSQL scan/index it
directly (~0.03s). SQLite keeps the Python cosine path and ignores this.
"""
from django.db import migrations

_FORWARD = [
    "ALTER TABLE hongwen_kbchunk ADD COLUMN IF NOT EXISTS embedding_vec vector(1536) "
    "GENERATED ALWAYS AS ((embedding::text)::vector) STORED",
    "CREATE INDEX IF NOT EXISTS kbchunk_embedding_vec_hnsw "
    "ON hongwen_kbchunk USING hnsw (embedding_vec vector_cosine_ops)",
    "ANALYZE hongwen_kbchunk",
]
_BACKWARD = [
    "DROP INDEX IF EXISTS kbchunk_embedding_vec_hnsw",
    "ALTER TABLE hongwen_kbchunk DROP COLUMN IF EXISTS embedding_vec",
]


def forwards(apps, schema_editor):
    if schema_editor.connection.vendor != 'postgresql':
        return
    with schema_editor.connection.cursor() as cursor:
        for sql in _FORWARD:
            cursor.execute(sql)


def backwards(apps, schema_editor):
    if schema_editor.connection.vendor != 'postgresql':
        return
    with schema_editor.connection.cursor() as cursor:
        for sql in _BACKWARD:
            cursor.execute(sql)


class Migration(migrations.Migration):

    dependencies = [
        ('hongwen', '0012_hotline_escalation_text'),
    ]

    operations = [
        migrations.RunPython(forwards, backwards),
    ]
