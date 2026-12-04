# ManaBox Import Modes Implementation Plan

> **For agentic workers:** Execute this plan task-by-task natively in this session.

**Goal:** Add explicit update, new-set, and deck-scan import choices with safe quantity handling.

**Architecture:** Keep `CollectionImportStore` as the persistence boundary. Bulk mode retains snapshot reconciliation, new-set mode adds copies while detecting exact-file repeats and promoting copies skipped by an earlier bulk import, and deck scans retain reservations. The browser UI sends the selected mode through the existing `/api/import` endpoint.

**Tech Stack:** Python standard library, `unittest`, existing HTML and JavaScript frontend.

**Spec:** `docs/superpowers/specs/2026-12-04-manabox-import-modes-design.md`

## Global Constraints

- Preserve source CSVs and current collection/deck scan functionality.
- Do not add external dependencies.
- Use exact-file deduplication for repeat imports.

## Review Focus

- Existing same-file bulk uploads remain idempotent.
- Switching an already-uploaded bulk file to new-set mode adds only the previously skipped copies.
- Different new-set files add their full quantities even for existing card names.
- Scanned deck reservations remain unaffected.
- Invalid mode values remain rejected.

---

### Task 1: Mode-specific import logic and UI

**Files:** `collection_import.py`, `collection_web.py`, `web/index.html`, `web/app.js`, `README.md`, `tests/test_collection_import.py`, `tests/test_collection_web.py`.

- [ ] Add failing store tests for additive new-set imports, exact-file repeat safety, and switching a previously bulk-imported file to new-set mode.
- [ ] Run those focused tests and verify they fail for the missing mode.
- [ ] Implement mode-specific ledger handling and update endpoint result messages.
- [ ] Add the explicit three-choice UI and concise behavior help; update README instructions.
- [ ] Run focused tests, the complete unittest suite, Python compile checks, JavaScript syntax check, and `git diff --check`.
- [ ] Commit and push, then redeploy and verify the live import dialog.
