"""Read combat settings from the selected game's loose profile and mod configs.

The engine opens these files on the filesystem, independently of its Data/PAK
mounts. The comparer uses the profile supplied with the selected installation.
When the caller sets OPENBK2_USER_DATA_DIR, its existing profile takes priority
as it does in the game. Reading configs never executes console or Lua commands.
"""

import math
import os
from pathlib import Path
import re


_RULE_NAMES = {
    "ai.common.areadamagecoeff": "AreaDamageCoeff",
    "ai.common.armorforareadamage": "ArmorForAreaDamage",
    "ai.common.maxfirerangetoshootbyline": "CommonMaxFireRangeToShootByLine",
}
for _trajectory in (
    "Line",
    "Howitser",
    "Bomb",
    "Cannon",
    "Rocket",
    "Grenade",
    "Torpedo",
    "AARocket",
    "Flame",
    "ATGMLine",
    "ATGMTopAttack",
    "SAM",
):
    for _endpoint in ("Min", "Max"):
        _setting = _trajectory + _endpoint
        _RULE_NAMES["ai.artillery.dispersionratio." + _setting.lower()] = "ArtilleryDispersionRatio" + _setting


def _existing_path(path):
    """Resolve shipped Windows-style casing when inspecting an install on Linux."""
    if path.exists():
        return path
    if path == path.parent:
        return None
    parent = _existing_path(path.parent)
    if parent is None or not parent.is_dir():
        return None
    name = path.name.casefold()
    return next((item for item in parent.iterdir() if item.name.casefold() == name), None)


def _profile_root(install):
    local = _existing_path(install / "Profiles") or install / "Profiles"
    override = Path(os.environ.get("OPENBK2_USER_DATA_DIR", ""))
    if override.is_absolute():
        name_file = install / "app_name.txt"
        variant = name_file.read_text(encoding="utf-8-sig").strip() if name_file.is_file() else ""
        if variant and variant not in (".", "..") and not re.search(r'[<>:"/\\|?*\x00-\x1f]', variant):
            override /= variant
        profiles = _existing_path(override / "Profiles")
        if profiles and profiles.is_dir():
            return profiles
    return local


def _config_text(path):
    data = path.read_bytes()
    if data.startswith((b"\xff\xfe", b"\xfe\xff")):
        return data.decode("utf-16")
    try:
        return data.decode("utf-8-sig")
    except UnicodeDecodeError:
        # Legacy distribution configs also use Windows-1251.
        return data.decode("cp1251", errors="replace")


def legacy_rules(game_folder, mod_folder=""):
    """Return explicit legacy overrides to apply on top of the engine defaults."""
    data = Path(game_folder).resolve()
    install = data.parent if data.name.casefold() == "data" else data
    profiles = _profile_root(install)
    mod = Path(mod_folder).resolve() if mod_folder else None
    if mod and mod.name.casefold() == "data":
        mod = mod.parent
    roots = [install, profiles.resolve()]
    if mod:
        roots.append(mod)
    result = {}
    profile_name = "Player"

    def find(path):
        # Only read configs belonging to the selected game, mod or profile.
        path = path.resolve()
        if path.suffix.casefold() != ".cfg" or not any(path.is_relative_to(root) for root in roots):
            return None
        path = _existing_path(path)
        if path and path.is_file() and any(path.resolve().is_relative_to(root) for root in roots):
            return path
        return None

    def included(owner, name):
        path = Path(name.replace("\\", "/"))
        if path.is_absolute():
            original = _existing_path(install / "Profiles") or install / "Profiles"
            if path.is_relative_to(original):
                return find(profiles / path.relative_to(original))
            return find(path)
        parts = list(path.parts)
        while parts and parts[0] in (".", ".."):
            parts.pop(0)
        if parts and parts[0].casefold() == "profiles":
            return find(profiles.joinpath(*parts[1:]))
        return find(owner.parent / path) or find(profiles / path) or find(install.joinpath(*parts))

    def read(path, stack=()):
        nonlocal profile_name
        if not path or path in stack or len(stack) >= 32:
            return
        for line in _config_text(path).splitlines():
            # Config arguments may be quoted; avoid shell-style backslash escapes.
            tokens = [t.strip('"') for t in re.findall(r'"[^"]*"|[^\s]+', line.partition("//")[0])]
            if not tokens:
                continue
            command = tokens[0].casefold()
            if command == "exec":
                for name in tokens[1:]:
                    read(included(path, name), stack + (path,))
                continue
            elif command == "setvar" and len(tokens) >= 4 and tokens[2] == "=":
                key, value = tokens[1].casefold(), tokens[3]
            elif len(tokens) >= 2 and (command in _RULE_NAMES or command == "profile_name"):
                # CmdDefaultHandler also accepts a variable name followed by a value.
                key, value = command, tokens[1]
            else:
                continue
            if key == "profile_name":
                profile_name = value
            elif key in _RULE_NAMES:
                try:
                    number = float(value)
                except ValueError:
                    continue
                if math.isfinite(number):
                    name = _RULE_NAMES[key]
                    result[name] = int(number) if name == "ArmorForAreaDamage" else number

    # Game/main.cpp and Main/Profiles.cpp load startup, player, attached mod,
    # then the late configs. An exec is processed at the point where it occurs.
    read(find(profiles / "startup.cfg"))
    read(find(profiles / "global.cfg"))
    player = profiles / "default_profile"
    if profile_name and profile_name not in (".", "..") and not re.search(r'[<>:"/\\|?*]', profile_name):
        if find(profiles / profile_name / "user.cfg"):
            player = profiles / profile_name
    read(find(player / "user.cfg"))
    read(find(player / "input.cfg"))
    if mod:
        read(find(mod / "mod_config.cfg"))
    read(find(profiles / "autoexec.cfg"))
    read(find(profiles / "game.cfg"))
    return result
