r"""Turn a `pg_dump --schema-only` output into db/sql/schema.sql.

schema.sql is generated, never hand-edited. This script does the two things the raw dump
needs before it can be used:

  * drop the legacy_* objects. Those are the tables renamed at the item/composition
    migration and kept only so that migration can be undone; a fresh database must not
    receive them. pg_dump emits each object as a `-- Name: ...` chunk, so a chunk that
    mentions legacy_ goes away entirely (indexes and constraints included).
  * drop pg_dump's \restrict / \unrestrict lines. They are psql meta-commands, not SQL, and
    they are what makes a dump fail to import in anything but psql (pgAdmin, DBeaver, a
    driver).

Usage (from the repository root):

    pg_dump -h 192.168.100.2 -U postgres -d production_db --schema-only \
            --no-owner --no-privileges -f /tmp/schema_dump.sql
    python db/sql/regenerate_schema.py /tmp/schema_dump.sql

then review `git diff db/sql/schema.sql` and commit it together with the migration that
caused the change.
"""
import sys

# chr(92) instead of a literal backslash, so the psql meta-commands can be matched by
# prefix without a raw-string escape.
BACKSLASH = chr(92)

HEADER = """-- schema.sql - the whole production schema, generated from the live database.
--
-- DO NOT EDIT BY HAND. Regenerate it with db/sql/regenerate_schema.py after a migration
-- changes the structure, and commit it with that migration.
--
-- It is the shape to build a fresh database from:
--
--   psql -d production_db -f db/sql/schema.sql
--   psql -d production_db -f db/sql/seed_master_data.sql     (the catalogue it needs)
--   psql -d production_db -f db/sql/grant_app_privileges.sql
--
-- Owner and privileges are deliberately absent, and the legacy_* tables are left out: they
-- only exist in production so the item/composition migration can be undone. README.md
-- section 4 explains each table; db/sql/README.md has the short version of the rebuild.

"""


def split_chunks(lines):
    """Split pg_dump output at its `-- Name:` headers; the preamble is the first chunk."""
    chunks, buffer = [], []
    for line in lines:
        if line.startswith('-- Name: '):
            chunks.append(''.join(buffer))
            buffer = []
        buffer.append(line)
    chunks.append(''.join(buffer))
    return [chunk for chunk in chunks if chunk]


def main(dump_path):
    """Filter the dump and rewrite db/sql/schema.sql from the repository root."""
    with open(dump_path, encoding='utf-8') as f:
        lines = f.readlines()

    chunks = split_chunks(lines)
    kept = [chunk for chunk in chunks if 'legacy_' not in chunk]
    dropped = len(chunks) - len(kept)

    body = []
    for line in ''.join(kept).splitlines(keepends=True):
        if line.startswith(BACKSLASH + 'restrict') or line.startswith(BACKSLASH + 'unrestrict'):
            continue
        body.append(line)

    leftovers = [line.rstrip() for line in body if line.startswith(BACKSLASH)]
    with open('db/sql/schema.sql', 'w', encoding='utf-8') as f:
        f.write(HEADER)
        f.writelines(body)

    print(f'schema.sql written from {dump_path}: dropped {dropped} legacy_* chunk(s); '
          f'tables: {sum(1 for line in body if line.startswith("CREATE TABLE"))}; '
          f'psql-only lines left: {leftovers or "none"}')


if __name__ == '__main__':
    if len(sys.argv) != 2:
        sys.exit(__doc__)
    main(sys.argv[1])
