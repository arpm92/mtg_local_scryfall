"""Compute how saved decks reserve copies from the owned collection."""

import re
import unicodedata
from collections import defaultdict
from collections.abc import Mapping


SECTIONS = ("main", "sideboard", "commanders")


def _card_key(value):
    """Normalize ManaBox and decklist names for case- and spacing-safe lookup."""
    normalized = unicodedata.normalize("NFKC", str(value or ""))
    return re.sub(r"\s+", " ", normalized).strip().casefold()


def _positive_count(value):
    if isinstance(value, bool):
        return 0
    try:
        count = int(value)
    except (TypeError, ValueError, OverflowError):
        return 0
    return max(count, 0)


def summarize_allocations(cards, decks):
    """Return owned and reserved counts indexed by normalized card name.

    Deck section counts are added together per card and per deck. Malformed
    sections and non-positive counts are ignored so one bad record cannot
    crash collection browsing. A reservation shortage is reported explicitly
    and never represented as negative availability.
    """
    owned = defaultdict(int)
    for card in cards or ():
        if not isinstance(card, Mapping):
            continue
        key = _card_key(card.get("name"))
        if key:
            owned[key] += _positive_count(card.get("quantity", 0))

    reservations = defaultdict(lambda: defaultdict(int))
    built_by_deck = {}
    built_locations = defaultdict(lambda: defaultdict(int))
    for deck in decks or ():
        if not isinstance(deck, Mapping):
            continue
        deck_name = str(deck.get("name") or "Unnamed deck")
        deck_format = str(deck.get("format") or "")
        built_with_cards = bool(deck.get("built_with_cards"))
        proxies = deck.get("proxy_cards") or {}
        if not isinstance(proxies, Mapping):
            proxies = {}
        for section in SECTIONS:
            entries = deck.get(section) or {}
            if not isinstance(entries, Mapping):
                continue
            for name, raw_count in entries.items():
                key = _card_key(name)
                count = _positive_count(raw_count)
                if key and count and not proxies.get(name):
                    if built_with_cards:
                        deck_key = (deck_name, deck_format)
                        built_locations[key][deck_key] += count
                    if deck.get("ownership_mode") != "proposal":
                        reservations[key][deck_name] += count
                        built_by_deck[(key, deck_name)] = built_with_cards

    result = {}
    for key in set(owned) | set(reservations):
        total_owned = owned.get(key, 0)
        by_deck = reservations.get(key, {})
        total_reserved = sum(by_deck.values())
        result[key] = {
            "totalOwned": total_owned,
            "reserved": total_reserved,
            "available": max(0, total_owned - total_reserved),
            "shortage": max(0, total_reserved - total_owned),
            "builtDeckLocations": [
                {"name": name, "format": deck_format,
                 "quantity": quantity, "builtWithCards": True}
                for (name, deck_format), quantity in built_locations.get(key, {}).items()
            ],
            "reservedByDeck": [
                {"name": name, "quantity": by_deck.get(name, 0),
                 "builtWithCards": built_by_deck.get((key, name), False)}
                for name in by_deck
            ],
        }
    return result


def annotate_card_availability(cards, decks):
    """Return copied card objects annotated with name-level allocation data.

    Repeated printings of the same Oracle card share one availability summary,
    because saved decklists identify cards by name and do not select a physical
    printing. The input objects are never mutated.
    """
    summaries = summarize_allocations(cards, decks)
    result = []
    for card in cards or ():
        if not isinstance(card, Mapping):
            continue
        copied = dict(card)
        key = _card_key(card.get("name"))
        copied["availability"] = summaries.get(key, {
            "totalOwned": 0,
            "reserved": 0,
            "available": 0,
            "shortage": 0,
            "builtDeckLocations": [],
            "reservedByDeck": [],
        })
        result.append(copied)
    return result
