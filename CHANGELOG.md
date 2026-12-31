# Changelog

This project does not currently publish numbered releases. Changes are recorded under dated headings until release tags are introduced.

## 2026-12-31 — Deck lobby and physical build tracking

### Added

- Deck gallery and compact list views grouped by compatible format, with lead-card artwork and a separate deck details editor.
- Reversible **Built with cards** status for saved decks.
- Card detail locations for copies in decks marked as assembled with physical cards, including proposal decks. Proposal cards remain excluded from ownership reservations.
- Build-mode handoff that copies unchecked cards to the clipboard and opens MTGPrint so preferred printings can be selected there.

### Fixed

- Built-status changes refresh from the saved deck data so switching a deck back to a digital list remains visible after reload.
- Card gallery uses owned-card artwork before the saved deck catalog fallback.

### Verified

- The standard-library test suite passes with coverage for reversible built status and built proposal-deck locations.
- The live Portainer `mtg-live` stack was updated and its health endpoint verified.
