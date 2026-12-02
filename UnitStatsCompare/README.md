# Unit Stats Compare

Compare editable Blitzkrieg 2 unit and ammunition records in a Dear ImGui desktop window. The tool reads loose XDBs and PAK archives from the selected Data directory and optional mod. Changes to a matchup stay in memory.

## Run

From this directory, use Python 3.11 or newer. For a fresh virtual environment, install the dependencies and start the comparer with

```sh
python -m pip install -r requirements.txt
python stats_compare.py ../../../Versions/Current/Data
```

If Python 3.15 already has the packages installed, launch it directly with

```sh
python3.15 stats_compare.py ../../../Versions/Current/Data
```

Omit the path to choose folders in the app, or supply a second path to mount a mod. Search for a unit by its localized name or resource path, or browse the multiplayer roster. Squad entries list the individual soldier types.

Choosing a unit adds it to the **Pinned units** bar. You can also use **Pin** in the picker to add a unit for later. Use **Set attacker** or **Set defender** on a pin to put it in the matchup. **Unpin** removes it from the bar. Pins belong to the currently loaded game and mod.

Select a gun and shell, set the range in gameplay meters, and set the bearing relative to the defender. Auto armor side follows the shell trajectory and direction. Swapping the units keeps their edited loadouts. On narrower windows, use the Attacker, Comparison and Defender tabs to move between panels.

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

Run the headless regression suite with `python -m unittest discover -v`. The engine-side behavior is documented in [Hit processing, armor, cover, and damage](../../../docs/hit-processing.md).
