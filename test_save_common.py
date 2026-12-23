import json
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from add_credits import edit_index, edit_save as edit_credits, read_state, verify
from finish_machines import edit_save as edit_machines, plan_finishes
from recharge_cells import edit_save as edit_cells, plan_recharges
from remove_heat import edit_save as edit_heat, plan_cooldowns
from save_common import holder_chains, inventory_item_span, iter_items, object_span, parse_save, structural_diffs, write_save


def save_with_item(item):
    inventory = json.dumps({"saveItems": [item]}, separators=(",", ":"))
    return json.dumps({"playerStore": {"value": {"mainInvJSON": inventory}}}, separators=(",", ":"))


class SaveCommonTests(unittest.TestCase):
    def test_numeric_keys_and_object_span_with_escaped_strings(self):
        raw = r'{"outer":{-1:{"text":"a \"} b","nested":{2:3}}},"other":4}'
        parsed = parse_save(raw)
        self.assertEqual(parsed["outer"]["-1"]["nested"]["2"], 3)
        start = raw.index('{-1:')
        self.assertEqual(raw[slice(*object_span(raw, start))], r'{-1:{"text":"a \"} b","nested":{2:3}}}')

    def test_embedded_json_diffs_can_be_disabled(self):
        before = {"inventory": '{"items":[{"value":1}]}'}
        after = {"inventory": '{"items":[{"value":2}]}'}
        self.assertEqual(structural_diffs(before, after), [("inventory", "<json>", "items", 0, "value")])
        self.assertEqual(structural_diffs(before, after, embedded_json=False), [("inventory",)])
        self.assertEqual(structural_diffs({"text": "{broken"}, {"text": "{other"}), [("text",)])

    def test_inventory_helpers_locate_items_and_containers(self):
        items = [{"identifier": "bag", "uniqueId": 1, "childItems": [1]},
                 {"identifier": "item", "uniqueId": 2, "childItems": []}]
        store = {"mainInvJSON": json.dumps({"saveItems": items}, separators=(",", ":"))}
        raw = json.dumps(store, separators=(",", ":"))
        start, end = inventory_item_span(raw, "mainInvJSON", 1)
        self.assertIn(r'\"uniqueId\":1,', raw[start:end])
        self.assertNotIn(r'\"uniqueId\":2,', raw[start:end])
        self.assertEqual(list(iter_items(store)), [("mainInvJSON", 0, items[0]), ("mainInvJSON", 1, items[1])])
        self.assertEqual(holder_chains(store)[("mainInvJSON", 1)], ["bag"])
        with self.assertRaises(SystemExit):
            inventory_item_span(raw, "mainInvJSON", 99)

    @patch("save_common.game_running", return_value=False)
    @patch("save_common.sys.platform", "win32")
    def test_write_save_backs_up_and_rejects_stale_input(self, _game_running):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            save_dir = root / "saves"
            save_dir.mkdir()
            path = save_dir / "save.es3"
            path.write_bytes(b"original")
            backup = write_save(path, root / "backups", b"original", b"edited", "test")
            self.assertEqual(backup.read_bytes(), b"original")
            self.assertEqual(path.read_bytes(), b"edited")
            with self.assertRaisesRegex(ValueError, "changed during processing"):
                write_save(path, root / "backups", b"original", b"other", "stale")
            self.assertEqual(path.read_bytes(), b"edited")
            with self.assertRaisesRegex(ValueError, "outside the save folder"):
                write_save(path, save_dir / "backups", b"edited", b"other")

    @patch("save_common.game_running", return_value=True)
    @patch("save_common.sys.platform", "win32")
    def test_write_save_rejects_running_game(self, _game_running):
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "save.es3"
            path.write_bytes(b"original")
            with self.assertRaisesRegex(ValueError, "Close Probably Stolen"):
                write_save(path, Path(directory) / "backup", b"original", b"edited")
            self.assertEqual(path.read_bytes(), b"original")


class CommandRegressionTests(unittest.TestCase):
    def test_credit_edits_preserve_unrelated_embedded_json(self):
        save_raw = ('{"playerStore":{"value":{"playerCash":10,"runStats":{"creditsByDay":[5,10],'
                    '"netWorthByDay":[8,12]},"mainInvJSON":"{\\"items\\":[]}"}}}')
        index_raw = '{"preview_0":{"value":{"slotId":0,"credit":10}}}'
        before, index_before = parse_save(save_raw), parse_save(index_raw)
        state = read_state(before, index_before, 0)
        save_after = parse_save(edit_credits(save_raw, 10, 15, 5))
        index_after = parse_save(edit_index(index_raw, 0, 10, 15))
        self.assertEqual(verify(before, save_after, index_before, index_after, 0, 5, state)["playerCash"], 15)
        save_after["playerStore"]["value"]["mainInvJSON"] = '{"items": []}'
        with self.assertRaisesRegex(SystemExit, "Unexpected save change"):
            verify(before, save_after, index_before, index_after, 0, 5, state)

    def test_recharge_edit_uses_shared_inventory_diff(self):
        item = {
            "identifier": "energy_credit", "uniqueId": 1, "spriteAtlasPath": "Items/items_tool",
            "spritePath": "battery100", "_keys": ["power_source_item_energy", "power_source_item_max_energy"],
            "_values": [{"<identifier>k__BackingField": "power_source_item_energy", "valueInt": 2},
                        {"<identifier>k__BackingField": "power_source_item_max_energy", "valueInt": 10}],
        }
        raw = save_with_item(item)
        before = parse_save(raw)
        changes = plan_recharges(before["playerStore"]["value"])
        after = parse_save(edit_cells(raw, before, changes))
        saved = list(iter_items(after["playerStore"]["value"]))[0][2]
        self.assertEqual(saved["_values"][0]["valueInt"], 10)

    def test_remove_heat_edit_uses_shared_inventory_diff(self):
        item = {
            "identifier": "item", "uniqueId": 1, "name": "Item",
            "_keys": ["STOLEN_TAG", "STOLEN_VALUE_INT"],
            "_values": [{"<identifier>k__BackingField": "STOLEN_TAG", "valueInt": 1},
                        {"<identifier>k__BackingField": "STOLEN_VALUE_INT", "valueInt": 5}],
        }
        raw = save_with_item(item)
        before = parse_save(raw)
        changes = plan_cooldowns(before["playerStore"]["value"])
        after = parse_save(edit_heat(raw, before, changes))
        saved = list(iter_items(after["playerStore"]["value"]))[0][2]
        self.assertEqual(saved["_keys"], ["STOLEN_VALUE_INT"])
        self.assertEqual(saved["_values"][0]["valueInt"], 0)

    def test_machine_edit_uses_shared_inventory_diff(self):
        keys = ["PROGRESS_TYPE_MACHINE_TAG", "MACHINE_STATE_TAG", "MACHINE_PROGRESS_CURRENT_TAG",
                "MACHINE_PROGRESS_TARGET_TAG", "CURRENT_PROCESSING_SPEED_TAG"]
        values = [{"<identifier>k__BackingField": key} for key in keys]
        values[1]["internalValueString"] = "STATE_WORKING"
        for index, value in ((2, 2), (3, 10), (4, 1)):
            values[index]["valueInt"] = value
        item = {"identifier": "printer", "uniqueId": 1, "name": "Printer", "_keys": keys, "_values": values}
        raw = save_with_item(item)
        before = parse_save(raw)
        changes, skipped = plan_finishes(before["playerStore"]["value"])
        self.assertEqual(skipped, [])
        after = parse_save(edit_machines(raw, before, changes))
        saved = list(iter_items(after["playerStore"]["value"]))[0][2]
        self.assertEqual(saved["_values"][2]["valueInt"], 9)


if __name__ == "__main__":
    unittest.main()
