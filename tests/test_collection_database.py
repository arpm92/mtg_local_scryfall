import json
import sqlite3
import tempfile
import unittest
from pathlib import Path

from collection_database import CollectionDatabase, backup_legacy_files


class CollectionDatabaseTests(unittest.TestCase):
    def setUp(self):
        self.tempdir = tempfile.TemporaryDirectory()
        self.root = Path(self.tempdir.name)
        self.db_path = self.root / "mtg_collection.sqlite3"

    def tearDown(self):
        self.tempdir.cleanup()

    def test_initializes_sqlite_and_preserves_base_rows_and_imported_rows(self):
        base = [{"Name": "Abrade", "Quantity": "2", "Scryfall Oracle ID": "oracle-a",
                 "Scryfall ID": "printing-a", "Set code": "TST"}]
        database = CollectionDatabase(self.db_path)
        database.initialize(base_rows=base)

        rows = database.collection_rows()

        self.assertEqual(len(rows), 1)
        self.assertEqual(rows[0]["Name"], "Abrade")
        self.assertEqual(rows[0]["Quantity"], "2")
        self.assertEqual(database.stats(), {"rows": 1, "cards": 1, "copies": 2})

    def test_base_csv_is_only_needed_until_migration_is_complete(self):
        database = CollectionDatabase(self.db_path)
        self.assertTrue(database.needs_base_migration())

        database.initialize(base_rows=[{
            "Name": "Island", "Quantity": "1", "Scryfall Oracle ID": "oracle-island",
        }])

        self.assertFalse(database.needs_base_migration())

    def test_existing_base_rows_do_not_require_a_legacy_migration_marker(self):
        database = CollectionDatabase(self.db_path)
        database.initialize(base_rows=[{
            "Name": "Island", "Quantity": "1", "Scryfall Oracle ID": "oracle-island",
        }])
        connection = sqlite3.connect(str(self.db_path))
        try:
            connection.execute("DELETE FROM metadata WHERE key='base_rows_migrated'")
            connection.commit()
        finally:
            connection.close()

        self.assertFalse(database.needs_base_migration())

    def test_migrates_import_ledger_and_saved_decks_once(self):
        imports_path = self.root / "collection_imports.json"
        imports_path.write_text(json.dumps({"version": 1, "imports": [{
            "key": "legacy-key", "mode": "new_set", "sha256": "abc",
            "summary": {"rows": 1, "copies": 3, "matched_rows": 1, "unmatched_rows": 0},
            "rows": [{"Name": "Island", "Quantity": "3", "Scryfall Oracle ID": "oracle-i"}],
            "added_copies": 3, "already_present_copies": 0, "previously_added_copies": 0,
            "deck": None,
        }]}), encoding="utf-8")
        deck_dir = self.root / "outputs" / "legacy"
        deck_dir.mkdir(parents=True)
        deck = {"name": "Test deck stored under the wrong folder", "format": "commander", "main": {"Island": 4},
                "sideboard": {}, "commanders": {}}
        (deck_dir / "test-pauper.json").write_text(json.dumps(deck), encoding="utf-8")
        database = CollectionDatabase(self.db_path)
        database.initialize(import_ledger_path=imports_path, decks_root=self.root / "outputs")
        database.initialize(import_ledger_path=imports_path, decks_root=self.root / "outputs")

        self.assertEqual(database.collection_rows()[0]["Quantity"], "3")
        self.assertEqual(database.decks(), [deck])
        self.assertEqual(database.stats(), {"rows": 1, "cards": 1, "copies": 3})

    def test_built_deck_status_persists_in_sqlite(self):
        database = CollectionDatabase(self.db_path)
        database.initialize()
        database.save_deck({
            "name": "Physical Pauper", "format": "pauper", "main": {"Abrade": 4},
            "sideboard": {}, "commanders": {},
        })

        deck = CollectionDatabase(self.db_path).decks()[0]
        deck["built_with_cards"] = True
        database.save_deck(deck)

        self.assertTrue(CollectionDatabase(self.db_path).decks()[0]["built_with_cards"])

    def test_built_status_persists_for_scanned_decks(self):
        database = CollectionDatabase(self.db_path)
        database.initialize()
        database.add({
            "mode": "deck", "deck_name": "Friday pile", "sha256": "scan-hash",
            "summary": {"rows": 1, "copies": 1, "matched_rows": 1, "unmatched_rows": 0},
            "rows": [{"Name": "Abrade", "Quantity": "1"}],
            "deck": {"name": "Friday pile", "format": "scanned", "main": {"Abrade": 1}},
        })

        database.set_scanned_deck_built("Friday pile", True)

        self.assertTrue(database.get_scanned_decks()[0]["built_with_cards"])

    def test_import_add_is_idempotent_and_undo_preserves_base_copies(self):
        base = [{"Name": "Abrade", "Quantity": "2", "Scryfall Oracle ID": "oracle-a",
                 "Scryfall ID": "printing-a"}]
        database = CollectionDatabase(self.db_path)
        database.initialize(base_rows=base)
        prepared = {
            "mode": "new_set", "deck_name": "", "sha256": "new-set-hash",
            "summary": {"rows": 1, "copies": 3, "matched_rows": 1, "unmatched_rows": 0},
            "rows": [{"Name": "Abrade", "Quantity": "3", "Scryfall Oracle ID": "oracle-a",
                      "Scryfall ID": "printing-b"}],
            "deck": None,
        }

        result = database.add(prepared, existing_rows=base)

        self.assertTrue(result["added"])
        self.assertFalse(database.add(prepared, existing_rows=base)["added"])
        self.assertEqual(database.stats()["copies"], 5)
        reversed_batch = database.undo_latest_import()
        self.assertEqual(reversed_batch["added_copies"], 3)
        self.assertEqual(database.stats()["copies"], 2)
        self.assertEqual(database.collection_rows()[0]["Quantity"], "2")

    def test_card_provenance_tracks_base_file_and_import_location(self):
        base = [{"Name": "Abrade", "Quantity": "2", "Scryfall Oracle ID": "oracle-a",
                 "Scryfall ID": "printing-a"}]
        database = CollectionDatabase(self.db_path)
        database.initialize(base_rows=base, base_source_file="original-box.csv")
        prepared = {
            "mode": "deck", "deck_name": "Friday Deck", "sha256": "deck-source",
            "source_file": "friday-deck.csv", "storage_location": "Deck case 2",
            "summary": {"rows": 1, "copies": 1},
            "rows": [{"Name": "Abrade", "Quantity": "1", "Scryfall Oracle ID": "oracle-a",
                      "Scryfall ID": "printing-a"}],
            "deck": {"name": "Friday Deck", "format": "scanned", "main": {"Abrade": 1}},
        }

        database.add(prepared)

        sources = database.card_sources()
        self.assertEqual(
            [(item["source_name"], item["source_file"], item["storage_location"], item["quantity"])
             for item in sources],
            [("original-box.csv", "original-box.csv", "", 2),
             ("Friday Deck", "friday-deck.csv", "Deck case 2", 1)],
        )

    def test_full_container_snapshot_updates_existing_copy_locations_without_adding_copies(self):
        base = [{"Name": "Abrade", "Quantity": "2", "Scryfall Oracle ID": "oracle-a",
                 "Scryfall ID": "printing-a", "Set code": "TST"}]
        database = CollectionDatabase(self.db_path)
        database.initialize(base_rows=base)
        prepared = {
            "mode": "bulk", "sha256": "container-snapshot", "source_file": "mythic.csv",
            "summary": {"rows": 1, "copies": 2, "matched_rows": 1, "unmatched_rows": 0},
            "rows": [{"Name": "Abrade", "Quantity": "2", "Scryfall Oracle ID": "oracle-a",
                      "Scryfall ID": "printing-a", "Set code": "TST", "Finish": "nonfoil",
                      "Language": "en", "Container Type": "box", "Container Name": "Red box",
                      "Scryfall Match Status": "matched"}],
            "deck": None,
        }

        result = database.add(prepared, existing_rows=base)

        self.assertEqual(result["added_copies"], 0)
        self.assertEqual(database.stats()["copies"], 2)
        sources = database.card_sources()
        self.assertEqual(len(sources), 1)
        self.assertEqual(sources[0]["source_file"], "mythic.csv")
        self.assertEqual(sources[0]["storage_location"], "Red box")
        self.assertEqual(sources[0]["container_type"], "box")
        self.assertEqual(sources[0]["quantity"], 2)

    def test_upgrades_existing_database_with_provenance_columns(self):
        connection = sqlite3.connect(str(self.db_path))
        connection.executescript("""
            CREATE TABLE import_batches (
                id INTEGER PRIMARY KEY AUTOINCREMENT, batch_key TEXT NOT NULL UNIQUE,
                mode TEXT NOT NULL, deck_name TEXT NOT NULL DEFAULT '', sha256 TEXT NOT NULL,
                summary_json TEXT NOT NULL, added_copies INTEGER NOT NULL DEFAULT 0,
                already_present_copies INTEGER NOT NULL DEFAULT 0,
                previously_added_copies INTEGER NOT NULL DEFAULT 0, deck_json TEXT,
                deck_removed INTEGER NOT NULL DEFAULT 0, reversed_at TEXT, created_at TEXT NOT NULL
            );
            PRAGMA user_version = 1;
        """)
        connection.close()

        CollectionDatabase(self.db_path).initialize()

        connection = sqlite3.connect(str(self.db_path))
        columns = {row[1] for row in connection.execute("PRAGMA table_info(import_batches)")}
        version = connection.execute("PRAGMA user_version").fetchone()[0]
        connection.close()
        self.assertIn("source_file", columns)
        self.assertIn("storage_location", columns)
        self.assertEqual(version, 3)

    def test_bulk_update_keeps_existing_delta_semantics(self):
        base = [{"Name": "Abrade", "Quantity": "2", "Scryfall Oracle ID": "oracle-a",
                 "Scryfall ID": "printing-a"}]
        database = CollectionDatabase(self.db_path)
        database.initialize(base_rows=base)
        prepared = {
            "mode": "bulk", "deck_name": "", "sha256": "bulk-hash",
            "summary": {"rows": 1, "copies": 5, "matched_rows": 1, "unmatched_rows": 0},
            "rows": [{"Name": "Abrade", "Quantity": "5", "Scryfall Oracle ID": "oracle-a",
                      "Scryfall ID": "printing-a"}],
            "deck": None,
        }

        result = database.add(prepared, existing_rows=base)

        self.assertEqual(result["added_copies"], 3)
        self.assertEqual(result["already_present_copies"], 2)
        self.assertEqual(database.stats()["copies"], 5)

    def test_decks_are_stored_and_removed_by_format_and_name(self):
        database = CollectionDatabase(self.db_path)
        database.initialize()
        deck = {"name": "Green Machine", "format": "commander", "main": {"Forest": 99},
                "commanders": {"Test Commander": 1}}

        database.save_deck(deck)

        self.assertEqual(database.decks(), [deck])
        self.assertTrue(database.delete_deck("commander", "Green Machine"))
        self.assertEqual(database.decks(), [])

    def test_rows_and_decks_survive_reopening_the_database(self):
        database = CollectionDatabase(self.db_path)
        database.initialize(base_rows=[{"Name": "Forest", "Quantity": "4"}])
        deck = {"name": "Green Machine", "format": "commander", "main": {"Forest": 99}}
        database.save_deck(deck)

        reopened = CollectionDatabase(self.db_path)
        reopened.initialize()

        self.assertEqual(reopened.stats()["copies"], 4)
        self.assertEqual(reopened.decks(), [deck])

    def test_undo_is_blocked_when_saved_decks_need_the_imported_copies(self):
        database = CollectionDatabase(self.db_path)
        base = [{"Name": "Abrade", "Quantity": "1", "Scryfall Oracle ID": "oracle-a"}]
        database.initialize(base_rows=base)
        database.add({
            "mode": "new_set", "deck_name": "", "sha256": "reserved-import",
            "summary": {"rows": 1, "copies": 2},
            "rows": [{"Name": "Abrade", "Quantity": "2", "Scryfall Oracle ID": "oracle-a"}],
            "deck": None,
        }, existing_rows=base)
        database.save_deck({"name": "Three Abrades", "format": "pauper",
                             "main": {"Abrade": 3}, "sideboard": {}, "commanders": {}})

        with self.assertRaisesRegex(ValueError, "saved deck needs the copies"):
            database.undo_latest_import()

        self.assertEqual(database.stats()["copies"], 3)

    def test_failed_import_rolls_back_all_rows_and_batch_metadata(self):
        database = CollectionDatabase(self.db_path)
        database.initialize(base_rows=[{"Name": "Island", "Quantity": "1"}])
        prepared = {
            "mode": "new_set", "deck_name": "", "sha256": "atomic-failure",
            "summary": {"rows": 2, "copies": 2},
            "rows": [
                {"Name": "Abrade", "Quantity": "1"},
                {"Name": "Mountain", "Quantity": "0"},
            ],
            "deck": None,
        }

        with self.assertRaisesRegex(ValueError, "positive quantity"):
            database.add(prepared)

        self.assertEqual(database.stats()["copies"], 1)
        self.assertIsNone(database.latest_import())

    def test_pre_migration_backup_copies_sources_without_modifying_them(self):
        outputs = self.root / "outputs"
        deck_dir = outputs / "pauper"
        deck_dir.mkdir(parents=True)
        csv_path = self.root / "collection.csv"
        csv_path.write_text("Name,Quantity\nIsland,2\n", encoding="utf-8")
        ledger_path = outputs / "collection_imports.json"
        ledger_path.write_text('{"version":1,"imports":[]}', encoding="utf-8")
        deck_path = deck_dir / "test.json"
        deck_path.write_text('{"name":"test"}', encoding="utf-8")

        backup = backup_legacy_files(outputs, ledger_path, outputs, csv_path)

        self.assertEqual((backup / "collection" / csv_path.name).read_text(encoding="utf-8"),
                         csv_path.read_text(encoding="utf-8"))
        self.assertEqual((backup / "collection_imports.json").read_text(encoding="utf-8"),
                         ledger_path.read_text(encoding="utf-8"))
        self.assertEqual((backup / "pauper" / deck_path.name).read_text(encoding="utf-8"),
                         deck_path.read_text(encoding="utf-8"))


if __name__ == "__main__":
    unittest.main()
