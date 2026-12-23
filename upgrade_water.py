#!/usr/bin/env python3
"""Upgrade filled water containers in a Probably Stolen save.

- By default, eligible containers whose actual purity is below High-Quality get a
  High-Quality liquid mix (same total volume) plus High-Quality labels/conditions.
- --pure-water instead targets the game's Pure Water tier (99.9%+ purity).
- Eligible containers whose actual purity is already High-Quality but whose label is not
  only get their labels/conditions fixed.
- Bottles, pitchers, jugs and water tanks are upgraded. Vending machine/fountain stock,
  containers sitting inside a machine (e.g. a jug in the water purifier),
  empty containers, rations, non-water liquids and water above the selected
  tier keep their liquid.
- Any of those skipped items (except empty ones, which the game relabels when
  refilled) whose shown label differs from its actual label gets its label
  corrected to the actual one (liquid untouched).
- Sold items are never changed.
- --fill-containers also tops eligible containers (including empty ones) up to their full capacity with water of the selected tier. Water
  already in the tier, or above High-Quality, keeps its own mix when topped up.
  Fill-level sprites and the WATER/household item type are recomputed by the
  game when the save loads, so only the liquid needs editing.

The save is edited in place with targeted text replacements so the on-disk
format (including unquoted numeric keys) is preserved. A backup is written
outside the save folder before anything is changed.

Usage:
    python upgrade_water.py              # apply
    python upgrade_water.py --dry-run    # report only
    python upgrade_water.py --pure-water # upgrade eligible water to Pure Water
    python upgrade_water.py --fill-containers  # also fill eligible containers to full
"""
import argparse
import datetime
import json
import os
import re
import shutil
import sys
from pathlib import Path

from save_common import DEFAULT_BACKUP_DIR, DEFAULT_SAVE, NUMERIC_KEY, SOLD_FIELD, VENDING_FIELDS
from save_common import compact, holder_chains, inventory_item_span, iter_items, object_span, parse_save
from save_common import running_game_processes, structural_diffs

WATER_CATEGORY = "CATEGORY_WATER_PURITY"
HQ_IDENTIFIER = "High-Quality Water"
PURE_IDENTIFIER = "Pure Water"
UNKNOWN_WATER = "Unknown Water"
# Purity is WATER parts per 10,000 of all liquid parts (9900 = 99%), as in WaterHelper.GetWaterPurity.
PURITY_SCALE = 10000
# WaterFeatureHelper.WATER_PURITIES: each grade's minimum purity, best first, with its English label.
WATER_GRADES = (
    (9990, PURE_IDENTIFIER), (9900, HQ_IDENTIFIER), (9800, "Basewater"),
    (9600, "Ghostwater"), (9000, "Rustwater"), (3500, "Gutterflow"),
)
GRADE_MINIMUMS = {grade: minimum for minimum, grade in WATER_GRADES}
PURE_MIN, PURE_MAX = GRADE_MINIMUMS[PURE_IDENTIFIER], PURITY_SCALE
HQ_MIN, HQ_MAX = GRADE_MINIMUMS[HQ_IDENTIFIER], PURE_MIN - 1
PART_PREFIX = "CURRENT_PART_"
CAPACITY_KEY = "LIQUID_CONTAINER_CAPACITY"
LABEL_KEYS = ("publicDisplay", "actualDisplay", "fakeCondition", "realCondition")
WATER_CONTAINER_IDENTIFIER = re.compile(r"(bottled_water|water_pitcher|water_jug|water_tank)$")
# Anything holding an item that does not match this (a machine, a bay of machines, ...) excludes it.
STORAGE_HOLDER_IDENTIFIER = re.compile(r"(save_bag|storage_bay|storage_bay_large|smuggler_bay|backpack)$")

# Used only when the save has no High-Quality water left to copy from.
FALLBACK_HQ_CONDITION = {
    "display": HQ_IDENTIFIER, "identifier": HQ_IDENTIFIER, "modValue": 50, "modValueDisplay": 0,
    "isTransformative": False, "category": WATER_CATEGORY, "hiddenAsPublic": False,
    "customValue": HQ_MIN, "onActivateActionId": None, "compareValue": 0,
}
FALLBACK_TEMPLATE = {
    "source": "built-in fallback",
    "publicDisplay": "High-Quality Water (99%-99.9% Purity)",
    "actualDisplay": "High-Quality Water (99%-99.9% Purity)",
    "fakeCondition": FALLBACK_HQ_CONDITION,
    "realCondition": FALLBACK_HQ_CONDITION,
    "parts": {"WATER": 795833, "HEAVY_METAL": 2308, "CHEMICAL_CONTAMINANT": 4618},
}


def purity(parts):
    total = sum(parts.values())
    return parts.get("WATER", 0) * PURITY_SCALE // total if total else None


def water_grade(water_purity):
    return next((grade for minimum, grade in WATER_GRADES if water_purity >= minimum), UNKNOWN_WATER)


def item_kv(item):
    return dict(zip(item.get("_keys", []), item.get("_values", [])))


def liquid_parts(item):
    return {k[len(PART_PREFIX):]: v["valueInt"] for k, v in item_kv(item).items() if k.startswith(PART_PREFIX)}


def water_features(store):
    return {
        f["parentItemUniqueId"]: (i, f)
        for i, f in enumerate(store["savedItemFeatureList"])
        if f.get("category") == WATER_CATEGORY
    }


def find_template(store, features):
    for field, _, item in iter_items(store):
        entry = features.get(item["uniqueId"])
        if not entry:
            continue
        feature = entry[1]
        parts = liquid_parts(item)
        if (feature["fakeCondition"]["identifier"] == HQ_IDENTIFIER
                and feature["realCondition"]["identifier"] == HQ_IDENTIFIER
                and feature["publicDisplay"] == feature["actualDisplay"]
                and purity(parts) is not None and HQ_MIN <= purity(parts) <= HQ_MAX):
            return {
                "source": f"{field} item {item['uniqueId']} ({item['name']}, {purity(parts)})",
                "publicDisplay": feature["publicDisplay"],
                "actualDisplay": feature["actualDisplay"],
                "fakeCondition": feature["fakeCondition"],
                "realCondition": feature["realCondition"],
                "parts": {k: v for k, v in parts.items() if v},
            }
    return FALLBACK_TEMPLATE


def scaled_mix(template_parts, all_part_names, total, target_purity=None):
    template_total = sum(template_parts.values())
    mix = {name: 0 for name in all_part_names}
    if target_purity is not None:
        contaminant_total = sum(amount for name, amount in template_parts.items() if name != "WATER")
        if contaminant_total == 0:
            raise SystemExit("Template has no contaminant distribution; cannot build a target mix.")
        target_contaminants = total - (target_purity * total + PURITY_SCALE - 1) // PURITY_SCALE
        assigned = 0
        for name, amount in template_parts.items():
            if name == "WATER":
                continue
            mix[name] = target_contaminants * amount // contaminant_total
            assigned += mix[name]
        if assigned < target_contaminants:
            name = next(name for name, amount in template_parts.items() if name != "WATER" and amount)
            mix[name] += target_contaminants - assigned
        mix["WATER"] = total - target_contaminants
        return mix
    for name, amount in template_parts.items():
        if name != "WATER":
            mix[name] = total * amount // template_total
    mix["WATER"] = total - sum(v for k, v in mix.items() if k != "WATER")
    return mix


def container_capacity(item):
    return item_kv(item).get(CAPACITY_KEY, {}).get("valueInt", 0)


def in_tier_mix(own_parts, template_parts, total, target_min, target_max, target_purity):
    """Top up with the container's own mix if it stays in the tier, else use the template mix."""
    own_mix = scaled_mix(own_parts, own_parts.keys(), total)
    if target_min <= purity(own_mix) <= target_max:
        return own_mix
    return scaled_mix(template_parts, own_parts.keys(), total, target_purity=target_purity)


def plan_changes(store, template, pure_water=False, fill=False):
    features = water_features(store)
    chains = holder_chains(store)
    target_min = PURE_MIN if pure_water else HQ_MIN
    target_max = PURE_MAX if pure_water else HQ_MAX
    target_identifier = PURE_IDENTIFIER if pure_water else HQ_IDENTIFIER
    target_template = template
    if pure_water:
        pure_condition = dict(template["realCondition"])
        pure_condition.update({
            "display": PURE_IDENTIFIER,
            "identifier": PURE_IDENTIFIER,
            "modValue": 100,
            "customValue": PURE_MIN,
        })
        target_template = {
            **template,
            "publicDisplay": "Pure Water (99.9%+ Purity)",
            "actualDisplay": "Pure Water (99.9%+ Purity)",
            "fakeCondition": pure_condition,
            "realCondition": pure_condition,
        }
    plans, notes = [], []
    for field, index, item in iter_items(store):
        uid = item["uniqueId"]
        if uid not in features:
            continue
        feature_index, feature = features[uid]
        parts = liquid_parts(item)
        total = sum(parts.values())
        fill_to = max(total, container_capacity(item)) if fill else total
        label = f"{field} item {uid} ({item['name']})"
        if field == SOLD_FIELD:
            continue
        current = purity(parts)
        machine = next((h for h in chains[(field, index)] if not STORAGE_HOLDER_IDENTIFIER.search(h)), None)
        keeps_liquid_but_fillable = False
        if field in VENDING_FIELDS:
            skip_reason = f"in {field}"
        elif not WATER_CONTAINER_IDENTIFIER.search(item["identifier"]):
            skip_reason = "not a bottle, pitcher, jug or water tank"
        elif machine:
            skip_reason = f"inside {machine}"
        elif fill_to == 0:
            skip_reason = "empty"
        elif not pure_water and current is not None and current > HQ_MAX:
            skip_reason = f"purity {current} is above High-Quality"
            keeps_liquid_but_fillable = fill_to > total
        else:
            skip_reason = None
        if skip_reason:
            label_matches = (feature["publicDisplay"] == feature["actualDisplay"]
                             and feature["fakeCondition"] == feature["realCondition"])
            if not keeps_liquid_but_fillable and (total == 0 or label_matches):
                notes.append(f"skip {label}: {skip_reason}")
                continue
            new_parts = scaled_mix(parts, parts.keys(), fill_to) if keeps_liquid_but_fillable else None
            plans.append({
                "uid": uid, "label": f"{label} [{skip_reason}]", "field": field, "item_index": index,
                "feature_index": feature_index, "feature": feature, "old_total": total, "total": fill_to,
                "old_purity": current, "new_purity": purity(new_parts) if new_parts else current or 0,
                "new_parts": new_parts, "old_label": feature["publicDisplay"], "requires_hq": False,
                "target": {
                    "publicDisplay": feature["actualDisplay"], "actualDisplay": feature["actualDisplay"],
                    "fakeCondition": feature["realCondition"], "realCondition": feature["realCondition"],
                },
            })
            continue
        target_purity = target_min if pure_water else None
        new_parts = None
        if current is None or current < target_min:
            new_parts = scaled_mix(template["parts"], parts.keys(), fill_to, target_purity=target_purity)
        elif fill_to > total:
            new_parts = in_tier_mix(parts, template["parts"], fill_to, target_min, target_max, target_purity)
        if new_parts is not None:
            new_purity = purity(new_parts)
            if not target_min <= new_purity <= target_max:
                raise SystemExit(f"Template mix gives purity {new_purity} for {label}; aborting.")
        else:
            new_purity = current
        labels_ok = all(feature[k] == target_template[k] for k in LABEL_KEYS)
        if new_parts is None and labels_ok and feature["customIntValue1"] == new_purity:
            notes.append(f"ok   {label}: already {target_identifier} ({current})")
            continue
        plans.append({
            "uid": uid, "label": label, "field": field, "item_index": index,
            "feature_index": feature_index, "feature": feature, "old_total": total, "total": fill_to,
            "old_purity": current, "new_purity": new_purity, "new_parts": new_parts,
            "old_label": feature["publicDisplay"], "requires_hq": True,
            "target_min": target_min, "target_max": target_max,
            "target_identifier": target_identifier,
            "target": {k: target_template[k] for k in LABEL_KEYS},
        })
    return plans, notes


def replace_once(text, old, new, context):
    if text.count(old) != 1:
        raise SystemExit(f"Could not uniquely locate {old[:60]!r} in {context}; aborting.")
    return text.replace(old, new)


def apply_feature_edit(raw, plan, template):
    uid, feature = plan["uid"], plan["feature"]
    spans = []
    for m in re.finditer(rf'"parentItemUniqueId":{uid},', raw):
        start, end = object_span(raw, raw.rfind("{", 0, m.start()))
        if json.loads(raw[start:end]).get("category") == WATER_CATEGORY:
            spans.append((start, end))
    if len(spans) != 1:
        raise SystemExit(f"Expected one water feature for item {uid}, found {len(spans)}; aborting.")
    start, end = spans[0]
    segment = raw[start:end]
    context = f"water feature of {uid}"
    for key in ("publicDisplay", "actualDisplay"):
        segment = replace_once(segment, f'"{key}":{compact(feature[key])}', f'"{key}":{compact(template[key])}', context)
    for key in ("fakeCondition", "realCondition"):
        segment = replace_once(segment, f'"{key}":{compact(feature[key])}', f'"{key}":{compact(template[key])}', context)
    segment = replace_once(segment, f'"customIntValue1":{feature["customIntValue1"]},',
                           f'"customIntValue1":{plan["new_purity"]},', context)
    return raw[:start] + segment + raw[end:]


def apply_liquid_edit(raw, plan):
    start, end = inventory_item_span(raw, plan["field"], plan["uid"])
    segment = raw[start:end]
    for part, amount in plan["new_parts"].items():
        pattern = re.compile(r'(\\"<identifier>k__BackingField\\":\\"' + PART_PREFIX + re.escape(part)
                             + r'\\",[^{}]*?\\"valueInt\\":)-?\d+')
        segment, count = pattern.subn(lambda m: m.group(1) + str(amount), segment)
        if count != 1:
            raise SystemExit(f"Could not locate {PART_PREFIX}{part} for item {plan['uid']}; aborting.")
    return raw[:start] + segment + raw[end:]


def verify(before, after, plans):
    store_before = before["playerStore"]["value"]
    store_after = after["playerStore"]["value"]
    allowed_features = {p["feature_index"] for p in plans}
    allowed_items = {(p["field"], p["item_index"]) for p in plans if p["new_parts"]}
    for path in structural_diffs(before, after):
        if path[:3] == ("playerStore", "value", "savedItemFeatureList") and path[3] in allowed_features:
            continue
        if (len(path) == 9 and path[:2] == ("playerStore", "value") and path[3:5] == ("<json>", "saveItems")
                and (path[2], path[5]) in allowed_items and path[6] == "_values" and path[8] == "valueInt"):
            item = json.loads(store_before[path[2]])["saveItems"][path[5]]
            if item["_keys"][path[7]].startswith(PART_PREFIX):
                continue
        raise SystemExit(f"Unexpected change at {path}; aborting.")
    features = water_features(store_after)
    items = {(f, i): item for f, i, item in iter_items(store_after)}
    for p in plans:
        feature = features[p["uid"]][1]
        parts = liquid_parts(items[(p["field"], p["item_index"])])
        actual = purity(parts)
        ok = (sum(parts.values()) == p["total"]
              and all(feature[k] == p["target"][k] for k in LABEL_KEYS)
              and feature["customIntValue1"] == p["new_purity"])
        if p["requires_hq"]:
            ok = (ok and p["target_min"] <= actual <= p["target_max"] and actual == p["new_purity"]
                  and feature["fakeCondition"]["identifier"] == p["target_identifier"]
                  and feature["realCondition"]["identifier"] == p["target_identifier"])
        else:
            ok = ok and actual == p["new_purity"]
        if not ok:
            raise SystemExit(f"Verification failed for {p['label']}; aborting.")


def main():
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--save", type=Path, default=DEFAULT_SAVE, help="save file to edit (default: save_0.es3)")
    parser.add_argument("--backup-dir", type=Path, default=DEFAULT_BACKUP_DIR)
    parser.add_argument("--dry-run", action="store_true", help="report planned changes without writing")
    parser.add_argument("--pure-water", action="store_true",
                        help="upgrade eligible filled containers to Pure Water (99.9%%+)")
    parser.add_argument("--fill-containers", action="store_true",
                        help="also fill eligible containers (including empty ones) to full capacity")
    args = parser.parse_args()

    running = running_game_processes()
    if running and not args.dry_run:
        raise SystemExit(f"Close the game first (running: {', '.join(running)}).")

    raw = args.save.read_bytes().decode("utf-8")
    before = parse_save(raw)
    store = before["playerStore"]["value"]
    template = find_template(store, water_features(store))
    plans, notes = plan_changes(store, template, args.pure_water, args.fill_containers)

    print(f"Save:     {args.save}")
    print(f"Template: {template['source']}")
    for note in notes:
        print("  " + note)
    if not plans:
        print("Nothing to change.")
        return
    for p in plans:
        kind = "liquid + labels" if p["new_parts"] else "labels only"
        volume = p["total"] if p["old_total"] == p["total"] else f"{p['old_total']} -> {p['total']}"
        old_purity = "empty" if p["old_purity"] is None else p["old_purity"]
        print(f"  EDIT {p['label']}: {p['old_label']} / actual {old_purity} -> "
              f"{p['target']['publicDisplay']} / actual {p['new_purity']} ({kind}, volume {volume})")

    edited = raw
    for p in plans:
        edited = apply_feature_edit(edited, p, p["target"])
        if p["new_parts"]:
            edited = apply_liquid_edit(edited, p)
    if len(NUMERIC_KEY.findall(edited)) != len(NUMERIC_KEY.findall(raw)):
        raise SystemExit("Numeric-key layout changed unexpectedly; aborting.")
    verify(before, parse_save(edited), plans)

    if args.dry_run:
        print("Dry run: no files written.")
        return

    args.backup_dir.mkdir(parents=True, exist_ok=True)
    stamp = datetime.datetime.now().strftime("%Y%m%d-%H%M%S")
    backup = args.backup_dir / f"{args.save.stem}_backup_{stamp}{args.save.suffix}"
    shutil.copy2(args.save, backup)
    if backup.read_bytes() != args.save.read_bytes():
        raise SystemExit("Backup verification failed; save not modified.")

    temp = args.save.with_name(args.save.name + ".tmp")
    with open(temp, "w", encoding="utf-8", newline="") as fh:
        fh.write(edited)
    os.replace(temp, args.save)

    reread = args.save.read_bytes().decode("utf-8")
    try:
        verify(before, parse_save(reread), plans)
    except SystemExit:
        shutil.copy2(backup, args.save)
        print("Post-write verification failed; original restored from backup.", file=sys.stderr)
        raise
    print(f"Done. {len(plans)} item(s) updated and verified from disk.")
    print(f"Backup:   {backup}")


if __name__ == "__main__":
    main()
