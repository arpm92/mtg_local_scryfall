# ManaBox Import Modes Design

## Intent

Let users choose whether a ManaBox CSV updates the current collection snapshot or adds a newly scanned set. This prevents a new set from being mistaken for quantities already owned while keeping bulk re-exports from double-counting.

## Design

The import dialog will offer three explicit modes: **Bulk export — update collection**, **New set — add these copies**, and **Deck scan — add and reserve copies**. Bulk mode keeps the current snapshot reconciliation. New-set mode adds its quantities even when card names are already owned; re-uploading the identical file is idempotent. If that exact file was previously processed as a bulk update, a subsequent New set upload adds the copies that the update path skipped, without adding the already-imported copies again. Deck scans retain their current reservation behavior.

## Constraints and non-goals

Keep the original ManaBox CSV unchanged, use the existing import ledger and local Scryfall enrichment, add no dependencies, and preserve the current deck-scan workflow. Import modes apply only to collection quantity behavior; they do not alter card matching or printing identity.

## Approaches considered

- Treat every upload as an update: rejected because a new set may contain additional copies of names already owned.
- Treat every upload as additive: rejected because re-exporting the full ManaBox collection would duplicate quantities.
- Require an explicit mode and apply mode-specific quantity rules: selected because it matches the user's update-versus-new-set distinction and preserves safe bulk refreshes.

## Calls

The user specified that a bulk ManaBox export updates the collection and a new set is added as new copies. “New set” is additive, including cards with names already present. Only byte-identical repeat uploads are deduplicated.
