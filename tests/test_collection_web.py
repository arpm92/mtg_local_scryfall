import csv
import base64
import json
import tempfile
import unittest
from http.server import ThreadingHTTPServer
from pathlib import Path
from threading import Thread
from urllib.error import HTTPError
from urllib.request import Request, urlopen
from unittest.mock import patch

import collection_web as web
from collection_database import CollectionDatabase
from codex_chat import CodexChat


class CollectionWebTests(unittest.TestCase):
    def setUp(self):
        self.tempdir = tempfile.TemporaryDirectory()
        self.root = Path(self.tempdir.name)

    def tearDown(self):
        self.tempdir.cleanup()

    def test_card_dialog_close_handler_is_scoped_to_its_button(self):
        app_script = (Path(web.ROOT) / "web" / "app.js").read_text(encoding="utf-8")

        self.assertIn("$('#card-dialog .dialog-close').addEventListener('click'", app_script)

    def test_deck_proxy_controls_ribbon_build_status_and_export(self):
        app_script = (Path(web.ROOT) / "web" / "app.js").read_text(encoding="utf-8")
        styles = (Path(web.ROOT) / "web" / "styles.css").read_text(encoding="utf-8")
        index = (Path(web.ROOT) / "web" / "index.html").read_text(encoding="utf-8")

        self.assertIn('id="deck-proxy-toggle"', app_script)
        self.assertIn('class="deck-proxy-ribbon">PROXY</span>', app_script)
        self.assertIn("!isProxyCard(name)", app_script)
        self.assertIn("isProxyCard(name)) && Number(count) > 0", app_script)
        self.assertIn("/api/decks/proxies", app_script)
        self.assertIn('id="export-proxy-cards"', index)
        self.assertIn(".deck-proxy-ribbon", styles)

    def test_deck_submission_preserves_only_proxy_flags_for_cards_in_deck(self):
        deck = web.deck_from_submission({
            "name": "Proxy fixture", "format": "legacy", "main": {"Abrade": 2},
            "proxy_cards": {"Abrade": True, "Missing Card": True, "Other": False},
        })

        self.assertEqual(deck["proxy_cards"], {"Abrade": True})

    def test_collection_has_legendary_creature_commander_filter(self):
        index = (Path(web.ROOT) / "web" / "index.html").read_text(encoding="utf-8")
        app_script = (Path(web.ROOT) / "web" / "app.js").read_text(encoding="utf-8")

        self.assertIn('id="commander-filter"', index)
        self.assertIn('<option value="legendary-creature">Legendary creatures</option>', index)
        self.assertIn("commander === 'legendary-creature' && !isLegendaryCreature(card)", app_script)
        self.assertIn("typeLine.includes('legendary') && typeLine.includes('creature')", app_script)
        self.assertIn("if (key === 'legendarycreature') return isLegendaryCreature(card)", app_script)

    def test_import_dialog_exposes_latest_import_undo(self):
        index = (Path(web.ROOT) / "web" / "index.html").read_text(encoding="utf-8")
        app_script = (Path(web.ROOT) / "web" / "app.js").read_text(encoding="utf-8")

        self.assertIn('id="undo-last-import"', index)
        self.assertIn("/api/import/latest", app_script)
        self.assertIn("/api/import/undo", app_script)

    def test_import_dialog_records_storage_location_and_card_details_show_sources(self):
        index = (Path(web.ROOT) / "web" / "index.html").read_text(encoding="utf-8")
        app_script = (Path(web.ROOT) / "web" / "app.js").read_text(encoding="utf-8")

        self.assertIn('id="import-storage-location"', index)
        self.assertIn("sourceFile: file.name", app_script)
        self.assertIn("storageLocation: $('#import-storage-location').value.trim()", app_script)
        self.assertIn("Where to find it", app_script)
        self.assertIn("availability.builtDeckLocations", app_script)
        self.assertIn("Assembled with physical cards", app_script)

    def test_deck_primer_displays_synergy_engine_details(self):
        app_script = (Path(web.ROOT) / "web" / "app.js").read_text(encoding="utf-8")

        self.assertIn("const engineDetails = report.engine_details || []", app_script)
        self.assertIn("report.engine_heading || 'Synergy engine'", app_script)
        self.assertIn("report.connive_opening_estimate", app_script)
        self.assertIn("Opening hand estimate", app_script)
        self.assertIn("report.sideboard_strategy", app_script)

    def test_legacy_format_is_exposed_in_builder_battles_and_api_rules(self):
        handler = web.make_handler({}, architect=web.load_architect())
        server = ThreadingHTTPServer(("127.0.0.1", 0), handler)
        thread = Thread(target=server.serve_forever, daemon=True)
        thread.start()
        try:
            with urlopen("http://127.0.0.1:{}/api/formats".format(server.server_port)) as response:
                formats = json.loads(response.read())
        finally:
            server.shutdown()
            server.server_close()
            thread.join(timeout=2)
        self.assertEqual(formats["legacy"]["main_min_size"], 60)
        index = (Path(web.ROOT) / "web" / "index.html").read_text(encoding="utf-8")
        app_script = (Path(web.ROOT) / "web" / "app.js").read_text(encoding="utf-8")
        self.assertIn('<option value="legacy">Legacy</option>', index)
        self.assertIn("'legacy'", app_script)

    def test_saved_deck_compatibility_uses_each_format_validator(self):
        deck = {
            "name": "Green counters",
            "format": "legacy",
            "main": {"Owned Common Creature": 4, "Forest": 56},
            "sideboard": {},
            "commanders": {},
        }
        cards = [
            {"name": "Owned Common Creature", "quantity": 4, "type_line": "Creature",
             "oracle_text": "", "legalities": {"commander": "not_legal", "pauper": "legal",
             "standard": "not_legal", "legacy": "legal"}},
            {"name": "Forest", "quantity": 60, "type_line": "Basic Land — Forest",
             "oracle_text": "", "legalities": {"commander": "legal", "pauper": "legal",
             "standard": "legal", "legacy": "legal"}},
        ]

        compatible = web.deck_compatible_formats(deck, cards, web.load_architect())

        self.assertEqual(compatible, ["pauper", "legacy"])

    def test_commander_deck_is_not_misclassified_as_a_60_card_format(self):
        deck = {
            "name": "Commander fixture",
            "format": "commander",
            "main": {"Forest": 99},
            "sideboard": {},
            "commanders": {"Owned Commander": 1},
        }
        cards = [
            {"name": "Forest", "quantity": 99, "type_line": "Basic Land — Forest",
             "oracle_text": "", "color_identity": [], "legalities": {"commander": "legal", "pauper": "legal",
             "standard": "legal", "legacy": "legal"}},
            {"name": "Owned Commander", "quantity": 1, "type_line": "Legendary Creature — Human",
             "oracle_text": "", "color_identity": [], "legalities": {"commander": "legal", "pauper": "not_legal",
             "standard": "not_legal", "legacy": "legal"}},
        ]

        compatible = web.deck_compatible_formats(deck, cards, web.load_architect())

        self.assertEqual(compatible, ["commander"])

    def test_decks_view_has_create_button_and_format_subsections(self):
        index = (Path(web.ROOT) / "web" / "index.html").read_text(encoding="utf-8")
        app_script = (Path(web.ROOT) / "web" / "app.js").read_text(encoding="utf-8")
        stylesheet = (Path(web.ROOT) / "web" / "styles.css").read_text(encoding="utf-8")

        self.assertIn('id="create-deck"', index)
        self.assertIn('id="deck-lobby"', index)
        self.assertIn('id="back-to-decks"', index)
        self.assertIn('data-lobby-view="list"', index)
        self.assertIn('id="mtgprint-remaining-cards"', index)
        self.assertIn("compatible_formats", app_script)
        self.assertIn("saved-deck-format-section", app_script)
        self.assertIn("$('#create-deck').addEventListener('click', createNewDeck)", app_script)
        self.assertIn("#deck-editor { scroll-margin-top:", stylesheet)
        self.assertIn('id="validate-deck"', index)
        self.assertIn('id="save-deck"', index)
        self.assertIn('id="deck-validation"', index)
        self.assertIn("allocation_report", app_script)
        self.assertIn("data-built-deck", app_script)
        self.assertIn("/api/decks/built", app_script)
        self.assertIn("showDeckEditor()", app_script)
        self.assertIn("state.all.find(card => card.name === faceName)", app_script)
        self.assertIn("openRemainingCardsInMtgPrint", app_script)
        self.assertIn("checks[buildEntryKey(section, name)]", app_script)
        self.assertIn("lines.join('\\n')", app_script)
        self.assertIn('id="proxy-print-dialog"', index)
        self.assertIn('id="proxy-print-list"', index)
        self.assertIn("function copyProxyPrintList()", app_script)
        self.assertIn("function downloadProxyPrintList()", app_script)

    def test_validation_results_render_as_card_note_location_table(self):
        app_script = (Path(web.ROOT) / "web" / "app.js").read_text(encoding="utf-8")
        stylesheet = (Path(web.ROOT) / "web" / "styles.css").read_text(encoding="utf-8")

        self.assertIn('<th scope="col">Card</th>', app_script)
        self.assertIn('<th scope="col">Note</th>', app_script)
        self.assertIn('<th scope="col">Where found</th>', app_script)
        self.assertNotIn("deck-validation-errors", app_script)
        self.assertIn(".validation-results-table", stylesheet)
        self.assertIn(".validation-location", stylesheet)
        self.assertIn("$('#save-deck').disabled = !hasCards", app_script)

    def test_scanned_decks_can_select_a_format_and_commander_from_the_scan(self):
        index = (Path(web.ROOT) / "web" / "index.html").read_text(encoding="utf-8")
        app_script = (Path(web.ROOT) / "web" / "app.js").read_text(encoding="utf-8")

        self.assertIn('<select id="deck-format">', index)
        self.assertIn('id="scanned-commander"', index)
        self.assertIn("function chooseScannedCommander(name)", app_script)
        self.assertIn("source_scanned_name: state.deckInfo.name", app_script)
        self.assertIn("function onDeckFormatChange()", app_script)

    def test_scanned_commander_is_selected_from_card_details(self):
        index = (Path(web.ROOT) / "web" / "index.html").read_text(encoding="utf-8")
        app_script = (Path(web.ROOT) / "web" / "app.js").read_text(encoding="utf-8")

        self.assertIn('id="card-dialog"', index)
        self.assertIn('id="scanned-commander-toggle"', app_script)
        self.assertIn("data-commander-card=", app_script)
        self.assertIn("chooseScannedCommander(toggle.checked ? toggle.dataset.commanderCard : '')", app_script)

    def test_loading_a_saved_deck_refreshes_and_renders_its_validation(self):
        app_script = (Path(web.ROOT) / "web" / "app.js").read_text(encoding="utf-8")

        self.assertIn("async function checkSavedDeck(deck)", app_script)
        self.assertIn("fetch('/api/decks/validate'", app_script)
        self.assertIn("checkSavedDeck(deck)", app_script)
        self.assertIn("renderDeckValidation(result.validation)", app_script)

    def test_saved_deck_list_shows_validation_and_primer_availability(self):
        app_script = (Path(web.ROOT) / "web" / "app.js").read_text(encoding="utf-8")

        self.assertIn("deck.validation?.valid", app_script)
        self.assertIn("deck.report?.primary_objective", app_script)
        self.assertIn("Validation passed", app_script)
        self.assertIn("Primer available", app_script)

    def test_scanned_deck_format_analysis_uses_owned_card_legality(self):
        architect = web.load_architect()
        cards = [{"name": "Forest", "quantity": 60, "type_line": "Basic Land — Forest",
                  "oracle_text": "", "legalities": {"pauper": "legal", "legacy": "legal"}}]
        deck = {"name": "Forest scan", "format": "scanned", "main": {"Forest": 60},
                "sideboard": {}, "commanders": {}}

        compatible = web.deck_compatible_formats(deck, cards, architect)

        self.assertIn("pauper", compatible)
        self.assertIn("legacy", compatible)
        self.assertEqual(deck["format_analysis"]["commander_candidates"], [])

    def test_scanned_commander_analysis_suggests_only_a_valid_in_scan_commander(self):
        architect = web.load_architect()
        cards = [
            {"name": "Forest", "quantity": 99, "type_line": "Basic Land — Forest",
             "oracle_text": "", "color_identity": [], "legalities": {"commander": "legal"}},
            {"name": "Sylvan Leader", "quantity": 1, "type_line": "Legendary Creature — Elf",
             "oracle_text": "", "color_identity": ["G"], "legalities": {"commander": "legal"}},
        ]
        deck = {"name": "Forest Commander scan", "format": "scanned",
                "main": {"Forest": 99, "Sylvan Leader": 1}, "sideboard": {}, "commanders": {}}

        compatible = web.deck_compatible_formats(deck, cards, architect)

        self.assertIn("commander", compatible)
        self.assertEqual(deck["format_analysis"]["commander_candidates"], ["Sylvan Leader"])

    def test_scanned_reservation_is_not_double_counted_during_validation(self):
        architect = web.load_architect()
        cards = [{"name": "Forest", "quantity": 60, "type_line": "Basic Land — Forest",
                  "oracle_text": "", "legalities": {"pauper": "legal"}}]
        scanned = {"name": "Forest scan", "format": "scanned", "main": {"Forest": 60},
                   "sideboard": {}, "commanders": {}}
        deck = {"name": "Forest scan", "format": "pauper", "source_scanned_name": "Forest scan",
                "main": {"Forest": 60}, "sideboard": {}, "commanders": {}}

        result = web.validate_deck_allocations(deck, cards, [scanned], architect)

        self.assertTrue(result["valid"], result["errors"])

    def test_validation_reports_shared_cards_and_reserved_deck_locations(self):
        architect = web.load_architect()
        cards = [
            {"name": "Owned Common Creature", "quantity": 2, "type_line": "Creature",
             "oracle_text": "", "legalities": {"pauper": "legal", "legacy": "legal"}},
            {"name": "Forest", "quantity": 60, "type_line": "Basic Land — Forest",
             "oracle_text": "", "legalities": {"pauper": "legal", "legacy": "legal"}},
        ]
        deck = {"name": "Green counters", "format": "pauper",
                "main": {"Owned Common Creature": 2, "Forest": 58},
                "sideboard": {}, "commanders": {}}
        other = {"name": "Shang-Chi counters", "format": "legacy",
                 "main": {"Owned Common Creature": 1, "Forest": 59},
                 "sideboard": {}, "commanders": {}}

        result = web.validate_deck_allocations(deck, cards, [other], architect)

        self.assertFalse(result["valid"])
        self.assertEqual(result["allocation_report"], [{
            "card_name": "Owned Common Creature", "needed": 2, "owned": 2,
            "reserved_elsewhere": 1, "available": 1, "shortage": 1,
            "locations": [{"deck": "Shang-Chi counters", "copies": 1, "built_with_cards": False}],
        }])

    def test_proposed_deck_keeps_format_validity_separate_from_owned_quantity(self):
        architect = web.load_architect()
        cards = [
            {"name": "Owned Common Creature", "quantity": 1, "type_line": "Creature",
             "oracle_text": "", "legalities": {"legacy": "legal"}},
            {"name": "Forest", "quantity": 60, "type_line": "Basic Land — Forest",
             "oracle_text": "", "legalities": {"legacy": "legal"}},
        ]
        deck = {"name": "Quantity Proposal", "format": "legacy", "ownership_mode": "proposal",
                "main": {"Owned Common Creature": 4, "Forest": 56}, "sideboard": {}, "commanders": {}}

        result = web.validate_deck_allocations(deck, cards, [], architect)

        self.assertTrue(result["valid"], result["errors"])
        self.assertFalse(result["collection_complete"])
        self.assertEqual(result["allocation_report"][0]["shortage"], 3)

    def test_unowned_scryfall_catalog_cards_validate_and_keep_missing_quantity_visible(self):
        architect = web.load_architect()
        cards = [{"name": "Forest", "quantity": 60, "type_line": "Basic Land — Forest",
                  "oracle_text": "", "legalities": {"pauper": "legal"}}]
        catalog_card = {
            "name": "Catalog Goblin", "quantity": 0, "type_line": "Creature — Goblin",
            "oracle_text": "Haste", "mana_cost": "{R}", "mana_value": 1,
            "colors": ["R"], "color_identity": ["R"], "keywords": ["Haste"],
            "legalities": {"pauper": "legal"}, "image_uris": {}, "scryfall_uri": "https://scryfall.com/card/test/1",
        }
        deck = {
            "name": "Purchase Proposal", "format": "pauper", "ownership_mode": "proposal",
            "main": {"Catalog Goblin": 4, "Forest": 56}, "sideboard": {}, "commanders": {},
            "card_catalog": [catalog_card],
        }

        result = web.validate_deck_allocations(deck, cards, [], architect)
        compatible = web.deck_compatible_formats(deck, cards, architect)

        self.assertTrue(result["valid"], result["errors"])
        self.assertFalse(result["collection_complete"])
        missing = next(row for row in result["allocation_report"] if row["card_name"] == "Catalog Goblin")
        self.assertEqual((missing["owned"], missing["available"], missing["shortage"]), (0, 0, 4))
        self.assertIn("pauper", compatible)

    def test_unowned_deck_card_metadata_is_loaded_from_the_local_scryfall_bulk(self):
        bulk = self.root / "oracle.json"
        bulk.write_text(json.dumps([{
            "name": "Catalog Goblin", "type_line": "Creature — Goblin", "oracle_text": "Haste",
            "mana_cost": "{R}", "cmc": 1, "colors": ["R"], "color_identity": ["R"],
            "keywords": ["Haste"], "legalities": {"pauper": "legal"},
            "scryfall_uri": "https://scryfall.com/card/test/1",
            "image_uris": {"normal": "https://cards.scryfall.io/normal/front/test.jpg"},
        }]), encoding="utf-8")
        deck = {"name": "Purchase Proposal", "format": "pauper",
                "main": {"Catalog Goblin": 4}, "sideboard": {}, "commanders": {}}

        added = web.attach_scryfall_catalog(deck, [], bulk)

        self.assertEqual(len(added), 1)
        self.assertEqual(deck["card_catalog"][0]["oracle_text"], "Haste")
        self.assertEqual(deck["card_catalog"][0]["quantity"], 0)

    def test_saved_purchase_proposal_uses_catalog_for_format_display_and_csv_download(self):
        import gzip
        bulk = self.root / "oracle_cards.jsonl.gz"
        record = {
            "name": "Catalog Goblin", "type_line": "Creature — Goblin", "oracle_text": "Haste",
            "mana_cost": "{R}", "cmc": 1, "colors": ["R"], "color_identity": ["R"],
            "keywords": ["Haste"], "legalities": {"pauper": "legal"},
            "scryfall_uri": "https://scryfall.com/card/test/1",
            "image_uris": {"normal": "https://cards.scryfall.io/normal/front/test.jpg"},
        }
        with gzip.open(bulk, "wt", encoding="utf-8") as handle:
            handle.write(json.dumps(record) + "\n")
        cards = [{"name": "Forest", "quantity": 60, "type_line": "Basic Land — Forest",
                  "oracle_text": "", "legalities": {"pauper": "legal", "legacy": "legal"}}]
        output = self.root / "outputs" / "pauper"
        output.mkdir(parents=True)
        (output / "purchase-proposal.json").write_text(json.dumps({
            "name": "Purchase Proposal", "format": "pauper", "ownership_mode": "proposal",
            "main": {"Catalog Goblin": 4, "Forest": 56}, "sideboard": {}, "commanders": {},
        }), encoding="utf-8")
        handler = web.make_handler({}, architect=web.load_architect(), engine_cards=cards, bulk_path=bulk)
        server = ThreadingHTTPServer(("127.0.0.1", 0), handler)
        thread = Thread(target=server.serve_forever, daemon=True)
        thread.start()
        try:
            with patch.object(web, "ROOT", self.root):
                with urlopen("http://127.0.0.1:{}/api/decks".format(server.server_port)) as response:
                    decks = json.loads(response.read())
                deck = next(item for item in decks if item["name"] == "Purchase Proposal")
                self.assertIn("pauper", deck["compatible_formats"])
                self.assertEqual(deck["display_cards"]["Catalog Goblin"]["oracleText"], "Haste")
                self.assertTrue(deck["validation"]["valid"])
                self.assertFalse(deck["validation"]["collection_complete"])
                csv_url = "http://127.0.0.1:{}/api/decks/unowned.csv?format=pauper&name=Purchase%20Proposal".format(server.server_port)
                with urlopen(csv_url) as response:
                    rows = list(csv.DictReader(response.read().decode("utf-8-sig").splitlines()))
                self.assertEqual(rows[0]["Cardmarket import line"], "4 Catalog Goblin")
                self.assertEqual(rows[0]["Oracle text"], "Haste")
                self.assertTrue((output / "purchase-proposal-unowned.csv").is_file())
        finally:
            server.shutdown()
            server.server_close()
            thread.join(timeout=2)

    def test_proposal_bundle_exports_unowned_cards_with_scryfall_oracle_details(self):
        catalog_card = {
            "name": "Catalog Goblin", "quantity": 0, "type_line": "Creature — Goblin",
            "oracle_text": "Haste", "mana_cost": "{R}", "mana_value": 1,
            "scryfall_uri": "https://scryfall.com/card/test/1",
        }
        deck = {
            "name": "Purchase Proposal", "format": "pauper", "ownership_mode": "proposal",
            "main": {"Catalog Goblin": 4, "Forest": 56}, "sideboard": {}, "commanders": {},
            "card_catalog": [catalog_card],
            "validation": {"valid": True, "collection_complete": False, "counts": {"main": 60},
                           "allocation_report": [{"card_name": "Catalog Goblin", "needed": 4,
                                                  "owned": 0, "reserved_elsewhere": 0,
                                                  "available": 0, "shortage": 4, "locations": []}]},
        }

        files = web.load_architect().save_bundle(deck, [], self.root / "outputs")

        csv_path = self.root / "outputs" / "pauper" / "purchase-proposal-unowned.csv"
        self.assertEqual(files.get("unowned_csv"), str(csv_path))
        with csv_path.open(encoding="utf-8-sig", newline="") as handle:
            row = next(csv.DictReader(handle))
        self.assertEqual(row["Card"], "Catalog Goblin")
        self.assertEqual(row["Missing copies"], "4")
        self.assertEqual(row["Oracle text"], "Haste")
        self.assertEqual(row["Scryfall URL"], catalog_card["scryfall_uri"])

    def test_purchase_summary_alone_can_export_missing_cards_csv(self):
        deck = {
            "name": "Owned Inventory Gap", "format": "pauper",
            "main": {"Catalog Goblin": 4}, "sideboard": {}, "commanders": {},
            "card_catalog": [{"name": "Catalog Goblin", "type_line": "Creature — Goblin",
                              "oracle_text": "Haste", "mana_cost": "{R}", "mana_value": 1,
                              "scryfall_uri": "https://scryfall.com/card/test/1"}],
            "ownership_summary": {"cards_to_buy": [{"card": "Catalog Goblin", "deck_count": 4,
                                                        "owned": 0, "to_buy": 4}]},
        }

        files = web.load_architect().save_bundle(deck, [], self.root / "outputs")

        csv_path = self.root / "outputs" / "pauper" / "owned-inventory-gap-unowned.csv"
        self.assertEqual(files.get("unowned_csv"), str(csv_path))
        with csv_path.open(encoding="utf-8-sig", newline="") as handle:
            row = next(csv.DictReader(handle))
        self.assertEqual(row["Cardmarket import line"], "4 Catalog Goblin")

    def test_deck_view_marks_unowned_cards_and_shows_oracle_details(self):
        app_script = (Path(web.ROOT) / "web" / "app.js").read_text(encoding="utf-8")

        self.assertIn("state.deckInfo?.display_cards", app_script)
        self.assertIn("NOT OWNED", app_script)
        self.assertIn("SHORT", app_script)
        self.assertIn("oracleText", app_script)

    def test_deck_lobby_repaints_after_collection_and_supports_custom_cover(self):
        app_script = (Path(web.ROOT) / "web" / "app.js").read_text(encoding="utf-8")

        self.assertIn("renderSavedDecks();\n  return data;", app_script)
        self.assertIn("deckFrontControl(card.name)", app_script)
        self.assertIn("Use as deck front", app_script)
        self.assertIn("if (front) chooseDeckFront(front.checked ? front.dataset.deckFrontCard : '')", app_script)
        self.assertIn("mainNames.includes(deck.front_card)", app_script)
        self.assertIn("front_card: $('#deck-format').value === 'commander' ? '' : state.deckFrontCard", app_script)

    def test_deck_builder_can_filter_available_cards_by_color(self):
        app_script = (Path(web.ROOT) / "web" / "app.js").read_text(encoding="utf-8")
        index_html = (Path(web.ROOT) / "web" / "index.html").read_text(encoding="utf-8")

        self.assertIn('id="deck-color-filter"', index_html)
        for color in ('White', 'Blue', 'Black', 'Red', 'Green', 'Multicolor', 'Colorless'):
            self.assertIn(f">{color}</option>", index_html)
        self.assertIn("deckCardMatchesColor(card, color)", app_script)
        self.assertIn("list(card.colors).map(value => value.toUpperCase())", app_script)
        self.assertIn("colors.includes(color)", app_script)
        self.assertIn("if (color === 'multicolor') return colors.length > 1", app_script)
        self.assertIn("if (color === 'colorless') return colors.length === 0", app_script)
        self.assertIn("$('#deck-color-filter').addEventListener('change', renderDeckBuilder)", app_script)

    def test_deck_builder_groups_available_cards_by_color(self):
        app_script = (Path(web.ROOT) / "web" / "app.js").read_text(encoding="utf-8")
        stylesheet = (Path(web.ROOT) / "web" / "styles.css").read_text(encoding="utf-8")

        self.assertIn("function deckCardColorGroup(card)", app_script)
        self.assertIn("const colorOrder = ['White', 'Blue', 'Black', 'Red', 'Green', 'Multicolor', 'Colorless']", app_script)
        self.assertIn('class="deck-color-group"', app_script)
        self.assertIn(".deck-color-group h3", stylesheet)
        self.assertIn("section === 'commanders' ? 'Commander' : deckTypeCategory(entry.card)", app_script)
        self.assertIn('class="deck-color-subcategory"', app_script)
        self.assertIn('.deck-color-subcategory[data-color-group="R"]', stylesheet)

    def test_deck_submission_preserves_front_card_only_when_it_is_in_the_deck(self):
        deck = web.deck_from_submission({
            "name": "Front Card Fixture", "format": "legacy",
            "main": {"Island": 59, "Mulldrifter": 1}, "front_card": "Mulldrifter",
        })
        self.assertEqual(deck["front_card"], "Mulldrifter")

        deck = web.deck_from_submission({
            "name": "Invalid Front Fixture", "format": "legacy",
            "main": {"Island": 60}, "front_card": "Mulldrifter",
        })
        self.assertEqual(deck["front_card"], "")

        deck = web.deck_from_submission({
            "name": "Commander Front Fixture", "format": "commander",
            "main": {"Island": 99}, "commanders": {"A Commander": 1},
            "front_card": "Island",
        })
        self.assertEqual(deck["front_card"], "")

    def test_deck_submission_preserves_existing_primer_and_forge_evidence(self):
        report = {"primary_objective": "Win through a resilient Angel engine."}
        evidence = {"status": "completed", "completed_games": 10, "wins": 4, "losses": 6}
        history = [{"iteration": 2, "stage": "tested revision"}]

        deck = web.deck_from_submission({
            "name": "Abzan Angel Wardens", "format": "legacy",
            "main": {"Island": 60}, "report": report,
            "forge_evidence": evidence, "optimization_history": history,
        })

        self.assertEqual(deck["report"], report)
        self.assertEqual(deck["forge_evidence"], evidence)
        self.assertEqual(deck["optimization_history"], history)

    def test_analysis_update_preserves_decklist_and_allocation_validation(self):
        architect = web.load_architect()
        decks_dir = self.root / "outputs" / "legacy"
        decks_dir.mkdir(parents=True)
        original = {
            "name": "Analysis Fixture", "format": "legacy",
            "main": {"Forest": 60}, "sideboard": {}, "commanders": {},
            "validation": {"valid": True, "collection_complete": False,
                           "allocation_report": [{"card_name": "Fixture", "shortage": 1}]},
            "report": {"primary_objective": "Old strategy."},
        }
        deck_path = decks_dir / "analysis-fixture.json"
        deck_path.write_text(json.dumps(original), encoding="utf-8")
        report = {"primary_objective": "Updated strategy."}
        evidence = {"status": "completed", "completed_games": 10, "wins": 4, "losses": 6}
        with patch.object(web, "ROOT", self.root):
            server = ThreadingHTTPServer(("127.0.0.1", 0), web.make_handler(
                {"cards": []}, architect=architect,
                engine_cards=[{"name": "Forest", "type_line": "Basic Land — Forest",
                               "quantity": 99, "legalities": {"legacy": "legal"}}],
            ))
            thread = Thread(target=server.serve_forever, daemon=True)
            thread.start()
            try:
                body = json.dumps({
                    "name": original["name"], "format": original["format"],
                    "report": report, "forge_evidence": evidence,
                }).encode("utf-8")
                request = Request(
                    "http://127.0.0.1:{}/api/decks/analysis".format(server.server_port),
                    data=body, headers={"Content-Type": "application/json"},
                )
                with urlopen(request) as response:
                    result = json.loads(response.read())
            finally:
                server.shutdown()
                server.server_close()
                thread.join(timeout=2)

        saved = json.loads(deck_path.read_text(encoding="utf-8"))
        self.assertEqual(result["deck"]["report"], report)
        self.assertEqual(saved["forge_evidence"], evidence)
        self.assertEqual(saved["main"], original["main"])
        self.assertEqual(saved["validation"], original["validation"])

    def test_saving_a_quantity_proposal_skips_reservation_but_keeps_shortage_details(self):
        architect = web.load_architect()
        cards = [
            {"name": "Owned Common Creature", "quantity": 1, "type_line": "Creature",
             "oracle_text": "", "legalities": {"legacy": "legal"}},
            {"name": "Forest", "quantity": 60, "type_line": "Basic Land — Forest",
             "oracle_text": "", "legalities": {"legacy": "legal"}},
        ]
        decks_dir = self.root / "outputs" / "legacy"
        decks_dir.mkdir(parents=True)
        with patch.object(web, "ROOT", self.root):
            server = ThreadingHTTPServer(("127.0.0.1", 0), web.make_handler(
                {"cards": []}, architect=architect, engine_cards=cards
            ))
            thread = Thread(target=server.serve_forever, daemon=True)
            thread.start()
            try:
                body = json.dumps({
                    "name": "Quantity Proposal", "format": "legacy", "ownership_mode": "proposal",
                    "main": {"Owned Common Creature": 4, "Forest": 56},
                    "sideboard": {}, "commanders": {},
                    "report": {"primary_objective": "Preserve a clear testable plan."},
                }).encode("utf-8")
                request = Request("http://127.0.0.1:{}/api/decks".format(server.server_port),
                                  data=body, headers={"Content-Type": "application/json"})
                with urlopen(request) as response:
                    result = json.loads(response.read())
                self.assertTrue(result["deck"]["validation"]["valid"])
                self.assertFalse(result["deck"]["validation"]["collection_complete"])
                saved = json.loads((decks_dir / "quantity-proposal.json").read_text(encoding="utf-8"))
                self.assertEqual(saved["ownership_mode"], "proposal")
                self.assertEqual(saved["validation"]["allocation_report"][0]["shortage"], 3)
            finally:
                server.shutdown()
                server.server_close()
                thread.join(timeout=2)

    def test_validation_shows_current_deck_location_without_double_reserving_it(self):
        architect = web.load_architect()
        cards = [
            {"name": "Owned Common Creature", "quantity": 3, "type_line": "Creature",
             "oracle_text": "", "legalities": {"pauper": "legal"}},
            {"name": "Forest", "quantity": 60, "type_line": "Basic Land — Forest",
             "oracle_text": "", "legalities": {"pauper": "legal"}},
        ]
        deck = {"name": "Green counters", "format": "pauper",
                "main": {"Owned Common Creature": 2, "Forest": 58},
                "sideboard": {}, "commanders": {}}
        other = {"name": "Second deck", "format": "legacy", "built_with_cards": True,
                 "main": {"Owned Common Creature": 1, "Forest": 59},
                 "sideboard": {}, "commanders": {}}

        result = web.validate_deck_allocations(deck, cards, [deck, other], architect)

        self.assertTrue(result["valid"])
        row = next(item for item in result["allocation_report"]
                   if item["card_name"] == "Owned Common Creature")
        self.assertEqual(row["available"], 2)
        self.assertEqual(row["current_deck_copies"], 2)
        self.assertEqual(row["current_deck_name"], "Green counters")
        self.assertEqual(row["locations"], [{"deck": "Second deck", "copies": 1, "built_with_cards": True}])

    def test_validate_deck_endpoint_is_read_only_and_returns_allocation_locations(self):
        architect = web.load_architect()
        cards = [
            {"name": "Owned Common Creature", "quantity": 2, "type_line": "Creature",
             "oracle_text": "", "legalities": {"pauper": "legal", "legacy": "legal"}},
            {"name": "Forest", "quantity": 60, "type_line": "Basic Land — Forest",
             "oracle_text": "", "legalities": {"pauper": "legal", "legacy": "legal"}},
        ]
        decks_dir = self.root / "outputs" / "legacy"
        decks_dir.mkdir(parents=True)
        (decks_dir / "other.json").write_text(json.dumps({
            "name": "Shang-Chi counters", "format": "legacy",
            "main": {"Owned Common Creature": 1, "Forest": 59},
            "sideboard": {}, "commanders": {},
        }), encoding="utf-8")
        with patch.object(web, "ROOT", self.root):
            server = ThreadingHTTPServer(("127.0.0.1", 0), web.make_handler(
                {"cards": []}, architect=architect, engine_cards=cards
            ))
            thread = Thread(target=server.serve_forever, daemon=True)
            thread.start()
            try:
                body = json.dumps({
                    "name": "Green counters", "format": "pauper",
                    "main": {"Owned Common Creature": 2, "Forest": 58},
                    "sideboard": {}, "commanders": {},
                }).encode("utf-8")
                request = Request("http://127.0.0.1:{}/api/decks/validate".format(server.server_port),
                                  data=body, headers={"Content-Type": "application/json"})
                with urlopen(request) as response:
                    result = json.loads(response.read())
                    self.assertEqual(response.status, 200)
                self.assertFalse(result["validation"]["valid"])
                self.assertEqual(result["validation"]["allocation_report"][0]["locations"][0]["deck"],
                                 "Shang-Chi counters")
                self.assertEqual(len(list(decks_dir.glob("*.json"))), 1)
            finally:
                server.shutdown()
                server.server_close()
                thread.join(timeout=2)

    def test_save_keeps_deck_as_proposal_when_collection_has_shortage(self):
        architect = web.load_architect()
        cards = [
            {"name": "Owned Common Creature", "quantity": 2, "type_line": "Creature",
             "oracle_text": "", "legalities": {"pauper": "legal"}},
            {"name": "Forest", "quantity": 60, "type_line": "Basic Land — Forest",
             "oracle_text": "", "legalities": {"pauper": "legal"}},
        ]
        decks_dir = self.root / "outputs" / "legacy"
        decks_dir.mkdir(parents=True)
        (decks_dir / "other.json").write_text(json.dumps({
            "name": "Shang-Chi counters", "format": "legacy",
            "main": {"Owned Common Creature": 1, "Forest": 59},
            "sideboard": {}, "commanders": {},
        }), encoding="utf-8")
        with patch.object(web, "ROOT", self.root):
            server = ThreadingHTTPServer(("127.0.0.1", 0), web.make_handler(
                {"cards": []}, architect=architect, engine_cards=cards
            ))
            thread = Thread(target=server.serve_forever, daemon=True)
            thread.start()
            try:
                body = json.dumps({
                    "name": "Green counters", "format": "pauper",
                    "main": {"Owned Common Creature": 2, "Forest": 58},
                    "sideboard": {}, "commanders": {},
                }).encode("utf-8")
                request = Request("http://127.0.0.1:{}/api/decks".format(server.server_port),
                                  data=body, headers={"Content-Type": "application/json"})
                with urlopen(request) as response:
                    result = json.loads(response.read())
                self.assertEqual(result["deck"]["ownership_mode"], "proposal")
                self.assertFalse(result["validation"]["collection_complete"])
                self.assertEqual(result["validation"]["allocation_report"][0]["locations"], [
                    {"deck": "Shang-Chi counters", "copies": 1, "built_with_cards": False}
                ])
                self.assertTrue((self.root / "outputs" / "pauper").exists())
            finally:
                server.shutdown()
                server.server_close()
                thread.join(timeout=2)

    def test_load_collection_and_cached_images(self):
        csv_path = self.root / "collection.csv"
        fields = ["Name", "Quantity", "Set code", "Set name", "Scryfall Oracle ID",
                  "Oracle Name", "Mana Value", "Colors", "Color Identity", "Type Line", "Scryfall ID"]
        with csv_path.open("w", encoding="utf-8-sig", newline="") as handle:
            writer = csv.DictWriter(handle, fieldnames=fields)
            writer.writeheader()
            writer.writerow({"Name": "Test Card", "Quantity": "3", "Set code": "TST",
                             "Set name": "Test Set", "Scryfall Oracle ID": "oracle-test", "Scryfall ID": "11111111-1111-4111-8111-111111111111",
                             "Oracle Name": "Test Card", "Mana Value": "2.0", "Colors": "U",
                             "Color Identity": "U", "Type Line": "Creature — Wizard"})
            writer.writerow({"Name": "Test Card", "Quantity": "2", "Set code": "ALT",
                             "Set name": "Alternate Set", "Scryfall Oracle ID": "oracle-test", "Scryfall ID": "22222222-2222-4222-8222-222222222222",
                             "Oracle Name": "Test Card", "Mana Value": "2.0", "Colors": "U",
                             "Color Identity": "U", "Type Line": "Creature — Wizard"})
        cache = self.root / "cache"
        cache.mkdir()
        (cache / "oracle_cards.json").write_text(json.dumps([{
            "name": "Test Card", "oracle_id": "oracle-test",
            "image_uris": {"normal": "https://cards.scryfall.io/test.jpg"},
            "legalities": {"standard": "legal", "pauper": "not_legal"},
            "all_parts": [
                {"id": "token-id", "component": "token", "name": "Wizard", "type_line": "Token Creature — Wizard"},
                {"id": "other-id", "component": "combo_piece", "name": "Other Card", "type_line": "Creature — Wizard"},
            ],
        }]), encoding="utf-8")
        payload = web.load_collection(csv_path, cache)
        self.assertEqual(payload["summary"], {"cards": 1, "rows": 2, "copies": 5, "uniqueNames": 1})
        self.assertEqual(payload["cards"][0]["imageUrl"], "https://cards.scryfall.io/normal/front/1/1/11111111-1111-4111-8111-111111111111.jpg")
        self.assertEqual(payload["cards"][0]["scryfallUrl"], "https://scryfall.com/card/11111111-1111-4111-8111-111111111111")
        self.assertEqual(payload["cards"][0]["typeLine"], "Creature — Wizard")
        self.assertEqual(payload["cards"][0]["quantity"], 5)
        self.assertEqual(payload["cards"][0]["setCodes"], ["TST", "ALT"])
        self.assertEqual(len(payload["cards"][0]["printings"]), 2)
        self.assertEqual(payload["cards"][0]["printings"][1]["imageUrl"],
                         "https://cards.scryfall.io/normal/front/2/2/22222222-2222-4222-8222-222222222222.jpg")
        self.assertEqual(payload["cards"][0]["printings"][1]["scryfallUrl"],
                         "https://scryfall.com/card/22222222-2222-4222-8222-222222222222")
        self.assertEqual(payload["cards"][0]["legalities"]["standard"], "legal")
        self.assertEqual([token["name"] for token in payload["cards"][0]["relatedTokens"]], ["Wizard"])

    def test_card_images_uses_faces_for_double_faced_card(self):
        front, back = web.card_images({"card_faces": [
            {"image_uris": {"normal": "front.jpg"}},
            {"image_uris": {"normal": "back.jpg"}},
        ]})
        self.assertEqual((front, back), ("front.jpg", "back.jpg"))

    def test_hand_tester_module_is_served_to_browser(self):
        server = ThreadingHTTPServer(("127.0.0.1", 0), web.make_handler({"cards": []}))
        thread = Thread(target=server.serve_forever, daemon=True)
        thread.start()
        try:
            with urlopen("http://127.0.0.1:{}/hand_tester.js".format(server.server_port)) as response:
                self.assertEqual(response.status, 200)
                self.assertIn("MtgHandTester", response.read().decode("utf-8"))
        finally:
            server.shutdown()
            server.server_close()
            thread.join(timeout=2)

    def test_simulation_stats_module_is_served_to_browser(self):
        server = ThreadingHTTPServer(("127.0.0.1", 0), web.make_handler({"cards": []}))
        thread = Thread(target=server.serve_forever, daemon=True)
        thread.start()
        try:
            with urlopen("http://127.0.0.1:{}/simulation_stats.js".format(server.server_port)) as response:
                self.assertEqual(response.status, 200)
                self.assertIn("MtgSimulationStats", response.read().decode("utf-8"))
        finally:
            server.shutdown()
            server.server_close()
            thread.join(timeout=2)

    def test_deck_export_module_is_served_and_controls_are_available(self):
        server = ThreadingHTTPServer(("127.0.0.1", 0), web.make_handler({"cards": []}))
        thread = Thread(target=server.serve_forever, daemon=True)
        thread.start()
        try:
            with urlopen("http://127.0.0.1:{}/deck_export.js".format(server.server_port)) as response:
                self.assertEqual(response.status, 200)
                self.assertIn("MtgDeckExport", response.read().decode("utf-8"))
        finally:
            server.shutdown()
            server.server_close()
            thread.join(timeout=2)
        index = (web.ROOT / "web" / "index.html").read_text(encoding="utf-8")
        app_script = (web.ROOT / "web" / "app.js").read_text(encoding="utf-8")
        self.assertIn("Moxfield / Archidekt / ManaBox (.txt)", index)
        self.assertIn('id="copy-deck-export"', index)
        self.assertIn("MtgDeckExport.toCsv(deck)", app_script)

    def test_mobile_styles_keep_saved_decks_and_fit_chat_within_phone_width(self):
        stylesheet = (web.ROOT / "web" / "styles.css").read_text(encoding="utf-8")

        self.assertIn("@media (max-width: 1000px)", stylesheet)
        self.assertIn(".saved-deck-group { grid-template-columns: repeat(auto-fill", stylesheet)
        self.assertIn("#saved-decks.is-list .saved-deck-group", stylesheet)
        self.assertIn(".chat-messages { min-height: 34dvh;", stylesheet)
        self.assertIn(".chat-form { grid-template-columns: minmax(0, 1fr) auto;", stylesheet)

    def test_saved_deck_build_checklist_is_available_and_persists_progress(self):
        index = (web.ROOT / "web" / "index.html").read_text(encoding="utf-8")
        app_script = (web.ROOT / "web" / "app.js").read_text(encoding="utf-8")
        stylesheet = (web.ROOT / "web" / "styles.css").read_text(encoding="utf-8")

        self.assertIn('id="build-deck-mode"', index)
        self.assertIn('id="build-deck-progress"', index)
        self.assertIn("data-build-card=", app_script)
        self.assertIn("mtg-deck-build-checks-v1", app_script)
        self.assertIn("cards are physical and collected", app_script)
        self.assertIn(".deck-build-check", stylesheet)

    def test_chat_model_picker_defaults_to_gpt_5_6_luna(self):
        app_script = (web.ROOT / "web" / "app.js").read_text(encoding="utf-8")

        self.assertIn("const DEFAULT_CHAT_MODEL = 'gpt-5.6-luna';", app_script)
        self.assertIn("model.id === DEFAULT_CHAT_MODEL", app_script)

    def _post_simulation(self, decks, submitted):
        outputs = self.root / "outputs"
        for deck in decks:
            directory = outputs / deck["format"]
            directory.mkdir(parents=True, exist_ok=True)
            (directory / (deck["name"].lower().replace(" ", "-") + ".json")).write_text(
                json.dumps(deck), encoding="utf-8"
            )

        class FakeArchitect:
            DEFAULT_FORGE = "/forge"

        with patch.object(web, "ROOT", self.root), patch.object(web, "ForgeSimulationService") as service_type:
            service = service_type.return_value
            service.available.return_value = True
            service.start.return_value = {"id": "a" * 32, "status": "queued"}
            server = ThreadingHTTPServer(("127.0.0.1", 0), web.make_handler(
                {"cards": []}, architect=FakeArchitect(), engine_cards=[]
            ))
            thread = Thread(target=server.serve_forever, daemon=True)
            thread.start()
            try:
                body = json.dumps(submitted).encode("utf-8")
                request = Request(
                    "http://127.0.0.1:{}/api/simulations".format(server.server_port),
                    data=body,
                    headers={"Content-Type": "application/json"},
                )
                try:
                    with urlopen(request) as response:
                        return response.status, json.loads(response.read()), service
                except HTTPError as error:
                    return error.code, json.loads(error.read()), service
            finally:
                server.shutdown()
                server.server_close()
                thread.join(timeout=2)

    def test_battle_endpoint_starts_valid_same_format_constructed_pairs(self):
        for format_name in ("pauper", "standard", "legacy"):
            with self.subTest(format=format_name):
                deck_a = {"name": "Deck A", "format": format_name, "main": {"Card A": 60}}
                deck_b = {"name": "Deck B", "format": format_name, "main": {"Card B": 60}}
                status, result, service = self._post_simulation(
                    [deck_a, deck_b],
                    {"mode": "battle", "format": format_name, "deckA": "Deck A", "deckB": "Deck B", "games": 2},
                )
                self.assertEqual(status, 202)
                self.assertEqual(result["status"], "queued")
                service.start.assert_called_once_with(deck_a, [deck_b], 2)

    def test_battle_endpoint_rejects_missing_and_mismatched_decks(self):
        deck_a = {"name": "Deck A", "format": "pauper", "main": {"Card A": 60}}
        standard = {"name": "Deck B", "format": "standard", "main": {"Card B": 60}}
        cases = (
            ([deck_a], {"mode": "battle", "format": "pauper", "deckA": "Deck A", "deckB": "Missing"}),
            ([deck_a, standard], {"mode": "battle", "format": "pauper", "deckA": "Deck A", "deckB": "Deck B"}),
        )
        for decks, submitted in cases:
            with self.subTest(submitted=submitted):
                status, result, service = self._post_simulation(decks, submitted)
                self.assertEqual(status, 400)
                self.assertIn("saved", result["error"].casefold())
                service.start.assert_not_called()

    def test_battle_endpoint_rejects_commander_pairwise_route(self):
        decks = [
            {"name": name, "format": "commander", "main": {"Card": 99}, "commanders": {"Leader": 1}}
            for name in ("Deck A", "Deck B")
        ]
        status, result, service = self._post_simulation(
            decks,
            {"mode": "battle", "format": "commander", "deckA": "Deck A", "deckB": "Deck B"},
        )
        self.assertEqual(status, 400)
        self.assertIn("commander", result["error"].casefold())
        service.start.assert_not_called()

    def test_existing_commander_simulation_still_requires_three_opponents(self):
        names = ("Primary", "Opponent One", "Opponent Two", "Opponent Three")
        decks = [
            {"name": name, "format": "commander", "main": {"Card": 99}, "commanders": {"Leader": 1}}
            for name in names
        ]
        status, result, service = self._post_simulation(
            decks,
            {"format": "commander", "deckName": "Primary",
             "opponents": list(names[1:]), "games": 4},
        )
        self.assertEqual(status, 202)
        self.assertEqual(result["status"], "queued")
        self.assertEqual(service.start.call_args.args[0]["name"], "Primary")
        self.assertEqual([item["name"] for item in service.start.call_args.args[1]], list(names[1:]))

    def test_printing_images_use_exact_card_uuid_and_reject_invalid_identifiers(self):
        front, back = web.printing_image_urls("33333333-3333-4333-8333-333333333333")
        self.assertEqual(front, "https://cards.scryfall.io/normal/front/3/3/33333333-3333-4333-8333-333333333333.jpg")
        self.assertEqual(back, "https://cards.scryfall.io/normal/back/3/3/33333333-3333-4333-8333-333333333333.jpg")
        self.assertEqual(web.printing_image_urls("not-a-scryfall-id"), ("", ""))

    def test_missing_collection_is_rejected(self):
        with self.assertRaisesRegex(ValueError, "not found"):
            web.choose_collection(self.root / "missing.csv")

    def test_archive_saved_deck_moves_complete_bundle_to_trash(self):
        output = self.root / "outputs"
        directory = output / "standard"
        directory.mkdir(parents=True)
        slug = "test-deck"
        (directory / (slug + ".json")).write_text(json.dumps({
            "name": "Test Deck", "format": "standard", "main": {}
        }), encoding="utf-8")
        (directory / (slug + ".dck")).write_text("[Main]\n", encoding="utf-8")
        (directory / (slug + "-report.md")).write_text("# Test Deck\n", encoding="utf-8")
        result = web.archive_saved_deck("standard", "Test Deck", output)
        self.assertEqual(len(result["moved"]), 3)
        self.assertFalse((directory / (slug + ".json")).exists())
        self.assertTrue(Path(result["trash"]).is_dir())

    def test_archive_saved_legacy_deck_moves_complete_bundle_to_trash(self):
        output = self.root / "outputs"
        directory = output / "legacy"
        directory.mkdir(parents=True)
        (directory / "old-legal.json").write_text(json.dumps({
            "name": "Old Legal", "format": "legacy", "main": {"Island": 60}
        }), encoding="utf-8")
        result = web.archive_saved_deck("legacy", "Old Legal", output)
        self.assertEqual(len(result["moved"]), 1)
        self.assertFalse((directory / "old-legal.json").exists())

    def test_network_handler_requires_basic_auth_except_healthcheck(self):
        handler = web.make_handler({}, auth_username="tester", auth_password="a-strong-test-password")
        server = ThreadingHTTPServer(("127.0.0.1", 0), handler)
        thread = Thread(target=server.serve_forever, daemon=True)
        thread.start()
        base = "http://127.0.0.1:{}".format(server.server_port)
        try:
            with self.assertRaises(HTTPError) as error:
                urlopen(base + "/api/collection")
            self.assertEqual(error.exception.code, 401)
            request = Request(base + "/api/collection", headers={
                "Authorization": "Basic dGVzdGVyOmEtc3Ryb25nLXRlc3QtcGFzc3dvcmQ="
            })
            with urlopen(request) as response:
                self.assertEqual(response.status, 200)
            with urlopen(base + "/healthz") as response:
                self.assertEqual(json.loads(response.read()), {"ok": True})
        finally:
            server.shutdown()
            server.server_close()
            thread.join(timeout=2)

    def test_chat_endpoint_uses_server_bridge(self):
        class FakeChat:
            def status(self):
                return {"available": True, "message": "connected"}

            def ask(self, request, saved_decks, cards, model=None):
                self.received = (request["message"], cards)
                return "A grounded suggestion."

        chat = FakeChat()
        server = ThreadingHTTPServer(("127.0.0.1", 0), web.make_handler({"cards": [{"name": "Owned Card"}]}, chat=chat))
        thread = Thread(target=server.serve_forever, daemon=True)
        thread.start()
        base = "http://127.0.0.1:{}".format(server.server_port)
        try:
            with urlopen(base + "/api/chat/status") as response:
                self.assertTrue(json.loads(response.read())["available"])
            body = json.dumps({"message": "suggest an edit", "history": [], "deckName": ""}).encode("utf-8")
            request = Request(base + "/api/chat", data=body, headers={"Content-Type": "application/json"})
            with urlopen(request) as response:
                self.assertEqual(json.loads(response.read()), {"answer": "A grounded suggestion."})
            self.assertEqual(chat.received, ("suggest an edit", [{"name": "Owned Card"}]))
        finally:
            server.shutdown()
            server.server_close()
            thread.join(timeout=2)

    def test_unexpected_chat_exception_returns_json_instead_of_dropping_connection(self):
        class FailingChat:
            def ask(self, request, saved_decks, cards, model=None):
                raise KeyError("fixture internal failure")

        server = ThreadingHTTPServer(("127.0.0.1", 0), web.make_handler(
            {"cards": [{"name": "Owned Card"}]}, chat=FailingChat()
        ))
        thread = Thread(target=server.serve_forever, daemon=True)
        thread.start()
        base = "http://127.0.0.1:{}".format(server.server_port)
        try:
            body = json.dumps({"message": "What do I own?", "history": []}).encode("utf-8")
            request = Request(base + "/api/chat", data=body, headers={"Content-Type": "application/json"})
            with self.assertRaises(HTTPError) as error:
                urlopen(request)

            self.assertEqual(error.exception.code, 500)
            payload = json.loads(error.exception.read())
            self.assertIn("failed unexpectedly", payload["error"])
        finally:
            server.shutdown()
            server.server_close()
            thread.join(timeout=2)

    def test_chat_generated_deck_stays_a_draft_until_saved_through_deck_api(self):
        architect = web.load_architect()
        engine_cards = [
            {"name": "Owned Sprout", "quantity": 4, "mana_cost": "{G}", "mana_value": 1,
             "color_identity": ["G"], "type_line": "Creature — Plant", "oracle_text": "Trample.",
             "legalities": {"pauper": "legal"}, "printings": [{"set": "TST", "collector": "1"}]},
            {"name": "Forest", "quantity": 1, "mana_cost": "", "mana_value": 0,
             "color_identity": [], "type_line": "Basic Land — Forest", "oracle_text": "({T}: Add {G}.)",
             "legalities": {"pauper": "not_legal"}, "printings": [{"set": "TST", "collector": "2"}]},
        ]
        deck = {"name": "Chat Fixture Deck", "format": "pauper",
                "main": {"Owned Sprout": 4, "Forest": 56}, "sideboard": {}, "commanders": {},
                "archetype": "mono-green aggro", "colors": ["G"], "power_target": "fixture",
                "report": {"primary_objective": "Win through creature combat."}}

        class FakeDeckChat:
            def pending_deck_creation_request(self, request):
                return CodexChat.pending_deck_creation_request(request)

            def is_deck_creation_request(self, request):
                return "create" in request.get("message", "").casefold()

            def create_deck(self, request, saved_decks, cards, engine, owned_cards, model=None):
                self.received_message = request["message"]
                return {"deck": deck, "answer": "Created the fixture deck."}

        chat = FakeDeckChat()
        with patch.object(web, "ROOT", self.root):
            server = ThreadingHTTPServer(("127.0.0.1", 0), web.make_handler(
                {"cards": []}, architect=architect, engine_cards=engine_cards, chat=chat
            ))
            thread = Thread(target=server.serve_forever, daemon=True)
            thread.start()
            base = "http://127.0.0.1:{}".format(server.server_port)
            try:
                body = json.dumps({
                    "message": "Pauper",
                    "history": [
                        {"role": "user", "content": "Create a mono-green Pauper deck."},
                        {"role": "assistant", "content": "Which format should I use: Commander, Pauper, or Standard?"},
                    ],
                }).encode("utf-8")
                request = Request(base + "/api/chat", data=body, headers={"Content-Type": "application/json"})
                with urlopen(request) as response:
                    result = json.loads(response.read())
                    self.assertEqual(response.status, 200)
                self.assertTrue(result["deckDraft"]["validation"]["valid"])
                self.assertNotIn("deck", result)
                self.assertEqual(chat.received_message, "Create a mono-green Pauper deck. Pauper")
                with urlopen(base + "/api/decks") as response:
                    saved_decks = json.loads(response.read())
                self.assertNotIn(deck["name"], [saved["name"] for saved in saved_decks])

                save_body = {key: result["deckDraft"].get(key) for key in (
                    "name", "format", "main", "sideboard", "commanders", "colors", "archetype", "report"
                )}
                save_request = Request(
                    base + "/api/decks", data=json.dumps(save_body).encode("utf-8"),
                    headers={"Content-Type": "application/json"}
                )
                with urlopen(save_request) as response:
                    saved_result = json.loads(response.read())
                    self.assertEqual(response.status, 201)
                self.assertTrue(Path(saved_result["files"]["json"]).is_file())
                self.assertTrue(Path(saved_result["files"]["forge"]).is_file())
                with urlopen(base + "/api/decks") as response:
                    saved_decks = json.loads(response.read())
                self.assertIn(deck["name"], [saved["name"] for saved in saved_decks])
            finally:
                server.shutdown()
                server.server_close()
                thread.join(timeout=2)

    def test_deck_save_keeps_the_provided_strategy_report(self):
        architect = web.load_architect()
        engine_cards = [
            {"name": "Owned Sprout", "quantity": 4, "mana_cost": "{G}", "mana_value": 1,
             "color_identity": ["G"], "type_line": "Creature â€” Plant", "oracle_text": "Trample.",
             "legalities": {"pauper": "legal"}, "printings": [{"set": "TST", "collector": "1"}]},
            {"name": "Forest", "quantity": 1, "mana_cost": "", "mana_value": 0,
             "color_identity": [], "type_line": "Basic Land â€” Forest", "oracle_text": "({T}: Add {G}.)",
             "legalities": {"pauper": "not_legal"}, "printings": [{"set": "TST", "collector": "2"}]},
        ]
        report = {"primary_objective": "Marvel Heroes gain life and grow a counter board.",
                  "early_game": "Deploy cheap Heroes and establish the life-gain engine."}
        with patch.object(web, "ROOT", self.root):
            server = ThreadingHTTPServer(("127.0.0.1", 0), web.make_handler(
                {"cards": []}, architect=architect, engine_cards=engine_cards
            ))
            thread = Thread(target=server.serve_forever, daemon=True)
            thread.start()
            try:
                body = json.dumps({
                    "name": "Report Fixture Deck", "format": "pauper",
                    "main": {"Owned Sprout": 4, "Forest": 56}, "sideboard": {}, "commanders": {},
                    "colors": ["G"], "archetype": "test", "report": report,
                }).encode("utf-8")
                request = Request("http://127.0.0.1:{}/api/decks".format(server.server_port),
                                  data=body, headers={"Content-Type": "application/json"})
                with urlopen(request) as response:
                    saved = json.loads(response.read())["deck"]
                self.assertEqual(saved["report"]["primary_objective"], report["primary_objective"])
                self.assertEqual(saved["colors"], ["G"])
                saved_file = next((self.root / "outputs" / "pauper").glob("*.json"))
                self.assertEqual(json.loads(saved_file.read_text(encoding="utf-8"))["report"], report)
            finally:
                server.shutdown()
                server.server_close()
                thread.join(timeout=2)

    def test_saved_deck_can_toggle_and_persist_physical_build_status(self):
        csv_path = self.root / "collection.csv"
        csv_path.write_text("Name,Quantity\nAbrade,4\n", encoding="utf-8-sig")
        cache = self.root / "cache"
        cache.mkdir()
        bulk = cache / "oracle_cards.json"
        bulk.write_text(json.dumps([{
            "name": "Abrade", "oracle_id": "oracle-abrade", "id": "printing-abrade",
            "mana_cost": "{R}", "cmc": 1, "colors": ["R"], "color_identity": ["R"],
            "type_line": "Instant", "oracle_text": "Destroy target artifact or deal 3 damage.",
            "legalities": {"pauper": "legal"},
        }]), encoding="utf-8")
        database = CollectionDatabase(self.root / "outputs" / "mtg_collection.sqlite3")
        database.initialize(base_rows=web.read_csv(csv_path)[1])
        database.save_deck({
            "name": "Red practice list", "format": "pauper", "main": {"Abrade": 4},
            "sideboard": {}, "commanders": {},
            "report": {"primary_objective": "Use cheap red interaction."},
        })
        payload = web.load_collection(csv_path, cache)
        architect = web.load_architect()

        with patch.object(web, "ROOT", self.root):
            server = ThreadingHTTPServer(("127.0.0.1", 0), web.make_handler(
                payload, architect=architect, engine_cards=architect.load_collection(csv_path, bulk),
                import_store=database, collection_database=database,
                collection_csv=csv_path, bulk_path=bulk, cache_dir=cache,
            ))
            thread = Thread(target=server.serve_forever, daemon=True)
            thread.start()
            try:
                request = Request(
                    "http://127.0.0.1:{}/api/decks/built".format(server.server_port),
                    data=json.dumps({"name": "Red practice list", "format": "pauper", "built": True}).encode("utf-8"),
                    headers={"Content-Type": "application/json"},
                )
                with urlopen(request) as response:
                    result = json.loads(response.read())
                self.assertTrue(result["built"])
                with urlopen("http://127.0.0.1:{}/api/decks".format(server.server_port)) as response:
                    saved = json.loads(response.read())
                self.assertTrue(saved[0]["built_with_cards"])
                request = Request(
                    "http://127.0.0.1:{}/api/decks/built".format(server.server_port),
                    data=json.dumps({"name": "Red practice list", "format": "pauper", "built": False}).encode("utf-8"),
                    headers={"Content-Type": "application/json"},
                )
                with urlopen(request) as response:
                    result = json.loads(response.read())
                self.assertFalse(result["built"])
                with urlopen("http://127.0.0.1:{}/api/decks".format(server.server_port)) as response:
                    saved = json.loads(response.read())
                self.assertFalse(saved[0]["built_with_cards"])
            finally:
                server.shutdown()
                server.server_close()
                thread.join(timeout=2)

    def test_saved_deck_proxy_status_persists_and_can_be_cleared(self):
        database = CollectionDatabase(self.root / "outputs" / "mtg_collection.sqlite3")
        database.initialize(base_rows=[])
        database.save_deck({"name": "Proxy practice", "format": "legacy",
                            "main": {"Abrade": 2}, "sideboard": {}, "commanders": {}})
        architect = web.load_architect()
        with patch.object(web, "ROOT", self.root):
            server = ThreadingHTTPServer(("127.0.0.1", 0), web.make_handler(
                {}, architect=architect, import_store=database, collection_database=database
            ))
            thread = Thread(target=server.serve_forever, daemon=True)
            thread.start()
            try:
                with patch.object(architect, "save_bundle", return_value={}):
                    request = Request(
                        "http://127.0.0.1:{}/api/decks/proxies".format(server.server_port),
                        data=json.dumps({"name": "Proxy practice", "format": "legacy",
                                         "card": "Abrade", "proxy": True}).encode("utf-8"),
                        headers={"Content-Type": "application/json"},
                    )
                    with urlopen(request) as response:
                        result = json.loads(response.read())
                    self.assertTrue(result["deck"]["proxy_cards"]["Abrade"])

                    request = Request(
                        "http://127.0.0.1:{}/api/decks/proxies".format(server.server_port),
                        data=json.dumps({"name": "Proxy practice", "format": "legacy",
                                         "card": "Abrade", "proxy": False}).encode("utf-8"),
                        headers={"Content-Type": "application/json"},
                    )
                    with urlopen(request) as response:
                        result = json.loads(response.read())
                self.assertNotIn("Abrade", result["deck"]["proxy_cards"])
                self.assertEqual(database.decks()[0]["proxy_cards"], {})
            finally:
                server.shutdown()
                server.server_close()
                thread.join(timeout=2)

    def test_bulk_and_deck_imports_update_collection_and_deck_reservations(self):
        csv_path = self.root / "collection.csv"
        with csv_path.open("w", encoding="utf-8-sig", newline="") as handle:
            writer = csv.DictWriter(handle, fieldnames=["Name", "Oracle Name", "Quantity", "Set code", "Scryfall Oracle ID"])
            writer.writeheader()
            writer.writerow({"Name": "Test Card", "Oracle Name": "Test Card", "Quantity": "1",
                             "Set code": "TST", "Scryfall Oracle ID": "oracle-test"})
        cache = self.root / "cache"
        cache.mkdir()
        bulk = cache / "oracle_cards.json"
        bulk.write_text(json.dumps([{
            "name": "Test Card", "oracle_id": "oracle-test", "id": "printing-test",
            "mana_cost": "{U}", "cmc": 1, "colors": ["U"], "color_identity": ["U"],
            "type_line": "Creature — Test", "oracle_text": "A test card.",
            "legalities": {"commander": "legal"},
        }]), encoding="utf-8")
        payload = web.load_collection(csv_path, cache)
        store = web.CollectionImportStore(self.root / "outputs" / "imports.json")

        with patch.object(web, "ROOT", self.root):
            server = ThreadingHTTPServer(("127.0.0.1", 0), web.make_handler(
                payload, import_store=store, collection_csv=csv_path, bulk_path=bulk, cache_dir=cache
            ))
            thread = Thread(target=server.serve_forever, daemon=True)
            thread.start()
            base = "http://127.0.0.1:{}".format(server.server_port)
            try:
                for upload in (
                    {"mode": "bulk", "deckName": "", "csv": b"Name,Quantity,Set code\nTest Card,2,TST\n"},
                    {"mode": "new_set", "deckName": "", "csv": b"Name,Quantity,Set code\nTest Card,2,NEW\n"},
                    {"mode": "deck", "deckName": "Friday Deck", "csv": b"Name,Quantity,Set code\nTest Card,1,TST\n"},
                ):
                    body = json.dumps({
                        "mode": upload["mode"], "deckName": upload["deckName"],
                        "csvBase64": base64.b64encode(upload["csv"]).decode("ascii"),
                    }).encode("utf-8")
                    request = Request(base + "/api/import", data=body, headers={"Content-Type": "application/json"})
                    with urlopen(request) as response:
                        self.assertEqual(response.status, 201)
                        if upload["mode"] == "bulk":
                            imported = json.loads(response.read())
                            self.assertEqual(imported["addedCopies"], 1)
                            self.assertEqual(imported["alreadyPresentCopies"], 1)
                        elif upload["mode"] == "new_set":
                            imported = json.loads(response.read())
                            self.assertEqual(imported["addedCopies"], 2)
                            self.assertEqual(imported["alreadyPresentCopies"], 0)
                            self.assertEqual(imported["mode"], "new_set")

                # Repeating an exact new-set file is idempotent even when its card is owned.
                body = json.dumps({
                    "mode": "new_set", "deckName": "",
                    "csvBase64": base64.b64encode(
                        b"Name,Quantity,Set code\nTest Card,2,NEW\n"
                    ).decode("ascii"),
                }).encode("utf-8")
                request = Request(base + "/api/import", data=body, headers={"Content-Type": "application/json"})
                with urlopen(request) as response:
                    repeated = json.loads(response.read())
                    self.assertEqual(repeated["added"], False)

                # A changed full export reports the current total, not a delta.
                body = json.dumps({
                    "mode": "bulk", "deckName": "",
                    "csvBase64": base64.b64encode(
                        b"Name,Quantity,Set code\nTest Card,3,TST\n"
                    ).decode("ascii"),
                }).encode("utf-8")
                request = Request(base + "/api/import", data=body, headers={"Content-Type": "application/json"})
                with urlopen(request) as response:
                    updated = json.loads(response.read())
                    self.assertEqual(updated["addedCopies"], 0)
                    self.assertEqual(updated["alreadyPresentCopies"], 3)
                with urlopen(base + "/api/collection") as response:
                    collection = json.loads(response.read())
                card = collection["cards"][0]
                self.assertEqual(collection["summary"]["rows"], 4)
                self.assertEqual(card["quantity"], 5)
                self.assertEqual(card["availability"]["reserved"], 1)
                self.assertEqual(card["availability"]["available"], 4)
                with urlopen(base + "/api/decks") as response:
                    self.assertEqual(json.loads(response.read())[0]["format"], "scanned")

                body = json.dumps({"name": "Friday Deck", "format": "scanned"}).encode("utf-8")
                request = Request(base + "/api/decks", data=body, method="DELETE",
                                  headers={"Content-Type": "application/json"})
                with urlopen(request) as response:
                    self.assertTrue(json.loads(response.read())["removed"])
                with urlopen(base + "/api/collection") as response:
                    card = json.loads(response.read())["cards"][0]
                self.assertEqual(card["quantity"], 5, "deleting a scan deck must retain owned cards")
                self.assertEqual(card["availability"]["available"], 5)
            finally:
                server.shutdown()
                server.server_close()
                thread.join(timeout=2)


    def test_materialized_sqlite_rows_merge_case_insensitive_csv_headers(self):
        rows = [
            {"Name": "Old row", "Set code": "tst", "Quantity": "1"},
            {"Name": "New row", "Set Code": "mtg", "Set Name": "New Set", "Quantity": "2"},
        ]

        runtime_csv = web.materialize_collection_rows(rows, self.root / "runtime")
        fields, parsed_rows, _, _ = web.read_csv(runtime_csv)

        normalized = [web.normalize_header(field) for field in fields]
        self.assertEqual(len(normalized), len(set(normalized)))
        self.assertEqual(parsed_rows[0]["Set code"], "tst")
        self.assertEqual(parsed_rows[1]["Set code"], "mtg")
        self.assertEqual(parsed_rows[1]["Set name"], "New Set")

    def test_sqlite_backed_import_is_visible_after_store_reopen(self):
        csv_path = self.root / "collection.csv"
        csv_path.write_text(
            "Name,Oracle Name,Quantity,Scryfall Oracle ID,Scryfall ID\n"
            "Test Card,Test Card,1,oracle-test,printing-test\n",
            encoding="utf-8-sig",
        )
        cache = self.root / "cache"
        cache.mkdir()
        bulk = cache / "oracle_cards.json"
        bulk.write_text(json.dumps([{
            "name": "Test Card", "oracle_id": "oracle-test", "id": "printing-test",
            "mana_cost": "{U}", "cmc": 1, "colors": ["U"], "color_identity": ["U"],
            "type_line": "Creature — Test", "oracle_text": "A test card.",
            "legalities": {"commander": "legal"},
        }]), encoding="utf-8")
        database_path = self.root / "outputs" / "mtg_collection.sqlite3"
        database = CollectionDatabase(database_path)
        database.initialize(base_rows=web.read_csv(csv_path)[1])
        runtime_csv = web.materialize_collection_rows(database.collection_rows())
        self.assertNotEqual(runtime_csv.parent, self.root / "outputs")
        payload = web.load_collection(runtime_csv, cache)

        with patch.object(web, "ROOT", self.root):
            server = ThreadingHTTPServer(("127.0.0.1", 0), web.make_handler(
                payload, import_store=database, collection_database=database,
                collection_csv=csv_path, bulk_path=bulk, cache_dir=cache,
            ))
            thread = Thread(target=server.serve_forever, daemon=True)
            thread.start()
            try:
                request = Request(
                    "http://127.0.0.1:{}/api/import".format(server.server_port),
                    data=json.dumps({
                        "mode": "new_set", "deckName": "",
                        "sourceFile": "Box 4.csv", "storageLocation": "Green binder, page 6",
                        "csvBase64": base64.b64encode(b"Name,Quantity\nTest Card,2\n").decode("ascii"),
                    }).encode("utf-8"),
                    headers={"Content-Type": "application/json"},
                )
                with urlopen(request) as response:
                    self.assertEqual(json.loads(response.read())["addedCopies"], 2)
                with urlopen("http://127.0.0.1:{}/api/collection".format(server.server_port)) as response:
                    collection = json.loads(response.read())
                self.assertEqual(collection["summary"]["copies"], 3)
                self.assertEqual(collection["cards"][0]["sources"], [{
                    "sourceType": "collection", "sourceName": "Original collection", "sourceFile": "",
                    "storageLocation": "", "containerType": "", "quantity": 1,
                    "setCode": "", "collectorNumber": "",
                }, {
                    "sourceType": "new_set", "sourceName": "Box 4.csv", "sourceFile": "Box 4.csv",
                    "storageLocation": "Green binder, page 6", "containerType": "", "quantity": 2,
                    "setCode": "", "collectorNumber": "",
                }])
                undo = Request(
                    "http://127.0.0.1:{}/api/import/undo".format(server.server_port),
                    data=b"{}", method="POST", headers={"Content-Type": "application/json"},
                )
                with urlopen(undo) as response:
                    self.assertEqual(json.loads(response.read())["addedCopies"], 2)
                with urlopen("http://127.0.0.1:{}/api/collection".format(server.server_port)) as response:
                    collection = json.loads(response.read())
                self.assertEqual(collection["summary"]["copies"], 1)
            finally:
                server.shutdown()
                server.server_close()
                thread.join(timeout=2)

        reopened = CollectionDatabase(database_path)
        reopened.initialize()
        self.assertEqual(reopened.stats()["copies"], 1)


if __name__ == "__main__":
    unittest.main()
