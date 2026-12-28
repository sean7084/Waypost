"""Store KB chunk embeddings as a real pgvector column with an HNSW index.

The jsonb ``embedding`` column forced a per-row ``jsonb -> text -> vector`` cast
on every retrieval (~0.9s seq scan over a few thousand chunks). A stored
generated column materialises the vector once and lets PostgreSQL scan/index it
directly (~0.03s). ``hongwen_kbchunk_pad_vector`` pads/truncates any stored
list to the fixed 1536 dimensions (production rows are already 1536, but test
and legacy rows may be shorter or empty); the jsonb value itself is untouched.
SQLite keeps the Python cosine path and ignores this.
"""
from django.db import migrations

_PAD_FUNCTION = """
CREATE OR REPLACE FUNCTION hongwen_kbchunk_pad_vector(j jsonb) RETURNS vector
LANGUAGE plpgsql IMMUTABLE STRICT AS $$
DECLARE arr text;
BEGIN
  arr := array_to_string(ARRAY(SELECT jsonb_array_elements_text(j) LIMIT 1536), ',');
  IF arr = '' THEN
    arr := repeat('0,', 1535) || '0';
  ELSE
    arr := arr || repeat(',0', 1536 - jsonb_array_length(j));
  END IF;
  RETURN ('[' || arr || ']')::vector;
END $$;
"""

_FORWARD = [
    _PAD_FUNCTION,
    "ALTER TABLE hongwen_kbchunk ADD COLUMN IF NOT EXISTS embedding_vec vector(1536) "
    "GENERATED ALWAYS AS (hongwen_kbchunk_pad_vector(embedding)) STORED",
    "CREATE INDEX IF NOT EXISTS kbchunk_embedding_vec_hnsw "
    "ON hongwen_kbchunk USING hnsw (embedding_vec vector_cosine_ops)",
    "ANALYZE hongwen_kbchunk",
]
_BACKWARD = [
    "DROP INDEX IF EXISTS kbchunk_embedding_vec_hnsw",
    "ALTER TABLE hongwen_kbchunk DROP COLUMN IF EXISTS embedding_vec",
    "DROP FUNCTION IF EXISTS hongwen_kbchunk_pad_vector(jsonb)",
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
