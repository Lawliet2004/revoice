"""Personal dictionary, optional cleanup and the GTK/WebKit editor bridge."""

import os
import tempfile
import time
import unittest
from pathlib import Path
from unittest.mock import Mock, patch

from revoice_app import speech
from revoice_app.config import Store


class TranscriptToolsTests(unittest.TestCase):
    def test_dictionary_prefers_long_phrases_without_chaining_or_matching_substrings(self):
        terms = {"re": "RE", "re voice": "Revoice", "revoice": "other", "C++": "C plus plus"}
        result = speech.apply_dictionary("Re Voice, are we using C++? Re: Revoice.", terms)
        self.assertEqual(result, "Revoice, are we using C plus plus? RE: other.")

    def test_unicode_and_literal_replacements(self):
        self.assertEqual(speech.apply_dictionary("Éva and a.b", {"éva": "Eva", "a.b": r"\1"}), r"Eva and \1")
        self.assertEqual(speech.apply_dictionary("Keep  it.", {}), "Keep  it.")

    def test_rules_loaded_from_disk_ignore_malformed_entries(self):
        with tempfile.TemporaryDirectory() as tmp:
            paths = Path(tmp) / "prefs", Path(tmp) / "history"
            Store(*paths).set("dictionary", {" re voice ": "Revoice", "x": 3, "": "bad", "empty": " "})
            self.assertEqual(Store(*paths).settings["dictionary"], {"re voice": "Revoice"})

    def test_all_provider_results_receive_the_same_corrections(self):
        for provider, function in (("codex", "codex_dictate"), ("claude", "claude_dictate"),
                                   ("openai", "api_segments")):
            with self.subTest(provider=provider), patch.object(speech, function, return_value="re voice") as service:
                emit = Mock()
                recording = speech.Recording({"provider": provider, "language": "", "dictionary": {"re voice": "Revoice"}},
                                             "test", emit)
                recording.transcribe()
                emit.assert_called_once_with("result", "Revoice", 0)
                self.assertNotIn("Revoice", str(service.call_args))

    def test_cleanup_keeps_paragraphs_and_words_containing_fillers(self):
        self.assertEqual(speech.clean_transcript("Um, we  need uh, time .\n\n Keep the album!"),
                         "we need time.\n\nKeep the album!")
        self.assertEqual(speech.clean_transcript("um"), "um")


@unittest.skipUnless(os.environ.get("DISPLAY") or os.environ.get("WAYLAND_DISPLAY"), "Requires a display")
class EditorTests(unittest.TestCase):
    def setUp(self):
        import gi
        gi.require_version("Gtk", "3.0")
        gi.require_version("Gdk", "3.0")
        from gi.repository import Gio, GLib, Gtk
        from revoice_app.ui import Window

        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.context = GLib.MainContext.default()
        class EditorApp(Gtk.Application):
            # Test windows need GTK startup, but no desktop bus integration.
            def do_dbus_register(self, connection, path):
                return True

            def do_dbus_unregister(self, connection, path):
                pass

        app = self.app = EditorApp(application_id="org.revoice." + self._testMethodName, flags=Gio.ApplicationFlags.NON_UNIQUE)
        app.register()
        root = Path(folder.name)
        app.store = Store(root / "settings", root / "history")
        app.ready = app.shortcut_can_hold = True
        app.state = "idle"
        app.shortcut_label = "Ctrl+Super"
        app.shortcut_error = app.last_text = app.live_text = app.key = ""
        app.copy = Mock(return_value=True)
        app.toggle = Mock()
        with patch("revoice_app.ui.sources", return_value=[("test", "Test microphone")]), \
                patch("revoice_app.ui.candidate_logins", return_value=[]):
            self.win = Window(app)
        self.addCleanup(self.win.destroy)
        self.wait(lambda: self.win.home.loaded)

    def wait(self, condition):
        deadline = time.monotonic() + 5
        while not condition():
            self.context.iteration(False)
            if time.monotonic() > deadline:
                self.fail("No response from the editor")
            time.sleep(.002)

    def js(self, script):
        result = []
        def done(view, task):
            result.append(view.evaluate_javascript_finish(task).to_string())
        self.win.home.evaluate_javascript(script, -1, None, None, None, done)
        self.wait(lambda: result)
        return result[0]

    @patch("revoice_app.ui.agy.signed_in", return_value=False)
    @patch("revoice_app.ui.agy.quota_note", return_value="")
    def test_antigravity_login_selects_provider(self, quota, status):
        from gi.repository import Gtk

        def widgets(node):
            yield node
            if isinstance(node, Gtk.Container):
                for child in node.get_children():
                    yield from widgets(child)

        self.assertEqual(self.win.provider_panels.get_visible_child_name(), "codex")
        self.win.provider_combo.set_active_id("agy", notify=True)
        self.assertEqual(self.win.provider_panels.get_visible_child_name(), "agy")
        connect = next(widget.get_parent().get_parent() for widget in widgets(self.win)
                       if isinstance(widget, Gtk.Label) and widget.get_text() == "Connect Antigravity")
        with patch("revoice_app.ui.agy.login", return_value={"provider": "agy", "agy_connected": True}):
            connect.clicked()
            self.wait(lambda: self.app.store.settings["agy_connected"])
        self.assertEqual(self.win.provider_combo.get_active_id(), "agy")
        self.assertEqual(self.js("$('#modes').hidden"), "false")

    def test_web_provider(self):
        self.win.show()
        self.win.open_settings("speech")
        menu = self.win.provider_combo
        self.wait(lambda: menu.get_mapped())
        menu.clicked()
        self.wait(lambda: all(item.get_mapped() and item.get_allocated_width() >= 190
                              for item, _, _ in menu._items.values()))
        menu._items["gemini_web"][0].clicked()
        self.assertEqual(self.app.store.settings["provider"], "gemini_web")
        self.assertEqual(self.win.provider_panels.get_visible_child_name(), "gemini_web")
        self.assertEqual(self.js("$('#modes').hidden"), "false")
        self.assertEqual(self.js("$('#polish-label').textContent"), "Gemini Web only")

    def test_gemini_style_controls(self):
        self.win.provider_combo.set_active_id("gemini", notify=True)
        self.assertEqual(self.js("$('#modes').hidden"), "false")
        self.js("$('#modes button').click()")
        self.wait(lambda: self.app.store.settings["gemini_mode"] == "verbatim")
        self.app.state = "recording"
        self.win.refresh_home()
        self.assertEqual(self.js("$('#modes button').disabled"), "true")
        self.app.state = "idle"
        self.win.provider_combo.set_active_id("codex", notify=True)
        self.assertEqual(self.js("$('#modes').hidden"), "true")

    def test_polish_provider_and_effort_are_selectable(self):
        from gi.repository import Gtk
        def descendants(node):
            yield node
            if isinstance(node, Gtk.Container):
                for child in node.get_children():
                    yield from descendants(child)

        with patch("revoice_app.polish.credential", return_value=""):
            self.win.open_settings("polish")
            page = self.win.settings_pages.get_visible_child()
            options = {x.get_label(): x for x in descendants(page) if isinstance(x, Gtk.RadioButton)}
            for name in ("Low", "Medium", "High", "Minimal", "Auto", "None"):
                options[name].clicked()
                self.assertTrue(options[name].get_active())
            options["Custom"].clicked()
            base = next(x for x in descendants(page) if isinstance(x, Gtk.Entry)
                        and x.get_placeholder_text() == "https://example.com/v1")
            self.assertTrue(base.get_parent().get_parent().get_visible())
            base.set_text("https://example.com/v1")
            options["None"].clicked()
            save = next(x for x in descendants(page) if isinstance(x, Gtk.Button)
                        and any(isinstance(y, Gtk.Label) and y.get_text() == "Save changes" for y in descendants(x)))
            save.clicked()
            self.wait(lambda: self.app.store.settings["polish_provider"] == "custom")
            self.assertEqual(self.app.store.settings["polish_effort"], "none")
            self.assertEqual(self.app.store.settings["polish_url"], "https://example.com/v1")

    def test_recording_cancel_and_editor_actions(self):
        self.js("transcript.value='A test, um, draft.'; transcript.dispatchEvent(new Event('input')); $('#record').click()")
        self.wait(lambda: self.app.toggle.called)
        self.app.toggle.assert_called_once_with(dashboard=True)
        self.app.state = "recording"
        self.app.live_text = "New speech"
        self.win.refresh_home()
        self.assertEqual(self.js("transcript.value"), "New speech")
        self.assertEqual(self.js("$('#stop').getBoundingClientRect().width > 0"), "true")
        self.app.state = "idle"
        self.win.refresh_home()
        self.assertEqual(self.js("transcript.value"), "A test, um, draft.")
        self.js("$('#clean').click()")
        self.wait(lambda: self.js("transcript.value") == "A test, draft.")
        self.js("$('#copy').click()")
        self.wait(lambda: self.app.copy.called)
        self.app.copy.assert_called_once_with("A test, draft.")
        self.assertEqual(self.js("$('#undo').click(); transcript.value"), "A test, um, draft.")
        self.js("$('#clear').click()")
        self.wait(lambda: self.win.draft_cleared)
        self.win.refresh_home()
        self.assertEqual(self.js("$('#undo').click(); transcript.value"), "A test, um, draft.")
        self.win.edit_transcript("From library")
        self.assertEqual(self.js("transcript.value"), "From library")

    def test_input_selection_and_dictionary_edits(self):
        for field, value in (("device", "test"), ("language", "fr")):
            self.js(f"$('#{field}').click(); $('#{field}-menu [data-value={value}]').click()")
            self.wait(lambda: self.app.store.settings[field] == value)
        self.assertEqual(self.js("$('#input-name').textContent"), "Test microphone")
        self.win.navigate("dictionary")
        self.win.heard.set_text("Re voice")
        self.win.corrected.set_text("Revoice")
        self.win.add_term.clicked()
        self.win.heard.set_text("re voice")
        self.win.corrected.set_text("ReVoice")
        self.win.add_term.clicked()
        self.assertEqual(self.app.store.settings["dictionary"], {"re voice": "ReVoice"})
        self.win.save_term(remove="re voice")
        self.assertEqual(self.app.store.settings["dictionary"], {})

    def test_home_polish_toggle_switches_between_codex_only_and_polish(self):
        self.assertEqual(self.js("$('#polish-label').textContent"), "Codex only")
        with patch("revoice_app.polish.credential", return_value="saved-key"):
            self.js("$('#polish').click()")
            self.wait(lambda: self.app.store.settings["polish_enabled"] is True)
            self.assertEqual(self.js("$('#polish-label').textContent"), "AI polish")
            self.js("$('#polish').click()")
            self.wait(lambda: self.app.store.settings["polish_enabled"] is False)
            self.assertEqual(self.js("$('#polish-label').textContent"), "Codex only")
