#!/usr/bin/env python3
"""Finish in-progress Cryptographic Desequencer, 3D Printer, and DNA Manipulator jobs.

Sets each working machine's saved progress to one below its target (for
example 124/125), the same state the game can save itself. The game then
completes the job the next time the machine runs a cycle: overnight when you
end the day, or immediately when you use a Turbo Booster on it. This lets the
game create the output exactly as it normally would (keycards, printed parts
with quality, DNA results). The machine still needs power for that cycle, and
the Desequencer's output slot must be empty. Jobs an older version of this
script left at their full target are moved back to one below it.

Hydroponics and the Ammo Press are listed but left alone, because the game
simulates each of their cycles (plant growth, individual rounds).

Usage:
    python finish_machines.py --dry-run    # preview without writing
    python finish_machines.py              # close the game before applying
    python finish_machines.py --save <path>

Before writing, verifies a backup outside the save folder. Uses targeted
replacements so the game's save format is preserved.
"""
import argparse
import re
import subprocess
from dataclasses import dataclass
from pathlib import Path

from recharge_cells import write_save
from upgrade_water import DEFAULT_BACKUP_DIR, DEFAULT_SAVE, compact, holder_chains, inventory_item_span
from upgrade_water import iter_items, parse_save, structural_diffs

SOLD_FIELD = "soldInvJSON"
PROGRESS_MACHINE_TAG = "PROGRESS_TYPE_MACHINE_TAG"
STATE_KEY = "MACHINE_STATE_TAG"
STATE_WORKING = "STATE_WORKING"
CURRENT_KEY = "MACHINE_PROGRESS_CURRENT_TAG"
TARGET_KEY = "MACHINE_PROGRESS_TARGET_TAG"
SPEED_KEY = "CURRENT_PROCESSING_SPEED_TAG"
DESEQUENCER = "desequencer"
DESEQUENCER_STATE_KEY = "DESEQUENCER_STATE_TAG"
DESEQUENCER_WORKING = "STATE_DESEQUENCING"
# The game's own tag name is misspelled.
DESEQUENCER_PROGRESS_KEY = "DESEQUQUENCER_PROGRESS_TAG"
LOCKED_TAG = "LOCKED_TAG"
SUPPORTED_MACHINES = {
    DESEQUENCER: "Cryptographic Desequencer",
    "printer": "3D Printer",
    "plant_dna_manipulator": "DNA Manipulator",
}


@dataclass(frozen=True)
class Finish:
    field: str
    index: int
    uid: int
    label: str
    progress_keys: tuple[str, ...]
    current: int
    target: int
    card: tuple[int, int, str, str] | None

    @property
    def ready(self):
        return self.target - 1


@dataclass(frozen=True)
class Skipped:
    field: str
    index: int
    label: str
    reason: str


def tag_value(item, key, label):
    keys, values = item["_keys"], item["_values"]
    if len(keys) != len(values) or keys.count(key) != 1:
        raise ValueError(f"{label}: expected exactly one paired {key} entry.")
    index = keys.index(key)
    value = values[index]
    if value.get("<identifier>k__BackingField") != key:
        raise ValueError(f"{label}: invalid {key} entry.")
    return index, value


def int_tag(item, key, label):
    index, value = tag_value(item, key, label)
    if type(value.get("valueInt")) is not int:
        raise ValueError(f"{label}: invalid {key} value.")
    return index, value["valueInt"]


def string_tag(item, key):
    if key not in item["_keys"]:
        return None
    return item["_values"][item["_keys"].index(key)].get("internalValueString")


def progress_text(current, target):
    return re.compile(rf"(?<!\d){current}/{target}(?!\d)")


def desequencer_card(items, machine, current, target, label):
    """Find the locked card being written, whose description shows the progress."""
    pattern = progress_text(current, target)
    cards = []
    for child in machine["childItems"]:
        if not (isinstance(child, int) and 0 <= child < len(items)):
            raise ValueError(f"{label}: invalid child item reference {child!r}.")
        card = items[child]
        description = card.get("shortDescription")
        if LOCKED_TAG in card["_keys"] and isinstance(description, str) and len(pattern.findall(description)) == 1:
            cards.append((child, card["uniqueId"], description, pattern.sub(f"{target - 1}/{target}", description)))
    return cards[0] if len(cards) == 1 else None


def plan_finishes(store):
    finishes, skipped = [], []
    items_by_field = {}
    for field, index, item in iter_items(store):
        if field == SOLD_FIELD or PROGRESS_MACHINE_TAG not in item["_keys"]:
            continue
        identifier = item["identifier"]
        uid = item["uniqueId"]
        label = f"{SUPPORTED_MACHINES.get(identifier, item['name'])} #{uid}"
        if identifier == DESEQUENCER:
            working = string_tag(item, DESEQUENCER_STATE_KEY) == DESEQUENCER_WORKING
        else:
            working = string_tag(item, STATE_KEY) == STATE_WORKING
        if not working:
            continue
        if identifier not in SUPPORTED_MACHINES:
            skipped.append(Skipped(field, index, label, "the game simulates each of its cycles, so it is left to finish normally"))
            continue
        _, current = int_tag(item, CURRENT_KEY, label)
        _, target = int_tag(item, TARGET_KEY, label)
        if target <= 0:
            raise ValueError(f"{label}: invalid saved target {target}.")
        if current == target - 1:
            continue
        speed = int_tag(item, SPEED_KEY, label)[1] if SPEED_KEY in item["_keys"] else 0
        if speed < 1:
            skipped.append(Skipped(field, index, label, f"processing speed {speed} would never reach the target"))
            continue
        progress_keys, card = (CURRENT_KEY,), None
        if identifier == DESEQUENCER:
            _, mirrored = int_tag(item, DESEQUENCER_PROGRESS_KEY, label)
            if mirrored != current:
                raise ValueError(f"{label}: {DESEQUENCER_PROGRESS_KEY} ({mirrored}) does not match {CURRENT_KEY} ({current}).")
            progress_keys += (DESEQUENCER_PROGRESS_KEY,)
            if field not in items_by_field:
                items_by_field[field] = [saved for f, _, saved in iter_items({field: store[field]})]
            card = desequencer_card(items_by_field[field], item, current, target, label)
        finishes.append(Finish(field, index, uid, label, progress_keys, current, target, card))
    return finishes, skipped


def int_value_pattern(key):
    return re.compile(
        rf'(\\"<identifier>k__BackingField\\":\\"{key}\\",[^{{}}]*?\\"valueInt\\":)(-?\d+)(?=[,}}])'
    )


def escaped_field(key, value):
    # The game's save escapes "/" as "\/" in the inventory string.
    return compact(f'{compact(key)}:{compact(value)}')[1:-1].replace("/", "\\/")


def edit_save(raw, before, finishes):
    expected = set()
    before_items = {(field, index): item for field, index, item in iter_items(before["playerStore"]["value"])}
    for finish in finishes:
        start, end = inventory_item_span(raw, finish.field, finish.uid)
        segment = raw[start:end]
        item_path = ("playerStore", "value", finish.field, "<json>", "saveItems", finish.index)
        for key in finish.progress_keys:
            matches = list(int_value_pattern(key).finditer(segment))
            if len(matches) != 1 or int(matches[0].group(2)) != finish.current:
                raise ValueError(f"{finish.label}: could not uniquely locate {key}.")
            segment = segment[:matches[0].start(2)] + str(finish.ready) + segment[matches[0].end(2):]
            value_index = before_items[(finish.field, finish.index)]["_keys"].index(key)
            expected.add(item_path + ("_values", value_index, "valueInt"))
        raw = raw[:start] + segment + raw[end:]

        if finish.card:
            card_index, card_uid, old, new = finish.card
            start, end = inventory_item_span(raw, finish.field, card_uid)
            segment = raw[start:end]
            old_field = escaped_field("shortDescription", old)
            if segment.count(old_field) != 1:
                raise ValueError(f"{finish.label}: could not uniquely locate the card's progress description.")
            raw = raw[:start] + segment.replace(old_field, escaped_field("shortDescription", new), 1) + raw[end:]
            expected.add(("playerStore", "value", finish.field, "<json>", "saveItems", card_index, "shortDescription"))

    after = parse_save(raw)
    difference = expected.symmetric_difference(structural_diffs(before, after))
    if difference:
        raise ValueError(f"Unexpected or missing save change at {next(iter(difference))}.")
    remaining, _ = plan_finishes(after["playerStore"]["value"])
    if remaining:
        raise ValueError(f"{remaining[0].label}: progress is not one below its target.")
    return raw


def location(holders, field, index):
    chain = holders[(field, index)]
    return f"{field} in {chain[0]}" if chain else field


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
        finishes, skipped = plan_finishes(store)
        holders = holder_chains(store)
        print(f"Save: {path}")
        for skip in skipped:
            print(f"  Skipped {skip.label} [{location(holders, skip.field, skip.index)}]: {skip.reason}.")
        if not finishes:
            print("No supported machines need their progress changed.")
            return

        edited = edit_save(raw, before, finishes).encode("utf-8")
        for finish in finishes:
            print(f"  {finish.label} [{location(holders, finish.field, finish.index)}]: "
                  f"progress {finish.current}/{finish.target} -> {finish.ready}/{finish.target}")

        if args.dry_run:
            print(f"Dry run: {len(finishes)} machine(s) would be set one cycle from done. No files written.")
            return
        backup = write_save(path, args.backup_dir, original, edited, backup_label="finish_machines")
    except (OSError, ValueError, KeyError, TypeError, subprocess.CalledProcessError) as error:
        raise SystemExit(f"Finish machines failed: {error}") from None

    print(f"Set {len(finishes)} machine job(s) one cycle from done and verified the save.")
    print("They complete on the machine's next cycle: end the day, or use a Turbo Booster on the machine.")
    print("The machine needs power for that cycle, and the Desequencer's output slot must be empty.")
    print(f"Backup: {backup}")


if __name__ == "__main__":
    main()
