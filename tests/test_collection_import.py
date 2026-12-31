import json
import tempfile
import unittest
from pathlib import Path

from collection_import import CollectionImportStore, prepare_upload


class CollectionImportTests(unittest.TestCase):
    def setUp(self):
        self.tempdir = tempfile.TemporaryDirectory()
        self.root = Path(self.tempdir.name)
        self.bulk = self.root / "oracle_cards.json"
        self.bulk.write_text(json.dumps([
            {"id": "representative-id", "oracle_id": "oracle-a", "name": "Abrade",
             "cmc": 2, "colors": ["R"], "color_identity": ["R"],
             "type_line": "Instant", "oracle_text": "Choose one — Destroy target artifact; or deal 3 damage.",
             "legalities": {"commander": "legal"}},
            {"id": "representative-id-2", "oracle_id": "oracle-b", "name": "Island",
             "cmc": 0, "colors": [], "color_identity": [],
             "type_line": "Basic Land — Island", "oracle_text": "({T}: Add {U}.)",
             "legalities": {"commander": "legal"}},
        ]), encoding="utf-8")

    def tearDown(self):
        self.tempdir.cleanup()

    def test_prepare_bulk_upload_enriches_and_preserves_printing_and_quantity(self):
        source = (
            "Name;Quantity;Set code;Collector number;Scryfall ID;Scryfall URL\r\n"
            "Abrade;3;SOA;37;8f12c752-410c-45a6-a220-22cf115defbb;https://scryfall.com/card/soa/37/abrade\r\n"
        ).encode("utf-8-sig")
        result = prepare_upload(source, self.bulk, mode="bulk")
        row = result["rows"][0]
        self.assertEqual(result["summary"], {
            "rows": 1, "copies": 3, "matched_rows": 1, "unmatched_rows": 0,
        })
        self.assertEqual(row["Name"], "Abrade")
        self.assertEqual(row["Quantity"], "3")
        self.assertEqual(row["Set code"], "SOA")
        self.assertEqual(row["Collector number"], "37")
        self.assertEqual(row["Scryfall ID"], "8f12c752-410c-45a6-a220-22cf115defbb")
        self.assertEqual(row["Scryfall URL"], "https://scryfall.com/card/soa/37/abrade")
        self.assertEqual(row["Scryfall Oracle ID"], "oracle-a")
        self.assertEqual(row["Scryfall Match Status"], "matched")
        self.assertIsNone(result["deck"])

    def test_mythic_tools_export_uses_english_name_fallback_and_keeps_container_fields(self):
        source = (
            "Card Name,English Name,Set Code,Collector Number,Language,Quantity,Finish,"
            "Scryfall ID,Container Type,Container Name\n"
            "Desgaste,Abrade,SOA,37,es,2,nonfoil,wrong-print-id,box,Red box\n"
        ).encode("utf-8")
        result = prepare_upload(source, self.bulk, mode="new_set")
        row = result["rows"][0]
        self.assertEqual(row["Scryfall Match Status"], "matched")
        self.assertEqual(row["Card Name"], "Desgaste")
        self.assertEqual(row["Quantity"], "2")
        self.assertEqual(row["Container Type"], "box")
        self.assertEqual(row["Container Name"], "Red box")

    def test_deck_scan_builds_counted_deck_and_store_deduplicates_same_upload(self):
        source = b"Name,Quantity,Set code\nAbrade,2,SOA\nIsland,3,TST\n"
        result = prepare_upload(source, self.bulk, mode="deck", deck_name="Sideboard Practice")
        self.assertEqual(result["deck"], {
            "name": "Sideboard Practice", "format": "scanned",
            "main": {"Abrade": 2, "Island": 3},
        })
        store = CollectionImportStore(self.root / "imports.json")
        self.assertTrue(store.add(result)["added"])
        self.assertFalse(store.add(result)["added"])
        self.assertEqual(len(store.imported_rows()), 2)
        self.assertEqual(store.scanned_decks(), [result["deck"]])

    def test_bulk_snapshot_adds_only_quantity_increase_and_ignores_existing_copies(self):
        store = CollectionImportStore(self.root / "imports.json")
        existing = [{
            "Name": "Abrade", "Quantity": "2", "Scryfall Oracle ID": "oracle-a",
            "Scryfall ID": "existing-printing",
        }]

        first = prepare_upload(b"Name,Quantity\nAbrade,5\n", self.bulk, mode="bulk")
        added = store.add(first, existing_rows=existing)

        self.assertEqual(added["added_copies"], 3)
        self.assertEqual(added["already_present_copies"], 2)
        self.assertEqual([row["Quantity"] for row in store.imported_rows()], ["3"])
        self.assertFalse(store.add(first, existing_rows=existing)["added"])

        changed_export = prepare_upload(
            b"Name,Quantity\nAbrade,5\nIsland,2\n", self.bulk, mode="bulk"
        )
        added = store.add(changed_export, existing_rows=existing)

        self.assertEqual(added["added_copies"], 2)
        self.assertEqual(added["already_present_copies"], 5)
        self.assertEqual(
            [(row["Name"], row["Quantity"]) for row in store.imported_rows()],
            [("Abrade", "3"), ("Island", "2")],
        )

    def test_new_bulk_snapshot_with_no_increase_does_not_add_cards_twice(self):
        store = CollectionImportStore(self.root / "imports.json")
        existing = [{"Name": "Abrade", "Quantity": "2", "Scryfall Oracle ID": "oracle-a"}]
        first = prepare_upload(b"Name,Quantity\nAbrade,3\n", self.bulk, mode="bulk")
        store.add(first, existing_rows=existing)

        reformatted_export = prepare_upload(
            b"Quantity;Name\r\n3;Abrade\r\n", self.bulk, mode="bulk"
        )
        added = store.add(reformatted_export, existing_rows=existing)

        self.assertEqual(added["added_copies"], 0)
        self.assertEqual(added["already_present_copies"], 3)
        self.assertEqual([row["Quantity"] for row in store.imported_rows()], ["1"])

    def test_new_set_upload_adds_all_copies_even_when_the_card_is_already_owned(self):
        store = CollectionImportStore(self.root / "imports.json")
        existing = [{"Name": "Abrade", "Quantity": "2", "Scryfall Oracle ID": "oracle-a"}]
        source = b"Name,Quantity\nAbrade,3\n"
        prepared = prepare_upload(source, self.bulk, mode="new_set")

        added = store.add(prepared, existing_rows=existing)

        self.assertEqual(added["added_copies"], 3)
        self.assertEqual(added["already_present_copies"], 0)
        self.assertTrue(added["added"])
        self.assertFalse(store.add(prepared, existing_rows=existing)["added"])
        self.assertEqual([row["Quantity"] for row in store.imported_rows()], ["3"])

    def test_new_set_reimport_recovers_copies_skipped_by_prior_bulk_update(self):
        store = CollectionImportStore(self.root / "imports.json")
        existing = [{"Name": "Abrade", "Quantity": "2", "Scryfall Oracle ID": "oracle-a"}]
        source = b"Name,Quantity\nAbrade,3\n"
        bulk_update = prepare_upload(source, self.bulk, mode="bulk")
        self.assertEqual(store.add(bulk_update, existing_rows=existing)["added_copies"], 1)

        new_set = prepare_upload(source, self.bulk, mode="new_set")
        recovered = store.add(new_set, existing_rows=existing)

        self.assertEqual(recovered["added_copies"], 2)
        self.assertEqual(recovered["already_present_copies"], 0)
        self.assertTrue(recovered["added"])
        self.assertFalse(store.add(new_set, existing_rows=existing)["added"])
        self.assertEqual(sum(int(row["Quantity"]) for row in store.imported_rows()), 3)

    def test_unknown_and_ambiguous_cards_are_reported_without_creating_partial_deck(self):
        source = b"Name,Quantity\nAbrade,1\nMissing Card,1\n"
        result = prepare_upload(source, self.bulk, mode="deck", deck_name="Incomplete Scan")
        self.assertEqual(result["summary"]["unmatched_rows"], 1)
        self.assertIsNone(result["deck"])
        self.assertEqual(result["unmatched"][0]["Card Name"], "Missing Card")
        self.assertFalse(result["can_create_deck"])

    def test_ambiguous_name_is_not_guessed_for_a_deck_scan(self):
        records = json.loads(self.bulk.read_text(encoding="utf-8"))
        duplicate = dict(records[0], id="different-printing", oracle_id="oracle-ambiguous")
        records.append(duplicate)
        ambiguous_bulk = self.root / "ambiguous.json"
        ambiguous_bulk.write_text(json.dumps(records), encoding="utf-8")
        result = prepare_upload(
            b"Name,Quantity\nAbrade,1\n", ambiguous_bulk,
            mode="deck", deck_name="Ambiguous deck scan",
        )
        self.assertIsNone(result["deck"])
        self.assertIn("Ambiguous name", result["unmatched"][0]["Reason"])

    def test_exact_printing_id_resolves_ambiguous_bulk_name(self):
        records = json.loads(self.bulk.read_text(encoding="utf-8"))
        records.append(dict(records[0], id="other-printing", oracle_id="oracle-other"))
        ambiguous_bulk = self.root / "ambiguous-printings.json"
        ambiguous_bulk.write_text(json.dumps(records), encoding="utf-8")
        printing = dict(
            records[0], id="exact-printing", set="SOA", collector_number="37",
            name="Abrade",
        )
        calls = []

        def find_printing(print_id):
            calls.append(print_id)
            return printing

        result = prepare_upload(
            b"Name,Quantity,Set code,Collector number,Scryfall ID\n"
            b"Abrade,1,SOA,37,exact-printing\n",
            ambiguous_bulk, mode="bulk", printing_lookup=find_printing,
        )

        self.assertEqual(calls, ["exact-printing"])
        self.assertEqual(result["summary"]["unmatched_rows"], 0)
        self.assertEqual(result["rows"][0]["Scryfall Match Method"], "exact Scryfall printing ID")
        self.assertEqual(result["rows"][0]["Scryfall Oracle ID"], "oracle-a")

    def test_archidekt_export_fields_match_exact_printing(self):
        records = json.loads(self.bulk.read_text(encoding="utf-8"))
        records.append(dict(records[0], id="other-printing", oracle_id="oracle-other"))
        ambiguous_bulk = self.root / "archidekt-ambiguous.json"
        ambiguous_bulk.write_text(json.dumps(records), encoding="utf-8")
        printing = dict(
            records[0],
            id="archidekt-print", set="SOA", collector_number="37",
        )
        result = prepare_upload(
            b"Quantity,Name,Edition Code,Collector Number,Scryfall ID,Finish\n"
            b"2,Abrade,SOA,37,archidekt-print,Nonfoil\n",
            ambiguous_bulk, mode="new_set", printing_lookup=lambda print_id: printing,
        )

        row = result["rows"][0]
        self.assertEqual(result["summary"]["unmatched_rows"], 0)
        self.assertEqual(row["Quantity"], "2")
        self.assertEqual(row["Edition Code"], "SOA")
        self.assertEqual(row["Collector Number"], "37")
        self.assertEqual(row["Scryfall Match Method"], "exact Scryfall printing ID")

    def test_archidekt_edition_code_and_collector_number_resolve_ambiguous_names(self):
        records = json.loads(self.bulk.read_text(encoding="utf-8"))
        records.append(dict(records[0], id="other-printing", oracle_id="oracle-other"))
        ambiguous_bulk = self.root / "archidekt-ambiguous-set.json"
        ambiguous_bulk.write_text(json.dumps(records), encoding="utf-8")
        printing = dict(records[0], id="resolved-print", set="SOA", collector_number="37")
        calls = []

        def find_printing(print_id):
            calls.append(print_id)
            return printing

        result = prepare_upload(
            b"Quantity,Name,Edition Code,Collector Number\n2,Abrade,SOA,37\n",
            ambiguous_bulk, mode="new_set", printing_lookup=find_printing,
        )

        self.assertEqual(calls, ["set:SOA:37"])
        self.assertEqual(result["summary"]["unmatched_rows"], 0)
        self.assertEqual(result["rows"][0]["Scryfall Match Method"], "exact set and collector number")

    def test_exact_printing_id_can_import_tokens_missing_from_oracle_bulk(self):
        token = {
            "id": "soldier-print", "name": "Soldier", "set": "TMSH",
            "collector_number": "3", "layout": "token", "type_line": "Token Creature — Soldier",
            "oracle_text": "", "colors": [], "color_identity": [], "cmc": 0,
            "keywords": [], "legalities": {},
        }
        result = prepare_upload(
            b"Card Name,English Name,Set Code,Collector Number,Quantity,Scryfall ID\n"
            b"Soldier,Soldier,TMSH,3,1,soldier-print\n",
            self.bulk, mode="new_set", printing_lookup=lambda print_id: token,
        )

        self.assertEqual(result["summary"]["unmatched_rows"], 0)
        self.assertEqual(result["rows"][0]["Oracle Name"], "Soldier")
        self.assertEqual(result["rows"][0]["Type Line"], "Token Creature — Soldier")
        self.assertEqual(result["rows"][0]["Scryfall Match Method"], "exact Scryfall printing ID")

    def test_exact_printing_id_rejects_mismatched_metadata(self):
        wrong_card = {
            "id": "wrong-print", "name": "Island", "set": "SOA",
            "collector_number": "37", "type_line": "Basic Land — Island",
        }
        result = prepare_upload(
            b"Name,Quantity,Set code,Collector number,Scryfall ID\n"
            b"Unknown,1,SOA,37,wrong-print\n",
            self.bulk, mode="bulk", printing_lookup=lambda print_id: wrong_card,
        )

        self.assertEqual(result["summary"]["unmatched_rows"], 1)
        self.assertEqual(result["unmatched"][0]["Card Name"], "Unknown")

    def test_bad_headers_and_nonpositive_quantities_are_rejected(self):
        with self.assertRaisesRegex(ValueError, "card name"):
            prepare_upload(b"Quantity,Set code\n1,TST\n", self.bulk, mode="bulk")
        with self.assertRaisesRegex(ValueError, "positive whole number"):
            prepare_upload(b"Name,Quantity\nAbrade,0\n", self.bulk, mode="bulk")

    def test_store_rejects_malformed_existing_data_without_overwriting_it(self):
        path = self.root / "imports.json"
        path.write_text("not json", encoding="utf-8")
        store = CollectionImportStore(path)
        with self.assertRaisesRegex(ValueError, "invalid"):
            store.imported_rows()
        self.assertEqual(path.read_text(encoding="utf-8"), "not json")

    def test_removing_scanned_deck_releases_reservation_but_keeps_imported_cards(self):
        store = CollectionImportStore(self.root / "imports.json")
        prepared = prepare_upload(b"Name,Quantity\nAbrade,2\n", self.bulk, mode="deck", deck_name="Friday Deck")
        store.add(prepared)

        result = store.remove_scanned_deck("friday deck")

        self.assertTrue(result["removed"])
        self.assertEqual(store.scanned_decks(), [])
        self.assertEqual(len(store.imported_rows()), 1)
        self.assertEqual(store.imported_rows()[0]["Quantity"], "2")

    def test_different_scan_cannot_reuse_an_existing_deck_name(self):
        store = CollectionImportStore(self.root / "imports.json")
        store.add(prepare_upload(b"Name,Quantity\nAbrade,2\n", self.bulk, mode="deck", deck_name="Friday Deck"))
        with self.assertRaisesRegex(ValueError, "already exists"):
            store.add(prepare_upload(b"Name,Quantity\nAbrade,3\n", self.bulk, mode="deck", deck_name="Friday Deck"))


if __name__ == "__main__":
    unittest.main()
