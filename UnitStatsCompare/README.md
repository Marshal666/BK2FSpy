# Unit Stats Compare

Compare editable Blitzkrieg 2 unit and ammunition records in a Dear ImGui desktop window. The tool reads loose XDBs and PAK archives from the selected Data directory and optional mod. Changes to a matchup stay in memory.

## Run

On Windows, open `dist/stats_compare.exe` and select the game's **Data** directory. The executable includes Python and the application libraries. You supply the game data and, optionally, a mod folder. To make a fresh executable, follow the [build instructions](#build-the-windows-x64-executable).

To run from source, use Python 3.11 or newer. The examples below start in `BK2FSpy/UnitStatsCompare` and assume `OpenBK2` and `BK2FSpy` are sibling directories.

```sh
python -m pip install -r requirements.txt
python stats_compare.py ../../OpenBK2/Versions/Current/Data
```

Omit the path to choose folders in the app, or supply a second path to mount a mod. Search for a unit by its localized name or resource path, or browse the multiplayer roster. Squad entries list the individual soldier types.

## Build the Windows x64 executable

Use **Windows and x64 CPython**. This build was tested with CPython 3.15.0, PyInstaller 6.22.3, imgui-bundle 1.93.101, NumPy 2.5.5 and Pillow 13.0.0. Close any running copy of `dist/stats_compare.exe`. From `BK2FSpy\UnitStatsCompare`, run these PowerShell commands in order, continuing only if each succeeds.

```powershell
python3.15 -m venv .venv
.\.venv\Scripts\python.exe -m pip install -r requirements.txt "pyinstaller==6.22.3"
.\.venv\Scripts\python.exe -m unittest discover -v
.\.venv\Scripts\python.exe build_windows.py
```

If your Python installation uses the Windows launcher, use `py -3.15 -m venv .venv` for the first command. For later builds with the same dependencies, rerun the tests and the build command.

[build_windows.py](build_windows.py) checks for an x64 interpreter and packages `stats_compare.py` as a single windowed executable. It includes the application icon, ImGui assets, GLFW, the DDS decoder for unit icons and license files. The script stages the build in a temporary directory, then replaces `dist\stats_compare.exe` after PyInstaller succeeds. The executable can be copied on its own. Git ignores the generated `dist` directory.

To check the build, launch it with your Data path, select two units and toggle **Night** and **Bad weather**. With the stock modifiers and a nonzero dispersion radius, the combined radius should be 1.95 times the daytime value.

```powershell
.\dist\stats_compare.exe "..\..\OpenBK2\Versions\Current\Data"
```

## Set up a comparison

Choosing a unit adds it to the **Pinned units** bar. You can also use **Pin** in the picker to add a unit for later. Use **Set attacker** or **Set defender** on a pin to put it in the matchup. **Unpin** removes it from the bar. Pins belong to the currently loaded game and mod.

Select a gun and shell, set the range in gameplay meters, and set the bearing relative to the defender. Auto armor side follows the shell trajectory and direction. Swapping the units keeps their edited loadouts. On narrower windows, use the Attacker, Comparison and Defender tabs to move between panels.

### Armor and ammunition

**Weapon > Piercing type** edits the selected shell's `piercingType`. Older shells default to `Kinetic`. **Unit > Armor by side** shows regular armor and `AntiChemicalArmors` side by side. The **Anti-chemical sides** slider sets how many entries are supplied, in front, left, back, right, top and bottom order. New entries start with the regular values for that side.

A `Chemical` direct hit uses the selected side's anti-chemical range when present. An omitted side follows any edits to regular armor. An explicit 0 to 0 range remains zero. Infantry always has zero armor. **Impact and damage rolls** identifies the armor used for direct penetration. Legacy splash always checks regular armor. Resistance-based splash uses the unit's area resistance.

### Conditions and movement

**Night** and **Bad weather** affect both units. Each unit's `NighttimeModifier` and `BadWeatherModifier` independently replace the corresponding global `Common/NightStatModifier` and `Common/BadWeatherStatModifier` records. A neutral override cancels that condition's penalty. **Modifiers > Environment modifiers** shows each source, and **Applied stat bonuses** includes all active effects.

**Unit > Effective unit stats** shows the adjusted sight radius and forward speed. Mechanical units also show turn speed. Ground acceleration uses top speed divided by `AccelerationTime` in seconds. Missing values default to 2 seconds and nonpositive values give instant acceleration. This assumes ordinary forward movement without terrain or formation limits. Aircraft use a separate flight model.

For a rotating turret, `RotateTurretHoldTime` is the hold after a rotation order completes (default 500 ms). Artillery uses `UninstallRotate` for moving or turning and `UninstallTransport` for towing, in seconds per pack or deploy action. `CutSetupTimes` skips the additional 1.5 to 2 second idle wait before automatic deployment. The action timers still apply. The firing estimate assumes a deployed unit with a spotted target, so these timers and the unit's own sight radius do not restrict that estimate.

## Reading the results

- **AABBCoef** is the unit editor's name for the XDB field `SmallAABBCoeff`. It scales the half-size of the defender's combat footprint. For example, 0.7 gives it 70% of the full width and length.
- **AABB crack** compares the shell's crack power with the defender's AABB strength. Success uses the full combat footprint. The shell still has to land inside it, penetrate armor, and pass cover.
- **Cover crack** independently compares cover crack power with cover strength. On failure, the defender's ordinary cover modifier determines the chance of letting the hit through.
- **Legacy splash** starts at **30%** of a fresh damage roll and allows an armor roll **up to and including 300**. Editing the two values or choosing the loaded game rules lets you check a mod. A direct impact that fails armor or cover consumes the shot.
- **ResistanceBased splash** uses the shell's area cracking and the defender's area resistance, followed by the configured quadratic falloff from the combat footprint. The active mode is shown in **Splash rules**. An AI properties XDB takes precedence over profile settings when one is linked.
- A **damage roll** can deal zero HP. **One-shot per projectile** includes direct hits, splash, cover and missed shots. The separate conditional one-shot chance describes the damage roll after the direct-hit checks have passed.

## How the probabilities are calculated

The game's `RandQuadrInCircle` rolls one of 65,536 direction codes and a uniform radial distance. For each possible code, the comparer clips the ray against the rotated footprint and computes the fraction of radial distances that hit. NumPy processes the directions together. Splash uses the distance to the edges and rounded corners of the combat footprint and excludes impacts consumed by the full footprint. There is no random seed, point cloud, or C++ extension to build.

Penetration counts inclusive integer armor and piercing outcomes. Cracking uses the closed-form overlap of the two independent uniform rolls and awards ties to the shell. The radial and crack calculations treat the engine's floating-point rolls as continuous.

For resistance-based splash, the comparer calculates mean damage over distance bands. When damage varies within a band, the results include an error bound on the one-shot chance in percentage points. Repeated fire uses exact hit counts when every damaging sequence needs the same number of hits. Other variable-damage cases use 256 remaining-HP bins. Shot counts and firing times are estimates.

The matchup assumes a stationary target on level ground, available to the explosion's target search. It excludes obstructions, other units, movement, animation delays and flight time. Bombs use an entered release height and assume the nominal landing point is on the target. Guided missiles, torpedoes and flamethrowers display conditional impact statistics because their flight or sequence of explosions depends on additional game state.

Run the headless regression suite with `python -m unittest discover -v`. For the engine rules, see `docs/hit-processing.md` in the OpenBK2 checkout. This update was checked against OpenBK2 revision `1d8275b48`.
