# Probably Stolen save tools

These Python tools work with *Probably Stolen* saves:

- `inventory_finder.py` opens a read-only inventory browser with searchable category checkboxes, including Chip and Uncategorized filters.
- `show_events.py` lists today's market and news events and the events already queued for later days, including secret ones the game hasn't announced yet.
- `add_credits.py` adds or removes credits.
- `upgrade_water.py` upgrades eligible bottles, pitchers, jugs, and water tanks to High-Quality Water (or Pure Water with `--pure-water`). Add `--fill-containers` to also fill them, including empty ones, to full capacity.
- `recharge_cells.py` fills standard, Mk. II, and self-charging energy cells to their saved capacity, whether loose or installed. It also repairs stale charge sprites, including on cells already filled by an older version. It leaves sold cells and disposable batteries alone.
- `remove_heat.py` removes heat from stolen items, whether they are loose, stored, or installed. It clears them the same way the game does when heat runs out, and leaves sold items alone.
- `finish_machines.py` gets jobs in Cryptographic Desequencers, 3D Printers, and DNA Manipulators one cycle from done. It sets each job's saved progress to one below its target (for example `124/125`), and the game creates the result (for example, the written keycard) the next time the machine runs: when you end the day, or right away if you use a Turbo Booster on it. Jobs left at their full target by an older version are moved back to one below it. The machine still needs power for that cycle, and a Desequencer's output slot must be empty. Hydroponics and the Ammo Press are listed but left alone, because the game simulates each of their cycles.

The editing tools make backups before changing saves. Start with `--dry-run` to see what would change without writing anything.

Keep `save_common.py` alongside the command scripts; it provides their shared save helpers.

The examples use `python`. If your system uses `python3` for Python 3, substitute `python3`.

## Finding inventory items by category

```text
python inventory_finder.py
```

The finder opens slot 0 by default. Use **Open save...** or `--save <path>` to browse another save, and **Reload** to pick up changes after the game saves. On CrossOver, set `USERPROFILE` as shown below or open the save manually.

Type in **Search categories** (`Alt+S`) to narrow the checkbox list, then check one or more categories. An item appears once if it matches **any** checked category. Searching does not clear checked categories; **Clear selection** shows all items again.

Type in **Search items** (`Alt+I`) to show only items whose name contains the text, for example "scrap" finds Scrap Metal. Matching ignores case, and with several words each word must appear somewhere in the name. The item search combines with any checked categories. Press `Esc` in the box or use **Clear search** to empty it.

Results show the item name, saved purchase price, estimated value, saved categories, and location, including containers. The purchase price is the game's saved bought-at price; it shows **Unavailable** when no price is saved and may be the same for different items. The estimate uses the game's saved per-unit `unitValue` multiplied by `unitCount`; it is not a guaranteed sale offer. If either saved value is missing, the finder shows **Unavailable** rather than substituting the base value. The finder leaves out sold items, vending stock, and the game's internal save bags.

For Immunivax Injectors, **Actual condition** shows the saved true condition, such as Genuine, Counterfeit, or Unusable, even if the game shows a different label. If no condition is saved, it shows **Unavailable**. Other items leave this column blank. This reveals hidden information but does not change the save or the in-game label.

Two finder-only filters appear in the alphabetical category list when your save has matching items. They are not game categories and do not change the save:

- **Chip** matches items whose name contains the word "Chip", such as 3D printer chips and Cryptographic Desequencer Chips, whatever their saved categories.
- **Uncategorized** matches items with no saved categories. Their Categories column shows "Uncategorized".

Each checkbox shows how many items are in that category. Categories the game defines but your inventory doesn't contain are listed under **Not in inventory** below the checkboxes. The search filters this section too, so searching "chemical" shows whether you have any Chemical Supply items. Category names match the game's English labels.

Click **Estimated value (credits)** or use **Sort by value** to sort highest first. Activate it again for lowest first. Unavailable estimates stay at the bottom in both directions.

Click **Location** or use **Sort by location** to group items that are in the same place, A to Z. Activate it again for Z to A. Within each location, items stay sorted by value, highest first. An arrow in the column heading shows the active sort.

### Water totals

Open the **Water** tab (`Alt+W`, or `Ctrl+Tab` to switch tabs) to see how much water you have of each grade: Pure Water, High-Quality Water, Basewater, Ghostwater, Rustwater and Gutterflow. Each grade shows its total volume in litres and its number of containers. Grades start collapsed. Expand a grade (click its arrow, or select it and press `Right` or `Enter`) to list its containers with their volume, the grade they are labelled as, and their location, including jugs inside machines such as the water purifier. Water is graded by its **actual** purity using the game's thresholds, so a mislabelled container appears under its real grade with its label shown alongside. The summary line gives the total volume, the number of empty containers, and the free capacity left across all containers. Volumes are rounded down to 0.01 L like the game's water scanner, so grade totals can differ from the overall total by 0.01 L. In the Items tab, the **Actual condition** column also shows each water container's actual grade, or "Empty".

The finder requires Python with Tkinter (`python -m tkinter` checks whether it is available). It never writes to the save, so you do not need to quit the game to use it.

## Showing current and upcoming events

```text
python show_events.py
```

The game rolls each day's events overnight and then saves, so the morning save already holds that day's events. The tool prints:

- **Active today**: events running now, their days, and their price effects (for example `Weapon -35%`). The game adds these percentages to the market modifier of items with that tag.
- **Queued for later days**: events the game has already scheduled, such as rent, tips from clients, and faction operations, with how many days until each starts.

The **shown** column says where the game shows the event to you. Active events appear in the newspaper unless the game hides them there (rent, for example), and on the calendar unless they are flavor-only news. Queued events appear on the calendar only after you've been told about them; ones marked **not yet (secret until it starts)**, such as secret faction operations, are revealed when they begin.

Most random events are not queued. The game rolls for them each morning and they start immediately, so no save shows them in advance.

Add `--descriptions` to print each event's news text, `--cooldowns` to list how many days remain before each recent event can happen again, and `--save <path>` to read another save. The tool only reads the save, so the game can stay open.

## Using the tools with a CrossOver bottle on macOS

The game does not need to run natively on macOS for these tools to work. Python runs on macOS and edits the save files inside the CrossOver bottle.

### 1. Find your bottle's Windows user folder

CrossOver bottles are usually under:

```text
~/Library/Application Support/CrossOver/Bottles/
```

Open your bottle's folder, then find `drive_c/users/`. The user folder is often named `crossover`, but use the folder that actually exists in your bottle. The folder should contain (or be the parent of) the game's `AppData/LocalLow/Questing Goose Studio/Probably Stolen` save folder.

### 2. Open Terminal and set `USERPROFILE`

Change to the folder containing these scripts, then set `USERPROFILE` to your bottle's Windows user folder. Replace `<BottleName>` and `crossover` with the names on your Mac:

```bash
cd "/path/to/ProbablyStolen_Tools"
export USERPROFILE="$HOME/Library/Application Support/CrossOver/Bottles/<BottleName>/drive_c/users/crossover"
```

Keep using this same Terminal window to run the tools. If you open a new window, set `USERPROFILE` again.

### 3. Preview the changes

```bash
python add_credits.py 600 --dry-run
python upgrade_water.py --dry-run
python recharge_cells.py --dry-run
python remove_heat.py --dry-run
python finish_machines.py --dry-run
```

The examples preview adding 600 credits, upgrading eligible water, recharging cells, removing heat from stolen items, and finishing machine jobs in progress. To remove credits, use a negative amount, such as `-250`. `add_credits.py` uses save slot 0 by default; choose another slot with `--slot`.

If a command says it cannot find the save, double-check that `USERPROFILE` points to the correct bottle user folder and that the save is in slot 0 (or specify the right slot for `add_credits.py`).

### 4. Apply the changes

When the preview looks right, run the command again without `--dry-run`:

```bash
python add_credits.py 600
python upgrade_water.py
python recharge_cells.py
python remove_heat.py
python finish_machines.py
```

**Quit the game before applying changes.** On macOS, the tools cannot detect whether the game is still open.

Backups are saved inside the bottle user's `Documents/ProbablyStolen_SaveBackups` folder. If Steam Cloud reports a save conflict after an edit, choose the edited local save.

## Running on Windows

With Python installed, run the scripts from this folder. They use your Windows user profile to locate the default save folder and put backups in your Documents folder:

```powershell
python add_credits.py 600 --dry-run
python upgrade_water.py --dry-run
python recharge_cells.py --dry-run
python remove_heat.py --dry-run
python finish_machines.py --dry-run
```

Remove `--dry-run` to apply a change.
