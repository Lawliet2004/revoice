"""Appearance choices and the sign-in cards."""

import os
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from revoice_app import appearance, config


class AppearanceTests(unittest.TestCase):
    def test_unknown_appearance_falls_back_and_known_choices_stick(self):
        with tempfile.TemporaryDirectory() as folder:
            settings = Path(folder) / "settings.json"
            history = Path(folder) / "history.json"
            settings.write_text(
                '{"tone": "neon", "accent": "sea", "text_size": "large", "corners": "round",'
                ' "waveform": "spark", "pill_size": "huge", "pill_surface": "glass",'
                ' "density": "tight", "reading_face": "script", "live_pill": "yes"}'
            )
            with patch.multiple(config, SETTINGS=settings, HISTORY=history):
                store = config.Store()
        self.assertEqual(store.settings["tone"], "snow")
        self.assertEqual(store.settings["accent"], "sea")
        self.assertEqual(store.settings["text_size"], "large")
        self.assertEqual(store.settings["corners"], "round")
        self.assertEqual(store.settings["waveform"], "bars")
        self.assertEqual(store.settings["pill_size"], "compact")
        self.assertEqual(store.settings["pill_surface"], "charcoal")
        self.assertEqual(store.settings["density"], "regular")
        self.assertEqual(store.settings["reading_face"], "sans")
        self.assertIs(store.settings["live_pill"], False)
        with tempfile.TemporaryDirectory() as folder:
            settings = Path(folder) / "settings.json"
            history = Path(folder) / "history.json"
            settings.write_text(
                '{"waveform": "ribbon", "pill_size": "large", "pill_surface": "paper",'
                ' "density": "roomy", "reading_face": "mono", "live_pill": true}'
            )
            with patch.multiple(config, SETTINGS=settings, HISTORY=history):
                known = config.Store()
        self.assertEqual(known.settings["tone"], "snow")
        self.assertEqual(known.settings["waveform"], "ribbon")
        self.assertEqual(known.settings["pill_size"], "large")
        self.assertEqual(known.settings["pill_surface"], "paper")
        self.assertEqual(known.settings["density"], "roomy")
        self.assertEqual(known.settings["reading_face"], "mono")
        self.assertIs(known.settings["live_pill"], True)

    def test_cool_sea_desk_reaches_the_shell_and_the_home_page(self):
        settings = {"tone": "cool", "accent": "sea", "text_size": "large", "corners": "sharp"}
        css = appearance.stylesheet(settings)
        self.assertIn("@define-color base #e7eef2;", css)
        self.assertIn("@define-color accent #1f5275;", css)
        self.assertIn("font-size: 16px", css)
        self.assertIn("#canvas { border-radius: 10px; }", css)
        home = appearance.web_appearance(settings)
        self.assertEqual(home["vars"]["--color-accent"], "#1f5275")
        self.assertEqual(home["vars"]["--color-record"], "#1a4664")
        self.assertEqual(home["fontSize"], "16px")
        self.assertEqual(appearance.web_appearance({})["vars"]["--color-accent"], "#1d1d1f")

    def test_roomy_mono_sets_density_and_a_monospace_face(self):
        home = appearance.web_appearance({"density": "roomy", "reading_face": "mono"})
        self.assertEqual(home["vars"]["--density"], "1.14")
        self.assertIn("ui-monospace, monospace", home["vars"]["--font-serif"])

    def test_sans_large_preview_overrides_the_sample_line(self):
        css = appearance.stylesheet({"reading_face": "sans", "text_size": "large"})
        self.assertIn("font-size: 16px", css)
        self.assertIn("#appearance-preview { font-family: sans-serif; font-size: 32px; }", css)

    def test_sign_in_cards_name_codex_and_claude(self):
        missing = appearance.account_view("claude", False, False, "", None)
        self.assertEqual(missing["sign"], "Sign in with Claude")
        self.assertEqual(missing["status"], "Sign in to Claude")
        self.assertTrue(missing["show_use"])
        self.assertFalse(missing["show_disconnect"])
        connected = appearance.account_view("codex", True, True, "/home/me/.codex/auth.json", "/home/me/.codex/auth.json")
        self.assertEqual(connected["status"], "Connected via Codex")
        self.assertEqual(connected["sign"], "Sign in with Codex")
        self.assertFalse(connected["show_use"])
        self.assertTrue(connected["show_disconnect"])
        self.assertFalse(connected["show_existing"])
        found = appearance.account_view("codex", False, False, "", "/home/me/.codex/auth.json")
        self.assertTrue(found["show_existing"])
        self.assertIn("already on this computer", found["detail"])

    def test_new_appearance_customization_options_and_presets(self):
        with tempfile.TemporaryDirectory() as folder:
            settings = Path(folder) / "settings.json"
            history = Path(folder) / "history.json"
            settings.write_text(
                '{"tone": "espresso", "accent": "teal", "pill_surface": "frosted",'
                ' "pill_position": "top", "border_style": "crisp"}'
            )
            with patch.multiple(config, SETTINGS=settings, HISTORY=history):
                store = config.Store()
        self.assertEqual(store.settings["tone"], "espresso")
        self.assertEqual(store.settings["accent"], "teal")
        self.assertEqual(store.settings["pill_surface"], "frosted")
        self.assertEqual(store.settings["pill_position"], "top")
        self.assertEqual(store.settings["border_style"], "crisp")
        css = appearance.stylesheet(store.settings)
        self.assertIn("@define-color base #140f0c;", css)
        self.assertIn("@define-color accent #2dd4bf;", css)
        self.assertIn("@define-color line #9d8a78;", css)
        self.assertEqual(len(appearance.LIGHT_TONES), 4)
        self.assertEqual(len(appearance.DARK_TONES_ORDERED), 4)
        self.assertGreaterEqual(len(appearance.APPEARANCE_PRESETS), 5)


@unittest.skipUnless(os.environ.get("DISPLAY") or os.environ.get("WAYLAND_DISPLAY"), "no display")
class SettingsWindowTests(unittest.TestCase):
    def test_speech_page_shows_both_sign_in_buttons(self):
        import gi

        gi.require_version("Gtk", "3.0")
        from gi.repository import Gio, Gtk

        from revoice_app import __main__ as revoice

        Gtk.init([])
        with tempfile.TemporaryDirectory() as folder:
            with patch.multiple(config, SETTINGS=Path(folder) / "settings.json", HISTORY=Path(folder) / "history.json"):
                class TestApp(revoice.App):
                    def do_dbus_register(self, connection, path):
                        return True

                    def do_dbus_unregister(self, connection, path):
                        pass

                app = TestApp()
                app.set_application_id("org.revoice.tests.Appearance")
                app.set_flags(Gio.ApplicationFlags.NON_UNIQUE)
                app.register()
                window = revoice.Window(app)
            window.open_settings("speech")
            labels = []

            def collect(widget):
                if isinstance(widget, Gtk.Label):
                    labels.append(widget.get_text())
                if isinstance(widget, Gtk.Container):
                    for child in widget.get_children():
                        collect(child)

            collect(window)
            self.assertIn("Sign in with Codex", labels)
            self.assertIn("Sign in with Claude", labels)
            self.assertIn("Appearance", labels)
            self.assertEqual(window.settings_pages.get_visible_child_name(), "speech")
            self.assertNotIn("claude", window.settings_nav)
            codex = window.accounts["codex"]
            claude = window.accounts["claude"]
            self.assertTrue(codex.sign.get_visible())
            self.assertTrue(claude.sign.get_visible())
            self.assertTrue(codex.badge.get_visible())
            window.choose_appearance("accent", "sea")
            self.assertEqual(app.store.settings["accent"], "sea")
            self.assertIn("@define-color accent #1f5275;", appearance.stylesheet(app.store.settings))
            # Edge cases: reset restores live_pill, clear library disabled when empty, dropdown silent sync
            window.live_pill_switch.set_active(True)
            self.assertTrue(app.store.settings["live_pill"])
            window.reset_appearance()
            self.assertFalse(app.store.settings["live_pill"])
            self.assertFalse(window.live_pill_switch.get_active())
            self.assertFalse(window.clear_library_btn.get_sensitive())
            self.assertFalse(window.settings_clear_btn.get_sensitive())
            window.home_action("clear", None)
            self.assertTrue(window.draft_cleared)
            self.assertEqual(window.visible_transcript(), "")
            window.destroy()
