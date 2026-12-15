#!/usr/bin/env python3
"""Fully recharge standard, Mk. II, and self-charging energy cells.

Includes loose cells and cells installed in machines in the live inventories.
Uses each cell's saved capacity and fixes stale sprites on already-full cells.
Leaves sold items, other batteries, item placement, and capacity alone.

Usage:
    python recharge_cells.py --dry-run    # preview without writing
    python recharge_cells.py              # close the game before applying
    python recharge_cells.py --save <path>

Before writing, verifies a backup outside the save folder. Uses targeted
replacements so the game's save format is preserved.
"""
import argparse
import csv
import datetime
import os
import re
import subprocess
import sys
import tempfile
from dataclasses import dataclass
from pathlib import Path

from upgrade_water import DEFAULT_BACKUP_DIR, DEFAULT_SAVE, compact, holder_chains, inventory_item_span
from upgrade_water import iter_items, parse_save, structural_diffs

CELL_TYPES = {
    "energy_credit": ("Energy Cell", "Items/items_tool", "battery100"),
    "energy_credit_ext": ("Energy Cell (Mk. II)", "Items/items_tool", "battery_ext100"),
    "energy_credit_breeder": ("Self Charging Energy Cell", "Items/items_tool2", "sbattery100"),
}
SPRITE_FIELDS = ("spriteAtlasPath", "spritePath")
CHARGE_KEY = "power_source_item_energy"
CAPACITY_KEY = "power_source_item_max_energy"
CHARGE_VALUE = re.compile(
    rf'(\\"<identifier>k__BackingField\\":\\"{CHARGE_KEY}\\",[^{{}}]*?\\"valueInt\\":)(-?\d+)(?=[,}}])'
)


@dataclass(frozen=True)
class Recharge:
    field: str
    index: int
    uid: int
    label: str
    value_index: int
    charge: int
    capacity: int
    sprite_edits: tuple[tuple[str, str, str], ...]

    @property
    def needs_charge(self):
        return self.charge < self.capacity


def read_int_tag(item, key, label):
    keys, values = item["_keys"], item["_values"]
    if len(keys) != len(values) or keys.count(key) != 1:
        raise ValueError(f"{label}: expected exactly one paired {key} entry.")
    index = keys.index(key)
    value = values[index]
    if value.get("<identifier>k__BackingField") != key or type(value.get("valueInt")) is not int:
        raise ValueError(f"{label}: invalid {key} entry.")
    return index, value["valueInt"]


def plan_recharges(store):
    changes = []
    for field, index, item in iter_items(store):
        if field == "soldInvJSON" or item["identifier"] not in CELL_TYPES:
            continue
        uid = item["uniqueId"]
        name, atlas, sprite = CELL_TYPES[item["identifier"]]
        label = f"{name} #{uid}"
        value_index, charge = read_int_tag(item, CHARGE_KEY, label)
        _, capacity = read_int_tag(item, CAPACITY_KEY, label)
        if capacity <= 0:
            raise ValueError(f"{label}: invalid saved capacity {capacity}.")
        sprite_edits = []
        for key, target in zip(SPRITE_FIELDS, (atlas, sprite)):
            current = item.get(key)
            if not isinstance(current, str):
                raise ValueError(f"{label}: invalid {key} entry.")
            if current != target:
                sprite_edits.append((key, current, target))
        if charge < capacity or sprite_edits:
            changes.append(Recharge(field, index, uid, label, value_index, charge, capacity, tuple(sprite_edits)))
    return changes


def escaped_sprite_field(key, value):
    return compact(f'{compact(key)}:{compact(value)},')[1:-1]


def edit_save(raw, before, changes):
    expected = set()
    for change in changes:
        start, end = inventory_item_span(raw, change.field, change.uid)
        segment = raw[start:end]
        item_path = ("playerStore", "value", change.field, "<json>", "saveItems", change.index)
        if change.needs_charge:
            matches = list(CHARGE_VALUE.finditer(segment))
            if len(matches) != 1 or int(matches[0].group(2)) != change.charge:
                raise ValueError(f"{change.label}: could not uniquely locate the saved charge.")
            match = matches[0]
            segment = segment[:match.start(2)] + str(change.capacity) + segment[match.end(2):]
            expected.add(item_path + ("_values", change.value_index, "valueInt"))
        for key, current, target in change.sprite_edits:
            old = escaped_sprite_field(key, current)
            if segment.count(old) != 1:
                raise ValueError(f"{change.label}: could not uniquely locate {key}.")
            segment = segment.replace(old, escaped_sprite_field(key, target), 1)
            expected.add(item_path + (key,))
        raw = raw[:start] + segment + raw[end:]

    after = parse_save(raw)
    difference = expected.symmetric_difference(structural_diffs(before, after))
    if difference:
        raise ValueError(f"Unexpected or missing save change at {next(iter(difference))}.")
    remaining = plan_recharges(after["playerStore"]["value"])
    if remaining:
        raise ValueError(f"{remaining[0].label}: charge or sprite still needs updating.")
    return raw


def game_running():
    exe = "Probably Stolen.exe"
    result = subprocess.run(
        ["tasklist.exe", "/FI", f"IMAGENAME eq {exe}", "/FO", "CSV", "/NH"],
        capture_output=True, text=True, check=True,
    )
    return any(row and row[0].casefold() == exe.casefold() for row in csv.reader(result.stdout.splitlines()))


def write_save(path, backup_dir, original, edited, backup_label="recharge"):
    if sys.platform == "win32":
        if game_running():
            raise ValueError("Close Probably Stolen before writing the save.")
    else:
        print("Cannot check the game process on this platform. Probably Stolen must be closed.", file=sys.stderr)
    backup_dir = backup_dir.resolve()
    if backup_dir.is_relative_to(path.parent):
        raise ValueError("The backup directory must be outside the save folder.")
    backup_dir.mkdir(parents=True, exist_ok=True)
    stamp = datetime.datetime.now().strftime("%Y%m%d-%H%M%S-%f")
    backup = backup_dir / f"{path.stem}_before_{backup_label}_{stamp}{path.suffix}"
    with backup.open("xb") as file:
        file.write(original)
    if backup.read_bytes() != original:
        raise OSError("Backup verification failed; save not modified.")

    temp = tempfile.NamedTemporaryFile(dir=path.parent, suffix=".tmp", delete=False)
    staged = Path(temp.name)
    try:
        with temp:
            temp.write(edited)
        if staged.read_bytes() != edited:
            raise OSError("Staged save verification failed; save not modified.")
        if path.read_bytes() != original:
            raise ValueError("The save changed during processing; no edits were applied.")
        os.replace(staged, path)
    finally:
        staged.unlink(missing_ok=True)
    if path.read_bytes() != edited:
        raise OSError(f"Post-write verification failed. Original save backup: {backup}")
    return backup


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
        changes = plan_recharges(store)
        print(f"Save: {path}")
        if not changes:
            print("No cells need recharging or sprite updates.")
            return

        edited = edit_save(raw, before, changes).encode("utf-8")
        holders = holder_chains(store)
        for change in changes:
            chain = holders[(change.field, change.index)]
            location = f"{change.field} in {chain[0]}" if chain else change.field
            details = []
            if change.needs_charge:
                details.append(f"{change.charge}/{change.capacity} -> {change.capacity}/{change.capacity}")
            if change.sprite_edits:
                sprites = ", ".join(f"{current} -> {target}" for _, current, target in change.sprite_edits)
                details.append(f"sprite {sprites}")
            print(f"  {change.label} [{location}]: {'; '.join(details)}")

        if args.dry_run:
            print(f"Dry run: {len(changes)} cell(s) would be updated. No files written.")
            return
        backup = write_save(path, args.backup_dir, original, edited)
    except (OSError, ValueError, KeyError, TypeError, subprocess.CalledProcessError) as error:
        raise SystemExit(f"Recharge failed: {error}") from None

    print(f"Updated {len(changes)} cell(s) and verified the save.")
    print(f"Backup: {backup}")


if __name__ == "__main__":
    main()
