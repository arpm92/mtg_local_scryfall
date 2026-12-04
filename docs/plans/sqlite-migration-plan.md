# SQLite Migration Plan

## Recommendation

Use SQLite as the collection app's source of truth. This is a single-server application with one web service, so SQLite provides relational constraints and reliable transactions without adding a database server or a Python dependency. Keep CSV import and export for ManaBox compatibility. Persist the database beside the existing application data on the server's mounted `outputs` volume, and include it in backups. Enable foreign keys; consider WAL mode only after confirming the container's storage supports it reliably.

## Goals and Data Safety

- Preserve the current collection, printing variants, quantities, decks, reservations, and import history.
- Keep bulk update, new-set addition, and deck-scan imports distinct and repeatable.
- Make each import atomic, traceable, and reversible without removing pre-existing copies.
- Keep Scryfall card/printing metadata refreshable independently from owned quantities.
- Continue accepting ManaBox CSV files and exporting enriched CSV files.

Before migration, create timestamped backups of the current enriched collection, import ledger, deck data, and database target. Produce a parity report of distinct cards, printings, copies, decks, and reserved copies. Abort migration if any total or identity mapping differs; retain the originals for rollback.

## Database Tables

- `cards`: Oracle identity and rules fields, keyed by Scryfall Oracle ID.
- `printings`: set, collector number, language, finish, Scryfall printing ID, image URIs, and rarity, keyed by printing ID.
- `collection_items`: owned quantity per printing and finish, with a foreign key to `printings`.
- `decks` and `deck_cards`: deck metadata and card quantities; store commander designation and format explicitly.
- `deck_reservations`: quantities assigned to decks, checked against owned quantities.
- `import_batches`: source filename/hash, import mode, timestamp, row/copy counts, and status.
- `import_lines`: original row data, resolved printing, quantity changes, already-counted quantity, and unmatched/ambiguous status for audit and undo.

Treat printing identity as the ownership key; use Oracle identity for card rules and cross-printing lookup. Preserve unresolved source rows instead of guessing. Use parameterized SQL and database constraints for quantities, uniqueness, and references.

## Import and Undo Semantics

Run parsing, matching, inventory changes, reservations, and ledger writes in one transaction. Reject a repeated file hash for the same import mode unless the user explicitly chooses a re-import action. An update import reconciles against the current bulk inventory according to the existing documented behavior; a new-set import adds its scanned quantities; a deck scan adds inventory and records the deck/reservations. Record exact deltas so undo can reverse only that batch. Mark a batch reversed rather than deleting its audit history, and refuse or report undo conflicts if later deck reservations depend on those copies.

Keep the current import behavior during the first migration. Before introducing quantity-decrease behavior for an update import, define whether the upload is a full authoritative snapshot and how it interacts with cards added by new-set and deck scans.

## Migration and Rollout

1. Inventory current files and APIs; map CSV fields and card/printing identities into the schema above.
2. On first startup, back up the source CSV, import ledger, and saved deck JSON; import the source rows, legacy import history, and decks in one-time migrations.
3. Keep the original CSV and JSON files for rollback. The SQLite database becomes the active collection and deck source after migration.
4. Use transactions for import, deck, and undo operations. Continue exporting deck JSON/Forge files and use a temporary CSV only where existing card-indexing code requires it.
5. Verify per-printing quantities and aggregate row/card/copy totals, SQLite integrity and foreign keys, idempotent imports, reversible batches, deck reservations, and persistence after container restart.
6. Deploy with the pre-migration backup and health check. Do not delete legacy files or accept CSV replacement as a database refresh until production parity is verified.

The application code, schema, one-time migration, import undo flow, and regression coverage are implemented and deployed. Portainer reported the MTG container healthy after redeploy. The live app returned 1,186 distinct cards, 2,164 copies, and 33 saved decks after migration; the prior collection counts were preserved. Keep the pre-migration backup and legacy CSV/JSON files until a separate database backup has been confirmed.

## Acceptance Checks and Decisions

Require exact parity for owned copies, printing identities, decks, and reservations; no partial inventory changes after a failed import; duplicate uploads must not double-count; and undo must affect only the selected batch. Decide before implementation whether an update CSV can reduce quantities, whether import hashes are blocked or can be explicitly overridden, and how deck scans release reservations when a deck is deleted.
