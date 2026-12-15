#!/usr/bin/env python3
"""Add (or remove) Credits in a Probably Stolen save slot.

Changes, for the chosen slot:
- save_<slot>.es3: playerStore.value.playerCash += amount, and the final existing
  entry of runStats.creditsByDay and runStats.netWorthByDay += amount.
  No history entries are appended and earlier entries are not touched.
- saves_index.es3: preview_<slot>.value.credit is set to the new playerCash.
  history_<slot>, other previews and dated save_<slot>_day*.es3 snapshots are untouched.

Both files are edited with targeted text replacements so the on-disk format
(including unquoted numeric keys) is preserved. Both originals are backed up
together outside the save folder before writing, and the result is reread and
verified; on failure the originals are restored.

Usage:
    python add_credits.py 600                     # add 600
    python add_credits.py 600 --dry-run           # report only
    python add_credits.py -250                    # remove 250
    python add_credits.py 600 --expect-cash 67    # only apply if cash is currently 67
"""
import argparse
import datetime
import json
import os
import re
import shutil
import subprocess
import sys
from pathlib import Path

USER_HOME = Path(os.environ["USERPROFILE"])
DEFAULT_SAVE_DIR = USER_HOME / "AppData" / "LocalLow" / "Questing Goose Studio" / "Probably Stolen"
DEFAULT_BACKUP_DIR = USER_HOME / "Documents" / "ProbablyStolen_SaveBackups"
INDEX_NAME = "saves_index.es3"
NUMERIC_KEY = re.compile(r'([{,]\s*)(-?\d+)(\s*:)')


def parse_save(text):
    return json.loads(NUMERIC_KEY.sub(r'\1"\2"\3', text))


def running_game_processes():
    try:
        out = subprocess.run(["tasklist", "/FO", "CSV", "/NH"], capture_output=True, text=True, check=True).stdout
    except (OSError, subprocess.CalledProcessError):
        return []
    names = [line.split('","')[0].strip('"') for line in out.splitlines()]
    return [n for n in names if "probably" in n.lower()]


def object_span(raw, start):
    depth, in_string, i = 0, False, start
    while True:
        c = raw[i]
        if in_string:
            if c == "\\":
                i += 1
            elif c == '"':
                in_string = False
        elif c == '"':
            in_string = True
        elif c == "{":
            depth += 1
        elif c == "}":
            depth -= 1
            if depth == 0:
                return start, i + 1
        i += 1


def unique_match(pattern, text, context):
    matches = list(re.finditer(pattern, text))
    if len(matches) != 1:
        raise SystemExit(f"Expected exactly one match for {context}, found {len(matches)}; aborting.")
    return matches[0]


def replace_span(text, start, end, new):
    return text[:start] + new + text[end:]


def edit_save(raw, old_cash, new_cash, amount):
    m = unique_match(r'"playerCash":(-?\d+)', raw, "playerCash")
    if int(m.group(1)) != old_cash:
        raise SystemExit("playerCash in text does not match parsed value; aborting.")
    raw = replace_span(raw, m.start(1), m.end(1), str(new_cash))
    for series in ("creditsByDay", "netWorthByDay"):
        m = unique_match(rf'"{series}":\[(-?\d+(?:,-?\d+)*)\]', raw, series)
        last = m.group(1).rsplit(",", 1)[-1]
        last_start = m.end(1) - len(last)
        raw = replace_span(raw, last_start, m.end(1), str(int(last) + amount))
    return raw


def edit_index(raw, slot, old_credit, new_cash):
    m = unique_match(rf'"preview_{slot}":\{{', raw, f"preview_{slot}")
    start, end = object_span(raw, m.end() - 1)
    segment = raw[start:end]
    credit = unique_match(r'"credit":(-?\d+)', segment, f"preview_{slot} credit")
    if int(credit.group(1)) != old_credit:
        raise SystemExit(f"preview_{slot} credit in text does not match parsed value; aborting.")
    segment = replace_span(segment, credit.start(1), credit.end(1), str(new_cash))
    return raw[:start] + segment + raw[end:]


def structural_diffs(a, b, path=()):
    if type(a) is not type(b):
        return [path]
    if isinstance(a, dict):
        if list(a) != list(b):
            return [path]
        return [d for k in a for d in structural_diffs(a[k], b[k], path + (k,))]
    if isinstance(a, list):
        if len(a) != len(b):
            return [path]
        return [d for i, (x, y) in enumerate(zip(a, b)) for d in structural_diffs(x, y, path + (i,))]
    return [] if a == b else [path]


def read_state(save, index, slot):
    store = save["playerStore"]["value"]
    stats = store["runStats"]
    preview = index.get(f"preview_{slot}")
    if preview is None:
        raise SystemExit(f"{INDEX_NAME} has no preview_{slot}; aborting.")
    if preview["value"]["slotId"] != slot or store.get("saveSlotId", slot) != slot:
        raise SystemExit(f"Slot ID mismatch (preview {preview['value']['slotId']}, "
                         f"save {store.get('saveSlotId')}, expected {slot}); aborting.")
    if not stats["creditsByDay"] or not stats["netWorthByDay"]:
        raise SystemExit("creditsByDay/netWorthByDay history is empty; aborting.")
    return {
        "playerCash": store["playerCash"],
        "creditsByDay[-1]": stats["creditsByDay"][-1],
        "netWorthByDay[-1]": stats["netWorthByDay"][-1],
        f"preview_{slot}.credit": preview["value"]["credit"],
    }


def verify(save_before, save_after, index_before, index_after, slot, amount, before):
    stats = ("playerStore", "value", "runStats")
    allowed_save = {
        ("playerStore", "value", "playerCash"),
        stats + ("creditsByDay", len(save_before["playerStore"]["value"]["runStats"]["creditsByDay"]) - 1),
        stats + ("netWorthByDay", len(save_before["playerStore"]["value"]["runStats"]["netWorthByDay"]) - 1),
    }
    allowed_index = {(f"preview_{slot}", "value", "credit")}
    for name, diffs, allowed in (("save", structural_diffs(save_before, save_after), allowed_save),
                                 ("index", structural_diffs(index_before, index_after), allowed_index)):
        unexpected = [p for p in diffs if p not in allowed]
        if unexpected:
            raise SystemExit(f"Unexpected {name} change at {unexpected[0]}; aborting.")
    after = read_state(save_after, index_after, slot)
    expected_cash = before["playerCash"] + amount
    if (after["playerCash"] != expected_cash
            or after["creditsByDay[-1]"] != before["creditsByDay[-1]"] + amount
            or after["netWorthByDay[-1]"] != before["netWorthByDay[-1]"] + amount
            or after[f"preview_{slot}.credit"] != expected_cash):
        raise SystemExit("Verification of new values failed; aborting.")
    return after


def write_atomic(path, text):
    temp = path.with_name(path.name + ".tmp")
    with open(temp, "w", encoding="utf-8", newline="") as fh:
        fh.write(text)
    os.replace(temp, path)


def main():
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("amount", type=int, help="credits to add (negative to remove)")
    parser.add_argument("--slot", type=int, default=0, help="save slot ID (default: 0)")
    parser.add_argument("--save-dir", type=Path, default=DEFAULT_SAVE_DIR)
    parser.add_argument("--backup-dir", type=Path, default=DEFAULT_BACKUP_DIR)
    parser.add_argument("--expect-cash", type=int,
                        help="abort unless playerCash currently equals this (guards against double-applying)")
    parser.add_argument("--dry-run", action="store_true", help="report planned changes without writing")
    args = parser.parse_args()

    if args.amount == 0:
        raise SystemExit("Amount is 0; nothing to do.")
    running = running_game_processes()
    if running and not args.dry_run:
        raise SystemExit(f"Close the game first (running: {', '.join(running)}).")

    save_path = args.save_dir / f"save_{args.slot}.es3"
    index_path = args.save_dir / INDEX_NAME
    missing = [str(p) for p in (save_path, index_path) if not p.is_file()]
    if missing:
        raise SystemExit(f"Not found: {', '.join(missing)}")
    save_raw = save_path.read_bytes().decode("utf-8")
    index_raw = index_path.read_bytes().decode("utf-8")
    save_before, index_before = parse_save(save_raw), parse_save(index_raw)
    before = read_state(save_before, index_before, args.slot)

    if before["playerCash"] != before[f"preview_{args.slot}.credit"]:
        print(f"Note: preview credit ({before[f'preview_{args.slot}.credit']}) differs from "
              f"playerCash ({before['playerCash']}); it will be set to the new playerCash.")
    if args.expect_cash is not None and before["playerCash"] != args.expect_cash:
        raise SystemExit(f"playerCash is {before['playerCash']}, expected {args.expect_cash}; not changing anything.")
    new_cash = before["playerCash"] + args.amount
    if new_cash < 0:
        raise SystemExit(f"playerCash would become {new_cash}; aborting.")

    save_edited = edit_save(save_raw, before["playerCash"], new_cash, args.amount)
    index_edited = edit_index(index_raw, args.slot, before[f"preview_{args.slot}.credit"], new_cash)
    for name, old, new in ((save_path.name, save_raw, save_edited), (INDEX_NAME, index_raw, index_edited)):
        if len(NUMERIC_KEY.findall(old)) != len(NUMERIC_KEY.findall(new)):
            raise SystemExit(f"Numeric-key layout changed unexpectedly in {name}; aborting.")
    after = verify(save_before, parse_save(save_edited), index_before, parse_save(index_edited),
                   args.slot, args.amount, before)

    print(f"Save dir: {args.save_dir}")
    print(f"Slot {args.slot}: {args.amount:+d} credits")
    for key in before:
        print(f"  {key:<22} {before[key]:>8} -> {after[key]}")

    if args.dry_run:
        print("Dry run: no files written.")
        return

    stamp = datetime.datetime.now().strftime("%Y%m%d-%H%M%S")
    backup_dir = args.backup_dir / f"credits_slot{args.slot}_{stamp}"
    backup_dir.mkdir(parents=True, exist_ok=False)
    for path in (save_path, index_path):
        backup = backup_dir / path.name
        shutil.copy2(path, backup)
        if backup.read_bytes() != path.read_bytes():
            raise SystemExit("Backup verification failed; save not modified.")

    try:
        write_atomic(save_path, save_edited)
        write_atomic(index_path, index_edited)
        verify(save_before, parse_save(save_path.read_bytes().decode("utf-8")),
               index_before, parse_save(index_path.read_bytes().decode("utf-8")),
               args.slot, args.amount, before)
    except BaseException:
        for path in (save_path, index_path):
            shutil.copy2(backup_dir / path.name, path)
        print("Write or post-write verification failed; originals restored from backup.", file=sys.stderr)
        raise
    print("Done. Both files updated and verified from disk.")
    print(f"Backup:   {backup_dir}")


if __name__ == "__main__":
    main()
