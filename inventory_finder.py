#!/usr/bin/env python3
"""Browse items in a Probably Stolen save by category without modifying it."""

import argparse
import re
import tkinter as tk
from dataclasses import dataclass
from pathlib import Path
from tkinter import filedialog, messagebox, ttk

from upgrade_water import DEFAULT_SAVE, SOLD_FIELD, VENDING_FIELDS, holder_chains, iter_items, parse_save

CHIP_FILTER = "finder:chip"
UNCATEGORIZED_FILTER = "finder:uncategorized"
FINDER_FILTER_LABELS = {CHIP_FILTER: "Chip", UNCATEGORIZED_FILTER: "Uncategorized"}
CHIP_NAME = re.compile(r"\bchip\b", re.IGNORECASE)


@dataclass(frozen=True)
class InventoryItem:
    name: str
    categories: tuple[str, ...]
    location: str
    estimated_value: int | None
    filters: tuple[str, ...] = ()


def item_estimated_value(item):
    unit_value = item.get("unitValue")
    unit_count = item.get("unitCount")
    if unit_value is None or unit_count is None:
        return None
    if type(unit_value) is not int or type(unit_count) is not int or unit_count < 0:
        raise ValueError(f"{item.get('name', 'Item')}: invalid saved estimated value.")
    return unit_value * unit_count


def readable_label(identifier):
    if identifier in FINDER_FILTER_LABELS:
        return FINDER_FILTER_LABELS[identifier]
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
    items = []
    for field, index, item in iter_items(owned_store):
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
        items.append(InventoryItem(
            item["name"], categories, " > ".join(location), item_estimated_value(item),
            item_filters(item["name"], categories),
        ))
    return sorted(items, key=lambda item: (item.name.casefold(), item.location.casefold()))


def matching_items(items, selected, *, value_descending=None):
    matches = [item for item in items if not selected or selected.intersection(item.filters)]
    if value_descending is not None:
        direction = -1 if value_descending else 1
        matches.sort(key=lambda item: (item.estimated_value is None, (item.estimated_value or 0) * direction))
    return matches


class InventoryFinder:
    def __init__(self, root, path):
        self.root = root
        self.path = path
        self.items = []
        self.categories = {}
        self.value_descending: bool | None = None
        self.search = tk.StringVar()
        self.save_status = tk.StringVar(value="No save loaded")
        self.result_status = tk.StringVar()
        self.category_status = tk.StringVar()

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

        body = ttk.Frame(root, padding=(8, 0, 8, 8))
        body.grid(row=1, column=0, sticky="nsew")
        body.columnconfigure(1, weight=1)
        body.rowconfigure(0, weight=1)

        filters = ttk.LabelFrame(body, text="Categories (match any)", padding=8)
        filters.grid(row=0, column=0, sticky="ns", padx=(0, 8))
        filters.rowconfigure(3, weight=1)
        filters.columnconfigure(0, weight=1)
        ttk.Label(filters, text="Search categories (Alt+S)", underline=0).grid(row=0, column=0, sticky="w")
        self.search_entry = ttk.Entry(filters, textvariable=self.search, width=28)
        self.search_entry.grid(row=1, column=0, sticky="ew", pady=(2, 6))
        root.bind("<Alt-s>", lambda event: self.search_entry.focus_set())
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
        for widget in (self.category_canvas, self.category_frame):
            self.bind_category_wheel(widget)
        ttk.Button(filters, text="Clear selection", command=self.clear_selection).grid(
            row=4, column=0, sticky="w", pady=(6, 0))

        results = ttk.Frame(body)
        results.grid(row=0, column=1, sticky="nsew")
        results.columnconfigure(0, weight=1)
        results.rowconfigure(1, weight=1)
        results_toolbar = ttk.Frame(results)
        results_toolbar.grid(row=0, column=0, sticky="ew", pady=(0, 4))
        ttk.Button(results_toolbar, text="Sort by value", command=self.toggle_value_sort).pack(side="right")
        ttk.Label(results_toolbar, textvariable=self.result_status).pack(side="left")
        columns = ("item", "estimated_value", "categories", "location")
        self.table = ttk.Treeview(results, columns=columns, show="headings", selectmode="browse")
        self.table.grid(row=1, column=0, sticky="nsew")
        headings = ("Item", "Estimated value (credits)", "Categories", "Location")
        for column, heading, width in zip(columns, headings, (200, 150, 230, 200)):
            self.table.heading(column, text=heading)
            self.table.column(column, width=width, minwidth=100)
        self.table.heading("estimated_value", command=self.toggle_value_sort)
        vertical = ttk.Scrollbar(results, orient="vertical", command=self.table.yview)
        vertical.grid(row=1, column=1, sticky="ns")
        horizontal = ttk.Scrollbar(results, orient="horizontal", command=self.table.xview)
        horizontal.grid(row=2, column=0, sticky="ew")
        self.table.configure(yscrollcommand=vertical.set, xscrollcommand=horizontal.set)

        self.search.trace_add("write", self.filter_categories)
        self.filter_categories()
        self.update_results()
        self.reload()
        self.search_entry.focus_set()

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
        self.categories.clear()
        available = {category for item in items for category in item.filters}
        for category in sorted(available, key=lambda key: (readable_label(key).casefold(), key)):
            checked = tk.BooleanVar(value=category in selected)
            button = ttk.Checkbutton(self.category_frame, text=readable_label(category),
                                     variable=checked, command=self.update_results)
            button.bind("<FocusIn>", self.show_focused_category)
            self.bind_category_wheel(button)
            self.categories[category] = checked, button
        self.filter_categories()
        self.update_results()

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
        visible = 0
        for category, (_, button) in self.categories.items():
            label = readable_label(category).casefold()
            if all(term in label for term in terms):
                button.grid(row=visible, column=0, sticky="w")
                visible += 1
            else:
                button.grid_remove()
        self.category_status.set(f"{visible} categories shown" if visible else "No categories found")
        self.category_canvas.yview_moveto(0)

    def selected_categories(self):
        return {category for category, (checked, _) in self.categories.items() if checked.get()}

    def clear_selection(self):
        for checked, _ in self.categories.values():
            checked.set(False)
        self.update_results()

    def toggle_value_sort(self):
        self.value_descending = not self.value_descending
        self.update_results()
        self.table.yview_moveto(0)

    def update_results(self):
        selected = self.selected_categories()
        matches = matching_items(self.items, selected, value_descending=self.value_descending)
        self.table.delete(*self.table.get_children())
        for item in matches:
            categories = ", ".join(readable_label(category) for category in item.categories) or "Uncategorized"
            value = "Unavailable" if item.estimated_value is None else f"{item.estimated_value:,}"
            self.table.insert("", "end", values=(item.name, value, categories, item.location))
        scope = f"{len(selected)} categories selected" if selected else "all categories"
        status = f"{len(matches)} of {len(self.items)} items ({scope})"
        if self.value_descending is not None:
            order = "high to low" if self.value_descending else "low to high"
            status += f" | Value: {order}"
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
