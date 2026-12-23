#!/usr/bin/env python3
"""Browse items in a Probably Stolen save by category without modifying it."""

import argparse
import re
import tkinter as tk
from dataclasses import dataclass
from pathlib import Path
from tkinter import filedialog, messagebox, ttk

from save_common import DEFAULT_SAVE, SOLD_FIELD, VENDING_FIELDS, holder_chains, iter_items, parse_save
from upgrade_water import (CAPACITY_KEY, UNKNOWN_WATER, WATER_CATEGORY, WATER_GRADES, container_capacity,
                           liquid_parts, purity, water_grade)

CHIP_FILTER = "finder:chip"
UNCATEGORIZED_FILTER = "finder:uncategorized"
FINDER_FILTER_LABELS = {CHIP_FILTER: "Chip", UNCATEGORIZED_FILTER: "Uncategorized"}
CHIP_NAME = re.compile(r"\bchip\b", re.IGNORECASE)
IMMUNIVAX_IDENTIFIER = "large_purple_injector"
INJECTOR_CONDITION_CATEGORY = "CATEGORY_GENUINE_INJECTOR"
PURCHASE_PRICE_TAG = "BOUGHT_PRICE_TAG"
EMPTY_WATER = "Empty"
MICROLITRES_PER_LITRE = 1_000_000

# The game's TypeHelper.ALL_TYPES_LIST with its English labels. The game's English table
# has no labels for MODIFIED_SEED or SECURITY_SUPPLY; "Security Supply" is the game's fallback.
GAME_CATEGORY_LABELS = {
    "FOOD": "Food", "MEDICAL": "Medical", "MATERIAL": "Material", "HOUSEHOLD_GOOD": "Household Good",
    "SUBSTANCE": "Substance", "WEAPON": "Weapon", "NOT_FOR_RESALE": "Not For Resale",
    "SUPPLY_CRATE": "Supply Crate", "TOOL": "Tool", "MEDICAL_TOOL": "Medical Tool", "CONTRABAND": "Contraband",
    "RESTRICTED_1": "Restricted I", "RESTRICTED_2": "Restricted II", "RESTRICTED_3": "Restricted III",
    "MAKESHIFT": "Makeshift", "LOWTECH": "Low-Tech", "MIDLINE": "Midline", "HIGHEND": "High-End", "RARE": "Rare",
    "LUXURY_ITEM": "Luxury Item", "ART": "Art", "WATER": "Water", "WATER_RATION": "Water Ration",
    "FARMING_SUPPLIES": "Farming Supply", "CHEMICAL_SUPPLIES": "Chemical Supply", "FRESH_FOOD": "Fresh Food",
    "PROCESSED_FOOD": "Processed Food", "TREAT": "Treat", "BREVAGE": "Beverage", "DOCUMENT": "Document",
    "ACCESS_CARD": "Access Card", "SEED": "Seed", "MODIFIED_SEED": "Modified Seed",
    "BASIC_MATERIAL": "Basic Material", "REFINED_MATERIAL": "Refined Material", "ENERGY_CELL": "Energy Cell",
    "NARCOTIC": "Narcotic", "POISON": "Poison", "STORAGE": "Storage",
    "WATER_PURIFICATION_SUPPLY": "Water Purification Supply", "OXYGEN_SUPPLY": "Oxygen Supply",
    "ALCOHOL": "Alcohol", "MELEE_WEAPON": "Melee Weapon", "FIREARM": "Firearm", "MODDABLE": "Moddable",
    "AMMUNITION": "Ammunition", "MUNITION": "Munition", "GUN_MOD": "Gun Mod", "SECURITY_SUPPLY": "Security Supply",
    "MODULE": "Modules", "NODE": "Node", "HYDROPONIC_MODULE": "Hydroponic Module", "ALARM_MODULE": "Alarm Module",
    "PRINTER_MODULE": "Printer Module", "EVAPORATOR_MODULE": "Evaporator Module", "MACHINE": "Machine",
    "ORGAN": "Organ", "ARMOR": "Armor", "FILTER": "Filter", "LOTTERY": "Lottery", "JUNK": "Junk",
}


@dataclass(frozen=True)
class InventoryItem:
    name: str
    categories: tuple[str, ...]
    location: str
    estimated_value: int | None
    filters: tuple[str, ...] = ()
    actual_condition: str = ""
    purchase_price: int | None = None
    water: "WaterContents | None" = None


@dataclass(frozen=True)
class WaterContents:
    volume: int
    capacity: int
    grade: str
    label: str


@dataclass(frozen=True)
class WaterGradeTotal:
    grade: str
    volume: int
    containers: tuple[InventoryItem, ...]


def item_water(item, feature):
    if CAPACITY_KEY not in item.get("_keys", []):
        return None
    parts = liquid_parts(item)
    capacity = container_capacity(item)
    if any(type(amount) is not int or amount < 0 for amount in [*parts.values(), capacity]):
        raise ValueError(f"{item.get('name', 'Item')}: invalid saved water volume.")
    volume = sum(parts.values())
    grade = water_grade(purity(parts)) if volume else EMPTY_WATER
    label = feature.get("fakeCondition", {}).get("display", "") if volume and feature else ""
    return WaterContents(volume, capacity, grade, label)


def water_totals(items):
    containers = {}
    for item in items:
        if item.water and item.water.volume:
            containers.setdefault(item.water.grade, []).append(item)
    grades = [grade for _, grade in WATER_GRADES] + [UNKNOWN_WATER] * (UNKNOWN_WATER in containers)
    return [
        WaterGradeTotal(grade, sum(item.water.volume for item in containers.get(grade, [])),
                        tuple(sorted(containers.get(grade, []), key=lambda item: -item.water.volume)))
        for grade in grades
    ]


def format_litres(volume):
    centilitres = volume // (MICROLITRES_PER_LITRE // 100)
    return f"{centilitres / 100:,.2f} L"


def item_estimated_value(item):
    unit_value = item.get("unitValue")
    unit_count = item.get("unitCount")
    if unit_value is None or unit_count is None:
        return None
    if type(unit_value) is not int or type(unit_count) is not int or unit_count < 0:
        raise ValueError(f"{item.get('name', 'Item')}: invalid saved estimated value.")
    return unit_value * unit_count


def item_purchase_price(item):
    keys = item.get("_keys", [])
    if PURCHASE_PRICE_TAG not in keys:
        return None
    values = item.get("_values", [])
    label = item.get("name", "Item")
    if not isinstance(keys, list) or not isinstance(values, list) or len(keys) != len(values) or keys.count(PURCHASE_PRICE_TAG) != 1:
        raise ValueError(f"{label}: invalid saved purchase price tag.")
    value = values[keys.index(PURCHASE_PRICE_TAG)]
    if (not isinstance(value, dict) or value.get("<identifier>k__BackingField") != PURCHASE_PRICE_TAG
            or type(value.get("valueInt")) is not int or value["valueInt"] < 0):
        raise ValueError(f"{label}: invalid saved purchase price.")
    return value["valueInt"]


def readable_label(identifier):
    if identifier in FINDER_FILTER_LABELS:
        return FINDER_FILTER_LABELS[identifier]
    if identifier in GAME_CATEGORY_LABELS:
        return GAME_CATEGORY_LABELS[identifier]
    words = re.sub(r"(?<=[a-z0-9])(?=[A-Z])", " ", identifier)
    return words.replace("_", " ").title()


def item_filters(name, categories):
    filters = list(categories) or [UNCATEGORIZED_FILTER]
    if CHIP_NAME.search(name):
        filters.append(CHIP_FILTER)
    return tuple(filters)


def load_inventory(path):
    store = parse_save(path.read_text(encoding="utf-8"))["playerStore"]["value"]
    if not isinstance(store, dict) or not isinstance(store.get("mainInvJSON"), str):
        raise ValueError("The save does not contain a main inventory.")

    owned_store = {field: value for field, value in store.items() if field not in VENDING_FIELDS | {SOLD_FIELD}}
    holders = holder_chains(owned_store)
    owned_items = list(iter_items(owned_store))
    injector_ids = {item["uniqueId"] for _, _, item in owned_items if item["identifier"] == IMMUNIVAX_IDENTIFIER}
    injector_conditions = {}
    for feature in store.get("savedItemFeatureList", []):
        if (feature.get("category") == INJECTOR_CONDITION_CATEGORY
                and feature.get("parentItemUniqueId") in injector_ids):
            uid = feature["parentItemUniqueId"]
            if uid in injector_conditions:
                raise ValueError(f"Injector #{uid}: multiple saved conditions.")
            condition = feature.get("realCondition")
            if not isinstance(condition, dict) or not isinstance(condition.get("display"), str) or not condition["display"]:
                raise ValueError(f"Injector #{uid}: invalid actual condition.")
            injector_conditions[uid] = condition["display"]
    water_features = {
        feature.get("parentItemUniqueId"): feature for feature in store.get("savedItemFeatureList", [])
        if feature.get("category") == WATER_CATEGORY
    }
    items = []
    for field, index, item in owned_items:
        categories = item["itemTypes"]
        if not isinstance(categories, list) or not all(isinstance(category, str) and category for category in categories):
            raise ValueError(f"{field} item {index}: invalid category list.")
        if item["identifier"].endswith("save_bag"):
            continue
        location = [readable_label(field.removesuffix("InvJSON"))]
        location.extend(
            readable_label(holder) for holder in reversed(holders[field, index])
            if not holder.endswith("save_bag")
        )
        categories = tuple(sorted(set(categories)))
        water = item_water(item, water_features.get(item["uniqueId"]))
        if item["identifier"] == IMMUNIVAX_IDENTIFIER:
            actual_condition = injector_conditions.get(item["uniqueId"], "Unavailable")
        else:
            actual_condition = water.grade if water else ""
        items.append(InventoryItem(
            item["name"], categories, " > ".join(location), item_estimated_value(item),
            item_filters(item["name"], categories), actual_condition, item_purchase_price(item), water,
        ))
    return sorted(items, key=lambda item: (item.name.casefold(), item.location.casefold()))


def category_counts(items):
    counts = {}
    for item in items:
        for category in set(item.filters):
            counts[category] = counts.get(category, 0) + 1
    return counts


def sort_by_value(items, descending):
    direction = -1 if descending else 1
    items.sort(key=lambda item: (item.estimated_value is None, (item.estimated_value or 0) * direction))


def matching_items(items, selected, *, name_search="", sort_by=None, descending=False):
    search_words = name_search.casefold().split()
    matches = [
        item for item in items
        if (not selected or selected.intersection(item.filters))
        and all(word in item.name.casefold() for word in search_words)
    ]
    if sort_by == "value":
        sort_by_value(matches, descending)
    elif sort_by == "location":
        sort_by_value(matches, descending=True)
        matches.sort(key=lambda item: item.location.casefold(), reverse=descending)
    return matches


class InventoryFinder:
    def __init__(self, root, path):
        self.root = root
        self.path = path
        self.items = []
        self.categories = {}
        self.empty_categories = {}
        self.sort_by: str | None = None
        self.sort_descending = False
        self.search = tk.StringVar()
        self.item_search = tk.StringVar()
        self.save_status = tk.StringVar(value="No save loaded")
        self.result_status = tk.StringVar()
        self.category_status = tk.StringVar()
        self.water_status = tk.StringVar()

        root.title("Probably Stolen - Inventory Finder")
        root.geometry("1000x600")
        root.minsize(720, 400)
        root.columnconfigure(0, weight=1)
        root.rowconfigure(1, weight=1)

        toolbar = ttk.Frame(root, padding=8)
        toolbar.grid(row=0, column=0, sticky="ew")
        ttk.Button(toolbar, text="Open save...", command=self.open_save).pack(side="left")
        ttk.Button(toolbar, text="Reload", command=self.reload).pack(side="left", padx=8)
        ttk.Label(toolbar, textvariable=self.save_status).pack(side="left")

        self.notebook = ttk.Notebook(root)
        self.notebook.grid(row=1, column=0, sticky="nsew", padx=8, pady=(0, 8))
        self.notebook.enable_traversal()
        body = ttk.Frame(self.notebook, padding=8)
        self.notebook.add(body, text="Items")
        body.columnconfigure(1, weight=1)
        body.rowconfigure(0, weight=1)
        self.items_tab = body
        self.build_water_tab()

        filters = ttk.LabelFrame(body, text="Categories (match any)", padding=8)
        filters.grid(row=0, column=0, sticky="ns", padx=(0, 8))
        filters.rowconfigure(3, weight=1)
        filters.columnconfigure(0, weight=1)
        ttk.Label(filters, text="Search categories (Alt+S)", underline=0).grid(row=0, column=0, sticky="w")
        self.search_entry = ttk.Entry(filters, textvariable=self.search, width=28)
        self.search_entry.grid(row=1, column=0, sticky="ew", pady=(2, 6))
        root.bind("<Alt-s>", lambda event: self.focus_items_widget(self.search_entry))
        ttk.Label(filters, textvariable=self.category_status).grid(row=2, column=0, sticky="w")

        self.category_canvas = tk.Canvas(filters, width=235, highlightthickness=0, takefocus=False)
        self.category_canvas.grid(row=3, column=0, sticky="nsew")
        scrollbar = ttk.Scrollbar(filters, orient="vertical", command=self.category_canvas.yview)
        scrollbar.grid(row=3, column=1, sticky="ns")
        self.category_canvas.configure(yscrollcommand=scrollbar.set, yscrollincrement=20)
        self.category_frame = ttk.Frame(self.category_canvas)
        category_window = self.category_canvas.create_window(0, 0, anchor="nw", window=self.category_frame)
        self.category_canvas.bind("<Configure>", lambda event: self.category_canvas.itemconfigure(
            category_window, width=event.width))
        self.category_frame.bind("<Configure>", self.update_category_scroll)
        self.empty_heading = ttk.Label(self.category_frame, text="Not in inventory", font="TkHeadingFont")
        for widget in (self.category_canvas, self.category_frame, self.empty_heading):
            self.bind_category_wheel(widget)
        ttk.Button(filters, text="Clear selection", command=self.clear_selection).grid(
            row=4, column=0, sticky="w", pady=(6, 0))

        results = ttk.Frame(body)
        results.grid(row=0, column=1, sticky="nsew")
        results.columnconfigure(0, weight=1)
        results.rowconfigure(2, weight=1)
        item_search_bar = ttk.Frame(results)
        item_search_bar.grid(row=0, column=0, sticky="ew", pady=(0, 4))
        item_search_bar.columnconfigure(1, weight=1)
        ttk.Label(item_search_bar, text="Search items (Alt+I)", underline=7).grid(row=0, column=0, padx=(0, 6))
        self.item_search_entry = ttk.Entry(item_search_bar, textvariable=self.item_search)
        self.item_search_entry.grid(row=0, column=1, sticky="ew")
        self.item_search_entry.bind("<Escape>", lambda event: self.item_search.set(""))
        root.bind("<Alt-i>", lambda event: self.focus_items_widget(self.item_search_entry))
        ttk.Button(item_search_bar, text="Clear search", command=lambda: self.item_search.set("")).grid(
            row=0, column=2, padx=(8, 0))
        results_toolbar = ttk.Frame(results)
        results_toolbar.grid(row=1, column=0, sticky="ew", pady=(0, 4))
        sort_buttons = ttk.Frame(results_toolbar)
        sort_buttons.pack(side="right")
        ttk.Button(sort_buttons, text="Sort by value", command=lambda: self.toggle_sort("value")).pack(side="left")
        ttk.Button(sort_buttons, text="Sort by location", command=lambda: self.toggle_sort("location")).pack(
            side="left", padx=(8, 0))
        ttk.Label(results_toolbar, textvariable=self.result_status).pack(side="left")
        columns = ("item", "actual_condition", "purchase_price", "estimated_value", "categories", "location")
        self.table = ttk.Treeview(results, columns=columns, show="headings", selectmode="browse")
        self.table.grid(row=2, column=0, sticky="nsew")
        self.headings = dict(zip(columns, ("Item", "Actual condition", "Purchase price (credits)",
                                           "Estimated value (credits)", "Categories", "Location")))
        for column, width in zip(columns, (200, 130, 150, 150, 230, 200)):
            self.table.heading(column, text=self.headings[column])
            self.table.column(column, width=width, minwidth=100)
        self.table.heading("estimated_value", command=lambda: self.toggle_sort("value"))
        self.table.heading("location", command=lambda: self.toggle_sort("location"))
        vertical = ttk.Scrollbar(results, orient="vertical", command=self.table.yview)
        vertical.grid(row=2, column=1, sticky="ns")
        horizontal = ttk.Scrollbar(results, orient="horizontal", command=self.table.xview)
        horizontal.grid(row=3, column=0, sticky="ew")
        self.table.configure(yscrollcommand=vertical.set, xscrollcommand=horizontal.set)

        self.search.trace_add("write", self.filter_categories)
        self.item_search.trace_add("write", lambda *_: self.update_results())
        self.filter_categories()
        self.update_results()
        self.reload()
        self.search_entry.focus_set()

    def build_water_tab(self):
        tab = ttk.Frame(self.notebook, padding=8)
        self.notebook.add(tab, text="Water", underline=0)
        tab.columnconfigure(0, weight=1)
        tab.rowconfigure(1, weight=1)
        ttk.Label(tab, textvariable=self.water_status, wraplength=900).grid(
            row=0, column=0, columnspan=2, sticky="w", pady=(0, 4))
        columns = ("volume", "containers", "label", "location")
        self.water_table = ttk.Treeview(tab, columns=columns, show="tree headings", selectmode="browse")
        self.water_table.grid(row=1, column=0, sticky="nsew")
        self.water_table.heading("#0", text="Grade / container")
        self.water_table.column("#0", width=260, minwidth=160)
        for column, heading, width in zip(columns, ("Volume", "Containers", "Labelled as", "Location"),
                                          (110, 90, 200, 260)):
            self.water_table.heading(column, text=heading)
            self.water_table.column(column, width=width, minwidth=80, anchor="e" if column == "volume" else "w")
        scrollbar = ttk.Scrollbar(tab, orient="vertical", command=self.water_table.yview)
        scrollbar.grid(row=1, column=1, sticky="ns")
        self.water_table.configure(yscrollcommand=scrollbar.set)

    def update_water(self):
        self.water_table.delete(*self.water_table.get_children())
        totals = water_totals(self.items)
        for total in totals:
            parent = self.water_table.insert(
                "", "end", text=total.grade, open=bool(total.containers),
                values=(format_litres(total.volume), len(total.containers), "", ""))
            for item in total.containers:
                self.water_table.insert(parent, "end", text=item.name, values=(
                    format_litres(item.water.volume), "", item.water.label, item.location))
        containers = [item for item in self.items if item.water]
        filled = sum(1 for item in containers if item.water.volume)
        total_volume = sum(total.volume for total in totals)
        free = sum(max(item.water.capacity - item.water.volume, 0) for item in containers)
        self.water_status.set(
            f"{format_litres(total_volume)} of water in {filled} containers, graded by actual purity. "
            f"{len(containers) - filled} empty containers; {format_litres(free)} free capacity in total.")

    def focus_items_widget(self, widget):
        self.notebook.select(self.items_tab)
        widget.focus_set()

    def open_save(self):
        path = filedialog.askopenfilename(
            parent=self.root, title="Open a Probably Stolen save",
            initialdir=self.path.parent, filetypes=[("Probably Stolen saves", "*.es3"), ("All files", "*")],
        )
        if path:
            self.load(Path(path))

    def reload(self):
        self.load(self.path)

    def load(self, path):
        try:
            items = load_inventory(path)
        except (OSError, ValueError, KeyError, TypeError) as error:
            messagebox.showerror("Could not load save", f"{path}\n\n{error}", parent=self.root)
            return

        selected = self.selected_categories()
        self.items = items
        self.path = path
        self.save_status.set(f"Showing: {path}")
        for _, button in self.categories.values():
            button.destroy()
        for label in self.empty_categories.values():
            label.destroy()
        self.categories.clear()
        self.empty_categories.clear()
        counts = category_counts(items)
        by_label = lambda key: (readable_label(key).casefold(), key)
        for category in sorted(counts, key=by_label):
            checked = tk.BooleanVar(value=category in selected)
            button = ttk.Checkbutton(self.category_frame, text=f"{readable_label(category)} ({counts[category]})",
                                     variable=checked, command=self.update_results)
            button.bind("<FocusIn>", self.show_focused_category)
            self.bind_category_wheel(button)
            self.categories[category] = checked, button
        for category in sorted(set(GAME_CATEGORY_LABELS).difference(counts), key=by_label):
            label = ttk.Label(self.category_frame, text=readable_label(category))
            self.bind_category_wheel(label)
            self.empty_categories[category] = label
        self.filter_categories()
        self.update_results()
        self.update_water()

    def bind_category_wheel(self, widget):
        widget.bind("<MouseWheel>", lambda event: self.category_canvas.yview_scroll(
            -1 if event.delta > 0 else 1, "units"))
        widget.bind("<Button-4>", lambda event: self.category_canvas.yview_scroll(-1, "units"))
        widget.bind("<Button-5>", lambda event: self.category_canvas.yview_scroll(1, "units"))

    def update_category_scroll(self, event):
        self.category_canvas.configure(scrollregion=self.category_canvas.bbox("all"))

    def show_focused_category(self, event):
        top = self.category_canvas.canvasy(0)
        height = self.category_canvas.winfo_height()
        y = event.widget.winfo_y()
        bottom = y + event.widget.winfo_height()
        if y < top:
            self.category_canvas.yview_scroll(int((y - top) // 20), "units")
        elif bottom > top + height:
            self.category_canvas.yview_scroll(int((bottom - top - height + 19) // 20), "units")

    def filter_categories(self, *_):
        terms = self.search.get().strip().casefold().replace("_", " ").split()

        def matches_search(category):
            searchable = f"{readable_label(category)} {category.replace('_', ' ')}".casefold()
            return all(term in searchable for term in terms)

        row = 0
        for category, (_, button) in self.categories.items():
            if matches_search(category):
                button.grid(row=row, column=0, sticky="w")
                row += 1
            else:
                button.grid_remove()
        owned = row
        empty = [label for category, label in self.empty_categories.items() if matches_search(category)]
        for label in self.empty_categories.values():
            label.grid_remove()
        if empty:
            self.empty_heading.grid(row=row, column=0, sticky="w", pady=(10, 2))
            for label in empty:
                row += 1
                label.grid(row=row, column=0, sticky="w", padx=(4, 0))
        else:
            self.empty_heading.grid_remove()
        if owned or empty:
            self.category_status.set(f"{owned} in inventory, {len(empty)} not in inventory")
        else:
            self.category_status.set("No categories found")
        self.category_canvas.yview_moveto(0)

    def selected_categories(self):
        return {category for category, (checked, _) in self.categories.items() if checked.get()}

    def clear_selection(self):
        for checked, _ in self.categories.values():
            checked.set(False)
        self.update_results()

    def toggle_sort(self, sort_by):
        if self.sort_by == sort_by:
            self.sort_descending = not self.sort_descending
        else:
            self.sort_by = sort_by
            self.sort_descending = sort_by == "value"
        for column, column_sort in (("estimated_value", "value"), ("location", "location")):
            arrow = (" \u25bc" if self.sort_descending else " \u25b2") if column_sort == sort_by else ""
            self.table.heading(column, text=self.headings[column] + arrow)
        self.update_results()
        self.table.yview_moveto(0)

    def update_results(self):
        selected = self.selected_categories()
        name_search = self.item_search.get().strip()
        matches = matching_items(
            self.items, selected, name_search=name_search, sort_by=self.sort_by, descending=self.sort_descending)
        self.table.delete(*self.table.get_children())
        for item in matches:
            categories = ", ".join(readable_label(category) for category in item.categories) or "Uncategorized"
            value = "Unavailable" if item.estimated_value is None else f"{item.estimated_value:,}"
            price = "Unavailable" if item.purchase_price is None else f"{item.purchase_price:,}"
            self.table.insert("", "end", values=(item.name, item.actual_condition, price, value, categories, item.location))
        scope = f"{len(selected)} categories selected" if selected else "all categories"
        if name_search:
            scope += f', name contains "{name_search}"'
        status = f"{len(matches)} of {len(self.items)} items ({scope})"
        if self.sort_by == "value":
            status += f" | Value: {'high to low' if self.sort_descending else 'low to high'}"
        elif self.sort_by == "location":
            status += f" | Location: {'Z to A' if self.sort_descending else 'A to Z'}, then value high to low"
        self.result_status.set(status)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--save", type=Path, default=DEFAULT_SAVE, help="save file to open (default: save_0.es3)")
    args = parser.parse_args()

    try:
        root = tk.Tk()
    except tk.TclError as error:
        parser.exit(1, f"Could not start the inventory finder: {error}\n")
    InventoryFinder(root, args.save.resolve())
    root.mainloop()


if __name__ == "__main__":
    main()
