# Probably Stolen save tools

These Python tools edit a *Probably Stolen* save:

- `add_credits.py` adds or removes credits.
- `upgrade_water.py` upgrades eligible bottles, pitchers, jugs, and water tanks to High-Quality Water (or Pure Water with `--pure-water`). Add `--fill-containers` to also fill them, including empty ones, to full capacity.
- `recharge_cells.py` fills standard, Mk. II, and self-charging energy cells to their saved capacity, whether loose or installed. It also repairs stale charge sprites, including on cells already filled by an older version. It leaves sold cells and disposable batteries alone.
- `remove_heat.py` removes heat from stolen items, whether they are loose, stored, or installed. It clears them the same way the game does when heat runs out, and leaves sold items alone.

They make backups before changing saves. Start with `--dry-run` to see what would change without writing anything.

The examples use `python`. If your system uses `python3` for Python 3, substitute `python3`.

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
```

The examples preview adding 600 credits, upgrading eligible water, recharging cells, and removing heat from stolen items. To remove credits, use a negative amount, such as `-250`. `add_credits.py` uses save slot 0 by default; choose another slot with `--slot`.

If a command says it cannot find the save, double-check that `USERPROFILE` points to the correct bottle user folder and that the save is in slot 0 (or specify the right slot for `add_credits.py`).

### 4. Apply the changes

When the preview looks right, run the command again without `--dry-run`:

```bash
python add_credits.py 600
python upgrade_water.py
python recharge_cells.py
python remove_heat.py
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
```

Remove `--dry-run` to apply a change.
