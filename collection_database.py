"""Transactional SQLite persistence for collection imports and saved decks."""

import json
import shutil
import sqlite3
from collections import defaultdict
from contextlib import contextmanager
from datetime import datetime, timezone
from pathlib import Path

from collection_import import (
    _bulk_snapshot_delta,
    _copies_not_imported_yet,
    _inventory_key,
    _printing_key,
    _quantity,
)


def _safe_source_file(value):
    value = str(value or "").strip().replace("\\", "/").rsplit("/", 1)[-1]
    if len(value) > 255:
        raise ValueError("Source filename must be 255 characters or fewer.")
    return value


def _source_record(row, source_type, source_name, source_file, storage_location,
                   quantity, created_at="", container_type=""):
    return {
        "card_key": row["card_key"], "oracle_id": row["oracle_id"] or "",
        "name": row["name"], "source_type": source_type,
        "source_name": source_name, "source_file": source_file or "",
        "storage_location": storage_location or "", "container_type": container_type or "",
        "quantity": int(quantity or 0),
        "set_code": row["set_code"] or "", "collector_number": row["collector_number"] or "",
        "finish": row["finish"] or "", "language": row["language"] or "",
        "created_at": created_at or "",
    }


class CollectionDatabase:
    """Store owned collection rows, import history, and decks in SQLite."""

    SCHEMA_VERSION = 3

    def __init__(self, path):
        self.path = Path(path)

    def _connect(self):
        self.path.parent.mkdir(parents=True, exist_ok=True)
        connection = sqlite3.connect(str(self.path), timeout=30)
        connection.row_factory = sqlite3.Row
        connection.execute("PRAGMA foreign_keys = ON")
        connection.execute("PRAGMA busy_timeout = 30000")
        return connection

    @contextmanager
    def _database(self):
        connection = self._connect()
        try:
            yield connection
            connection.commit()
        except Exception:
            connection.rollback()
            raise
        finally:
            connection.close()

    def needs_base_migration(self):
        """Whether the legacy collection CSV must still be imported into SQLite."""
        if not self.path.is_file():
            return True
        with self._database() as db:
            metadata_table = db.execute(
                "SELECT 1 FROM sqlite_master WHERE type='table' AND name='metadata'"
            ).fetchone()
            if not metadata_table:
                return True
            if self._meta(db, "base_rows_migrated") is not None:
                return False
            rows_table = db.execute(
                "SELECT 1 FROM sqlite_master WHERE type='table' AND name='collection_base_rows'"
            ).fetchone()
            if rows_table:
                row_count = db.execute("SELECT COUNT(*) FROM collection_base_rows").fetchone()[0]
                if row_count:
                    return False
            return True

    def initialize(self, base_rows=None, import_ledger_path=None, decks_root=None,
                   base_source_file=None, base_storage_location=""):
        """Create the schema and idempotently import legacy CSV/JSON state."""
        base_source_file = _safe_source_file(base_source_file)
        with self._database() as db:
            current_version = int(db.execute("PRAGMA user_version").fetchone()[0])
            if current_version > self.SCHEMA_VERSION:
                raise ValueError("The collection database was created by a newer application version.")
            db.executescript("""
                CREATE TABLE IF NOT EXISTS metadata (
                    key TEXT PRIMARY KEY,
                    value TEXT NOT NULL
                );
                CREATE TABLE IF NOT EXISTS cards (
                    card_key TEXT PRIMARY KEY,
                    oracle_id TEXT,
                    name TEXT NOT NULL
                );
                CREATE TABLE IF NOT EXISTS printings (
                    printing_key TEXT PRIMARY KEY,
                    card_key TEXT NOT NULL REFERENCES cards(card_key),
                    scryfall_id TEXT,
                    set_code TEXT,
                    collector_number TEXT,
                    finish TEXT NOT NULL DEFAULT '',
                    language TEXT NOT NULL DEFAULT '',
                    metadata_json TEXT NOT NULL DEFAULT '{}'
                );
                CREATE TABLE IF NOT EXISTS collection_base_rows (
                    row_id INTEGER PRIMARY KEY AUTOINCREMENT,
                    ordinal INTEGER NOT NULL,
                    card_key TEXT NOT NULL REFERENCES cards(card_key),
                    printing_key TEXT NOT NULL REFERENCES printings(printing_key),
                    quantity INTEGER NOT NULL CHECK(quantity > 0),
                    row_json TEXT NOT NULL
                );
                CREATE TABLE IF NOT EXISTS import_batches (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    batch_key TEXT NOT NULL UNIQUE,
                    mode TEXT NOT NULL,
                    deck_name TEXT NOT NULL DEFAULT '',
                    source_file TEXT NOT NULL DEFAULT '',
                    storage_location TEXT NOT NULL DEFAULT '',
                    sha256 TEXT NOT NULL,
                    summary_json TEXT NOT NULL,
                    added_copies INTEGER NOT NULL DEFAULT 0,
                    already_present_copies INTEGER NOT NULL DEFAULT 0,
                    previously_added_copies INTEGER NOT NULL DEFAULT 0,
                    deck_json TEXT,
                    deck_removed INTEGER NOT NULL DEFAULT 0 CHECK(deck_removed IN (0,1)),
                    reversed_at TEXT,
                    created_at TEXT NOT NULL
                );
                CREATE TABLE IF NOT EXISTS import_lines (
                    batch_id INTEGER NOT NULL REFERENCES import_batches(id),
                    ordinal INTEGER NOT NULL,
                    card_key TEXT NOT NULL REFERENCES cards(card_key),
                    printing_key TEXT NOT NULL REFERENCES printings(printing_key),
                    quantity INTEGER NOT NULL CHECK(quantity > 0),
                    row_json TEXT NOT NULL,
                    PRIMARY KEY(batch_id, ordinal)
                );
                CREATE TABLE IF NOT EXISTS import_container_rows (
                    batch_id INTEGER NOT NULL REFERENCES import_batches(id),
                    ordinal INTEGER NOT NULL,
                    card_key TEXT NOT NULL REFERENCES cards(card_key),
                    printing_key TEXT NOT NULL REFERENCES printings(printing_key),
                    quantity INTEGER NOT NULL CHECK(quantity > 0),
                    row_json TEXT NOT NULL,
                    PRIMARY KEY(batch_id, ordinal)
                );
                CREATE TABLE IF NOT EXISTS decks (
                    format TEXT NOT NULL,
                    name TEXT NOT NULL COLLATE NOCASE,
                    deck_json TEXT NOT NULL,
                    source_path TEXT NOT NULL DEFAULT '',
                    created_at TEXT NOT NULL,
                    updated_at TEXT NOT NULL,
                    PRIMARY KEY(format, name)
                );
                CREATE TABLE IF NOT EXISTS deck_cards (
                    format TEXT NOT NULL,
                    deck_name TEXT NOT NULL COLLATE NOCASE,
                    section TEXT NOT NULL,
                    card_name TEXT NOT NULL,
                    quantity INTEGER NOT NULL CHECK(quantity > 0),
                    reserves_collection INTEGER NOT NULL CHECK(reserves_collection IN (0,1)),
                    PRIMARY KEY(format, deck_name, section, card_name),
                    FOREIGN KEY(format, deck_name) REFERENCES decks(format, name) ON DELETE CASCADE
                );
                CREATE VIEW IF NOT EXISTS collection_items AS
                    SELECT card_key, printing_key, SUM(quantity) AS quantity
                    FROM collection_base_rows GROUP BY card_key, printing_key
                    UNION ALL
                    SELECT l.card_key, l.printing_key, SUM(l.quantity) AS quantity
                    FROM import_lines l JOIN import_batches b ON b.id = l.batch_id
                    WHERE b.reversed_at IS NULL
                    GROUP BY l.card_key, l.printing_key;
            """)
            batch_columns = {row["name"] for row in db.execute("PRAGMA table_info(import_batches)")}
            if "source_file" not in batch_columns:
                db.execute("ALTER TABLE import_batches ADD COLUMN source_file TEXT NOT NULL DEFAULT ''")
            if "storage_location" not in batch_columns:
                db.execute("ALTER TABLE import_batches ADD COLUMN storage_location TEXT NOT NULL DEFAULT ''")
            db.execute("PRAGMA user_version = {}".format(self.SCHEMA_VERSION))
            if base_source_file and self._meta(db, "base_source_file") is None:
                self._set_meta(db, "base_source_file", base_source_file)
            if base_storage_location and self._meta(db, "base_storage_location") is None:
                self._set_meta(db, "base_storage_location", base_storage_location)
            if self._meta(db, "base_rows_migrated") is None and base_rows is not None:
                for ordinal, row in enumerate(base_rows):
                    self._insert_card_row(db, None, ordinal, row, base=True)
                self._set_meta(db, "base_rows_migrated", "1")
            if (self._meta(db, "legacy_imports_migrated") is None
                    and import_ledger_path and Path(import_ledger_path).is_file()):
                ledger_path = Path(import_ledger_path)
                ledger = json.loads(ledger_path.read_text(encoding="utf-8"))
                if (not isinstance(ledger, dict) or not isinstance(ledger.get("imports"), list)
                        or ledger.get("version") != 1):
                    raise ValueError("The saved collection import ledger has an unsupported format.")
                for entry in ledger["imports"]:
                    self._insert_legacy_import(db, entry)
                self._set_meta(db, "legacy_imports_migrated", "1")
            if (self._meta(db, "legacy_decks_migrated") is None and decks_root
                    and Path(decks_root).is_dir()):
                decks_root = Path(decks_root)
                for deck_path in sorted(decks_root.rglob("*.json")):
                    relative_parts = {part.casefold() for part in deck_path.relative_to(decks_root).parts}
                    if (".trash" in relative_parts or "simulations" in relative_parts
                            or "backups" in relative_parts or deck_path.name.endswith("simulation.json")
                            or deck_path.name == "collection-analysis.json"):
                        continue
                    try:
                        deck = json.loads(deck_path.read_text(encoding="utf-8"))
                    except (OSError, ValueError):
                        continue
                    if (isinstance(deck, dict) and deck.get("format") in
                            ("commander", "pauper", "standard", "legacy")
                            and deck.get("name") and isinstance(deck.get("main"), dict)):
                        self._save_deck(db, deck, str(deck_path))
                self._set_meta(db, "legacy_decks_migrated", "1")

    @staticmethod
    def _meta(db, key):
        row = db.execute("SELECT value FROM metadata WHERE key = ?", (key,)).fetchone()
        return row["value"] if row else None

    @staticmethod
    def _set_meta(db, key, value):
        db.execute("INSERT OR REPLACE INTO metadata(key, value) VALUES(?, ?)", (key, str(value)))

    @staticmethod
    def _identities(row):
        oracle_id = str(row.get("Scryfall Oracle ID") or row.get("Oracle ID") or "").strip().casefold()
        name = str(row.get("Oracle Name") or row.get("Name") or row.get("Card Name") or "Unknown card").strip()
        card_key = "oracle:" + oracle_id if oracle_id else _inventory_key(row)
        if not card_key:
            card_key = "name:" + " ".join(name.casefold().split())
        scryfall_id = str(row.get("Scryfall ID") or row.get("Scryfall Card ID") or "").strip().casefold()
        printing_key = _printing_key(row)
        if not scryfall_id and printing_key == "card":
            printing_key += ":" + card_key
        return card_key, printing_key, oracle_id, name, scryfall_id

    def _insert_card_row(self, db, batch_id, ordinal, row, base=False):
        card_key, printing_key, oracle_id, name, scryfall_id = self._identities(row)
        quantity = _quantity(row)
        if quantity <= 0:
            raise ValueError("Collection rows must have a positive quantity.")
        db.execute("""INSERT INTO cards(card_key, oracle_id, name) VALUES(?, ?, ?)
            ON CONFLICT(card_key) DO UPDATE SET oracle_id=COALESCE(excluded.oracle_id, cards.oracle_id),
            name=excluded.name""", (card_key, oracle_id or None, name))
        finish = str(row.get("Foil") or row.get("Finish") or "").strip().casefold()
        language = str(row.get("Language") or "").strip().casefold()
        set_code = str(row.get("Set code") or row.get("Set Code") or row.get("Edition Code") or row.get("Set") or "").strip()
        collector = str(row.get("Collector number") or row.get("Collector Number") or "").strip()
        db.execute("""INSERT INTO printings(printing_key, card_key, scryfall_id, set_code,
            collector_number, finish, language, metadata_json) VALUES(?, ?, ?, ?, ?, ?, ?, ?)
            ON CONFLICT(printing_key) DO UPDATE SET card_key=excluded.card_key,
            scryfall_id=COALESCE(excluded.scryfall_id, printings.scryfall_id),
            set_code=COALESCE(excluded.set_code, printings.set_code),
            collector_number=COALESCE(excluded.collector_number, printings.collector_number),
            finish=excluded.finish, language=excluded.language""",
            (printing_key, card_key, scryfall_id or None, set_code or None, collector or None,
             finish, language, "{}"))
        if base:
            db.execute("""INSERT INTO collection_base_rows(ordinal, card_key, printing_key,
                quantity, row_json) VALUES(?, ?, ?, ?, ?)""",
                (ordinal, card_key, printing_key, quantity, json.dumps(row, ensure_ascii=False)))
        else:
            db.execute("""INSERT INTO import_lines(batch_id, ordinal, card_key, printing_key,
                quantity, row_json) VALUES(?, ?, ?, ?, ?, ?)""",
                (batch_id, ordinal, card_key, printing_key, quantity, json.dumps(row, ensure_ascii=False)))

    @staticmethod
    def _save_deck(db, deck, source_path=""):
        name = str(deck.get("name") or "").strip()
        format_name = str(deck.get("format") or "").strip().casefold()
        if not name or not format_name:
            raise ValueError("A saved deck needs a name and format.")
        now = datetime.now(timezone.utc).isoformat()
        existing = db.execute("SELECT created_at FROM decks WHERE format=? AND name=?",
                              (format_name, name)).fetchone()
        created = existing["created_at"] if existing else now
        db.execute("""INSERT INTO decks(format, name, deck_json, source_path, created_at, updated_at)
            VALUES(?, ?, ?, ?, ?, ?) ON CONFLICT(format, name) DO UPDATE SET
            deck_json=excluded.deck_json, source_path=excluded.source_path, updated_at=excluded.updated_at""",
            (format_name, name, json.dumps(deck, ensure_ascii=False), source_path, created, now))
        db.execute("DELETE FROM deck_cards WHERE format=? AND deck_name=?", (format_name, name))
        reserves = deck.get("ownership_mode") != "proposal"
        proxies = deck.get("proxy_cards") or {}
        if not isinstance(proxies, dict):
            proxies = {}
        for section in ("main", "sideboard", "commanders"):
            entries = deck.get(section) or {}
            if not isinstance(entries, dict):
                continue
            for card_name, raw_quantity in entries.items():
                try:
                    quantity = int(raw_quantity)
                except (TypeError, ValueError):
                    continue
                if quantity > 0:
                    db.execute("""INSERT INTO deck_cards(format, deck_name, section,
                        card_name, quantity, reserves_collection) VALUES(?, ?, ?, ?, ?, ?)""",
                        (format_name, name, section, str(card_name), quantity,
                         int(reserves and not proxies.get(card_name))))

    def _insert_legacy_import(self, db, entry):
        key = str(entry.get("key") or "").strip()
        if not key:
            # Legacy ledgers created before stable keys are repaired deterministically.
            import hashlib
            material = "\0".join((str(entry.get("mode") or ""),
                                  str(entry.get("deck_name") or "").casefold(),
                                  str(entry.get("sha256") or "")))
            key = hashlib.sha256(material.encode("utf-8")).hexdigest()
        cursor = db.execute("""INSERT OR IGNORE INTO import_batches(batch_key, mode, deck_name,
            source_file, storage_location,
            sha256, summary_json, added_copies, already_present_copies, previously_added_copies,
            deck_json, created_at) VALUES(?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)""",
            (key, str(entry.get("mode") or "new_set"), str(entry.get("deck_name") or ""),
             str(entry.get("source_file") or ""), str(entry.get("storage_location") or ""),
             str(entry.get("sha256") or "legacy"), json.dumps(entry.get("summary") or {}),
             int(entry.get("added_copies", 0) or 0), int(entry.get("already_present_copies", 0) or 0),
             int(entry.get("previously_added_copies", 0) or 0),
             json.dumps(entry.get("deck"), ensure_ascii=False) if entry.get("deck") else None,
             str(entry.get("created_at") or datetime.now(timezone.utc).isoformat())))
        if not cursor.rowcount:
            return
        batch_id = cursor.lastrowid
        for ordinal, row in enumerate(entry.get("rows") or []):
            self._insert_card_row(db, batch_id, ordinal, row)
        if entry.get("reversed_at"):
            db.execute("UPDATE import_batches SET reversed_at=? WHERE id=?",
                       (entry["reversed_at"], batch_id))

    def add(self, prepared, existing_rows=None):
        mode = prepared.get("mode")
        if mode not in ("bulk", "new_set", "deck") or not prepared.get("sha256"):
            raise ValueError("Import data is missing its mode or content hash.")
        if mode == "deck" and not prepared.get("deck"):
            raise ValueError("A deck scan must fully match before it can be saved.")
        rows = prepared.get("rows")
        if not isinstance(rows, list) or not rows:
            raise ValueError("Import data contains no collection rows.")
        import hashlib
        material = "\0".join((mode, str(prepared.get("deck_name") or "").casefold(), prepared["sha256"]))
        key = hashlib.sha256(material.encode("utf-8")).hexdigest()
        with self._database() as db:
            db.execute("BEGIN IMMEDIATE")
            previous = db.execute("SELECT * FROM import_batches WHERE batch_key=?", (key,)).fetchone()
            if previous:
                return {"added": False, "key": key, "added_copies": previous["added_copies"],
                        "already_present_copies": previous["already_present_copies"],
                        "previously_added_copies": previous["previously_added_copies"]}
            if mode == "deck":
                requested_name = str(prepared.get("deck_name") or "").casefold()
                if any(str((item.get("deck") or {}).get("name") or "").casefold() == requested_name
                       for item in self.scanned_decks(db)):
                    raise ValueError("A scanned deck with this name already exists.")
            rows_to_store = rows
            added = sum(_quantity(row) for row in rows)
            already = previous_added = 0
            if mode == "bulk":
                current = list(existing_rows or []) + self.imported_rows(db)
                rows_to_store, added, already = _bulk_snapshot_delta(rows, current)
            elif mode == "new_set":
                prior = db.execute("""SELECT * FROM import_batches WHERE mode='bulk' AND sha256=?
                    AND reversed_at IS NULL ORDER BY id LIMIT 1""", (prepared["sha256"],)).fetchone()
                if prior:
                    previous_added = int(prior["added_copies"])
                    rows_to_store = _copies_not_imported_yet(rows, self._batch_rows(db, prior["id"]))
                    added = sum(_quantity(row) for row in rows_to_store)
            source_file = _safe_source_file(prepared.get("source_file"))
            storage_location = str(prepared.get("storage_location") or "").strip()
            if len(storage_location) > 160:
                raise ValueError("Storage location must be 160 characters or fewer.")
            cursor = db.execute("""INSERT INTO import_batches(batch_key, mode, deck_name,
                source_file, storage_location, sha256,
                summary_json, added_copies, already_present_copies, previously_added_copies,
                deck_json, created_at) VALUES(?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)""",
                (key, mode, str(prepared.get("deck_name") or ""), source_file, storage_location,
                 str(prepared["sha256"]),
                 json.dumps(prepared.get("summary") or {}), added, already, previous_added,
                 json.dumps(prepared.get("deck"), ensure_ascii=False) if prepared.get("deck") else None,
                 datetime.now(timezone.utc).isoformat()))
            batch_id = cursor.lastrowid
            for ordinal, row in enumerate(rows_to_store):
                self._insert_card_row(db, batch_id, ordinal, row)
            # A full bulk export is also the latest location snapshot. Store its
            # rows separately so cards already owned are not counted twice, but
            # their Mythic Tools container assignments still update.
            if mode == "bulk" and any(
                str(row.get("Container Name") or "").strip()
                for row in rows
            ):
                snapshot_totals = defaultdict(int)
                snapshot_identities = []
                for row in rows:
                    if str(row.get("Scryfall Match Status") or "").casefold() == "unmatched":
                        continue
                    card_key, printing_key, _, _, _ = self._identities(row)
                    quantity = _quantity(row)
                    if quantity > 0:
                        snapshot_totals[(card_key, printing_key)] += quantity
                        snapshot_identities.append((row, card_key, printing_key, quantity))
                allowed_snapshot_keys = set()
                for key, incoming_quantity in snapshot_totals.items():
                    current = db.execute("""SELECT COALESCE(SUM(quantity), 0) AS quantity
                        FROM collection_items WHERE card_key=? AND printing_key=?""", key).fetchone()
                    # Do not let an incomplete or stale export hide copies that
                    # remain in the collection but are absent from this file.
                    if incoming_quantity >= int(current["quantity"] or 0):
                        allowed_snapshot_keys.add(key)
                for ordinal, (row, card_key, printing_key, quantity) in enumerate(snapshot_identities):
                    if (card_key, printing_key) not in allowed_snapshot_keys:
                        continue
                    _, _, oracle_id, name, scryfall_id = self._identities(row)
                    db.execute("""INSERT INTO cards(card_key, oracle_id, name) VALUES(?, ?, ?)
                        ON CONFLICT(card_key) DO UPDATE SET
                        oracle_id=COALESCE(excluded.oracle_id, cards.oracle_id), name=excluded.name""",
                        (card_key, oracle_id or None, name))
                    finish = str(row.get("Foil") or row.get("Finish") or "").strip().casefold()
                    language = str(row.get("Language") or "").strip().casefold()
                    set_code = str(row.get("Set code") or row.get("Set Code") or row.get("Edition Code") or row.get("Set") or "").strip()
                    collector = str(row.get("Collector number") or row.get("Collector Number") or "").strip()
                    db.execute("""INSERT INTO printings(printing_key, card_key, scryfall_id, set_code,
                        collector_number, finish, language, metadata_json) VALUES(?, ?, ?, ?, ?, ?, ?, '{}')
                        ON CONFLICT(printing_key) DO UPDATE SET card_key=excluded.card_key,
                        scryfall_id=COALESCE(excluded.scryfall_id, printings.scryfall_id),
                        set_code=COALESCE(excluded.set_code, printings.set_code),
                        collector_number=COALESCE(excluded.collector_number, printings.collector_number),
                        finish=excluded.finish, language=excluded.language""",
                        (printing_key, card_key, scryfall_id or None, set_code or None,
                         collector or None, finish, language))
                    db.execute("""INSERT INTO import_container_rows(batch_id, ordinal,
                        card_key, printing_key, quantity, row_json) VALUES(?, ?, ?, ?, ?, ?)""",
                        (batch_id, ordinal, card_key, printing_key, quantity,
                         json.dumps(row, ensure_ascii=False)))
        return {"added": True, "key": key, "added_copies": added,
                "already_present_copies": already, "previously_added_copies": previous_added}

    @staticmethod
    def _batch_rows(db, batch_id):
        return [json.loads(row["row_json"]) for row in db.execute(
            "SELECT row_json FROM import_lines WHERE batch_id=? ORDER BY ordinal", (batch_id,))]

    def imported_rows(self, db=None):
        if db is not None:
            query = db.execute("""SELECT l.row_json FROM import_lines l JOIN import_batches b ON b.id=l.batch_id
                WHERE b.reversed_at IS NULL ORDER BY b.id, l.ordinal""")
            return [json.loads(row["row_json"]) for row in query]
        with self._database() as connection:
            return self.imported_rows(connection)

    def base_rows(self):
        with self._database() as db:
            rows = db.execute("SELECT row_json FROM collection_base_rows ORDER BY ordinal, row_id")
            return [json.loads(row["row_json"]) for row in rows]

    def collection_rows(self):
        return self.base_rows() + self.imported_rows()

    def card_sources(self):
        """Return per-card ownership sources with their import or storage labels."""
        sources = []
        with self._database() as db:
            snapshot = db.execute("""SELECT b.id, b.source_file FROM import_batches b
                JOIN import_container_rows r ON r.batch_id=b.id
                WHERE b.mode='bulk' AND b.reversed_at IS NULL
                ORDER BY b.id DESC LIMIT 1""").fetchone()
            snapshot_id = int(snapshot["id"]) if snapshot else 0
            snapshot_printings = set()
            snapshot_print_ids = set()
            if snapshot:
                snapshot_printings = {
                    (row["card_key"], row["printing_key"])
                    for row in db.execute("""SELECT DISTINCT card_key, printing_key
                        FROM import_container_rows WHERE batch_id=?""", (snapshot_id,))
                }
                snapshot_print_ids = {
                    (row["card_key"], row["scryfall_id"])
                    for row in db.execute("""SELECT DISTINCT r.card_key, p.scryfall_id
                        FROM import_container_rows r JOIN printings p ON p.printing_key=r.printing_key
                        WHERE r.batch_id=? AND p.scryfall_id IS NOT NULL""", (snapshot_id,))
                }
            base_file = self._meta(db, "base_source_file") or ""
            base_location = self._meta(db, "base_storage_location") or ""
            base_query = db.execute("""SELECT c.card_key, c.oracle_id, c.name, p.printing_key,
                    p.scryfall_id, p.set_code,
                    p.collector_number, p.finish, p.language, SUM(r.quantity) AS quantity
                FROM collection_base_rows r
                JOIN cards c ON c.card_key=r.card_key
                JOIN printings p ON p.printing_key=r.printing_key
                GROUP BY c.card_key, p.printing_key ORDER BY MIN(r.ordinal), MIN(r.row_id)""")
            for row in base_query:
                if ((row["card_key"], row["printing_key"]) in snapshot_printings
                        or (row["card_key"], row["scryfall_id"]) in snapshot_print_ids):
                    continue
                sources.append(_source_record(
                    row, "collection", base_file or "Original collection",
                    base_file, base_location, row["quantity"],
                ))
            imported_query = db.execute("""SELECT c.card_key, c.oracle_id, c.name, l.printing_key,
                    p.scryfall_id,
                    p.set_code,
                    p.collector_number, p.finish, p.language, l.quantity, l.row_json,
                    b.id AS batch_id, b.mode, b.deck_name, b.source_file, b.storage_location,
                    b.created_at
                FROM import_lines l
                JOIN import_batches b ON b.id=l.batch_id
                JOIN cards c ON c.card_key=l.card_key
                JOIN printings p ON p.printing_key=l.printing_key
                WHERE b.reversed_at IS NULL ORDER BY b.id, l.ordinal""")
            grouped = {}
            for row in imported_query:
                if (row["batch_id"] <= snapshot_id
                        and ((row["card_key"], row["printing_key"]) in snapshot_printings
                             or (row["card_key"], row["scryfall_id"]) in snapshot_print_ids)):
                    continue
                mode = row["mode"]
                filename = row["source_file"] or ""
                deck_name = row["deck_name"] or ""
                source_name = deck_name if mode == "deck" and deck_name else filename or "Earlier import"
                try:
                    original_row = json.loads(row["row_json"] or "{}")
                except (TypeError, ValueError):
                    original_row = {}
                normalized = {str(key).strip().casefold(): value
                              for key, value in original_row.items()}
                container_name = str(normalized.get("container name") or "").strip()
                container_type = str(normalized.get("container type") or "").strip()
                storage_location = container_name or row["storage_location"] or ""
                key = (row["batch_id"], row["card_key"], row["set_code"],
                       row["collector_number"], row["finish"], row["language"],
                       container_type.casefold(), storage_location.casefold())
                if key not in grouped:
                    grouped[key] = {
                        "row": row, "mode": mode, "source_name": source_name,
                        "source_file": filename, "storage_location": storage_location,
                        "container_type": container_type, "quantity": 0,
                        "created_at": row["created_at"],
                    }
                grouped[key]["quantity"] += int(row["quantity"] or 0)
            for item in grouped.values():
                sources.append(_source_record(
                    item["row"], item["mode"], item["source_name"], item["source_file"],
                    item["storage_location"], item["quantity"], item["created_at"],
                    item["container_type"],
                ))
            if snapshot:
                snapshot_query = db.execute("""SELECT c.card_key, c.oracle_id, c.name,
                        p.set_code, p.collector_number, p.finish, p.language,
                        r.quantity, r.row_json
                    FROM import_container_rows r
                    JOIN cards c ON c.card_key=r.card_key
                    JOIN printings p ON p.printing_key=r.printing_key
                    WHERE r.batch_id=? ORDER BY r.ordinal""", (snapshot_id,))
                snapshot_sources = {}
                for row in snapshot_query:
                    try:
                        original_row = json.loads(row["row_json"] or "{}")
                    except (TypeError, ValueError):
                        original_row = {}
                    normalized = {str(key).strip().casefold(): value
                                  for key, value in original_row.items()}
                    container_name = str(normalized.get("container name") or "").strip()
                    container_type = str(normalized.get("container type") or "").strip()
                    key = (row["card_key"], row["set_code"], row["collector_number"],
                           row["finish"], row["language"], container_type.casefold(),
                           container_name.casefold())
                    if key not in snapshot_sources:
                        snapshot_sources[key] = {
                            "row": row, "container_name": container_name,
                            "container_type": container_type, "quantity": 0,
                        }
                    snapshot_sources[key]["quantity"] += int(row["quantity"] or 0)
                for item in snapshot_sources.values():
                    row = item["row"]
                    sources.append(_source_record(
                        row, "bulk", snapshot["source_file"] or "Collection snapshot",
                        snapshot["source_file"] or "", item["container_name"],
                        item["quantity"], container_type=item["container_type"],
                    ))
        return sources

    @staticmethod
    def scanned_decks(db=None):
        if db is None:
            raise ValueError("Use scanned_decks() on an initialized database instance.")
        rows = db.execute("""SELECT deck_json FROM import_batches WHERE mode='deck'
            AND deck_json IS NOT NULL AND deck_removed=0 AND reversed_at IS NULL ORDER BY id""")
        return [json.loads(row["deck_json"]) for row in rows]

    def get_scanned_decks(self):
        with self._database() as db:
            return self.scanned_decks(db)

    def set_scanned_deck_built(self, deck_name, built):
        wanted = str(deck_name or "").strip().casefold()
        with self._database() as db:
            db.execute("BEGIN IMMEDIATE")
            rows = db.execute("""SELECT id, deck_json FROM import_batches WHERE mode='deck'
                AND deck_json IS NOT NULL AND deck_removed=0 AND reversed_at IS NULL""").fetchall()
            for row in rows:
                deck = json.loads(row["deck_json"] or "{}")
                if str(deck.get("name") or "").strip().casefold() == wanted:
                    deck["built_with_cards"] = bool(built)
                    db.execute("UPDATE import_batches SET deck_json=? WHERE id=?",
                               (json.dumps(deck, ensure_ascii=False), row["id"]))
                    return deck
        raise LookupError("Scanned deck not found.")

    def remove_scanned_deck(self, deck_name):
        wanted = str(deck_name or "").strip().casefold()
        with self._database() as db:
            db.execute("BEGIN IMMEDIATE")
            rows = db.execute("""SELECT id, deck_json FROM import_batches WHERE mode='deck'
                AND deck_removed=0 AND reversed_at IS NULL""").fetchall()
            for row in rows:
                deck = json.loads(row["deck_json"] or "{}")
                if str(deck.get("name") or "").casefold() == wanted:
                    db.execute("UPDATE import_batches SET deck_removed=1 WHERE id=?", (row["id"],))
                    return {"name": deck.get("name"), "format": "scanned", "removed": True}
        raise LookupError("Scanned deck not found.")

    def undo_latest_import(self):
        with self._database() as db:
            db.execute("BEGIN IMMEDIATE")
            batch = db.execute("SELECT * FROM import_batches WHERE reversed_at IS NULL ORDER BY id DESC LIMIT 1").fetchone()
            if not batch:
                raise LookupError("No active collection import was found.")
            lines = self._batch_rows(db, batch["id"])
            if self._undo_would_break_deck(db, lines):
                raise ValueError("This import cannot be undone while a saved deck needs the copies it added.")
            reversed_at = datetime.now(timezone.utc).isoformat()
            db.execute("UPDATE import_batches SET reversed_at=? WHERE id=?", (reversed_at, batch["id"]))
            return {"key": batch["batch_key"], "mode": batch["mode"],
                    "added_copies": batch["added_copies"], "reversed_at": reversed_at}

    def latest_import(self):
        with self._database() as db:
            row = db.execute("""SELECT batch_key, mode, deck_name, summary_json,
                source_file, storage_location, added_copies, already_present_copies FROM import_batches
                WHERE reversed_at IS NULL ORDER BY id DESC LIMIT 1""").fetchone()
            if not row:
                return None
            return {
                "key": row["batch_key"], "mode": row["mode"], "deck_name": row["deck_name"],
                "source_file": row["source_file"], "storage_location": row["storage_location"],
                "summary": json.loads(row["summary_json"]),
                "added_copies": row["added_copies"],
                "already_present_copies": row["already_present_copies"],
            }

    @staticmethod
    def _undo_would_break_deck(db, import_rows):
        subtract = defaultdict(int)
        for row in import_rows:
            subtract[_inventory_key(row)] += _quantity(row)
        if not subtract:
            return False
        owned = defaultdict(int)
        for row in db.execute("""SELECT c.name, SUM(i.quantity) AS quantity
            FROM collection_items i JOIN cards c ON c.card_key=i.card_key GROUP BY i.card_key"""):
            owned[_inventory_key({"Name": row["name"]})] += row["quantity"] or 0
        reserved = defaultdict(int)
        for row in db.execute("""SELECT card_name, SUM(quantity) AS quantity FROM deck_cards
            WHERE reserves_collection=1 GROUP BY lower(card_name)"""):
            reserved[_inventory_key({"Name": row["card_name"]})] += row["quantity"] or 0
        return any(reserved[key] > max(0, owned[key] - subtract[key]) for key in subtract)

    def save_deck(self, deck, source_path=""):
        with self._database() as db:
            db.execute("BEGIN IMMEDIATE")
            self._save_deck(db, deck, source_path)

    def decks(self):
        with self._database() as db:
            return [json.loads(row["deck_json"]) for row in db.execute(
                "SELECT deck_json FROM decks ORDER BY format, name COLLATE NOCASE")]

    def delete_deck(self, format_name, deck_name):
        with self._database() as db:
            db.execute("BEGIN IMMEDIATE")
            cursor = db.execute("DELETE FROM decks WHERE format=? AND name=?",
                                (str(format_name or "").casefold(), str(deck_name or "").strip()))
            return cursor.rowcount > 0

    def stats(self):
        with self._database() as db:
            row = db.execute("""SELECT COUNT(*) AS rows, COUNT(DISTINCT card_key) AS cards,
                SUM(quantity) AS copies FROM (
                    SELECT card_key, quantity FROM collection_base_rows
                    UNION ALL SELECT l.card_key, l.quantity FROM import_lines l
                    JOIN import_batches b ON b.id=l.batch_id WHERE b.reversed_at IS NULL
                )""").fetchone()
            return {"rows": row["rows"], "cards": row["cards"], "copies": row["copies"] or 0}


def backup_legacy_files(target_root, import_ledger_path=None, decks_root=None, collection_csv=None):
    """Copy legacy JSON state once before its one-time database migration."""
    source_paths = []
    if collection_csv and Path(collection_csv).is_file():
        source_paths.append(Path(collection_csv))
    if import_ledger_path and Path(import_ledger_path).is_file():
        source_paths.append(Path(import_ledger_path))
    if decks_root and Path(decks_root).is_dir():
        for format_name in ("commander", "pauper", "standard", "legacy"):
            source_paths.extend((Path(decks_root) / format_name).glob("*.json"))
    if not source_paths:
        return None
    stamp = datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%SZ")
    backup_root = Path(target_root) / "backups" / ("pre-sqlite-" + stamp)
    for path in source_paths:
        if not path.is_file():
            continue
        if collection_csv and path.resolve() == Path(collection_csv).resolve():
            relative = Path("collection") / path.name
        elif decks_root and Path(decks_root).resolve() in path.resolve().parents:
            relative = path.resolve().relative_to(Path(decks_root).resolve())
        else:
            relative = Path("ledger") / path.name
        target = backup_root / relative
        target.parent.mkdir(parents=True, exist_ok=True)
        shutil.copy2(str(path), str(target))
    return backup_root
