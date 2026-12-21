"""Dear ImGui viewer for Blitzkrieg 2 unit and weapon XDBs."""

import argparse
from collections import deque
from copy import deepcopy
from dataclasses import dataclass, field
from functools import lru_cache
import math
from pathlib import Path
import re
from zipfile import BadZipFile

import numpy as np
from imgui_bundle import hello_imgui, imgui, portable_file_dialogs

from game_data_loader import Catalog, LEGACY_SPLASH, Unit
from recent_items import load_recent_items, save_recent_items
from unit_analysis import unit_metrics
from unit_comparer import ARMOR_SIDES, compare, firing_range, is_chemical_piercing, trajectory_name, uses_chemical_armor


SIDES = ("Attacker", "Defender")
ARMOR = list(ARMOR_SIDES)
PIERCING_TYPES = ["Kinetic", "Chemical"]
PAGE_SIZE = 16
PRIMARY_RESULTS = (
    "One-shot per projectile (%)",
    "Mean damage per projectile",
    "Estimated shots to kill",
    "Estimated firing time to kill (s)",
)
DATA_ERRORS = (OSError, ValueError, LookupError, BadZipFile)
ROLE_COLORS = ((0.95, 0.73, 0.43, 1), (0.55, 0.80, 0.93, 1))
ACCENT = (0.57, 0.85, 0.75, 1)
SUBTLE = (0.66, 0.73, 0.77, 1)
UNIT_ALIASES = {"SmallAABBCoeff": "AABBCoef"}
UNIT_HELP = {
    "AccelerationTime": "Seconds from rest to top speed on the ground. Zero or less means instant acceleration.",
    "UninstallTransport": "UninstallTransport in seconds to pack or deploy for transport.",
    "UninstallRotate": "UninstallRotate in seconds to pack or deploy for pushing or turning.",
}
WEAPON_LABELS = {
    "BrokeTrackProbability": "Track break chance",
    "Area": "Primary splash radius",
    "Area2": "Secondary splash radius",
    "trajectory": "Trajectory",
    "FireRate": "Rate of fire",
    "AmmoPerBurst": "Rounds per burst",
    "piercingType": "Piercing type",
}
PER_SHOT = (
    "Direct damage roll per projectile (%)",
    "Splash damage roll per projectile (%)",
    "No damage roll per projectile (%)",
    "Break track per projectile (%)",
)


@dataclass
class Selection:
    unit: Unit | None = None
    weapon_index: int = 0
    enabled: set[str] = field(default_factory=set)
    entrenched: bool = False
    prone: bool = False
    foxhole: str = ""
    reinf: str = ""
    level: int = 1

    @property
    def is_prone(self):
        # CSoldierEntrenchSelfState forces the soldier to lie down after digging.
        return bool(self.unit and self.unit.stats.get("Infantry") and (self.entrenched or self.prone))

    def bonuses(self, catalog, night=False, bad_weather=False):
        return catalog.bonuses(
            self.unit,
            self.enabled,
            self.entrenched,
            self.reinf,
            self.level,
            self.foxhole,
            night=night,
            bad_weather=bad_weather,
        )


def wrapped(text):
    # XDBs can contain percent signs, so pass user data to the unformatted API.
    imgui.push_text_wrap_pos()
    imgui.text_unformatted(str(text))
    imgui.pop_text_wrap_pos()


def tooltip(text):
    if imgui.begin_tooltip():
        # A tooltip sizes itself from its text. Wrapping to its own right edge
        # gives it no width on the first frame, so choose a width from the viewport.
        style = imgui.get_style()
        margins = 2 * (style.window_padding.x + style.display_safe_area_padding.x)
        available = imgui.get_window_viewport().work_size.x - margins
        width = min(32 * imgui.get_font_size(), max(1.0, available))
        imgui.push_text_wrap_pos(imgui.get_cursor_pos_x() + width)
        imgui.text_unformatted(text)
        imgui.pop_text_wrap_pos()
        imgui.end_tooltip()


def center(width):
    imgui.set_cursor_pos_x(imgui.get_cursor_pos_x() + max(0, (imgui.get_content_region_avail().x - width) / 2))


def title(text, color=ACCENT, size=1.2):
    imgui.push_font(None, imgui.get_style().font_size_base * size)
    center(imgui.calc_text_size(text).x)
    imgui.push_style_color(imgui.Col_.text, color)
    wrapped(text)
    imgui.pop_style_color()
    imgui.pop_font()


def muted(text):
    imgui.push_style_color(imgui.Col_.text, SUBTLE)
    wrapped(text)
    imgui.pop_style_color()


def fields(table_id, label_weight=1.0, value_weight=1.0):
    if not imgui.begin_table(table_id, 2, imgui.TableFlags_.sizing_stretch_prop):
        return False
    imgui.table_setup_column("Field", imgui.TableColumnFlags_.width_stretch, label_weight)
    imgui.table_setup_column("Value", imgui.TableColumnFlags_.width_stretch, value_weight)
    return True


def field(label, source=None):
    imgui.table_next_row()
    imgui.table_set_column_index(0)
    imgui.align_text_to_frame_padding()
    wrapped(label)
    if source and imgui.is_item_hovered():
        tooltip(source)
    imgui.table_set_column_index(1)
    imgui.set_next_item_width(-1)


def weapon_label(name):
    words = re.sub(r"([A-Z]+)([A-Z][a-z])", r"\1 \2", name)
    words = re.sub(r"(?<=[a-z])(?=[A-Z])", " ", words).split()
    return WEAPON_LABELS.get(name) or " ".join(
        word if word.isupper() or i == 0 else word.lower() for i, word in enumerate(words)
    )


def edit_stats(stats, keys=None, table_id="Stats", weapon=False):
    if not fields(table_id):
        return False
    changed = False
    for name in keys if keys is not None else stats:
        if name not in stats:
            continue
        value = stats[name]
        label = weapon_label(name) if weapon else UNIT_ALIASES.get(name, name)
        field(label, UNIT_HELP.get(name, name))
        control = "##" + name
        if name == "Infantry":
            wrapped("Infantry" if value else "Mechanical unit")
            continue
        elif name == "piercingType":
            edited, index = imgui.combo(control, int(is_chemical_piercing(value)), PIERCING_TYPES)
            new_value = PIERCING_TYPES[index]
        elif isinstance(value, bool):
            edited, new_value = imgui.checkbox(control, value)
        elif isinstance(value, int):
            edited, new_value = imgui.input_int(control, value, 0)
        elif isinstance(value, float):
            edited, new_value = imgui.input_double(control, value, format="%.6g")
        else:
            wrapped(value or "None")
            continue
        if edited:
            stats[name] = new_value
            changed = True
    imgui.end_table()
    return changed


def paired_stats(stats, table_id, headers, pairs):
    """Keep the two axes or ends of a range on the same row."""
    if not imgui.begin_table(table_id, 3, imgui.TableFlags_.sizing_stretch_prop):
        return False
    for label, width in zip(headers, (1.45, 0.8, 0.8)):
        imgui.table_setup_column(label, imgui.TableColumnFlags_.width_stretch, width)
    imgui.table_headers_row()
    changed = False
    for label, first, second in pairs:
        imgui.table_next_row()
        imgui.table_set_column_index(0)
        imgui.align_text_to_frame_padding()
        wrapped(label)
        for column, key in enumerate((first, second), 1):
            imgui.table_set_column_index(column)
            imgui.set_next_item_width(-1)
            edited, value = imgui.input_double("##" + key, stats[key], format="%.5g")
            if edited:
                stats[key] = value
                changed = True
            if imgui.is_item_hovered():
                source = f"{label}/{key[-1].lower()}" if label in ("AABBCenter", "AABBHalfSize") else key
                tooltip(source)
    imgui.end_table()
    return changed


def edit_armor(unit):
    if unit.stats["Infantry"]:
        muted("Infantry armor is zero on every side for both piercing types.")
        return False
    chemical = unit.anti_chemical_armors
    changed = False
    if fields("Armor setup"):
        field(
            "Anti-chemical sides",
            "AntiChemicalArmors is ordered from front to bottom. Omitted sides use regular armor.",
        )
        edited, count = imgui.slider_int("##chemical_sides", len(chemical), 0, len(ARMOR))
        if edited:
            count = max(0, min(count, len(ARMOR)))
            # Start each new override at the side's current armor. SArmor defaults to 100..120.
            for i in range(len(chemical), count):
                chemical.append(list(unit.armors[i]) if i < len(unit.armors) else [100.0, 120.0])
            del chemical[count:]
            changed = True
        imgui.end_table()
    muted("Armor values are minimum / maximum.")
    if imgui.begin_table("Armor values", 3, imgui.TableFlags_.sizing_stretch_prop):
        for header, weight in (("Side", 0.6), ("Regular", 1.2), ("Anti-chemical", 1.2)):
            imgui.table_setup_column(header, imgui.TableColumnFlags_.width_stretch, weight)
        imgui.table_headers_row()
        for i, side in enumerate(ARMOR):
            imgui.table_next_row()
            imgui.table_set_column_index(0)
            imgui.align_text_to_frame_padding()
            wrapped(side)
            for column, (key, ranges) in enumerate((("armors", unit.armors), ("AntiChemicalArmors", chemical)), 1):
                imgui.table_set_column_index(column)
                if i < len(ranges):
                    imgui.set_next_item_width(-1)
                    edited, bounds = imgui.input_float2(f"##{key}_{side}", ranges[i], format="%.4g")
                    if edited:
                        ranges[i] = list(bounds)
                        changed = True
                else:
                    muted("Uses regular" if column == 2 else "Missing")
        imgui.end_table()
    return changed


def armor_description(defender, facing, piercing):
    if defender.stats["Infantry"]:
        return "Infantry armor is zero for both piercing types."
    side = facing.lower()
    if uses_chemical_armor(defender, facing, piercing):
        return f"Chemical piercing uses {side} anti-chemical armor."
    if is_chemical_piercing(piercing):
        return f"Chemical piercing falls back to regular {side} armor."
    return f"Kinetic piercing uses regular {side} armor."


def bonus_description(stat, modifier):
    add, mult, zeros = modifier
    effect = "disabled" if zeros else f"add {add:g}, multiply {mult:g}"
    return f"{UNIT_ALIASES.get(stat, stat)}   {effect}"


def describe_bonuses(bonuses):
    for stat, modifier in bonuses.items():
        wrapped(bonus_description(stat, modifier))
        if stat in UNIT_ALIASES and imgui.is_item_hovered():
            tooltip(stat)


def result_value(name, value):
    if value == math.inf:
        return "Never"
    if name.endswith(" (%)"):
        return f"{value:.2f}%"
    if name.endswith(" (s)"):
        return f"{value:.3g} s"
    return f"{value:.4g}"


def result_rows(results, names, resistance_active):
    if not fields("Results", 3, 1):
        return
    for name in names:
        label = name.removesuffix(" (%)").removesuffix(" per projectile")
        if name == "Area resistance crack (%)" and not resistance_active:
            label += " (inactive in Legacy)"
        imgui.table_next_row()
        imgui.table_set_column_index(0)
        wrapped(label)
        imgui.table_set_column_index(1)
        value = result_value(name, results[name])
        imgui.set_cursor_pos_x(
            imgui.get_cursor_pos_x() + max(0, imgui.get_content_region_avail().x - imgui.calc_text_size(value).x)
        )
        imgui.text_unformatted(value)
    imgui.end_table()


class CompareApp:
    def __init__(self):
        self.catalog = None
        self.rules = {}
        self.folders = ["", ""]
        self.loaded_folders = []
        self.show_folders = True
        self.directory_dialog = None
        self.recent = load_recent_items()
        self.selections = [Selection(), Selection()]
        self.pinned = {}
        self.pin_start = 0
        self.names = {}
        self.pending_names = deque()
        self.icon = lru_cache(maxsize=64)(self.unit_icon)
        self.picker = None
        self.search = ""
        self.source = self.nation = self.tech = self.reinf = self.page = 0
        self.picker_key = None
        self.matches = []
        self.range = 0.0
        self.release_height = 0.0
        self.angle = 0.0
        self.side = 0
        self.night = False
        self.bad_weather = False
        self.dirty = True
        self.results = {}
        self.result_message = ""
        self.message = ""

    def open_folders(self):
        try:
            catalog = Catalog(*self.folders)
        except DATA_ERRORS as error:
            self.message = f"Could not open game data: {error}"
            return
        if self.catalog:
            self.catalog.close()
        self.catalog = catalog
        self.rules = deepcopy(catalog.rules)
        # Start legacy comparisons at the requested 30% damage and 300 armor.
        # Keep the original data available when evaluating a mod's authored rules.
        self.rules.update(LEGACY_SPLASH)
        self.loaded_folders = self.folders.copy()
        self.selections = [Selection(), Selection()]
        self.pinned.clear()
        self.pin_start = 0
        self.names.clear()
        self.pending_names.clear()
        self.icon.cache_clear()
        self.picker = None
        self.picker_key = None
        self.nation = self.tech = self.reinf = self.page = 0
        self.show_folders = False
        self.dirty = True
        self.message = ""
        title = Path(self.folders[1] or self.folders[0]).name
        entry = [title, *self.folders]
        self.recent = ([item for item in self.recent if item[1:] != entry[1:]] + [entry])[-16:]
        try:
            save_recent_items(self.recent)
        except OSError as error:
            self.message = f"Could not save recent folders: {error}"

    def folder_panel(self):
        if self.directory_dialog:
            index, dialog = self.directory_dialog
            if dialog.ready(0):
                path = dialog.result()
                if path:
                    self.folders[index] = path
                self.directory_dialog = None
        form_height = hello_imgui.em_size(1.6) + 3 * imgui.get_frame_height_with_spacing() + hello_imgui.em_size(2)
        imgui.dummy((0, max(0, (imgui.get_content_region_avail().y - form_height) / 2)))
        title("Open game data", size=1.6)
        imgui.spacing()
        width = min(hello_imgui.em_size(52), imgui.get_content_region_avail().x)
        center(width)
        imgui.begin_group()
        if imgui.begin_table("Folders", 3, imgui.TableFlags_.sizing_stretch_prop, (width, 0)):
            imgui.table_setup_column("Folder", imgui.TableColumnFlags_.width_fixed, hello_imgui.em_size(8))
            imgui.table_setup_column("Path", imgui.TableColumnFlags_.width_stretch)
            imgui.table_setup_column("Browse", imgui.TableColumnFlags_.width_fixed, hello_imgui.em_size(5))
            for i, label in enumerate(("Game data", "Mod (optional)")):
                field(label)
                _, self.folders[i] = imgui.input_text_with_hint("##" + label, "Folder path", self.folders[i])
                imgui.table_set_column_index(2)
                if imgui.button("Browse##" + label, (-1, 0)) and not self.directory_dialog:
                    dialog = portable_file_dialogs.select_folder(label, self.folders[i] or str(Path.home()))
                    self.directory_dialog = (i, dialog)
            imgui.end_table()
        imgui.spacing()
        imgui.end_group()
        style = imgui.get_style()
        action_width = imgui.calc_text_size("Open game data").x + 2 * style.frame_padding.x
        if self.catalog:
            action_width += style.item_spacing.x + imgui.calc_text_size("Cancel").x + 2 * style.frame_padding.x
        if self.recent:
            action_width += style.item_spacing.x + hello_imgui.em_size(11)
        center(action_width)
        if imgui.button("Open game data"):
            self.open_folders()
        if self.catalog:
            imgui.same_line()
            if imgui.button("Cancel"):
                self.show_folders = False
                self.folders = self.loaded_folders.copy()
                self.message = ""
        if self.recent:
            imgui.same_line()
            imgui.set_next_item_width(hello_imgui.em_size(11))
            if imgui.begin_combo("##recent", "Recent folders"):
                for name, game, mod in reversed(self.recent):
                    if imgui.selectable(f"{name}##{game}|{mod}", False)[0]:
                        self.folders = [game, mod]
                        self.open_folders()
                    if imgui.is_item_hovered():
                        tooltip("\n".join(filter(None, (game, mod))))
                imgui.end_combo()
        if self.message:
            wrapped(self.message)

    def load_selection(self, index, path, reinf=""):
        try:
            unit = self.catalog.load_unit(path)
        except DATA_ERRORS as error:
            self.message = f"Could not load {path}: {error}"
            return False
        # Typed paths, XDB hrefs and roster entries can all refer to the same pin.
        path = unit.path
        reinf = reinf or self.pinned.get(path, "")
        selection = Selection(unit=unit, reinf=reinf or str(unit.stats.get("ReinfType", "")))
        if unit.weapons:
            selection.weapon_index = max(
                range(len(unit.weapons)),
                key=lambda i: sum(unit.weapons[i].stats.get(key, 0) for key in ("Piercing", "PiercingRandom")),
            )
            if index == 0:
                _, self.range = firing_range(
                    unit, unit.weapons[selection.weapon_index].stats, self.rules, self.selections[1].unit
                )
        self.selections[index] = selection
        self.pin_unit(path, reinf)
        self.picker = None
        self.message = ""
        self.dirty = True
        return True

    def begin_picker(self, index):
        self.picker = index
        self.page = 0
        self.picker_key = None
        self.message = ""

    def pin_unit(self, path, reinf):
        if path not in self.pinned:
            # Reveal the new card on its page at the current window width.
            self.pin_start = len(self.pinned)
        self.pinned[path] = reinf

    def pinned_bar(self):
        imgui.push_id("Pinned units bar")
        count = len(self.pinned)
        if not count:
            muted("No pinned units")
            imgui.pop_id()
            return
        width = imgui.get_content_region_avail().x
        card_width = hello_imgui.em_size(16)
        per_page = max(1, int(width // card_width))
        pages = (count + per_page - 1) // per_page
        page = min(self.pin_start // per_page, pages - 1)
        imgui.align_text_to_frame_padding()
        imgui.text_unformatted(f"Pinned units ({count})")
        if pages > 1:
            for label, step, enabled in (("Previous", -1, page > 0), ("Next", 1, page + 1 < pages)):
                if step > 0 or width >= hello_imgui.em_size(20):
                    imgui.same_line()
                imgui.begin_disabled(not enabled)
                if imgui.small_button(label):
                    page += step
                    self.pin_start = page * per_page
                imgui.end_disabled()
            imgui.same_line()
            muted(f"Page {page + 1} of {pages}")
        start = page * per_page
        pins = list(self.pinned.items())[start : start + per_page]
        # Only upload icons for visible cards, including when a mod has hundreds of pins.
        flags = imgui.TableFlags_.sizing_stretch_same | imgui.TableFlags_.borders_inner_v
        if imgui.begin_table("Pinned cards", len(pins), flags, (min(width, card_width * len(pins)), 0)):
            for path, reinf in pins:
                imgui.table_next_column()
                imgui.push_id(path)
                self.draw_icon(path, hello_imgui.em_size(2.2))
                imgui.same_line()
                wrapped(self.unit_name(path))
                if imgui.is_item_hovered():
                    tooltip(path)
                for index, role in enumerate(SIDES):
                    if index and width >= card_width:
                        imgui.same_line()
                    selected = self.selections[index]
                    # Preserve any in-memory edits if the unit already occupies this side.
                    imgui.begin_disabled(selected.unit is not None and selected.unit.path == path)
                    if imgui.small_button(f"Set {role.lower()}"):
                        self.load_selection(index, path, reinf)
                    imgui.end_disabled()
                if width >= card_width:
                    imgui.same_line()
                if imgui.small_button("Unpin"):
                    del self.pinned[path]
                    self.picker_key = None
                imgui.pop_id()
            imgui.end_table()
        imgui.pop_id()

    def unit_name(self, path):
        if path not in self.names:
            try:
                self.names[path] = self.catalog.name(path) or Path(path).stem
            except DATA_ERRORS:
                self.names[path] = Path(path).stem
        return self.names[path]

    def unit_icon(self, path):
        try:
            icon = self.catalog.icon(path)
            if icon is not None:
                # Bound texture memory even when a mod ships large replacement icons.
                icon.thumbnail((96, 96))
                return hello_imgui.create_texture_gpu_from_rgba_data(np.ascontiguousarray(icon.convert("RGBA")))
        except DATA_ERRORS:
            pass
        return None

    def draw_icon(self, path, size):
        icon = self.icon(path)
        if icon is None:
            imgui.dummy((size, size))
            return
        scale = size / max(icon.width, icon.height)
        imgui.image(imgui.ImTextureRef(icon.texture_id()), (scale * icon.width, scale * icon.height))

    def picker_panel(self):
        if imgui.button("Back to matchup"):
            self.picker = None
            return
        title("Choose " + SIDES[self.picker].lower(), ROLE_COLORS[self.picker], 1.4)
        imgui.spacing()
        for i, label in enumerate(("All unit files", "Multiplayer roster", "Pinned units")):
            if i:
                imgui.same_line()
            if imgui.radio_button(label, self.source == i):
                self.source = i
        reinf = ""
        if self.source == 1:
            if not self.catalog.nations or not self.catalog.tech_levels:
                wrapped("This data folder has no multiplayer roster.")
                return
            columns = 3 if imgui.get_content_region_avail().x > hello_imgui.em_size(45) else 1
            if imgui.begin_table("Roster filters", columns, imgui.TableFlags_.sizing_stretch_same):
                imgui.table_next_column()
                imgui.align_text_to_frame_padding()
                muted("Nation")
                imgui.set_next_item_width(-1)
                _, self.nation = imgui.combo("##nation", self.nation, self.catalog.nations)
                imgui.table_next_column()
                imgui.align_text_to_frame_padding()
                muted("Tech level")
                imgui.set_next_item_width(-1)
                _, self.tech = imgui.combo("##tech", self.tech, self.catalog.tech_levels)
                imgui.table_next_column()
                imgui.align_text_to_frame_padding()
                muted("Reinforcement")
                try:
                    reinfs = self.catalog.reinforcements(self.nation, self.tech)
                except DATA_ERRORS as error:
                    reinfs = []
                    wrapped(f"Could not read multiplayer roster: {error}")
                if reinfs:
                    imgui.set_next_item_width(-1)
                    _, self.reinf = imgui.combo("##reinforcement", min(self.reinf, len(reinfs) - 1), reinfs)
                    reinf = reinfs[self.reinf]
                else:
                    muted("No reinforcements")
                imgui.end_table()
            if not reinf:
                return
        search_width = imgui.get_content_region_avail().x
        if self.source == 0:
            search_width -= (
                imgui.calc_text_size("Open exact path").x
                + 2 * imgui.get_style().frame_padding.x
                + imgui.get_style().item_spacing.x
            )
        imgui.set_next_item_width(max(hello_imgui.em_size(5), search_width))
        _, self.search = imgui.input_text_with_hint("##unit_search", "Search unit name or resource path", self.search)
        if self.source == 0:
            imgui.same_line()
            imgui.begin_disabled(not self.search.strip())
            if imgui.button("Open exact path") and self.load_selection(self.picker, self.search.strip()):
                imgui.end_disabled()
                return
            imgui.end_disabled()
        query = self.search.strip().casefold()
        key = (self.source, self.nation, self.tech, reinf, query)
        new_query = key != self.picker_key
        if new_query:
            if self.source == 0:
                paths = self.catalog.unit_paths
            elif self.source == 1:
                paths = self.catalog.roster(self.nation, self.tech, reinf)
            else:
                paths = list(self.pinned)
            self.matches = []
            self.pending_names.clear()
            for path in paths:
                if query in path.casefold() or query in self.names.get(path, "").casefold():
                    self.matches.append(path)
                elif path not in self.names:
                    self.pending_names.append(path)
            self.picker_key = key
            self.page = 0
        # Localized names reference additional files. Read in batches so a large
        # mod on a slow disk can still accept typing and display path matches.
        resolving = bool(self.pending_names)
        for _ in range(min(24, len(self.pending_names))):
            path = self.pending_names.popleft()
            if query in self.unit_name(path).casefold():
                self.matches.append(path)
        if (new_query or resolving) and not self.pending_names:
            # Keep authored unit records ahead of the stock editor's test backups.
            self.matches.sort(
                key=lambda path: (self.source == 0 and path.casefold().startswith("test/"), path.casefold())
            )
        if self.pending_names:
            muted("Searching localized unit names...")
        if not self.matches and not self.pending_names:
            wrapped("No matching units.")
            return
        pages = max(1, (len(self.matches) + PAGE_SIZE - 1) // PAGE_SIZE)
        for label, enabled, step in (("Previous", self.page > 0, -1), ("Next", self.page + 1 < pages, 1)):
            imgui.begin_disabled(not enabled)
            if imgui.small_button(label):
                self.page += step
            imgui.end_disabled()
            imgui.same_line()
        count = len(self.matches)
        muted(f"Page {self.page + 1} of {pages}    {count} {'unit' if count == 1 else 'units'}")
        wide = imgui.get_content_region_avail().x >= hello_imgui.em_size(54)
        flags = imgui.TableFlags_.scroll_y | imgui.TableFlags_.row_bg | imgui.TableFlags_.borders_inner_h
        if not imgui.begin_table("Unit search results", 4 if wide else 3, flags):
            return
        imgui.table_setup_column("##icon", imgui.TableColumnFlags_.width_fixed, hello_imgui.em_size(3))
        imgui.table_setup_column("Unit", imgui.TableColumnFlags_.width_stretch, 1)
        if wide:
            imgui.table_setup_column("Resource path", imgui.TableColumnFlags_.width_stretch, 2)
        imgui.table_setup_column("Pinned", imgui.TableColumnFlags_.width_fixed, hello_imgui.em_size(5))
        imgui.table_setup_scroll_freeze(0, 1)
        imgui.table_headers_row()
        for path in self.matches[self.page * PAGE_SIZE : (self.page + 1) * PAGE_SIZE]:
            imgui.push_id(path)
            imgui.table_next_row()
            imgui.table_set_column_index(0)
            self.draw_icon(path, hello_imgui.em_size(2.4))
            imgui.table_set_column_index(1)
            imgui.align_text_to_frame_padding()
            picked = imgui.selectable(self.unit_name(path), False)[0]
            if wide:
                imgui.table_set_column_index(2)
                imgui.align_text_to_frame_padding()
            muted(path)
            imgui.table_set_column_index(3 if wide else 2)
            pinned = path in self.pinned
            if imgui.small_button("Unpin" if pinned else "Pin"):
                if pinned:
                    del self.pinned[path]
                else:
                    self.pin_unit(path, reinf)
                self.picker_key = None
            imgui.pop_id()
            if picked and self.load_selection(self.picker, path, reinf or self.pinned.get(path, "")):
                break
        imgui.end_table()

    def modifiers(self, selection):
        infantry = selection.unit.stats.get("Infantry")
        label = "Dug-in pit (diggable terrain)" if infantry else "Entrenched"
        edited, selection.entrenched = imgui.checkbox(label, selection.entrenched)
        self.dirty |= edited
        if infantry:
            imgui.begin_disabled(selection.entrenched)
            edited, prone = imgui.checkbox("Prone", selection.is_prone)
            imgui.end_disabled()
            if edited:
                selection.prone = prone
                self.dirty = True
            if selection.entrenched and len(self.catalog.foxholes) > 1:
                pits = list(self.catalog.foxholes)
                current = pits.index(selection.foxhole) if selection.foxhole else 0
                edited, current = imgui.combo("Foxhole", current, pits)
                if edited:
                    selection.foxhole = pits[current]
                    self.dirty = True
        if fields("Experience fields"):
            types = [""] + list(self.catalog.levels)
            current = types.index(selection.reinf) if selection.reinf in types else 0
            field("Reinforcement")
            edited, current = imgui.combo("##reinforcement", current, ["Unspecified"] + types[1:])
            if edited:
                selection.reinf = types[current]
                self.dirty = True
            maximum = len(self.catalog.levels.get(selection.reinf, []))
            if maximum:
                field("Experience level")
                edited, selection.level = imgui.slider_int("##level", min(selection.level, maximum), 1, maximum)
                self.dirty |= edited
            imgui.end_table()
        if selection.unit.abilities:
            imgui.separator_text("Abilities")
        for name, modifiers in selection.unit.abilities.items():
            edited, enabled = imgui.checkbox(name, name in selection.enabled)
            if modifiers and imgui.is_item_hovered():
                tooltip("\n".join(bonus_description(stat, modifier) for stat, modifier in modifiers.items()))
            if edited:
                if enabled:
                    selection.enabled.add(name)
                else:
                    selection.enabled.discard(name)
                self.dirty = True
        if imgui.tree_node("Environment modifiers"):
            unit = selection.unit
            for name, active, override, common, modifier in (
                ("Night", self.night, unit.night_override, "NightStatModifier", unit.night_modifier),
                (
                    "Bad weather",
                    self.bad_weather,
                    unit.weather_override,
                    "BadWeatherStatModifier",
                    unit.weather_modifier,
                ),
            ):
                source = "unit override" if override else "global modifier"
                wrapped(f"{name} ({'active' if active else 'inactive'}) - {source}")
                if imgui.is_item_hovered():
                    tooltip(override or common)
                if modifier:
                    describe_bonuses(modifier)
                else:
                    muted("No stat changes.")
            imgui.tree_pop()
        if imgui.tree_node("Applied stat bonuses"):
            bonuses = selection.bonuses(self.catalog, self.night, self.bad_weather)
            if bonuses:
                describe_bonuses(bonuses)
            else:
                wrapped("No active stat bonuses.")
            imgui.tree_pop()

    def unit_panel(self, index):
        role = SIDES[index]
        title(role, ROLE_COLORS[index])
        selection = self.selections[index]
        unit = selection.unit
        if unit is not None:
            size = hello_imgui.em_size(4)
            center(size)
            self.draw_icon(unit.path, size)
            title(unit.name, size=1.1)
            if imgui.is_item_hovered():
                tooltip(unit.path)
        if imgui.button(f"Change {role.lower()}" if unit else f"Choose {role.lower()}", (-1, 0)):
            self.begin_picker(index)
        if unit is None:
            return
        imgui.spacing()
        muted("Weapon / shell")
        weapon = None
        if unit.weapons:
            imgui.set_next_item_width(-1)
            edited, selection.weapon_index = imgui.combo(
                "##weapon", selection.weapon_index, [weapon.name for weapon in unit.weapons]
            )
            self.dirty |= edited
            weapon = unit.weapons[selection.weapon_index]
        else:
            wrapped("No weapons")
        imgui.spacing()
        if not imgui.begin_tab_bar("Loadout"):
            return
        if imgui.begin_tab_item("Unit")[0]:
            footprint = ("SmallAABBCoeff", "AABBCenterX", "AABBCenterY", "AABBHalfSizeX", "AABBHalfSizeY")
            resistance = (
                "AABBStrengthMin",
                "AABBStrengthMax",
                "CoverStrengthMin",
                "CoverStrengthMax",
                "AreaDmgResistanceMin",
                "AreaDmgResistanceMax",
            )
            identity = ("Infantry", "UnitType", "DBtype", "ReinfType")
            other = [key for key in unit.stats if key not in footprint + resistance + identity]
            self.dirty |= edit_stats(unit.stats, other, "Unit values")
            if imgui.collapsing_header("Effective unit stats") and fields("Effective unit values", 1.3, 1):
                bonuses = selection.bonuses(self.catalog, self.night, self.bad_weather)
                for label, value in unit_metrics(unit, bonuses, self.rules).items():
                    field(label)
                    wrapped(value)
                imgui.end_table()
            if imgui.collapsing_header("Armor by side"):
                self.dirty |= edit_armor(unit)
            if imgui.collapsing_header("Hit footprint", imgui.TreeNodeFlags_.default_open):
                self.dirty |= edit_stats(unit.stats, ("SmallAABBCoeff",), "Footprint scale")
                self.dirty |= paired_stats(
                    unit.stats,
                    "Footprint geometry",
                    ("Footprint", "x", "y"),
                    (("AABBCenter", "AABBCenterX", "AABBCenterY"), ("AABBHalfSize", "AABBHalfSizeX", "AABBHalfSizeY")),
                )
            if imgui.collapsing_header("Cover and resistance", imgui.TreeNodeFlags_.default_open):
                self.dirty |= paired_stats(
                    unit.stats,
                    "Strength bounds",
                    ("Resistance", "Min", "Max"),
                    (
                        ("AABBStrength", "AABBStrengthMin", "AABBStrengthMax"),
                        ("CoverStrength", "CoverStrengthMin", "CoverStrengthMax"),
                        ("AreaDmgResistance", "AreaDmgResistanceMin", "AreaDmgResistanceMax"),
                    ),
                )
            if imgui.collapsing_header("Unit record"):
                muted(unit.path)
                edit_stats(unit.stats, identity, "Unit record fields")
            imgui.end_tab_item()
        if weapon is not None and imgui.begin_tab_item("Weapon")[0]:
            self.dirty |= edit_stats(weapon.stats, ("piercingType",), "Shell type", weapon=True)
            fire = (
                "RangeMin",
                "RangeMax",
                "AimingTime",
                "Dispersion",
                "AmmoPerBurst",
                "FireRate",
                "RelaxTime",
                "Speed",
                "Ceiling",
                "trajectory",
                "AimsForTop",
            )
            crack = [key for key in weapon.stats if "Crack" in key]
            damage = [key for key in weapon.stats if key != "piercingType" and key not in fire and key not in crack]
            for label, keys in (("Fire control", fire), ("Damage and piercing", damage), ("Cracking", crack)):
                if imgui.collapsing_header(label, imgui.TreeNodeFlags_.default_open):
                    self.dirty |= edit_stats(weapon.stats, keys, label + " fields", weapon=True)
            muted(weapon.path)
            imgui.end_tab_item()
        if imgui.begin_tab_item("Modifiers")[0]:
            self.modifiers(selection)
            imgui.end_tab_item()
        imgui.end_tab_bar()

    def calculate(self):
        self.results = {}
        self.result_message = ""
        self.dirty = False
        attacker, defender = self.selections
        if attacker.unit is None or defender.unit is None:
            self.result_message = "Choose both units to compare them."
        elif not attacker.unit.weapons:
            self.result_message = "The attacker has no weapon."
        else:
            bonuses = [s.bonuses(self.catalog, self.night, self.bad_weather) for s in self.selections]
            rules = dict(
                self.rules,
                AttackerEntrenched=attacker.entrenched,
                InfantryProne=defender.is_prone,
                IgnoreAABBCoeff="ABILITY_EXACT_SHOT" in attacker.enabled,
                TrackTargeting="ABILITY_TRACK_TARGETING" in attacker.enabled,
                BombReleaseHeight=self.release_height if self.release_height > 0 else None,
            )
            if "TrackDamageCoeff" in defender.unit.stats:
                rules["TrackDamageCoeff"] = defender.unit.stats["TrackDamageCoeff"]
            try:
                self.results = compare(
                    attacker.unit,
                    attacker.weapon_index,
                    defender.unit,
                    self.range,
                    self.angle,
                    (["Auto"] + ARMOR)[self.side],
                    *bonuses,
                    rules,
                )
            except (ValueError, ArithmeticError) as error:
                self.result_message = str(error)

    def splash_rules(self):
        modes = ["Legacy", "ResistanceBased"]
        mode = int(str(self.rules["AreaDamageSystem"]).lower() in ("resistancebased", "1"))
        summary = modes[mode]
        if mode == 0:
            summary += f"  ({self.rules['AreaDamageCoeff']:.0%}, armor {self.rules['ArmorForAreaDamage']})"
        if not imgui.collapsing_header(f"Splash rules   {summary}###splash-rules"):
            return
        if fields("Splash settings"):
            field("Area damage system")
            edited, mode = imgui.combo("##area_mode", mode, modes)
            if edited:
                self.rules["AreaDamageSystem"] = modes[mode]
                self.dirty = True
            if mode == 0:
                field("Damage (%)")
                edited, value = imgui.input_double(
                    "##splash_damage", self.rules["AreaDamageCoeff"] * 100, format="%.4g"
                )
                if edited:
                    self.rules["AreaDamageCoeff"] = value / 100
                    self.dirty = True
                field("Armor threshold")
                edited, value = imgui.input_int("##splash_armor", self.rules["ArmorForAreaDamage"])
                if edited:
                    self.rules["ArmorForAreaDamage"] = value
                    self.dirty = True
            imgui.end_table()
        if mode == 0:
            muted("Legacy splash checks regular armor for both piercing types.")
        if mode:
            wrapped("Falloff = a*x*x + b*x + c. x is distance as a fraction of the splash radius.")
            self.dirty |= edit_stats(self.rules["AreaDamageFalloff"])
        if imgui.small_button("Comparison defaults"):
            self.rules = deepcopy(self.catalog.rules)
            self.rules.update(LEGACY_SPLASH)
            self.dirty = True
        imgui.same_line()
        if imgui.small_button("Use loaded splash rules"):
            self.rules = deepcopy(self.catalog.rules)
            self.dirty = True

    def comparison_panel(self):
        title("Comparison")
        if imgui.button("Swap attacker and defender", (-1, 0)):
            self.selections.reverse()
            self.dirty = True
        attacker = self.selections[0]
        trajectory = ""
        if attacker.unit and attacker.unit.weapons:
            weapon = attacker.unit.weapons[attacker.weapon_index]
            trajectory = trajectory_name(weapon.stats.get("trajectory", ""))
            low, high = firing_range(attacker.unit, weapon.stats, self.rules, self.selections[1].unit)
        if fields("Shot settings", 0.9, 1.2):
            field("Range (m)")
            edited, self.range = imgui.input_double("##range", self.range, 0.5, 5.0, "%.2f")
            self.dirty |= edited
            if attacker.unit and attacker.unit.weapons:
                muted(f"Weapon range {low:g} to {high:g} m")
            field("Bearing (degrees)")
            edited, self.angle = imgui.slider_float("##bearing", self.angle, 0, 360, "%.1f")
            self.dirty |= edited
            field("Armor side")
            edited, self.side = imgui.combo("##side", self.side, ["Auto"] + ARMOR)
            self.dirty |= edited
            field("Environment")
            edited, self.night = imgui.checkbox("Night", self.night)
            self.dirty |= edited
            if imgui.get_content_region_avail().x > hello_imgui.em_size(10):
                imgui.same_line()
            edited, self.bad_weather = imgui.checkbox("Bad weather", self.bad_weather)
            self.dirty |= edited
            if trajectory == "BOMB":
                field("Release height (m)")
                edited, self.release_height = imgui.input_double("##height", self.release_height, 1, 10, "%.1f")
                self.dirty |= edited
                if self.release_height <= 0:
                    muted("Enter a positive height for a centered bomb run.")
            imgui.end_table()
        self.splash_rules()
        if self.dirty:
            self.calculate()
        if self.result_message:
            wrapped(self.result_message)
        if self.results and "One-shot per projectile (%)" not in self.results:
            wrapped("This trajectory has a separate flight or explosion model. Values below are conditional on impact.")
        if self.results and imgui.begin_table("Outcome summary", 2, imgui.TableFlags_.sizing_stretch_same):
            for name, label in zip(
                PRIMARY_RESULTS, ("One-shot chance", "Mean damage", "Est. shots to kill", "Est. firing time")
            ):
                if name in self.results:
                    imgui.table_next_column()
                    muted(label)
                    imgui.push_font(None, imgui.get_style().font_size_base * 1.35)
                    imgui.text_colored(ACCENT, result_value(name, self.results[name]))
                    imgui.pop_font()
            imgui.end_table()
        per_shot = [name for name in PER_SHOT if name in self.results]
        footprint_metrics = (
            "Dispersion radius (m)",
            "Visual footprint hit (%)",
            "Combat footprint hit (%)",
            "Reflected direct impact (%)",
        )
        details = [name for name in footprint_metrics if name in self.results]
        details.extend(name for name in self.results if name not in PRIMARY_RESULTS + PER_SHOT + footprint_metrics)
        resistance_active = str(self.rules["AreaDamageSystem"]).lower() in ("resistancebased", "1")
        for label, names in (("Projectile outcomes", per_shot), ("Impact and damage rolls", details)):
            if names and imgui.collapsing_header(label, imgui.TreeNodeFlags_.default_open):
                imgui.push_id(label)
                if names is details:
                    facing = next((side for side in ARMOR if f"{side} armor minimum" in self.results), None)
                    if facing:
                        muted(
                            armor_description(
                                self.selections[1].unit, facing, weapon.stats.get("piercingType", "Kinetic")
                            )
                        )
                result_rows(self.results, names, resistance_active)
                imgui.pop_id()
        if imgui.collapsing_header("Model assumptions"):
            wrapped("One stationary shooter and target on level terrain. The selected shell has unlimited ammunition.")
            wrapped(
                "Bearing starts at the front of the defender. 90 degrees is its left. Auto chooses the impact side."
            )
            wrapped(
                "Shot and time estimates use damage bands. Time excludes turning, flight, animation and cycle jitter."
            )
            if trajectory == "BOMB":
                wrapped("The release height is above the target. The nominal landing point is at its center.")
            if trajectory == "ROCKET":
                wrapped("The rocket burst passes the game's height check.")

    def draw(self):
        if self.show_folders or not self.catalog:
            self.folder_panel()
            return
        if imgui.small_button("Game folders"):
            self.show_folders = True
        imgui.same_line()
        muted("  +  ".join(filter(None, self.loaded_folders)))
        imgui.separator()
        if self.message:
            wrapped(self.message)
        self.pinned_bar()
        imgui.separator()
        if self.picker is not None:
            self.picker_panel()
            return
        panels = ("Attacker", "Comparison", "Defender")
        # At narrow widths each role gets the whole window and retains its own scroll position.
        if imgui.get_content_region_avail().x < hello_imgui.em_size(68):
            if imgui.begin_tab_bar("Narrow matchup"):
                for i, panel in enumerate(panels):
                    if imgui.begin_tab_item(panel)[0]:
                        imgui.begin_child(panel + " content", child_flags=imgui.ChildFlags_.always_use_window_padding)
                        if i == 1:
                            self.comparison_panel()
                        else:
                            self.unit_panel(i // 2)
                        imgui.end_child()
                        imgui.end_tab_item()
                imgui.end_tab_bar()
        elif imgui.begin_table("Matchup panels", 3, imgui.TableFlags_.resizable | imgui.TableFlags_.borders_inner_v):
            for name, weight in zip(panels, (1.0, 1.15, 1.0)):
                imgui.table_setup_column(name, imgui.TableColumnFlags_.width_stretch, weight)
            for i, panel in enumerate(panels):
                imgui.table_next_column()
                imgui.begin_child(panel, child_flags=imgui.ChildFlags_.always_use_window_padding)
                if i == 1:
                    self.comparison_panel()
                else:
                    self.unit_panel(i // 2)
                imgui.end_child()
            imgui.end_table()


def setup_style():
    imgui.style_colors_dark()
    style = imgui.get_style()
    style.window_padding = (12, 9)
    style.frame_padding = (7, 4)
    style.cell_padding = (5, 3)
    style.item_spacing = (8, 5)
    style.frame_rounding = 3
    style.set_color_(imgui.Col_.window_bg, (0.09, 0.12, 0.14, 1))
    style.set_color_(imgui.Col_.frame_bg, (0.15, 0.20, 0.23, 1))
    style.set_color_(imgui.Col_.button, (0.19, 0.29, 0.31, 1))
    style.set_color_(imgui.Col_.header, (0.16, 0.23, 0.26, 1))
    style.set_color_(imgui.Col_.tab, (0.13, 0.18, 0.21, 1))
    style.set_color_(imgui.Col_.tab_selected, (0.20, 0.31, 0.32, 1))
    style.set_color_(imgui.Col_.tab_selected_overline, ACCENT)
    for color in (
        imgui.Col_.frame_bg_hovered,
        imgui.Col_.button_hovered,
        imgui.Col_.header_hovered,
        imgui.Col_.tab_hovered,
    ):
        style.set_color_(color, (0.25, 0.39, 0.40, 1))
    for color in (imgui.Col_.slider_grab, imgui.Col_.check_mark):
        style.set_color_(color, ACCENT)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("game_folder", nargs="?", help="Game data folder containing loose XDBs or .pak files")
    parser.add_argument("mod_folder", nargs="?", help="Optional mod data folder")
    args = parser.parse_args()
    app = CompareApp()
    if args.game_folder:
        app.folders = [args.game_folder, args.mod_folder or ""]
        app.open_folders()
    params = hello_imgui.RunnerParams()
    params.app_window_params.window_title = "Blitzkrieg 2 Unit Stats Compare"
    params.app_window_params.window_geometry.size = (1360, 820)
    params.ini_folder_type = hello_imgui.IniFolderType.app_user_config_folder
    params.ini_filename = "BK2_Stats_Compare/window.ini"
    params.callbacks.show_gui = app.draw
    params.callbacks.setup_imgui_style = setup_style
    # Drop GPU handles while the rendering backend is still alive.
    params.callbacks.before_exit = app.icon.cache_clear
    try:
        hello_imgui.run(params)
    finally:
        if app.catalog:
            app.catalog.close()


if __name__ == "__main__":
    main()
