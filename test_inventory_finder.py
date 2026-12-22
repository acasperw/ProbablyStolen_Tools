import json
import tempfile
import unittest
from pathlib import Path

from inventory_finder import load_inventory


def inventory_item(identifier, uid, name):
    return {
        "identifier": identifier, "uniqueId": uid, "name": name,
        "itemTypes": [], "unitValue": 10, "unitCount": 1,
    }


def injector_feature(uid, actual, shown="Genuine"):
    return {
        "parentItemUniqueId": uid, "category": "CATEGORY_GENUINE_INJECTOR",
        "fakeCondition": {"display": shown}, "realCondition": {"display": actual},
    }


class InventoryConditionsTests(unittest.TestCase):
    def load(self, items, features):
        store = {
            "mainInvJSON": json.dumps({"saveItems": items}),
            "savedItemFeatureList": features,
        }
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "save.es3"
            path.write_text(json.dumps({"playerStore": {"value": store}}), encoding="utf-8")
            return load_inventory(path)

    def test_injectors_show_actual_condition_not_shown_condition(self):
        items = [
            inventory_item("large_purple_injector", 1, "Genuine injector"),
            inventory_item("large_purple_injector", 2, "Counterfeit injector"),
            inventory_item("large_purple_injector", 3, "Unusable injector"),
            inventory_item("large_purple_injector", 4, "Unknown injector"),
            inventory_item("other", 5, "Other item"),
        ]
        features = [injector_feature(1, "Genuine"), injector_feature(2, "Counterfeit"),
                    injector_feature(3, "Unusable")]
        conditions = {item.name: item.actual_condition for item in self.load(items, features)}
        self.assertEqual(conditions, {
            "Genuine injector": "Genuine", "Counterfeit injector": "Counterfeit",
            "Unusable injector": "Unusable", "Unknown injector": "Unavailable", "Other item": "",
        })

    def test_duplicate_or_invalid_condition_is_rejected(self):
        item = inventory_item("large_purple_injector", 1, "Injector")
        for features in ([injector_feature(1, "Genuine"), injector_feature(1, "Counterfeit")],
                         [injector_feature(1, None)]):
            with self.subTest(features=features), self.assertRaises(ValueError):
                self.load([item], features)

    def test_purchase_price_and_missing_price(self):
        purchased = inventory_item("other", 1, "Purchased")
        purchased["_keys"] = ["BOUGHT_PRICE_TAG"]
        purchased["_values"] = [{"<identifier>k__BackingField": "BOUGHT_PRICE_TAG", "valueInt": 102}]
        free = inventory_item("other", 2, "Zero price")
        free["_keys"] = ["BOUGHT_PRICE_TAG"]
        free["_values"] = [{"<identifier>k__BackingField": "BOUGHT_PRICE_TAG", "valueInt": 0}]
        missing = inventory_item("other", 3, "No price")
        prices = {item.name: item.purchase_price for item in self.load([purchased, free, missing], [])}
        self.assertEqual(prices, {"Purchased": 102, "Zero price": 0, "No price": None})

    def test_invalid_purchase_price_is_rejected(self):
        item = inventory_item("other", 1, "Bad price")
        item["_keys"] = ["BOUGHT_PRICE_TAG"]
        for values in ([], [{"<identifier>k__BackingField": "BOUGHT_PRICE_TAG", "valueInt": True}],
                       [{"<identifier>k__BackingField": "other", "valueInt": 100}]):
            item["_values"] = values
            with self.subTest(values=values), self.assertRaises(ValueError):
                self.load([item], [])


if __name__ == "__main__":
    unittest.main()
