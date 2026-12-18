import io
import json
import tempfile
import unittest
import urllib.error
from datetime import datetime, timedelta
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import Mock, patch

from revoice_app import __main__ as revoice
from revoice_app import config, desktop


class DesktopRecoveryTests(unittest.TestCase):
    def test_bad_history_entries_and_settings_keep_valid_saved_data(self):
        with tempfile.TemporaryDirectory() as folder:
            settings = Path(folder) / "settings.json"
            history = Path(folder) / "history.json"
            settings.write_text(json.dumps({"language": 123, "hold": False, "provider": "unknown", "auto_paste": 1}))
            history.write_text(json.dumps([
                None, {"text": 123}, {"text": "\ud800"}, {"text": "Preserved", "duration": "invalid"},
                {"text": "Also preserved", "duration": 1.75},
            ]))
            with patch.multiple(config, SETTINGS=settings, HISTORY=history):
                store = config.Store()
            saved = json.loads(history.read_text())
        self.assertEqual(store.settings["language"], "")
        self.assertEqual(store.settings["provider"], "codex")
        self.assertIs(store.settings["hold"], False)
        self.assertIs(store.settings["auto_paste"], True)
        self.assertEqual([row["text"] for row in store.history], ["Preserved", "Also preserved"])
        self.assertEqual([row["duration"] for row in store.history], [0, 1.75])
        self.assertTrue(all(row.get("at") for row in store.history))
        self.assertEqual([row["text"] for row in saved], ["Preserved", "Also preserved"])
        self.assertTrue(all(set(row) <= {"text", "duration", "at"} for row in saved))

    def test_fresh_library_file_drops_audio_and_junk_without_waiting_for_expiry(self):
        fresh = (datetime.now() - timedelta(days=1)).replace(microsecond=0).isoformat(timespec="seconds")
        with tempfile.TemporaryDirectory() as folder:
            history = Path(folder) / "history.json"
            settings = Path(folder) / "settings.json"
            history.write_text(json.dumps([
                {"text": "keep me", "duration": 1, "at": fresh, "audio": "must-not-persist"},
                None,
                {"text": 5},
            ]))
            with patch.multiple(config, SETTINGS=settings, HISTORY=history):
                store = config.Store()
            saved = json.loads(history.read_text())
        self.assertEqual(store.history, [{"text": "keep me", "duration": 1, "at": fresh}])
        self.assertEqual(saved, store.history)

    def test_text_library_keeps_three_days_and_drops_the_recording(self):
        now = datetime(2026, 11, 23, 12, 0, 0)
        old = (now - timedelta(days=3, minutes=1)).isoformat(timespec="seconds")
        fresh = (now - timedelta(days=2)).isoformat(timespec="seconds")
        with tempfile.TemporaryDirectory() as folder:
            history = Path(folder) / "history.json"
            settings = Path(folder) / "settings.json"
            history.write_text(json.dumps([
                {"text": "old words", "duration": 2, "at": old, "audio": "must-not-persist"},
                {"text": "fresh words", "duration": 1, "at": fresh},
            ]))
            class FixedClock(datetime):
                @classmethod
                def now(cls, tz=None):
                    return now

            with patch.multiple(config, SETTINGS=settings, HISTORY=history, datetime=FixedClock):
                store = config.Store()
                store.add("newer words", 0.5)
                saved = json.loads(history.read_text())
        self.assertEqual([row["text"] for row in saved], ["newer words", "fresh words"])
        self.assertTrue(all(set(row) <= {"text", "duration", "at"} for row in saved))
        self.assertEqual(config.connection_label("claude", True), "Connected via Claude")
        self.assertEqual(config.connection_label("codex", False), "Sign in to Codex")
        self.assertEqual(config.kept_until(fresh, now), "Removed tomorrow")

    def test_claude_login_refreshes_without_leaking_the_new_token_into_errors(self):
        with tempfile.TemporaryDirectory() as folder:
            path = Path(folder) / ".credentials.json"
            path.write_text(json.dumps({
                "claudeAiOauth": {"accessToken": "old-access", "refreshToken": "old-refresh", "expiresAt": 1},
                "other": {"kept": True},
            }))

            def opener(request, timeout=20):
                body = json.loads(request.data.decode())
                self.assertEqual(body["refresh_token"], "old-refresh")
                self.assertEqual(body["client_id"], config.CLAUDE_CLIENT_ID)
                payload = json.dumps({
                    "access_token": "new-access", "refresh_token": "new-refresh", "expires_in": 3600,
                }).encode()
                return io.BytesIO(payload)

            self.assertEqual(config.claude_token(str(path), opener=opener), "new-access")
            saved = json.loads(path.read_text())
            self.assertEqual(saved["other"], {"kept": True})
            self.assertEqual(saved["claudeAiOauth"]["accessToken"], "new-access")
            self.assertEqual(saved["claudeAiOauth"]["refreshToken"], "new-refresh")
            self.assertGreater(saved["claudeAiOauth"]["expiresAt"], 1_000_000_000_000)

            def reject(request, timeout=20):
                raise urllib.error.HTTPError(config.CLAUDE_TOKEN_URL, 401, "no", {}, io.BytesIO(b"secret-body"))

            path.write_text(json.dumps({
                "claudeAiOauth": {"accessToken": "old-access", "refreshToken": "old-refresh", "expiresAt": 1},
            }))
            with self.assertRaises(ValueError) as failure:
                config.claude_token(str(path), opener=reject)
            self.assertNotIn("secret-body", str(failure.exception))
            self.assertNotIn("new-access", str(failure.exception))

    def test_fresh_claude_token_is_reused_and_env_token_is_a_fallback(self):
        with tempfile.TemporaryDirectory() as folder:
            path = Path(folder) / ".credentials.json"
            expires = int(datetime.now().timestamp() * 1000) + 3_600_000
            path.write_text(json.dumps({
                "claudeAiOauth": {"accessToken": "still-good", "refreshToken": "refresh", "expiresAt": expires},
            }))

            def opener(*_args, **_kwargs):
                raise AssertionError("A current Claude sign-in should not be refreshed")

            self.assertEqual(config.claude_token(str(path), opener=opener), "still-good")
            self.assertTrue(config.claude_available(str(path)))
            with patch.object(config, "candidate_claude_logins", return_value=[Path(folder) / "missing.json"]):
                with patch.dict("os.environ", {"CLAUDE_CODE_OAUTH_TOKEN": "env-token"}, clear=False):
                    self.assertEqual(config.claude_token(""), "env-token")
                with patch.dict("os.environ", {"CLAUDE_CODE_OAUTH_TOKEN": ""}, clear=False):
                    with self.assertRaisesRegex(ValueError, "Connect your Claude"):
                        config.claude_token("")

    def test_browser_forms_keep_the_transcript_on_the_clipboard_longer(self):
        self.assertGreater(desktop.clipboard_grace("google-chrome"), desktop.clipboard_grace("org.kde.kate"))
        self.assertEqual(desktop.clipboard_grace("firefox"), desktop.BROWSER_PASTE_GRACE)
        self.assertEqual(desktop.clipboard_grace("konsole"), desktop.PASTE_CLIPBOARD_GRACE)

    def test_partial_transcript_updates_the_open_field(self):
        window = Mock()
        app = SimpleNamespace(
            generation=1, recording=Mock(), state="recording", live_text="", draft_timer=0, window=window,
        )
        revoice.App.handle(app, 1, "partial", ("Hello from voice",))
        self.assertEqual(app.live_text, "Hello from voice")
        window.refresh_home.assert_called_once()
        revoice.App.clear_draft_timer(app)
        app.state = "idle"
        revoice.App.handle(app, 1, "partial", ("ignored",))
        self.assertEqual(app.live_text, "Hello from voice")

    def test_unverified_target_blocks_paste_regardless_of_desktop(self):
        focus = SimpleNamespace(window=("", ""), locked=False)
        paste = desktop.Paste(focus)
        with patch.object(desktop, "KDE", False):
            with self.assertRaisesRegex(desktop.ClipboardError, "couldn’t verify"):
                paste.check_target(focus.window, lambda: True)
        with patch.object(desktop, "KDE", True):
            focus.window = ("active", "example")
            paste.check_target(focus.window, lambda: True)

    def test_external_kde_shortcut_can_change_after_an_unrecognized_binding(self):
        shortcut = object.__new__(desktop.KdeShortcut)
        shortcut.action = [desktop.APP_ID, "dictate", "Revoice", "Start"]
        shortcut.report = Mock()
        shortcut.external = Mock()
        shortcut.modifier_mask = None
        shortcut.validation_timer = 0
        shortcut.chord_down = False
        shortcut._set_binding("Ctrl+Super", True, desktop.qt_key("Ctrl+Super")[0])
        ctrl = desktop.MODIFIERS["Ctrl"]
        shortcut._changed(shortcut.action, [([ctrl | 0x01000010],)])  # Ctrl+Home is now recognized
        self.assertEqual(shortcut.shortcut, "Ctrl+Home")
        shortcut._changed(shortcut.action, [([ctrl | 0x01001234],)])  # Unrecognized exotic keycode
        self.assertEqual(shortcut.shortcut, "Desktop binding")
        shortcut._changed(shortcut.action, [([ctrl | ord("J")],)])
        self.assertEqual(shortcut.shortcut, "Ctrl+J")
        self.assertEqual(shortcut.external.call_args_list[-1].args, ("Ctrl+J",))

    def test_shortcut_saves_even_without_a_target_and_never_redirects_paste(self):
        for target, changed, enabled in ((False, False, True), (True, True, True), (True, False, False),
                                         (True, False, True)):
            with self.subTest(target=target, changed=changed, enabled=enabled):
                focus = Mock(locked=False, window=("win", "editor"), revision=2)
                focus.has_text_target.return_value = target
                app = SimpleNamespace(
                    quitting=False, focus=focus, generation=0, credential=lambda: "token",
                    window=Mock(draft_revision=0, draft_cleared=True), paste=Mock(), complete=Mock(),
                    store=Mock(settings=dict(config.DEFAULTS, auto_paste=enabled)),
                    update_pill=Mock(), clear_draft_timer=Mock(), library_note=lambda: "",
                    state="idle", shortcut_capturing=False, shortcut_intent="", shortcut_can_hold=True,
                )
                app.window.get_visible.return_value = False
                app.start = lambda **kw: revoice.App.start(app, **kw)
                app.keep_transcript = lambda *args: revoice.App.keep_transcript(app, *args)
                with patch.object(revoice, "Recording") as recording:
                    revoice.App.shortcut_press(app, provisional=True)
                    recording.return_value.start.assert_called_once_with(provisional=True)
                self.assertEqual(app.state, "recording")
                self.assertFalse(app.dashboard_recording)
                focus.has_text_target.return_value = True
                if changed:
                    focus.revision += 1
                revoice.App.handle(app, 1, "result", ("New text", 1, "Raw text", ""))
                self.assertEqual(app.last_text, "New text")
                self.assertFalse(app.window.draft_cleared)
                app.store.add.assert_called_once_with("New text", 1, original="Raw text")
                self.assertEqual(app.paste.insert.called, enabled and target and not changed)

    def test_partial_transcript_is_kept_with_an_error_without_auto_paste(self):
        app = SimpleNamespace(
            generation=1, recording=Mock(), keep_transcript=Mock(), complete=Mock(), paste=Mock(),
        )
        revoice.App.handle(app, 1, "error", ("Connection lost.", "Completed text.", .2))
        app.keep_transcript.assert_called_once_with("Completed text.", .2)
        app.complete.assert_called_once_with("Connection lost. The partial transcript is available to copy.", error=True)
        app.paste.insert.assert_not_called()
        self.assertIsNone(app.recording)

    def test_x11_shortcut_parsing_and_backend_detection(self):
        mask, key = desktop.parse_x11_shortcut("Ctrl+Alt+Space")
        self.assertEqual(mask, desktop.X11_MODIFIER_MASKS["Ctrl"] | desktop.X11_MODIFIER_MASKS["Alt"])
        self.assertEqual(key, "space")
        mask2, key2 = desktop.parse_x11_shortcut("Ctrl+Shift+R")
        self.assertEqual(mask2, desktop.X11_MODIFIER_MASKS["Ctrl"] | desktop.X11_MODIFIER_MASKS["Shift"])
        self.assertEqual(key2, "r")
        # Modifier-only, standalone function keys, and punctuation keys work on X11.
        mask3, key3 = desktop.parse_x11_shortcut("Ctrl+Super")
        self.assertEqual(mask3, desktop.X11_MODIFIER_MASKS["Ctrl"] | desktop.X11_MODIFIER_MASKS["Super"])
        self.assertEqual(key3, "")
        mask4, key4 = desktop.parse_x11_shortcut("F9")
        self.assertEqual(mask4, 0)
        self.assertEqual(key4, "F9")
        mask5, key5 = desktop.parse_x11_shortcut("Ctrl+Grave")
        self.assertEqual(mask5, desktop.X11_MODIFIER_MASKS["Ctrl"])
        self.assertEqual(key5, "grave")
        with self.assertRaises(ValueError):
            desktop.parse_x11_shortcut("A")
        with self.assertRaises(ValueError):
            desktop.parse_x11_shortcut("Ctrl")
        with patch.object(desktop, "KDE", False), patch.object(desktop, "WAYLAND", False):
            self.assertEqual(desktop.shortcut_backend_name(), "X11 Global Hotkey")
        with patch.object(desktop, "KDE", True):
            self.assertEqual(desktop.shortcut_backend_name(), "KDE Global Shortcuts")
        with patch.object(desktop, "KDE", False), patch.object(desktop, "WAYLAND", True):
            self.assertEqual(desktop.shortcut_backend_name(), "Desktop Portal")

    def test_raw_key_state_supports_modifier_chords_regular_combos_and_standalone_keys(self):
        state = desktop._RawKeyState({
            "Ctrl": {37, 105},
            "Shift": {50, 62},
            "Alt": {64, 108},
            "Super": {133, 134},
        })
        ctrl_super = desktop.X11_MODIFIER_MASKS["Ctrl"] | desktop.X11_MODIFIER_MASKS["Super"]
        state.set_binding(ctrl_super, set(), True)
        # Press Ctrl then Super -> provisional press, release -> confirmed release
        self.assertIsNone(state.on_key(37, True))
        self.assertEqual(state.on_key(133, True), "press_provisional")
        self.assertEqual(state.modifier_mask, ctrl_super)
        # Auto-repeat while held is ignored
        self.assertIsNone(state.on_key(133, True))
        self.assertEqual(state.on_key(133, False), "release")
        self.assertIsNone(state.on_key(37, False))
        self.assertEqual(state.modifier_mask, 0)

        # Reverse order (Super then Ctrl) also works
        self.assertIsNone(state.on_key(133, True))
        self.assertEqual(state.on_key(37, True), "press_provisional")
        self.assertEqual(state.on_key(37, False), "release")
        self.assertIsNone(state.on_key(133, False))

        # Pressing an extra key during Ctrl+Super (e.g. Ctrl+Super+Left) aborts cleanly
        self.assertIsNone(state.on_key(37, True))
        self.assertEqual(state.on_key(133, True), "press_provisional")
        self.assertEqual(state.on_key(113, True), "abort")
        self.assertIsNone(state.on_key(113, False))
        self.assertIsNone(state.on_key(133, False))
        self.assertIsNone(state.on_key(37, False))

        # Standalone key (F9 = keycode 75) triggers with no modifiers, ignored with Ctrl
        state.set_binding(0, {75}, False)
        self.assertEqual(state.on_key(75, True), "press")
        self.assertEqual(state.on_key(75, False), "release")
        self.assertIsNone(state.on_key(37, True))
        self.assertIsNone(state.on_key(75, True))
        self.assertIsNone(state.on_key(75, False))
        self.assertIsNone(state.on_key(37, False))

    def test_register_shortcut_respects_user_choice_without_hardcoded_rejections(self):
        assigned = []

        class FakeShortcuts:
            supports_modifier_only = True

            def assign(self, shortcut):
                assigned.append(shortcut)
                return shortcut

        app = SimpleNamespace(
            store=SimpleNamespace(settings={"shortcut": "Ctrl+Super"}, set=Mock()),
            shortcuts=FakeShortcuts(),
            report_shortcut=Mock(),
        )
        app.assign_shortcut = lambda sc: revoice.App.assign_shortcut(app, sc)
        with patch.object(revoice, "KDE", False):
            revoice.App.register_shortcut(app)
        self.assertEqual(assigned, ["Ctrl+Super"])

    def test_paste_check_target_works_on_x11_and_non_tracking_wayland(self):
        # X11 focus tracker provides window token -> works outside KDE
        x11_focus = SimpleNamespace(window=("x11:42", "xfce4-terminal"), locked=False, tracks_focus=True)
        paste = desktop.Paste(x11_focus)
        with patch.object(desktop, "KDE", False):
            paste.check_target(("x11:42", "xfce4-terminal"), lambda: True)
            with self.assertRaisesRegex(desktop.ClipboardError, "Focus changed"):
                paste.check_target(("x11:99", "firefox"), lambda: True)

        # GNOME Wayland without active-window API -> tracks_focus=False allows paste when not locked
        gnome_focus = SimpleNamespace(window=("", ""), locked=False, tracks_focus=False)
        gnome_paste = desktop.Paste(gnome_focus)
        with patch.object(desktop, "KDE", False):
            gnome_paste.check_target(("", ""), lambda: True)
            gnome_focus.locked = True
            with self.assertRaisesRegex(desktop.ClipboardError, "Focus changed"):
                gnome_paste.check_target(("", ""), lambda: True)

    def test_paste_prepare_keyboard_prefers_xtest_on_x11_without_uinput(self):
        focus = SimpleNamespace(window=("x11:42", "firefox"), locked=False, tracks_focus=True, bus=None)
        paste = desktop.Paste(focus)
        fake_xtest = Mock()
        with patch.object(desktop, "WAYLAND", False), patch.object(desktop, "_XTestKeyboard", return_value=fake_xtest):
            paste.prepare_keyboard()
            paste.send_keys(False)
        self.assertIs(paste.keyboard, fake_xtest)
        fake_xtest.send_paste.assert_called_once_with(False)

    def test_sources_falls_back_to_arecord_when_pactl_unavailable(self):
        alsa_output = (
            "**** List of CAPTURE Hardware Devices ****\n"
            "card 0: PCH [HDA Intel PCH], device 0: ALC256 Analog [ALC256 Analog]\n"
        )
        fake_res = SimpleNamespace(stdout=alsa_output, returncode=0)
        with patch.object(desktop.shutil, "which", side_effect=lambda cmd: "/usr/bin/arecord" if cmd == "arecord" else None), \
             patch.object(desktop.subprocess, "run", return_value=fake_res):
            rows = desktop.sources()
        self.assertEqual(rows, [("alsa:plughw:0,0", "HDA Intel PCH · ALC256 Analog")])

    def test_wayland_shortcut_switches_between_portal_and_evdev(self):
        bus = Mock()
        with patch.object(desktop.PortalShortcut, "is_available", return_value=True), \
             patch.object(desktop.EvdevShortcut, "available", return_value=True):
            ws = desktop.WaylandShortcut(bus, Mock(), Mock(), Mock(), Mock(), Mock())
            self.assertTrue(ws.supports_modifier_only)
            fake_portal = Mock(backend_name="Desktop Portal")
            fake_portal.assign.return_value = "Ctrl+Alt+Space"
            fake_evdev = Mock(backend_name="Linux Input")
            fake_evdev.assign.return_value = "Ctrl+Super"
            with patch.object(desktop, "PortalShortcut", return_value=fake_portal), \
                 patch.object(desktop, "EvdevShortcut", return_value=fake_evdev):
                self.assertEqual(ws.assign("Ctrl+Alt+Space"), "Ctrl+Alt+Space")
                self.assertEqual(ws.backend_name, "Desktop Portal")
                self.assertEqual(ws.assign("Ctrl+Super"), "Ctrl+Super")
                self.assertEqual(ws.backend_name, "Linux Input")
                fake_portal.close.assert_called_once()
            ws.close()

    def test_focus_service_blocks_missing_or_non_editable_text_targets(self):
        focus = object.__new__(desktop.FocusService)
        focus.window = ("", "")
        focus.editable = None
        with patch.object(desktop, "KDE", True):
            self.assertFalse(focus.has_text_target())
            focus.Changed("win-1", "google-chrome")
            self.assertIsNone(focus.editable)
            self.assertTrue(focus.has_text_target())
            focus.editable = False
            self.assertFalse(focus.has_text_target())
            focus.editable = True
            self.assertTrue(focus.has_text_target())
            # Terminals remain valid targets even if AT-SPI marks them non-editable
            focus.Changed("win-2", "konsole")
            focus.editable = False
            self.assertTrue(focus.has_text_target())
            # Switching to desktop (empty token) clears editable state and blocks
            focus.Changed("", "")
            self.assertFalse(focus.has_text_target())

    def test_a11y_blur_shell_and_container_events_do_not_break_paste_target(self):
        focus = object.__new__(desktop.FocusService)
        focus._window = ("win-1", "antigravity")
        focus._last_real_window = "win-1"
        focus._focus_identity = None
        focus.editable = True
        focus.revision = 1
        focus._editable_roles = frozenset({10})
        focus._non_editable_roles = frozenset({20})
        focus._editable_state = 99

        def make_source(pid, app_name, role, name="", editable=False, parent=None):
            app = SimpleNamespace(get_process_id=lambda: pid, get_name=lambda: app_name)
            states = SimpleNamespace(contains=lambda state: editable and state == 99)
            return SimpleNamespace(
                get_application=lambda: app,
                get_role=lambda: role,
                get_state_set=lambda: states,
                get_name=lambda: name,
                get_parent=lambda: parent,
            )

        # 1. Blur (detail1=0) must never clobber editable or bump revision.
        blur_event = SimpleNamespace(detail1=0, source=make_source(4242, "chrome", 20, "Tab"))
        focus._on_a11y_focus(blur_event)
        self.assertIs(focus.editable, True)
        self.assertEqual(focus.revision, 1)

        # 2. Shell / WebKitWebProcess events must be ignored.
        pill_event = SimpleNamespace(detail1=1, source=make_source(9999, "WebKitWebProcess", 20, "Cancel"))
        focus._on_a11y_focus(pill_event)
        self.assertIs(focus.editable, True)
        self.assertEqual(focus.revision, 1)

        # 3. Ancestor STATE_EDITABLE detects rich-text/contenteditable child nodes.
        editable_parent = make_source(4242, "antigravity", 30, "Prompt", editable=True)
        child_para = make_source(4242, "antigravity", 31, "Paragraph", editable=False, parent=editable_parent)
        focus._on_a11y_focus(SimpleNamespace(detail1=1, source=child_para))
        self.assertIs(focus.editable, True)
        self.assertEqual(focus.revision, 1)

        # Repeated focus on the same widget does not bump revision.
        focus._on_a11y_focus(SimpleNamespace(detail1=1, source=child_para))
        self.assertEqual(focus.revision, 1)

        # 4. Ambiguous container role (e.g. Electron PANEL/DOCUMENT_WEB) yields unknown (None), still pasteable.
        container = make_source(4242, "antigravity", 30, "Document", editable=False)
        focus._on_a11y_focus(SimpleNamespace(detail1=1, source=container))
        self.assertIsNone(focus.editable)
        self.assertEqual(focus.revision, 1)
        with patch.object(desktop, "KDE", True):
            self.assertTrue(focus.has_text_target())

        # 5. Confirmed non-editable control sets editable=False and bumps revision.
        button = make_source(4242, "antigravity", 20, "Submit", editable=False)
        focus._on_a11y_focus(SimpleNamespace(detail1=1, source=button))
        self.assertIs(focus.editable, False)
        self.assertEqual(focus.revision, 2)

        # 6. Transient empty window blip does not bump revision, but switching to another window does.
        focus.Changed("", "")
        self.assertEqual(focus.revision, 2)
        focus.Changed("win-1", "antigravity")
        self.assertEqual(focus.revision, 2)
        focus.Changed("win-2", "firefox")
        self.assertEqual(focus.revision, 3)

    def test_read_wayland_clipboard_trims_excess_formats_instead_of_failing(self):
        mimes = ["text/plain;charset=utf-8", "text/html", *(f"application/x-custom-{i}" for i in range(20))]
        with patch.object(desktop, "wayland_types", return_value=mimes), \
             patch.object(desktop.subprocess, "run", return_value=SimpleNamespace(stdout=b"ok")):
            entries = desktop.read_wayland_clipboard()
        self.assertEqual(len(entries), 16)
        self.assertEqual(entries[0][0], "text/plain;charset=utf-8")
        self.assertEqual(entries[1][0], "text/html")
