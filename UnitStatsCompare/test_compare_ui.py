from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch

from imgui_bundle import imgui

from game_data_loader import Catalog, Unit, Weapon
from stats_compare import CompareApp, Selection, edit_armor, edit_stats, tooltip


class CompareUITests(unittest.TestCase):
    def setUp(self):
        self.context = imgui.create_context()
        self.addCleanup(imgui.destroy_context, self.context)
        io = imgui.get_io()
        io.set_ini_filename(None)
        io.delta_time = 1 / 60
        # Layout needs font metrics, but no GPU or desktop window.
        io.backend_flags |= imgui.BackendFlags_.renderer_has_textures

    def render_panel(self, draw):
        imgui.get_io().display_size = (700, 800)
        imgui.new_frame()
        imgui.set_next_window_size((650, 760))
        imgui.begin("Panel")
        try:
            return draw()
        finally:
            imgui.end()
            imgui.render()

    def test_editing_chemical_armor_copies_only_the_selected_prefix(self):
        unit = Unit("Tank", "tank", {"Infantry": False}, [[i, i + 1] for i in range(6)], [], {})
        with patch.object(imgui, "slider_int", return_value=(True, 2)):
            self.assertTrue(self.render_panel(lambda: edit_armor(unit)))
        self.assertEqual(unit.anti_chemical_armors, [[0, 1], [1, 2]])
        original = imgui.input_float2

        def edit_front(label, bounds, **kwargs):
            return (True, [72, 81]) if label == "##AntiChemicalArmors_Front" else original(label, bounds, **kwargs)

        with patch.object(imgui, "input_float2", side_effect=edit_front):
            self.assertTrue(self.render_panel(lambda: edit_armor(unit)))
        self.assertEqual(unit.anti_chemical_armors, [[72, 81], [1, 2]])
        self.assertEqual(unit.armors[0], [0, 1])
        with patch.object(imgui, "slider_int", return_value=(True, 0)):
            self.assertTrue(self.render_panel(lambda: edit_armor(unit)))
        self.assertEqual(unit.anti_chemical_armors, [])

    def test_shell_editor_and_environment_controls_update_the_matchup(self):
        tmp = TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        Path(tmp.name, "Target.xdb").write_text("<MechUnitRPGStats/>", encoding="utf-8")
        catalog = Catalog(tmp.name)
        self.addCleanup(catalog.close)
        app = CompareApp()
        app.catalog = catalog
        app.rules = catalog.rules.copy()
        shell = {"piercingType": "Kinetic", "Piercing": 50, "PiercingRandom": 0, "RangeMax": 20}
        attacker = Unit("Shooter", "a", {"Infantry": False}, [], [Weapon("Shot", "w", shell)], {})
        defender = Unit("Target", "d", {"Infantry": False}, [[0, 0] for _ in range(6)], [], {})
        defender.anti_chemical_armors = [[60, 60]]
        attacker.night_modifier = {"WeaponPiercing": (0, 2, 0)}
        defender.weather_modifier = {"Cover": (0, 0.25, 0)}
        app.selections = [Selection(attacker), Selection(defender)]
        app.range = 10
        self.render_panel(app.comparison_panel)
        self.assertEqual(app.results["Front armor minimum"], 0)
        with patch.object(imgui, "combo", return_value=(True, 1)):
            app.dirty = self.render_panel(lambda: edit_stats(shell, ["piercingType"], weapon=True))
        self.assertEqual(shell["piercingType"], "Chemical")
        self.render_panel(app.comparison_panel)
        self.assertEqual(app.results["Front armor minimum"], 60)
        self.assertEqual(app.results["Penetration given combat-box hit (%)"], 0)
        self.assertEqual(app.results["Pass cover given hit (%)"], 100)
        with patch.object(imgui, "checkbox", return_value=(True, True)):
            self.render_panel(app.comparison_panel)
        self.assertTrue(app.night and app.bad_weather)
        self.assertEqual(app.results["Penetration given combat-box hit (%)"], 100)
        self.assertEqual(app.results["Pass cover given hit (%)"], 25)

    def render_tooltip(self, text, width):
        imgui.get_io().display_size = (width, 600)
        # The tooltip auto-sizes from the content measured on the preceding frame.
        for _ in range(2):
            imgui.new_frame()
            imgui.begin("Matchup")
            line_height = imgui.get_text_line_height()
            tooltip(text)
            imgui.end()
            imgui.render()
        window = next(w for w in self.context.windows if w.flags & imgui.WindowFlags_.tooltip)
        return window, line_height

    def test_multiline_description_keeps_one_line_per_modifier(self):
        text = "Cover   add 0, multiply 0.75\nWeaponDispersion   add 0, multiply 0.5"
        window, line_height = self.render_tooltip(text, 760)
        self.assertAlmostEqual(window.content_size.y, 2 * line_height)

    def test_long_path_wraps_inside_a_narrow_viewport(self):
        path = "/Mods/100% Test/" + "MixedCase/" * 20 + "UnitStats.xdb"
        window, line_height = self.render_tooltip(path, 320)
        self.assertGreater(window.content_size.x, 160)
        self.assertLessEqual(window.size.x, 320)
        self.assertGreater(window.content_size.y, line_height)

    def test_pins_are_visible_above_the_matchup_and_the_picker(self):
        tmp = TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        root = Path(tmp.name)
        path = "Fixture/MechUnitRPGStats.xdb"
        (root / path).parent.mkdir()
        (root / path).write_text("<MechUnitRPGStats><KeyName>Fixture</KeyName></MechUnitRPGStats>", encoding="utf-8")
        with patch("recent_items.history_path", return_value=root / "history.json"):
            app = CompareApp()
            app.folders = [tmp.name, ""]
            app.open_folders()
        self.addCleanup(app.catalog.close)
        self.assertTrue(app.load_selection(0, path))

        draw_text = imgui.text_unformatted
        positions = {}

        def record_text(text):
            draw_text(text)
            positions.setdefault(text, imgui.get_item_rect_min().y)

        for width, picker in ((1360, None), (760, None), (760, 1)):
            with self.subTest(width=width, picker=picker):
                if picker is not None:
                    app.begin_picker(picker)
                positions.clear()
                imgui.get_io().display_size = (width, 620)
                imgui.new_frame()
                imgui.set_next_window_size((width, 620))
                imgui.begin("Matchup")
                with patch.object(imgui, "text_unformatted", side_effect=record_text):
                    app.draw()
                imgui.end()
                imgui.render()
                self.assertLess(positions["Pinned units (1)"], positions["Fixture"])
                self.assertLess(
                    positions["Fixture"], positions["Choose defender" if picker is not None else "Attacker"]
                )
