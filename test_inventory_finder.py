import json
import tempfile
import unittest
from pathlib import Path

from inventory_finder import load_inventory, water_totals


def water_container(uid, name, parts, capacity=750000):
    item = inventory_item("bottled_water", uid, name)
    tags = {"LIQUID_CONTAINER_CAPACITY": capacity, **{f"CURRENT_PART_{part}": amount for part, amount in parts.items()}}
    item["_keys"] = list(tags)
    item["_values"] = [{"<identifier>k__BackingField": key, "valueInt": value} for key, value in tags.items()]
    return item


def water_feature(uid, shown):
    return {"parentItemUniqueId": uid, "category": "CATEGORY_WATER_PURITY", "fakeCondition": {"display": shown}}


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

    def test_water_is_graded_by_actual_purity_and_totalled(self):
        items = [
            water_container(1, "Pure bottle", {"WATER": 9990, "HEAVY_METAL": 10}),
            water_container(2, "Mislabelled bottle", {"WATER": 9899, "HEAVY_METAL": 101}),
            water_container(3, "Basewater jug", {"WATER": 98000, "HEAVY_METAL": 2000}),
            water_container(4, "Murky bottle", {"WATER": 3499, "HEAVY_METAL": 6501}),
            water_container(5, "Empty bottle", {}),
            inventory_item("other", 6, "Not a container"),
        ]
        inventory = {item.name: item for item in self.load(items, [water_feature(2, "High-Quality Water")])}
        self.assertEqual(inventory["Mislabelled bottle"].actual_condition, "Basewater")
        self.assertEqual(inventory["Mislabelled bottle"].water.label, "High-Quality Water")
        self.assertEqual(inventory["Empty bottle"].actual_condition, "Empty")
        self.assertIsNone(inventory["Not a container"].water)
        totals = {total.grade: (total.volume, [item.name for item in total.containers])
                  for total in water_totals(inventory.values())}
        self.assertEqual(totals, {
            "Pure Water": (10000, ["Pure bottle"]), "High-Quality Water": (0, []),
            "Basewater": (110000, ["Basewater jug", "Mislabelled bottle"]), "Ghostwater": (0, []),
            "Rustwater": (0, []), "Gutterflow": (0, []), "Unknown Water": (10000, ["Murky bottle"]),
        })


if __name__ == "__main__":
    unittest.main()
