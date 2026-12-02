"""Editable XDB records for the comparer, in the units used by the game database."""

import io
import posixpath
from dataclasses import dataclass
from functools import lru_cache
from xml.etree import ElementTree as ET

from game_resources import GameResources, resource_key
from legacy_settings import legacy_rules


UNIT_TAGS = ("MechUnitRPGStats", "InfantryRPGStats")
AVIATION_FIELDS = ("TurnRadius", "MaxHeight", "DivingAngle", "ClimbAngle", "TiltAngle", "TiltAcceleration", "TiltSpeed")

# Defaults from Stats_B2_M1/RPGStats.cll. In particular older XDBs omit the crack fields.
UNIT_DEFAULTS = {
    "MaxHP": 100.0,
    "Sight": 20.0,
    "Speed": 0.0,
    "RotateSpeed": 0.0,
    "SmallAABBCoeff": 0.0,
    "AABBStrengthMin": 1.0,
    "AABBStrengthMax": 1.0,
    "CoverStrengthMin": 1.0,
    "CoverStrengthMax": 1.0,
    "AreaDmgResistanceMin": 0.0,
    "AreaDmgResistanceMax": 1.0,
}
WEAPON_DEFAULTS = {
    "Dispersion": 0.0,
    "AimingTime": 0.0,
    "RangeMin": 0.0,
    "RangeMax": 0.0,
    "Ceiling": 0,
    "AmmoPerBurst": 0,
}
SHELL_DEFAULTS = {
    "trajectory": "TRAJECTORY_LINE",
    "DamageType": "DAMAGE_HEALTH",
    "Piercing": 0,
    "PiercingRandom": 100,
    "DamagePower": 50.0,
    "DamageRandom": 100,
    "Area": 0.0,
    "Area2": 0.0,
    "Speed": 800.0,
    "FireRate": 0.0,
    "RelaxTime": 0.0,
    "BrokeTrackProbability": 0.0,
    "AABBCrackBase": 0.0,
    "AABBCrackRandom": 0.0,
    "CoverCrackBase": 0.0,
    "CoverCrackRandom": 0.0,
    "AreaCrackingBase": 0.5,
    "AreaCrackingRandom": 0.5,
}
IDENTITY = (0.0, 1.0, 0)
# The comparison preset matches Versions/Current/Profiles/consts.cfg.
LEGACY_SPLASH = {"AreaDamageCoeff": 0.30, "ArmorForAreaDamage": 300}


@dataclass
class Weapon:
    name: str
    path: str
    stats: dict


@dataclass
class Unit:
    name: str
    path: str
    stats: dict
    armors: list
    weapons: list
    abilities: dict


def _fields(record, defaults):
    values = {}
    for field, default in defaults.items():
        raw = record.findtext(field)
        if raw is None or not raw.strip():
            values[field] = default
        else:
            values[field] = type(default)(raw.strip())
    return values


class Catalog:
    def __init__(self, game_folder, mod_folder=""):
        self.resources = GameResources(game_folder, mod_folder)
        # Cache parsed source XML per mount. Each load_unit still returns independently editable stats.
        self._xml = lru_cache(maxsize=64)(self._parse)
        self.name = lru_cache(maxsize=2048)(self._name)
        self._rosters = {}
        self.levels = {}
        self.tank_pits = []
        self.foxholes = {}
        self.reinf_types = {}
        self.rules = {
            "AreaDamageSystem": "Legacy",
            "AreaDamageFalloff": {"a": -1.0, "b": 0.0, "c": 1.0},
            # Compiled AIConsts values used when a game supplies no profile or XDB overrides.
            # The UI separately applies the requested comparison preset.
            "AreaDamageCoeff": 0.2,
            "ArmorForAreaDamage": 10,
            "DisableEntrenchmentReloadSlowdown": False,
        }
        try:
            files = self.resources.files
            if not any(path.endswith(".xdb") for path in files):
                raise ValueError(
                    "No XDB records found. Select the Data directory containing game resources or PAK files."
                )
            self.unit_paths = sorted(
                path for path in files if path.endswith(("mechunitrpgstats.xdb", "infantryrpgstats.xdb"))
            )
            root = "gameroot.xdb"
            consts = self._ref(root, self._xml(root).find("Consts"))
            if not consts:
                consts = self.resources.resolve("", "Consts/Game/GameContst_GameConsts.xdb")
            game = self._xml(consts)
            self._load_ai(self._ref(consts, game.find("AI")), game_folder, mod_folder)
            self.mp_path = self._ref(consts, game.find("Multiplayer"))
            mp = self._xml(self.mp_path)
            self.sides = mp.findall("Sides/Item")
            self.nations = self._labels(self.sides, "Side")
            self.tech_levels = self._labels(mp.findall("TechLevels/Item"), "Tech level")
        except Exception:
            self.close()
            raise

    def close(self):
        self._xml.cache_clear()
        self.name.cache_clear()
        self.resources.close()

    def _parse(self, path):
        if not path or path not in self.resources.files:
            return ET.Element("Missing")
        try:
            return ET.fromstring(self.resources.read(path))
        except ET.ParseError as error:
            raise ValueError(f"{path}: {error}") from error

    def _ref(self, owner, node):
        return self.resources.resolve(owner, node.get("href")) if node is not None else ""

    def _text(self, owner, node):
        path = self._ref(owner, node)
        if not path:
            return ""
        raw = self.resources.read(path)
        if raw.startswith((b"\xff\xfe", b"\xfe\xff")):
            return raw.decode("utf-16").strip("\x00\r\n ")
        return raw.decode("utf-8-sig", errors="replace").strip()

    def _labels(self, items, fallback):
        return [
            self._text(self.mp_path, item.find("NameFileRef")) or f"{fallback} {index + 1}"
            for index, item in enumerate(items)
        ]

    def _name(self, path):
        record = self._xml(resource_key(path))
        return (
            self._text(path, record.find("LocalizedNameFileRef"))
            or record.findtext("KeyName")
            or posixpath.basename(posixpath.dirname(path))
            or path
        )

    def icon(self, path):
        from PIL import Image

        texture = self._ref(path, self._xml(resource_key(path)).find("IconTexture"))
        image_path = self._ref(texture, self._xml(texture).find("DestName"))
        if not image_path:
            return None
        try:
            with Image.open(io.BytesIO(self.resources.read(image_path))) as image:
                return image.convert("RGBA")
        except (OSError, ValueError, NotImplementedError):
            return None

    def _modifier(self, owner, node):
        result = {}
        for field in self._xml(self._ref(owner, node)):
            if field.find("AddBonus") is None and field.find("MultBonus") is None and field.find("ZeroCount") is None:
                continue
            value = (
                float(field.findtext("AddBonus", "0")),
                float(field.findtext("MultBonus", "1")),
                int(field.findtext("ZeroCount", "0")),
            )
            if value != IDENTITY:
                result[field.tag] = value
        return result

    def _load_ai(self, path, game_folder, mod_folder):
        ai = self._xml(path)
        self.rules["AreaDamageSystem"] = ai.findtext("AreaDamageSystem", "Legacy")
        curve = ai.find("AreaDamageFalloff")
        if curve is not None:
            self.rules["AreaDamageFalloff"] = _fields(curve, self.rules["AreaDamageFalloff"])
        self.rules["DisableEntrenchmentReloadSlowdown"] = ai.findtext(
            "DisableEntrenchmentReloadSlowdown", "false"
        ).strip().lower() in ("true", "1")
        properties = self._xml(self._ref(path, ai.find("AIPropertyConsts")))
        if properties.tag == "AIPropertyConsts":
            # A bound properties resource replaces the whole profile, even when some XML fields are absent.
            self.rules["AreaDamageCoeff"] = float(properties.findtext("CommonAreaDamageCoeff", "0.2"))
            self.rules["ArmorForAreaDamage"] = int(properties.findtext("CommonArmorForAreaDamage", "10"))
            self.rules["CommonMaxFireRangeToShootByLine"] = float(
                properties.findtext("CommonMaxFireRangeToShootByLine", "1536")
            )
            for field in properties:
                if field.tag.startswith("ArtilleryDispersionRatio"):
                    self.rules[field.tag] = float(field.text)
        else:
            self.rules.update(legacy_rules(game_folder, mod_folder))
        for item in ai.findall("TankPits/digTankPits/Item"):
            pit = self._ref(path, item)
            record = self._xml(pit)
            length = float(record.findtext("AABBHalfSize/y", "0"))
            if length > 0:
                self.tank_pits.append((length, self._modifier(pit, record.find("InnerUnitBonus"))))
        for item in ai.findall("FoxHoles/Item"):
            pit = self._ref(path, item)
            if pit:
                self.foxholes[pit] = self._modifier(pit, self._xml(pit).find("InnerUnitBonus"))
        for item in ai.findall("ReinforcementTypes/Item"):
            self.reinf_types[item.findtext("UnitRPGType")] = item.findtext("ReinfType", "")
        for item in ai.findall("Common/expLevels/Item"):
            level_path = self._ref(path, item)
            level_data = self._xml(level_path)
            if level_data.findtext("DBType"):
                self.levels[level_data.findtext("DBType")] = [
                    self._modifier(level_path, level.find("StatsBonus")) for level in level_data.findall("levels/Item")
                ]

    def _roster_by_type(self, nation, tech):
        key = (nation, tech)
        if key in self._rosters:
            return self._rosters[key]
        rosters = {}
        levels = self.sides[nation].findall("TechLevels/Item") if 0 <= nation < len(self.sides) else []
        if 0 <= tech < len(levels):
            for item in levels[tech].findall("Reinforcements/Item"):
                path = self._ref(self.mp_path, item)
                record = self._xml(path)
                kind = record.findtext("Type")
                if not kind:
                    continue
                units = rosters.setdefault(kind, set())
                for entry in record.findall("Entries/Item"):
                    mech = self._ref(path, entry.find("MechUnit"))
                    if mech:
                        units.add(mech)
                    else:
                        # A squad has no single HP pool or weapon. Compare its individual member types.
                        squad = self._ref(path, entry.find("Squad"))
                        for member in self._xml(squad).findall("members/Item"):
                            member_path = self._ref(squad, member)
                            if member_path:
                                units.add(member_path)
        self._rosters[key] = {kind: sorted(paths) for kind, paths in rosters.items()}
        return self._rosters[key]

    def reinforcements(self, nation, tech):
        return list(self._roster_by_type(nation, tech))

    def roster(self, nation, tech, kind):
        return self._roster_by_type(nation, tech).get(kind, [])

    def load_unit(self, path):
        path = resource_key(path)
        record = self._xml(path)
        if record.tag not in UNIT_TAGS:
            raise ValueError(f"Expected a mech or infantry RPG stats record at {path}.")
        stats = _fields(record, UNIT_DEFAULTS)
        stats["Infantry"] = record.tag == "InfantryRPGStats"
        stats["DBtype"] = record.findtext("DBtype", "")
        stats["UnitType"] = record.findtext("UnitType", "")
        stats["ReinfType"] = self.reinf_types.get(stats["DBtype"], "")
        if stats["DBtype"].startswith("DB_RPG_TYPE_AVIA_"):
            stats.update(_fields(record, dict.fromkeys(AVIATION_FIELDS, 0.0)))
        for vector in ("AABBCenter", "AABBHalfSize"):
            for axis in ("x", "y"):
                stats[vector + axis.upper()] = float(record.findtext(f"{vector}/{axis}", "0"))
        armors = [
            [float(side.findtext("Min", "100")), float(side.findtext("Max", "120"))]
            for side in record.findall("armors/Item")
        ]
        # Infantry's GetRandomArmor returns zero for every side. Mech armor is authored per side.
        if stats["Infantry"]:
            armors = [[0.0, 0.0] for _ in range(6)]
        actions = self._ref(path, record.find("Actions")) or self.resources.resolve(
            "", "Other/UnitActions/Game/Units/dummy.xdb"
        )
        abilities = {}
        for item in self._xml(actions).findall("SpecialAbilities/Item"):
            ability_path = self._ref(actions, item)
            ability = self._xml(ability_path)
            name = ability.findtext("Name")
            if name:
                abilities[name] = self._modifier(ability_path, ability.find("StatsBonus"))
                if name == "ABILITY_TRACK_TARGETING":
                    stats["TrackDamageCoeff"] = float(ability.findtext("Parameter", "0"))
        platforms = [record] if stats["Infantry"] else record.findall("platforms/Item")
        weapons = []
        for platform_index, platform in enumerate(platforms):
            for gun_index, gun in enumerate(platform.findall("guns/Item")):
                weapon_path = self._ref(path, gun.find("Weapon"))
                weapon = self._xml(weapon_path)
                for shell_index, shell in enumerate(weapon.findall("shells/Item")):
                    fields = _fields(weapon, WEAPON_DEFAULTS)
                    fields.update(_fields(shell, SHELL_DEFAULTS))
                    label = f"{self.name(weapon_path)} [{platform_index + 1}/{gun_index + 1}/{shell_index + 1}]"
                    weapons.append(Weapon(label, weapon_path, fields))
        return Unit(self.name(path), path, stats, armors, weapons, abilities)

    def bonuses(self, unit, enabled_ability_names, entrenched, reinf_type, level, foxhole=""):
        sources = []
        if entrenched and unit.stats["Infantry"] and self.foxholes:
            sources.append(self.foxholes[foxhole or next(iter(self.foxholes))])
        elif entrenched and self.tank_pits and not unit.stats["Infantry"]:
            # GetRandomTankPit chooses the authored size needing the least relative resizing.
            length = unit.stats["AABBHalfSizeY"]
            _, shelter = min(self.tank_pits, key=lambda pit: abs(length / pit[0] - 1))
            sources.append(shelter)
        levels = self.levels.get(reinf_type, [])
        if levels:
            # UnitCreation applies one experience record; a higher level replaces the lower one.
            sources.append(levels[max(0, min(level - 1, len(levels) - 1))])
        sources.extend(bonus for name, bonus in unit.abilities.items() if name in enabled_ability_names)
        combined = {}
        for source in sources:
            for field, (add, mult, zeros) in source.items():
                prev_add, prev_mult, prev_zeros = combined.get(field, IDENTITY)
                combined[field] = (prev_add + add, prev_mult * mult, prev_zeros + zeros)
        return combined
