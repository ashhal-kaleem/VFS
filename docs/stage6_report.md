# Stage 6 - GUI Screens: Implementation Report

Date: 2026-12-04. Everything below was checked on disk / by running it, not taken from earlier summaries.

## Screens

| Screen | File | State |
|---|---|---|
| My Files, Recent Files (6.1) | ui/file_explorer.py | Already complete; now has GUI tests |
| Version History (6.2) | ui/version_history.py | Built: picker, version table, Save/Restore, Compare-to-current, multi-select Compare |
| Compare (6.2) | ui/compare.py | Built: diff viewer + Back button, opened from Version History |
| Trash (6.3) | ui/trash.py | Built: list, Restore, Delete Forever (confirmed) |

All wired into ui/main_window.py (`_show_compare` / `_go_back_from_compare`).

## Verification

- Headless smoke script `_smoke_stage6.py` (dialogs auto-confirmed): select file -> version history -> compare two versions -> restore -> move to Trash -> restore from Trash -> permanently delete. **Passed.**
- New tests: `tests/test_gui_trash_versions_compare.py` (17), `tests/test_gui_file_explorer.py` (15).
- Full suite: **240 passed** (208 before + 32 new).
- Headless screenshots, dark + light, of My Files, Recent, Version History, Trash, Compare reviewed by eye.

## Bugs found by screenshots (tests had not caught them) and fixed

1. Row action buttons clipped: default row height too small -> row height 48, cell margins 6/4.
2. Action column too narrow ("estor", "Compare to curren") -> fixed column width (`fix_column_width`).
3. Stale ghost widgets after table refresh / breadcrumb rebuild / Compare header swap (Qt only `deleteLater()`s) -> hide + detach first (`clear_cell_widgets`, breadcrumb and header rebuild).
4. Same row-height / width / ghost defects existed in the Integrity screen (same pattern); fixed there too.

## Not verified / known gaps

- Only the offscreen Qt platform was used; no run on a real display (WSLg / Windows).
- Integrity screen was not re-screenshotted after the fix (needs a finished audit); its 14 existing tests still pass.
- Pre-existing styling quirks, not touched: QLabels show a darker background bar (sidebar "WORKSPACE", My Files "DETAILS" panel); the breadcrumb button is not visually flat.
- No git repository in the project.
- `_smoke_stage6.py` is left in the project root as a re-runnable check; delete it if not wanted.
