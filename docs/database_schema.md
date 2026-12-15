# Database schema (Stage 2)

SQLite file managed entirely through `database.db_manager.DatabaseManager`.
Nothing else should run raw SQL against it.

## `nodes`
One row per file *or* directory, forming a tree via `parent_id`. The
single root directory (`parent_id IS NULL`, `name = ''`) is created
automatically the first time the database is opened.

| Column | Notes |
|---|---|
| `id` | primary key |
| `parent_id` | FK to `nodes.id`, `ON DELETE RESTRICT` - a directory can't be deleted while it still has children |
| `name` | unique among *active* siblings only (see index below) |
| `type` | `'file'` or `'directory'` |
| `storage_path` | for files, always `str(id)` - the physical filename is never derived from the user-chosen name, which rules out path traversal at this layer. Always `NULL` for directories |
| `current_sha256`, `size_bytes` | content metadata, set by `update_content_metadata()` |
| `created_at`, `modified_at` | content timestamps |
| `last_opened_at` | set only by `record_file_opened()` - drives Recent Files, and is never touched by edits |
| `is_trashed`, `trashed_at` | soft-delete state |

`idx_unique_active_siblings` is a **partial** unique index on
`(parent_id, name) WHERE is_trashed = 0`, not a table-level constraint -
so a trashed item's name can be reused immediately by something new,
while two active files/dirs still can't collide.

## `versions`
One row per saved snapshot. `node_id` is `ON DELETE CASCADE`, so
permanently deleting a file (e.g. emptying its trash entry) removes its
version history too - there is no path to an orphaned version row.
`version_number` is assigned sequentially per node (1, 2, 3, ...) and
`(node_id, version_number)` is unique. `version_type` is `'manual'`
(user chose Save Version, with a commit message) or `'safety'` (an
automatic snapshot taken before a destructive operation - restoring an
older version, or deleting a file whose content isn't already captured
by its latest saved version). Renaming, moving, normal edits, and
permanent deletion never create a version of either type - see
`core/version_control.py` for the full policy.

A version's row is only ever inserted after its snapshot bytes are
already written to `storage/snapshots/<node_id>/<version_number>`
(`core.version_control._create_version_from_bytes`); if the database
insert then fails, the just-written snapshot file is deleted so the two
can never drift into "bytes with no row" or "row with no bytes".
Reading a snapshot's content re-verifies its stored SHA-256 every time,
so corruption or tampering after creation raises `SnapshotCorruptedError`
rather than silently returning bad bytes.

## Why `last_opened_at` and `modified_at` are kept separate
Opening a file (`record_file_opened`) and editing one
(`update_content_metadata`) are different, intentionally non-overlapping
code paths. Recent Files is sorted by `last_opened_at` only, so editing
a file you haven't opened recently will never bump it to the top of
Recent Files, and simply viewing a file won't change its `modified_at`.
