#!/usr/bin/env python3
"""Remove heat from stolen items in a Probably Stolen save.

Matches the game's own StolenHelper.RemoveStolenStatus: the item's STOLEN_TAG
is cleared and its heat (STOLEN_VALUE_INT) is set to 0. On disk that means the
STOLEN_TAG entry is dropped and STOLEN_VALUE_INT is kept with value 0, exactly
like items whose heat has decayed in-game.

Includes loose items and items inside storage or machines in the live
inventories. Leaves sold items, item placement, and everything else alone.

Usage:
    python remove_heat.py --dry-run    # preview without writing
    python remove_heat.py              # close the game before applying
    python remove_heat.py --save <path>

Before writing, verifies a backup outside the save folder. Uses targeted
replacements so the game's save format is preserved.
"""
import argparse
import re
import subprocess
from dataclasses import dataclass
from pathlib import Path

from recharge_cells import write_save
from upgrade_water import DEFAULT_BACKUP_DIR, DEFAULT_SAVE, holder_chains, inventory_item_span
from upgrade_water import iter_items, parse_save, structural_diffs

STOLEN_TAG = "STOLEN_TAG"
HEAT_KEY = "STOLEN_VALUE_INT"
SOLD_FIELD = "soldInvJSON"
KEYS_ARRAY_START = '\\"_keys\\":['
STOLEN_KEY_ENTRY = re.compile(rf'\\"{STOLEN_TAG}\\",|,\\"{STOLEN_TAG}\\"(?=\]$)|^\\"{STOLEN_TAG}\\"(?=\]$)')
STOLEN_VALUE_ENTRY = re.compile(
    rf'\{{\\"<identifier>k__BackingField\\":\\"{STOLEN_TAG}\\",[^{{}}]*\}},'
    rf'|,\{{\\"<identifier>k__BackingField\\":\\"{STOLEN_TAG}\\",[^{{}}]*\}}(?=\])'
)
HEAT_VALUE = re.compile(
    rf'(\\"<identifier>k__BackingField\\":\\"{HEAT_KEY}\\",[^{{}}]*?\\"valueInt\\":)(-?\d+)(?=[,}}])'
)


@dataclass(frozen=True)
class Cooldown:
    field: str
    index: int
    uid: int
    label: str
    heat: int | None


def tag_index(item, key, label):
    keys, values = item["_keys"], item["_values"]
    if len(keys) != len(values) or keys.count(key) > 1:
        raise ValueError(f"{label}: unexpected {key} entries.")
    if key not in keys:
        return None
    index = keys.index(key)
    if values[index].get("<identifier>k__BackingField") != key:
        raise ValueError(f"{label}: invalid {key} entry.")
    return index


def plan_cooldowns(store):
    changes = []
    for field, index, item in iter_items(store):
        if field == SOLD_FIELD:
            continue
        uid = item["uniqueId"]
        label = f"{item['name']} #{uid}"
        if tag_index(item, STOLEN_TAG, label) is None:
            continue
        heat_index = tag_index(item, HEAT_KEY, label)
        heat = None
        if heat_index is not None:
            heat = item["_values"][heat_index].get("valueInt")
            if type(heat) is not int:
                raise ValueError(f"{label}: invalid {HEAT_KEY} value.")
        changes.append(Cooldown(field, index, uid, label, heat))
    return changes


def remove_unique(pattern, segment, label, what):
    matches = list(pattern.finditer(segment))
    if len(matches) != 1:
        raise ValueError(f"{label}: could not uniquely locate the {what}.")
    return segment[:matches[0].start()] + segment[matches[0].end():]


def remove_stolen_key(segment, label):
    keys_start = segment.find(KEYS_ARRAY_START)
    if keys_start == -1 or segment.count(KEYS_ARRAY_START) != 1:
        raise ValueError(f"{label}: could not uniquely locate the tag keys.")
    keys_start += len(KEYS_ARRAY_START)
    keys_end = segment.index("]", keys_start)
    keys = remove_unique(STOLEN_KEY_ENTRY, segment[keys_start:keys_end + 1], label, f"{STOLEN_TAG} key")
    return segment[:keys_start] + keys + segment[keys_end + 1:]


def expected_tags(item):
    tags = [(key, dict(value)) for key, value in zip(item["_keys"], item["_values"]) if key != STOLEN_TAG]
    for key, value in tags:
        if key == HEAT_KEY:
            value["valueInt"] = 0
    return tags


def edit_save(raw, before, changes):
    expected = set()
    for change in changes:
        start, end = inventory_item_span(raw, change.field, change.uid)
        segment = raw[start:end]
        segment = remove_stolen_key(segment, change.label)
        segment = remove_unique(STOLEN_VALUE_ENTRY, segment, change.label, f"{STOLEN_TAG} value")
        if change.heat is not None:
            matches = list(HEAT_VALUE.finditer(segment))
            if len(matches) != 1 or int(matches[0].group(2)) != change.heat:
                raise ValueError(f"{change.label}: could not uniquely locate the saved heat.")
            segment = segment[:matches[0].start(2)] + "0" + segment[matches[0].end(2):]
        raw = raw[:start] + segment + raw[end:]
        item_path = ("playerStore", "value", change.field, "<json>", "saveItems", change.index)
        expected.update({item_path + ("_keys",), item_path + ("_values",)})

    after = parse_save(raw)
    difference = expected.symmetric_difference(structural_diffs(before, after))
    if difference:
        raise ValueError(f"Unexpected or missing save change at {next(iter(difference))}.")
    before_items = {(field, index): item for field, index, item in iter_items(before["playerStore"]["value"])}
    after_items = {(field, index): item for field, index, item in iter_items(after["playerStore"]["value"])}
    for change in changes:
        after_item = after_items[(change.field, change.index)]
        if list(zip(after_item["_keys"], after_item["_values"])) != expected_tags(before_items[(change.field, change.index)]):
            raise ValueError(f"{change.label}: tags do not match the expected cooled-down state.")
    remaining = plan_cooldowns(after["playerStore"]["value"])
    if remaining:
        raise ValueError(f"{remaining[0].label}: still marked as stolen.")
    return raw


def main():
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--save", type=Path, default=DEFAULT_SAVE, help="save file to edit (default: save_0.es3)")
    parser.add_argument("--backup-dir", type=Path, default=DEFAULT_BACKUP_DIR)
    parser.add_argument("--dry-run", action="store_true", help="preview changes without writing")
    args = parser.parse_args()

    try:
        path = args.save.resolve()
        original = path.read_bytes()
        raw = original.decode("utf-8")
        before = parse_save(raw)
        store = before["playerStore"]["value"]
        changes = plan_cooldowns(store)
        print(f"Save: {path}")
        if not changes:
            print("No stolen items have heat.")
            return

        edited = edit_save(raw, before, changes).encode("utf-8")
        holders = holder_chains(store)
        for change in changes:
            chain = holders[(change.field, change.index)]
            location = f"{change.field} in {chain[0]}" if chain else change.field
            heat = "no saved heat" if change.heat is None else f"heat {change.heat} -> 0"
            print(f"  {change.label} [{location}]: {heat}, no longer stolen")

        if args.dry_run:
            print(f"Dry run: {len(changes)} item(s) would be cooled down. No files written.")
            return
        backup = write_save(path, args.backup_dir, original, edited, backup_label="remove_heat")
    except (OSError, ValueError, KeyError, TypeError, subprocess.CalledProcessError) as error:
        raise SystemExit(f"Remove heat failed: {error}") from None

    print(f"Cooled down {len(changes)} item(s) and verified the save.")
    print(f"Backup: {backup}")


if __name__ == "__main__":
    main()
