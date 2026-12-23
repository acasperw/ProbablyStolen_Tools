"""Shared save-format and file helpers for the command-line tools."""

import csv
import datetime
import json
import os
import re
import subprocess
import sys
import tempfile
from pathlib import Path

USER_HOME = Path(os.environ["USERPROFILE"])
DEFAULT_SAVE_DIR = USER_HOME / "AppData" / "LocalLow" / "Questing Goose Studio" / "Probably Stolen"
DEFAULT_SAVE = DEFAULT_SAVE_DIR / "save_0.es3"
DEFAULT_BACKUP_DIR = USER_HOME / "Documents" / "ProbablyStolen_SaveBackups"
SOLD_FIELD = "soldInvJSON"
VENDING_FIELDS = {"vendingMachineInvJSON", "vendingFountainInvJSON"}
NUMERIC_KEY = re.compile(r'([{,]\s*)(-?\d+)(\s*:)')


def parse_save(text):
    return json.loads(NUMERIC_KEY.sub(r'\1"\2"\3', text))


def compact(value):
    return json.dumps(value, separators=(",", ":"), ensure_ascii=False)


def iter_items(store):
    for field, value in store.items():
        if field.endswith("InvJSON") and isinstance(value, str) and value:
            for index, item in enumerate(json.loads(value).get("saveItems", [])):
                yield field, index, item


def holder_chains(store):
    """Map (field, item_index) to the identifiers of the items containing it, innermost first."""
    chains = {}
    for field, value in store.items():
        if not (field.endswith("InvJSON") and isinstance(value, str) and value):
            continue
        items = json.loads(value).get("saveItems", [])
        parent_index = {child: index for index, item in enumerate(items) for child in item.get("childItems", [])}
        for index in range(len(items)):
            chain, current, seen = [], index, {index}
            while current in parent_index and parent_index[current] not in seen:
                current = parent_index[current]
                seen.add(current)
                chain.append(items[current]["identifier"])
            chains[(field, index)] = chain
    return chains


def string_value_span(raw, field):
    marker = f'"{field}":"'
    assert raw.count(marker) == 1, f"expected one {field}"
    start = raw.index(marker) + len(marker)
    i = start
    while raw[i] != '"':
        i += 2 if raw[i] == "\\" else 1
    return start, i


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


def inventory_item_span(raw, field, uid):
    span_start, span_end = string_value_span(raw, field)
    key = f'\\"uniqueId\\":{uid},'
    body = raw[span_start:span_end]
    if body.count(key) != 1:
        raise SystemExit(f"Could not uniquely locate item {uid} in {field}; aborting.")
    item_marker = '{\\"identifier\\":'
    pos = body.index(key)
    item_start = body.rfind(item_marker, 0, pos)
    if item_start == -1:
        raise SystemExit(f"Could not locate the start of item {uid} in {field}; aborting.")
    next_item = body.find(item_marker, pos)
    item_end = next_item if next_item != -1 else len(body)
    return span_start + item_start, span_start + item_end


def structural_diffs(a, b, path=(), *, embedded_json=True):
    if embedded_json and isinstance(a, str) and isinstance(b, str) and a != b and a[:1] in "{[":
        try:
            return structural_diffs(json.loads(a), json.loads(b), path + ("<json>",), embedded_json=embedded_json)
        except ValueError:
            pass
    if type(a) is not type(b):
        return [path]
    if isinstance(a, dict):
        if list(a) != list(b):
            return [path]
        return [d for k in a for d in structural_diffs(a[k], b[k], path + (k,), embedded_json=embedded_json)]
    if isinstance(a, list):
        if len(a) != len(b):
            return [path]
        return [d for i, (x, y) in enumerate(zip(a, b))
                for d in structural_diffs(x, y, path + (i,), embedded_json=embedded_json)]
    return [] if a == b else [path]


def running_game_processes():
    try:
        out = subprocess.run(["tasklist", "/FO", "CSV", "/NH"], capture_output=True, text=True, check=True).stdout
    except (OSError, subprocess.CalledProcessError):
        return []
    names = [line.split('","')[0].strip('"') for line in out.splitlines()]
    return [n for n in names if "probably" in n.lower()]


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
