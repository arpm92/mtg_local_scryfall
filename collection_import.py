#!/usr/bin/env python3
"""Prepare and persist ManaBox/Mythic Tools CSV imports without editing source exports."""

import csv
import hashlib
import json
import os
import tempfile
import threading
import time
import urllib.error
import urllib.parse
import urllib.request
from collections import OrderedDict, defaultdict
from pathlib import Path

from enrich_mtg_collection import (
    ADDED_COLUMNS,
    ENGLISH_NAME_KEYS,
    NAME_KEYS,
    ORACLE_ID_KEYS,
    QUANTITY_KEYS,
    SCRYFALL_ID_KEYS,
    build_index,
    card_aliases,
    get_column,
    lookup,
    make_enrichment,
    normalize_name,
    read_csv,
)


_STORE_LOCK = threading.RLock()
_STORE_VERSION = 1
_SCRYFALL_HEADERS = {
    "User-Agent": "PersonalMTGCollection/1.0 (Scryfall printing lookup)",
    "Accept": "application/json",
}


def _fetch_scryfall_printing(print_id):
    """Fetch one unresolved printing by UUID or set code and collector number."""
    print_id = str(print_id).strip()
    if print_id.startswith("set:"):
        _, set_code, collector_number = print_id.split(":", 2)
        url = "https://api.scryfall.com/cards/{}/{}".format(
            urllib.parse.quote(set_code, safe=""),
            urllib.parse.quote(collector_number, safe=""),
        )
    else:
        url = "https://api.scryfall.com/cards/{}".format(urllib.parse.quote(print_id, safe=""))
    request = urllib.request.Request(url, headers=_SCRYFALL_HEADERS)
    try:
        with urllib.request.urlopen(request, timeout=12) as response:
            return json.loads(response.read().decode("utf-8"))
    finally:
        # Scryfall asks clients to keep requests below ten per second.
        time.sleep(0.11)


def _printing_matches_row(card, print_id, name, row):
    if not isinstance(card, dict):
        return False
    set_lookup = print_id.startswith("set:")
    if set_lookup:
        _, expected_set, expected_collector = print_id.split(":", 2)
        if (str(card.get("set") or "").casefold() != expected_set.casefold()
                or str(card.get("collector_number") or "").casefold() != expected_collector.casefold()):
            return False
    elif str(card.get("id") or "").casefold() != print_id.casefold():
        return False
    wanted_name = normalize_name(name)
    if wanted_name and wanted_name not in card_aliases(card):
        return False
    set_code = _row_value(row, "Set code", "Set Code", "Edition Code", "Set").casefold()
    collector = _row_value(row, "Collector number", "Collector Number", "Collector #").casefold()
    if set_code and str(card.get("set") or "").casefold() != set_code:
        return False
    if collector and str(card.get("collector_number") or "").casefold() != collector:
        return False
    return True


def _row_value(row, *names):
    values = {str(key).strip().casefold(): value for key, value in row.items()}
    for name in names:
        value = values.get(name.casefold())
        if value is not None and str(value).strip():
            return str(value).strip()
    return ""


def _inventory_key(row):
    name = _row_value(row, "Oracle Name", "Name", "Card Name")
    if name:
        return "name:" + " ".join(name.casefold().split())
    oracle_id = _row_value(row, "Scryfall Oracle ID", "Oracle ID")
    return "oracle:" + oracle_id.casefold() if oracle_id else ""


def _printing_key(row):
    finish = _row_value(row, "Foil", "Finish").casefold()
    language = _row_value(row, "Language").casefold()
    scryfall_id = _row_value(row, "Scryfall ID", "Scryfall Card ID")
    if scryfall_id:
        return "id:{}|{}|{}".format(scryfall_id.casefold(), finish, language)
    set_code = _row_value(row, "Set code", "Set Code", "Edition Code", "Set")
    collector = _row_value(row, "Collector number", "Collector Number", "Collector #")
    if set_code and collector:
        return "set:{}:{}|{}|{}".format(
            set_code.casefold(), collector.casefold(), finish, language
        )
    return "card"


def _quantity(row):
    try:
        return max(0, int(_row_value(row, "Quantity", "Qty") or "1"))
    except ValueError:
        return 0


def _bulk_snapshot_delta(uploaded_rows, existing_rows):
    """Return only copies above the quantities already in the collection.

    Bulk ManaBox files are treated as snapshots: for each card identity, the
    uploaded quantity is the current total, not an amount to add again.
    Printing keys are used to preserve the incoming printing when computing
    increases; card names reconcile older rows that lack Scryfall identifiers.
    """
    current_by_card = defaultdict(int)
    current_by_printing = defaultdict(int)
    for row in existing_rows:
        identity = _inventory_key(row)
        if not identity:
            continue
        quantity = _quantity(row)
        current_by_card[identity] += quantity
        current_by_printing[(identity, _printing_key(row))] += quantity

    incoming_by_card = OrderedDict()
    for row in uploaded_rows:
        identity = _inventory_key(row)
        if not identity:
            continue
        printing = _printing_key(row)
        incoming_by_card.setdefault(identity, OrderedDict()).setdefault(printing, []).append(row)

    deltas = []
    added_copies = 0
    uploaded_copies = sum(_quantity(row) for row in uploaded_rows)
    for identity, printings in incoming_by_card.items():
        incoming_total = sum(
            _quantity(row) for rows in printings.values() for row in rows
        )
        remaining = max(0, incoming_total - current_by_card[identity])
        if not remaining:
            continue
        for printing, rows in printings.items():
            incoming_printing_total = sum(_quantity(row) for row in rows)
            excess = max(
                0, incoming_printing_total - current_by_printing[(identity, printing)]
            )
            take = min(remaining, excess)
            if take:
                delta_row = dict(rows[0])
                delta_row["Quantity"] = str(take)
                deltas.append(delta_row)
                added_copies += take
                remaining -= take
            if not remaining:
                break
    return deltas, added_copies, max(0, uploaded_copies - added_copies)


def _copies_not_imported_yet(uploaded_rows, previously_imported_rows):
    """Return quantities from this file that an earlier bulk import skipped."""
    imported = defaultdict(int)
    for row in previously_imported_rows:
        imported[(_inventory_key(row), _printing_key(row))] += _quantity(row)

    remaining_rows = []
    for row in uploaded_rows:
        key = (_inventory_key(row), _printing_key(row))
        already_added = min(_quantity(row), imported[key])
        imported[key] -= already_added
        remaining = _quantity(row) - already_added
        if remaining:
            delta = dict(row)
            delta["Quantity"] = str(remaining)
            remaining_rows.append(delta)
    return remaining_rows


def prepare_upload(csv_bytes, bulk_path, mode="bulk", deck_name=None, indexes=None,
                   printing_lookup=None):
    """Parse and enrich a collection CSV upload using the local Oracle bulk file.

    Returns original rows with Oracle fields added, an unmatched-row report,
    summary totals, a content hash, and (for a fully matched deck scan) a
    draft ``format: scanned`` deck. This function never writes the source.
    """
    if mode not in ("bulk", "new_set", "deck"):
        raise ValueError("Choose a bulk update, new-set addition, or deck scan.")
    if not isinstance(csv_bytes, (bytes, bytearray)) or not csv_bytes:
        raise ValueError("The uploaded collection CSV is empty.")
    deck_name = str(deck_name or "").strip()
    if mode == "deck" and (not deck_name or len(deck_name) > 100):
        raise ValueError("A deck scan needs a name between 1 and 100 characters.")

    with tempfile.NamedTemporaryFile(suffix=".csv", delete=False) as uploaded:
        temp_path = Path(uploaded.name)
        uploaded.write(bytes(csv_bytes))
    try:
        fields, source_rows, delimiter, encoding = read_csv(temp_path)
    except (OSError, csv.Error, UnicodeError, ValueError) as error:
        raise ValueError("Could not read the uploaded collection CSV: {}".format(error)) from error
    finally:
        temp_path.unlink(missing_ok=True)

    if not source_rows:
        raise ValueError("The uploaded collection CSV contains no card rows.")
    name_column = get_column(fields, NAME_KEYS)
    if not name_column:
        raise ValueError("The uploaded collection CSV needs a card name column.")
    english_name_column = get_column(fields, ENGLISH_NAME_KEYS)
    oracle_column = get_column(fields, ORACLE_ID_KEYS)
    print_column = get_column(fields, SCRYFALL_ID_KEYS)
    quantity_column = get_column(fields, QUANTITY_KEYS)
    if indexes is None:
        if not bulk_path or not Path(bulk_path).is_file():
            raise ValueError("The local Scryfall Oracle Cards cache is not available.")
        indexes = build_index(Path(bulk_path))

    output_fields = list(fields)
    if "Name" not in output_fields:
        output_fields.append("Name")
    if "Quantity" not in output_fields:
        output_fields.append("Quantity")
    output_fields.extend(field for field in ADDED_COLUMNS if field not in output_fields)

    enriched_rows = []
    unmatched = []
    deck_counts = OrderedDict()
    total_copies = 0
    printing_lookup = printing_lookup or _fetch_scryfall_printing
    printing_cache = {}
    for row_number, source_row in enumerate(source_rows, start=2):
        row = dict(source_row)
        card_name = str(source_row.get(name_column) or "").strip()
        if not card_name:
            raise ValueError("CSV row {} is missing a card name.".format(row_number))
        raw_quantity = source_row.get(quantity_column) if quantity_column else "1"
        raw_quantity = str(raw_quantity or "").strip() or "1"
        try:
            quantity = int(raw_quantity)
        except (TypeError, ValueError) as error:
            raise ValueError("CSV row {} quantity must be a positive whole number.".format(row_number)) from error
        if quantity <= 0:
            raise ValueError("CSV row {} quantity must be a positive whole number.".format(row_number))
        row["Name"] = card_name
        row["Quantity"] = str(quantity)
        total_copies += quantity

        # Mythic Tools may export a localized Card Name. Its English Name
        # column is a safe fallback when a printing ID is absent or invalid.
        match_name_column = (
            english_name_column
            if english_name_column and str(row.get(english_name_column) or "").strip()
            else name_column
        )
        card, method, note = lookup(row, match_name_column, oracle_column, print_column, indexes)
        print_id = str(source_row.get(print_column) or "").strip() if print_column else ""
        lookup_id = print_id
        if not lookup_id:
            set_code = _row_value(source_row, "Set code", "Set Code", "Edition Code", "Set")
            collector = _row_value(source_row, "Collector number", "Collector Number", "Collector #")
            if set_code and collector:
                lookup_id = "set:{}:{}".format(set_code, collector)
        if not card and lookup_id:
            try:
                if lookup_id not in printing_cache:
                    printing_cache[lookup_id] = printing_lookup(lookup_id)
                printing = printing_cache[lookup_id]
            except (OSError, ValueError, urllib.error.URLError, TimeoutError):
                printing = None
            expected_name = str(source_row.get(match_name_column) or "").strip()
            if _printing_matches_row(printing, lookup_id, expected_name, source_row):
                card = printing
                method = "exact Scryfall printing ID" if print_id else "exact set and collector number"
                note = "Resolved through the Scryfall Cards API because this printing is absent or ambiguous in Oracle Cards bulk data."
        if card:
            enrichment = make_enrichment(card, method, note)
            row.update({key: value for key, value in enrichment.items() if key not in fields})
            oracle_name = str(card.get("name") or card_name).strip()
            count_key = oracle_name.casefold()
            old = deck_counts.get(count_key)
            deck_counts[count_key] = (old[0], old[1] + quantity) if old else (oracle_name, quantity)
        else:
            row.update({field: "" for field in ADDED_COLUMNS if field not in fields})
            if "Scryfall Match Status" not in fields:
                row["Scryfall Match Status"] = "unmatched"
            if "Scryfall Match Note" not in fields:
                row["Scryfall Match Note"] = note
            unmatched.append({
                "CSV Row": row_number,
                "Card Name": card_name,
                "Scryfall ID": str(source_row.get("Scryfall ID") or ""),
                "Reason": note,
            })
        enriched_rows.append(row)

    deck = None
    if mode == "deck" and not unmatched:
        deck = {
            "name": deck_name,
            "format": "scanned",
            "main": {name: quantity for name, quantity in deck_counts.values()},
        }
    return {
        "mode": mode,
        "deck_name": deck_name if mode == "deck" else "",
        "sha256": hashlib.sha256(bytes(csv_bytes)).hexdigest(),
        "fields": output_fields,
        "delimiter": delimiter,
        "encoding": encoding,
        "rows": enriched_rows,
        "unmatched": unmatched,
        "summary": {
            "rows": len(enriched_rows),
            "copies": total_copies,
            "matched_rows": len(enriched_rows) - len(unmatched),
            "unmatched_rows": len(unmatched),
        },
        "deck": deck,
        "can_create_deck": mode == "deck" and not unmatched,
    }


class CollectionImportStore:
    """Atomic JSON ledger for imports; repeated identical uploads are ignored."""

    def __init__(self, path):
        self.path = Path(path)

    def _load(self):
        if not self.path.exists():
            return {"version": _STORE_VERSION, "imports": []}
        try:
            content = json.loads(self.path.read_text(encoding="utf-8"))
        except (OSError, ValueError) as error:
            raise ValueError("The saved collection import ledger is invalid.") from error
        if (not isinstance(content, dict) or content.get("version") != _STORE_VERSION
                or not isinstance(content.get("imports"), list)):
            raise ValueError("The saved collection import ledger has an unsupported format.")
        return content

    @staticmethod
    def _key(prepared):
        if prepared.get("mode") not in ("bulk", "new_set", "deck") or not prepared.get("sha256"):
            raise ValueError("Import data is missing its mode or content hash.")
        material = "\0".join((
            prepared["mode"], str(prepared.get("deck_name") or "").casefold(), prepared["sha256"]
        ))
        return hashlib.sha256(material.encode("utf-8")).hexdigest()

    def add(self, prepared, existing_rows=None):
        """Save a prepared upload once; return ``added=False`` on re-upload."""
        if prepared.get("mode") == "deck" and not prepared.get("deck"):
            raise ValueError("A deck scan must fully match before it can be saved.")
        if not isinstance(prepared.get("rows"), list) or not prepared["rows"]:
            raise ValueError("Import data contains no collection rows.")
        import_key = self._key(prepared)
        with _STORE_LOCK:
            ledger = self._load()
            previous = next((item for item in ledger["imports"] if item.get("key") == import_key), None)
            if previous:
                return {
                    "added": False, "key": import_key,
                    "added_copies": previous.get("added_copies", 0),
                    "already_present_copies": previous.get("already_present_copies", 0),
                    "previously_added_copies": previous.get("previously_added_copies", 0),
                }
            if prepared.get("mode") == "deck":
                requested_name = str(prepared.get("deck_name") or "").casefold()
                if any(
                    str((item.get("deck") or {}).get("name") or "").casefold() == requested_name
                    for item in ledger["imports"]
                ):
                    raise ValueError("A scanned deck with this name already exists.")
            added_copies = sum(_quantity(row) for row in prepared["rows"])
            already_present_copies = 0
            previously_added_copies = 0
            rows_to_store = prepared["rows"]
            if prepared.get("mode") == "bulk":
                current_rows = list(existing_rows or [])
                current_rows.extend(
                    row for item in ledger["imports"] for row in item.get("rows", [])
                )
                rows_to_store, added_copies, already_present_copies = _bulk_snapshot_delta(
                    prepared["rows"], current_rows
                )
            elif prepared.get("mode") == "new_set":
                previous_bulk = next((
                    item for item in ledger["imports"]
                    if item.get("mode") == "bulk" and item.get("sha256") == prepared["sha256"]
                ), None)
                if previous_bulk:
                    previously_added_copies = previous_bulk.get("added_copies", 0)
                    rows_to_store = _copies_not_imported_yet(
                        prepared["rows"], previous_bulk.get("rows", [])
                    )
                    added_copies = sum(_quantity(row) for row in rows_to_store)
            record = {
                "key": import_key,
                "mode": prepared["mode"],
                "deck_name": prepared.get("deck_name") or "",
                "source_file": str(prepared.get("source_file") or "").strip().replace("\\", "/").rsplit("/", 1)[-1],
                "storage_location": str(prepared.get("storage_location") or "").strip(),
                "sha256": prepared["sha256"],
                "summary": prepared.get("summary") or {},
                "rows": rows_to_store,
                "container_snapshot_rows": (
                    prepared["rows"] if prepared.get("mode") == "bulk" and any(
                        _row_value(row, "Container Name") for row in prepared["rows"]
                    ) else []
                ),
                "added_copies": added_copies,
                "already_present_copies": already_present_copies,
                "previously_added_copies": previously_added_copies,
                "deck": prepared.get("deck"),
            }
            ledger["imports"].append(record)
            self._write(ledger)
        return {
            "added": True, "key": import_key,
            "added_copies": added_copies,
            "already_present_copies": already_present_copies,
            "previously_added_copies": previously_added_copies,
        }

    def _write(self, ledger):
        self.path.parent.mkdir(parents=True, exist_ok=True)
        fd, temp_name = tempfile.mkstemp(prefix=self.path.name + ".", suffix=".tmp", dir=str(self.path.parent))
        try:
            with os.fdopen(fd, "w", encoding="utf-8", newline="\n") as output:
                json.dump(ledger, output, ensure_ascii=False, separators=(",", ":"))
                output.write("\n")
                output.flush()
                os.fsync(output.fileno())
            os.replace(temp_name, self.path)
        finally:
            if os.path.exists(temp_name):
                os.remove(temp_name)

    def imported_rows(self):
        with _STORE_LOCK:
            return [row for entry in self._load()["imports"] for row in entry.get("rows", [])]

    def card_sources(self):
        """Return import provenance records for stores used without SQLite."""
        sources = []
        with _STORE_LOCK:
            entries = self._load()["imports"]
        snapshot_index = next((index for index in range(len(entries) - 1, -1, -1)
                               if entries[index].get("container_snapshot_rows")), None)
        snapshot_rows = entries[snapshot_index].get("container_snapshot_rows", []) if snapshot_index is not None else []
        snapshot_keys = {(_inventory_key(row), _printing_key(row)) for row in snapshot_rows}
        for entry_index, entry in enumerate(entries):
            mode = entry.get("mode") or "import"
            source_file = entry.get("source_file") or ""
            deck_name = entry.get("deck_name") or ""
            source_name = deck_name if mode == "deck" and deck_name else source_file or "Earlier import"
            for row in entry.get("rows", []):
                if (snapshot_index is not None and entry_index <= snapshot_index
                        and (_inventory_key(row), _printing_key(row)) in snapshot_keys):
                    continue
                name = str(row.get("Oracle Name") or row.get("Name") or "Unknown card").strip()
                oracle_id = str(row.get("Scryfall Oracle ID") or row.get("Oracle ID") or "").strip()
                sources.append({
                    "card_key": "oracle:" + oracle_id.casefold() if oracle_id else "name:" + name.casefold(),
                    "oracle_id": oracle_id, "name": name, "source_type": mode,
                    "source_name": source_name, "source_file": source_file,
                    "storage_location": _row_value(row, "Container Name") or entry.get("storage_location") or "",
                    "container_type": _row_value(row, "Container Type"),
                    "quantity": _quantity(row),
                    "set_code": row.get("Set code") or row.get("Set Code") or row.get("Edition Code") or row.get("Set") or "",
                    "collector_number": row.get("Collector number") or row.get("Collector Number") or "",
                    "finish": row.get("Foil") or row.get("Finish") or "",
                    "language": row.get("Language") or "",
                })
        if snapshot_index is not None:
            entry = entries[snapshot_index]
            source_file = entry.get("source_file") or ""
            for row in snapshot_rows:
                if str(row.get("Scryfall Match Status") or "").casefold() == "unmatched":
                    continue
                name = str(row.get("Oracle Name") or row.get("Name") or "Unknown card").strip()
                oracle_id = str(row.get("Scryfall Oracle ID") or row.get("Oracle ID") or "").strip()
                sources.append({
                    "card_key": "oracle:" + oracle_id.casefold() if oracle_id else "name:" + name.casefold(),
                    "oracle_id": oracle_id, "name": name, "source_type": "bulk",
                    "source_name": source_file or "Collection snapshot", "source_file": source_file,
                    "storage_location": _row_value(row, "Container Name"),
                    "container_type": _row_value(row, "Container Type"),
                    "quantity": _quantity(row),
                    "set_code": row.get("Set code") or row.get("Set Code") or row.get("Edition Code") or row.get("Set") or "",
                    "collector_number": row.get("Collector number") or row.get("Collector Number") or "",
                    "finish": row.get("Foil") or row.get("Finish") or "",
                    "language": row.get("Language") or "",
                })
        return sources

    def scanned_decks(self):
        with _STORE_LOCK:
            return [entry["deck"] for entry in self._load()["imports"]
                    if entry.get("mode") == "deck" and isinstance(entry.get("deck"), dict)]

    def set_scanned_deck_built(self, deck_name, built):
        wanted = str(deck_name or "").strip().casefold()
        with _STORE_LOCK:
            ledger = self._load()
            for entry in ledger["imports"]:
                deck = entry.get("deck")
                if isinstance(deck, dict) and str(deck.get("name") or "").strip().casefold() == wanted:
                    deck["built_with_cards"] = bool(built)
                    self._write(ledger)
                    return deck
        raise LookupError("Scanned deck not found.")

    def remove_scanned_deck(self, deck_name):
        """Remove a scan's reservation while keeping its cards in the collection."""
        wanted = str(deck_name or "").strip().casefold()
        with _STORE_LOCK:
            ledger = self._load()
            for entry in ledger["imports"]:
                deck = entry.get("deck")
                if isinstance(deck, dict) and str(deck.get("name") or "").casefold() == wanted:
                    entry["deck"] = None
                    self._write(ledger)
                    return {"name": deck.get("name"), "format": "scanned", "removed": True}
        raise LookupError("Scanned deck not found.")
