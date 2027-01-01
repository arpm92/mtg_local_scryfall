import unittest

from collection_allocation import annotate_card_availability, summarize_allocations


class CollectionAllocationTests(unittest.TestCase):
    def test_reservations_combine_main_sideboard_and_commanders_case_insensitively(self):
        cards = [{"name": "Abrade", "quantity": 4, "oracleId": "oracle-1"}]
        decks = [
            {"name": "Standard Heroes", "main": {"Abrade": 2},
             "sideboard": {"ABRADE": 1}, "commanders": {}},
            {"name": "Commander", "main": {}, "sideboard": {}, "commanders": {"abrade": 1}},
        ]

        result = annotate_card_availability(cards, decks)

        self.assertEqual(result[0]["availability"], {
            "totalOwned": 4,
            "reserved": 4,
            "available": 0,
            "shortage": 0,
            "builtDeckLocations": [],
            "reservedByDeck": [
                {"name": "Standard Heroes", "quantity": 3, "builtWithCards": False},
                {"name": "Commander", "quantity": 1, "builtWithCards": False},
            ],
        })
        self.assertEqual(cards[0]["quantity"], 4, "input collection rows must not be mutated")

    def test_shortage_never_makes_available_quantity_negative(self):
        result = annotate_card_availability(
            [{"name": "Forest", "quantity": 2}],
            [{"name": "Overfilled", "main": {"forest": 3}}],
        )

        self.assertEqual(result[0]["availability"]["available"], 0)
        self.assertEqual(result[0]["availability"]["shortage"], 1)

    def test_summary_aggregates_multiple_collection_groups_of_same_name(self):
        result = summarize_allocations(
            [{"name": "Abrade", "quantity": 2}, {"name": "ABRADE", "quantity": 3}],
            [{"name": "Draft deck", "main": {"Abrade": 2}}],
        )

        self.assertEqual(result["abrade"]["totalOwned"], 5)
        self.assertEqual(result["abrade"]["reserved"], 2)
        self.assertEqual(result["abrade"]["available"], 3)

    def test_proposed_decks_do_not_reserve_collection_copies(self):
        result = annotate_card_availability(
            [{"name": "Abrade", "quantity": 2}],
            [{"name": "Proposed deck", "ownership_mode": "proposal", "main": {"Abrade": 4}}],
        )

        self.assertEqual(result[0]["availability"]["available"], 2)
        self.assertEqual(result[0]["availability"]["reserved"], 0)

    def test_availability_marks_which_saved_deck_is_physically_built(self):
        result = annotate_card_availability(
            [{"name": "Abrade", "quantity": 4}],
            [{"name": "Red paper deck", "built_with_cards": True,
              "main": {"Abrade": 2}}],
        )

        self.assertEqual(result[0]["availability"]["reservedByDeck"], [
            {"name": "Red paper deck", "quantity": 2, "builtWithCards": True},
        ])
        self.assertEqual(result[0]["availability"]["builtDeckLocations"], [
            {"name": "Red paper deck", "format": "", "quantity": 2, "builtWithCards": True},
        ])

    def test_built_proposal_deck_is_a_physical_location_without_reserving_copies(self):
        result = annotate_card_availability(
            [{"name": "Savage Beating", "quantity": 1}],
            [{"name": "Cosmic Spider-Man Web of Fate", "format": "commander",
              "ownership_mode": "proposal", "built_with_cards": True,
              "main": {"Savage Beating": 1}}],
        )

        availability = result[0]["availability"]
        self.assertEqual(availability["reserved"], 0)
        self.assertEqual(availability["available"], 1)
        self.assertEqual(availability["builtDeckLocations"], [
            {"name": "Cosmic Spider-Man Web of Fate", "format": "commander",
             "quantity": 1, "builtWithCards": True},
        ])

    def test_proxy_cards_do_not_reserve_or_show_as_physical_deck_locations(self):
        result = annotate_card_availability(
            [{"name": "Abrade", "quantity": 1}],
            [{"name": "Proxy list", "format": "legacy", "built_with_cards": True,
              "main": {"Abrade": 1}, "proxy_cards": {"Abrade": True}}],
        )

        availability = result[0]["availability"]
        self.assertEqual(availability["reserved"], 0)
        self.assertEqual(availability["available"], 1)
        self.assertEqual(availability["reservedByDeck"], [])
        self.assertEqual(availability["builtDeckLocations"], [])


if __name__ == "__main__":
    unittest.main()
