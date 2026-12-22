"""Revoice Linux desktop entry point."""

import logging
import os
import shutil
import subprocess
import sys
import time
from pathlib import Path

VERSION = "0.3.0"

if __name__ == "__main__":
    if "--help" in sys.argv or "-h" in sys.argv:
        print("Usage: revoice [--background | --settings | --quit | --version]")
        raise SystemExit(0)
    if "--version" in sys.argv:
        print(f"Revoice {VERSION}")
        raise SystemExit(0)

import dbus
import gi

gi.require_version("Gtk", "3.0")
gi.require_version("Gdk", "3.0")
from gi.repository import Gdk, Gio, GLib, Gtk

from .appearance import stylesheet, web_appearance
from .config import APP_ID, LOGIN_HOME, Store, codex_token, valid_text
from .desktop import (
    ClipboardError, KDE, WAYLAND, FocusService, KdeShortcut, Paste, PortalShortcut,
    WaylandShortcut, X11Shortcut, copy_text, session_bus,
)
from .speech import Recording
from .ui import Window
from .visuals import Pill

DOUBLE_PRESS_SECONDS = .5
LOG = logging.getLogger("revoice")


class App(Gtk.Application):
    def __init__(self):
        super().__init__(application_id=APP_ID, flags=Gio.ApplicationFlags.HANDLES_COMMAND_LINE)
        self.store = Store()
        self.window = None
        self.pill = None
        self.bus = self.focus = self.paste = self.shortcuts = self.tray = self.tray_polish = None
        self._syncing_tray_polish = False
        self.shortcut_label = self.shortcut_error = ""
        self.shortcut_can_hold = False
        self.shortcut_capturing = False
        self.shortcut_intent = ""
        self.shortcut_started = 0.0
        self.shortcut_timer = 0
        self.state = "idle"
        self.generation = 0
        self.recording = None
        self.last_text = ""
        self.live_text = ""
        self.pill_text = ""
        self.polish_note = ""
        self.polishing = False
        self.focus_revision = 0
        self.paste_requested = False
        self.draft_timer = 0
        self.original = ("", "")
        self.dashboard_recording = False
        self.hands_free = False
        self.login_process = None
        self.quitting = False

    @property
    def ready(self):
        try:
            return bool(self.credential())
        except ValueError:
            return False

    def credential(self):
        if self.store.settings.get("provider") == "agy":
            from .agy import executable
            if not self.store.settings.get("agy_connected"):
                raise ValueError("Connect Antigravity in Settings → Accounts.")
            return executable()
        if self.store.settings.get("provider") == "google":
            from .google_auth import selected
            return selected(self.store.settings)
        if self.store.settings.get("provider") == "gemini":
            from .polish import gemini_key
            key = gemini_key()
            if not key:
                raise ValueError("Add a Gemini API key in Settings → Accounts.")
            return key
        return codex_token(self.store.settings["codex_auth"])

    def do_startup(self):
        Gtk.Application.do_startup(self)
        self.css = Gtk.CssProvider()
        self.css.load_from_data(stylesheet(self.store.settings).encode())
        Gtk.StyleContext.add_provider_for_screen(Gdk.Screen.get_default(), self.css,
                                                 Gtk.STYLE_PROVIDER_PRIORITY_APPLICATION)
        for name, callback in [
            ("show", lambda: self.show_window()),
            ("settings", lambda: self.show_window("settings")),
            ("history", lambda: self.show_window("history")),
            ("cancel", self.cancel),
            ("quit", self.quit),
        ]:
            action = Gio.SimpleAction.new(name, None)
            action.connect("activate", lambda _action, _value, handler=callback: handler())
            self.add_action(action)
        self.hold()

    def do_command_line(self, command):
        args = command.get_arguments()[1:]
        if "--quit" in args:
            self.quit()
            return 0
        self.initialize()
        if "--background" not in args:
            self.show_window("settings" if "--settings" in args else "overview")
        return 0

    def initialize(self):
        if self.pill:
            return
        try:
            self.bus = session_bus()
            self.focus = FocusService(self.bus)
            if KDE:
                self.shortcuts = KdeShortcut(
                    self.bus, self.shortcut_press, self.shortcut_release, self.shortcut_abort,
                    self.report_shortcut, self.shortcut_changed,
                )
            elif not WAYLAND:
                try:
                    self.shortcuts = X11Shortcut(
                        self.bus, self.shortcut_press, self.shortcut_release, self.shortcut_abort,
                        self.report_shortcut, self.shortcut_changed,
                    )
                except OSError:
                    self.shortcuts = WaylandShortcut(
                        self.bus, self.shortcut_press, self.shortcut_release, self.shortcut_abort,
                        self.report_shortcut, self.shortcut_changed,
                    )
            else:
                self.shortcuts = WaylandShortcut(
                    self.bus, self.shortcut_press, self.shortcut_release, self.shortcut_abort,
                    self.report_shortcut, self.shortcut_changed,
                )
            self.paste = Paste(self.focus, lambda: bool(getattr(self.shortcuts, "modifier_mask", 0)))
            self.paste.warm_async()
            self.register_shortcut()
        except (dbus.DBusException, OSError):
            self.shortcut_error = "The desktop shortcut service is unavailable."
        self.pill = Pill(self.toggle, self.cancel)
        self.window = Window(self)
        self.window.hide()
        self.create_tray()
        self.window.refresh_status()
        self.window.refresh_latest()
        self.update_pill()
        GLib.timeout_add_seconds(3600, self.prune_history)

    def prune_history(self):
        try:
            changed = self.store.prune()
        except OSError:
            return True
        if changed and self.window:
            if self.window.current == "history":
                self.window.refresh_history()
            self.window.refresh_latest()
        return True

    def show_window(self, page=None):
        self.initialize()
        self.window.show_all()
        self.window.refresh_latest()
        self.window.present()
        if page:
            self.window.navigate(page)

    def create_tray(self):
        try:
            gi.require_version("AyatanaAppIndicator3", "0.1")
            from gi.repository import AyatanaAppIndicator3 as Indicator
        except ValueError:
            return
        tray = Indicator.Indicator.new(APP_ID, str(Path(__file__).with_name("icon.svg")),
                                       Indicator.IndicatorCategory.APPLICATION_STATUS)
        tray.set_title("Revoice")
        tray.set_status(Indicator.IndicatorStatus.ACTIVE)
        menu = Gtk.Menu()
        for title, handler in [("Open Revoice", self.show_window), ("Start or stop dictation", self.toggle),
                               ("Cancel dictation", self.cancel)]:
            item = Gtk.MenuItem(label=title)
            item.connect("activate", lambda _, run=handler: run())
            menu.append(item)
        polish_item = Gtk.CheckMenuItem(label="AI polish")
        polish_item.set_active(bool(self.store.settings["polish_enabled"]))
        polish_item.connect("toggled", self.on_tray_polish_toggled)
        menu.append(polish_item)
        self.tray_polish = polish_item
        quit_item = Gtk.MenuItem(label="Quit Revoice")
        quit_item.connect("activate", lambda _: self.quit())
        menu.append(quit_item)
        tray.set_menu(menu)
        menu.show_all()
        self.tray = tray

    def on_tray_polish_toggled(self, item):
        if self._syncing_tray_polish or not self.window:
            return
        self.window.toggle_polish(item.get_active(), open_on_missing=True)

    def sync_tray_polish(self):
        if self.tray_polish is None:
            return
        self._syncing_tray_polish = True
        try:
            self.tray_polish.set_active(bool(self.store.settings["polish_enabled"]))
        finally:
            self._syncing_tray_polish = False

    def register_shortcut(self):
        preferred = self.store.settings["shortcut"]
        supports_mod_only = bool(getattr(self.shortcuts, "supports_modifier_only", False))
        fallbacks = (
            ("Ctrl+Super", "Shift+Super", "Ctrl+Alt+Space", "Ctrl+Shift+Space", "F9")
            if supports_mod_only else
            ("Ctrl+Alt+Space", "Ctrl+Shift+Space", "Alt+Shift+Space", "F9")
        )
        choices = list(dict.fromkeys([preferred, *fallbacks]))
        error = ""
        for shortcut in choices:
            error = self.assign_shortcut(shortcut)
            if not error:
                return
        self.report_shortcut("", False, error)

    def assign_shortcut(self, shortcut):
        if not self.shortcuts:
            return "The desktop shortcut service is unavailable."
        try:
            self.shortcuts.assign(shortcut)
            self.store.set("shortcut", shortcut)
        except ValueError as error:
            return str(error)
        except dbus.DBusException:
            return "The desktop couldn’t register that shortcut."
        except OSError:
            return "Couldn’t save the shortcut setting."
        return ""

    def report_shortcut(self, label, can_hold, error):
        if (label, can_hold) != (self.shortcut_label, self.shortcut_can_hold):
            self.shortcut_abort()
        self.shortcut_label, self.shortcut_can_hold, self.shortcut_error = label, can_hold, error
        if self.window:
            self.window.refresh_shortcut()

    def shortcut_changed(self, shortcut):
        self.store.set("shortcut", shortcut)

    def shortcut_press(self, provisional=False):
        if self.shortcut_capturing or self.quitting or self.shortcut_intent:
            return
        if not self.shortcut_can_hold or not self.store.settings["hold"]:
            if provisional:
                self.shortcut_intent = "toggle"
            else:
                self.toggle()
        elif self.state == "idle":
            self.shortcut_started = time.monotonic()
            if self.start(provisional=provisional):
                self.shortcut_intent = "start"
        elif self.state == "recording":
            if self.shortcut_timer:
                self.clear_shortcut_gesture()
                if time.monotonic() - self.shortcut_started <= DOUBLE_PRESS_SECONDS:
                    self.shortcut_intent = "lock"
                    return
            if provisional:
                self.shortcut_intent = "stop"
            else:
                self.stop()

    def shortcut_release(self):
        intent, self.shortcut_intent = self.shortcut_intent, ""
        if intent == "toggle":
            self.toggle()
        elif self.state == "recording" and intent == "start":
            remaining = DOUBLE_PRESS_SECONDS - (time.monotonic() - self.shortcut_started)
            if remaining > 0:
                self.shortcut_timer = GLib.timeout_add(max(1, round(remaining * 1000)), self.finish_shortcut_tap)
            else:
                self.stop()
        elif self.state == "recording" and intent == "lock":
            self.recording.confirm()
            self.hands_free = True
            self.update_pill()
            self.window.feedback("Hands-free recording. Tap your shortcut to stop.")
        elif self.state == "recording" and intent == "stop":
            self.stop()

    def finish_shortcut_tap(self):
        self.shortcut_timer = 0
        self.stop()
        return False

    def clear_shortcut_gesture(self):
        if self.shortcut_timer:
            GLib.source_remove(self.shortcut_timer)
            self.shortcut_timer = 0
        self.shortcut_intent = ""

    def shortcut_abort(self):
        discard = self.shortcut_intent in ("start", "lock") or self.shortcut_timer
        self.clear_shortcut_gesture()
        if discard:
            self.cancel()

    def start_login(self):
        return self.launch_cli(
            "codex", ["login"], f"CODEX_HOME={LOGIN_HOME}", LOGIN_HOME / "auth.json", codex_token, "codex_auth",
            "Install the Codex CLI, then use Sign in with Codex.",
            "Open a terminal, run codex login and connect the existing sign-in here.",
            "Connected via Codex.",
        )

    def launch_cli(self, program, args, environment, watched, reader, setting, missing, no_terminal, success):
        binary = shutil.which(program)
        if not binary:
            for folder in (Path.home() / ".local/bin", Path.home() / ".npm-global/bin"):
                candidate = folder / program
                if candidate.is_file():
                    binary = str(candidate)
                    break
        if not binary:
            return missing
        terminal = next((name for name in (
            "konsole", "xfce4-terminal", "kgx", "gnome-terminal", "alacritty", "kitty", "x-terminal-emulator", "xterm",
        ) if shutil.which(name)), None)
        if not terminal:
            return no_terminal
        if self.login_process and self.login_process.poll() is None:
            return "Finish signing in from the open terminal or browser."
        watched.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
        if terminal in {"kgx", "gnome-terminal", "kitty"}:
            prefix = [terminal, "--"]
        elif terminal == "xfce4-terminal":
            prefix = [terminal, "-x"]
        else:
            prefix = [terminal, "-e"]
        if terminal == "konsole":
            prefix.insert(1, "--separate")
        before = watched.stat().st_mtime_ns if watched.exists() else None
        try:
            self.login_process = subprocess.Popen(
                [*prefix, "env", environment, binary, *args],
                stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
            )
        except OSError:
            return "Revoice couldn’t open the sign-in terminal."
        deadline = time.monotonic() + 300

        def refresh():
            if watched.exists() and watched.stat().st_mtime_ns != before:
                try:
                    reader(str(watched))
                except ValueError:
                    return time.monotonic() < deadline
                self.store.set(setting, str(watched))
                self.window.refresh_status()
                self.window.feedback(success)
                return False
            return time.monotonic() < deadline

        GLib.timeout_add_seconds(1, refresh)
        return "Finish signing in in the terminal or browser. Revoice updates automatically."

    def start(self, dashboard=False, provisional=False):
        if self.quitting or (self.focus and self.focus.locked):
            return False
        try:
            credential = self.credential()
        except ValueError as error:
            self.complete(str(error), error=True)
            return False
        self.original = self.focus.window if self.focus else ("", "")
        # Only the field focused at shortcut time may receive the result.
        self.focus_revision = getattr(self.focus, "revision", 0)
        self.dashboard_recording = dashboard or (self.window.get_visible() and self.window.is_active())
        self.paste_requested = (
            self.store.settings["auto_paste"] and not self.dashboard_recording
            and self.focus is not None and self.focus.has_text_target()
        )
        self.generation += 1
        generation = self.generation
        def emit(kind, *values):
            GLib.idle_add(self.handle, generation, kind, values)
        codex_auth = self.store.settings["codex_auth"]

        def refresh_credential():
            return codex_token(codex_auth) if codex_auth else credential

        self.recording = Recording(self.store.settings, credential, emit, refresh_credential=refresh_credential)
        try:
            self.recording.start(provisional=provisional)
        except OSError:
            self.recording = None
            self.complete("PipeWire couldn’t open the microphone.", error=True)
            return False
        self.live_text = ""
        self.pill_text = ""
        self.polish_note = ""
        self.polishing = False
        self.clear_draft_timer()
        self.state = "recording"
        self.update_pill()
        self.window.feedback("Listening…")
        self.window.refresh_status()
        return True

    def stop(self):
        if not self.recording or self.state != "recording":
            return
        self.clear_shortcut_gesture()
        self.hands_free = False
        self.state = "processing"
        self.recording.stop()
        self.recording.confirm()
        self.update_pill()
        self.window.feedback("Finishing your dictation…")
        self.window.refresh_status()

    def toggle(self, dashboard=False):
        if self.state == "idle":
            self.start(dashboard)
        elif self.state == "recording":
            self.stop()
        elif dashboard:
            self.cancel()

    def cancel(self):
        self.generation += 1
        if self.recording:
            self.recording.cancel()
        self.recording = None
        self.clear_shortcut_gesture()
        self.clear_draft_timer()
        self.live_text = ""
        self.pill_text = ""
        self.polish_note = ""
        self.polishing = False
        self.hands_free = False
        self.state = "idle"
        if self.pill:
            self.update_pill()
        if self.window:
            self.window.feedback("Dictation cancelled.")
            self.window.refresh_status()

    def handle(self, generation, kind, values):
        if generation != self.generation or not self.recording:
            return False
        if kind == "level" and self.state == "recording":
            self.pill.energy = values[0]
            self.window.update_meter(values[0])
        elif kind == "partial" and self.state == "recording":
            text = values[0] if values else ""
            if not isinstance(text, str) or not valid_text(text):
                return False
            self.live_text = text
            self.pill_text = text
            if getattr(self, "update_pill", None):
                self.update_pill()
            if getattr(self, "draft_timer", 0):
                return False
            self.window.refresh_home()

            def flush(owner=self):
                owner.draft_timer = 0
                if getattr(owner, "state", "") == "recording" and getattr(owner, "window", None):
                    owner.window.refresh_home()
                return False

            self.draft_timer = GLib.timeout_add(120, flush)
        elif kind == "error":
            timer = getattr(self, "draft_timer", 0)
            if timer:
                GLib.source_remove(timer)
            self.draft_timer = 0
            self.live_text = ""
            self.recording.cancel()
            self.recording = None
            message = values[0]
            if len(values) == 3:
                self.keep_transcript(values[1], values[2])
                message += " The partial transcript is available to copy."
            self.complete(message, error=True)
        elif kind == "polishing":
            self.polishing = True
            self.update_pill()
            self.window.feedback("Polishing text…")
        elif kind == "result":
            timer = getattr(self, "draft_timer", 0)
            if timer:
                GLib.source_remove(timer)
            self.draft_timer = 0
            self.polishing = False
            text, duration = values[:2]
            original, warning = values[2:] or (None, "")
            self.polish_note = f"Using original. {warning} " if warning else ""
            self.pill_text = text
            self.live_text = ""
            self.recording = None
            will_paste = (
                self.paste_requested and self.store.settings["auto_paste"]
                and self.focus_revision == getattr(self.focus, "revision", 0)
                and self.paste is not None
            )
            if will_paste:
                self.state = "processing"
                self.paste.insert(text, self.original, self.store.settings["paste_key"],
                                  lambda error: self.paste_complete(generation, error),
                                  lambda: generation == self.generation and
                                  self.focus_revision == getattr(self.focus, "revision", 0))
            self.keep_transcript(text, duration, original)
            if will_paste:
                self.update_pill()
            elif (not self.paste_requested or not self.store.settings["auto_paste"]
                    or self.focus_revision != getattr(self.focus, "revision", 0)):
                self.complete(self.polish_note + "Transcript ready." + self.library_note())
            else:
                self.paste_complete(generation, "Automatic paste unavailable. Transcript ready to copy.")
        return False

    def clear_draft_timer(self):
        timer = getattr(self, "draft_timer", 0)
        if timer:
            GLib.source_remove(timer)
        self.draft_timer = 0

    def keep_transcript(self, text, duration, original=None):
        self.last_text = text
        self.window.draft_cleared = False
        self.window.draft_revision += 1
        try:
            self.store.add(text, duration, original=original)
        except OSError:
            LOG.warning("Could not write the transcript history.")
        self.window.refresh_latest()
        if self.window.current == "history":
            self.window.refresh_history()

    def library_note(self):
        return " Saved in your library for 3 days." if self.store.settings["save_history"] else ""

    def paste_complete(self, generation, error):
        if generation == self.generation:
            message = self.polish_note + (error or "Paste sent.")
            if self.store.settings["save_history"] and "library" not in message.casefold():
                message += self.library_note()
            self.complete(message, error=bool(error))
        return False

    def complete(self, message, error=False):
        self.state = "idle"
        self.polishing = False
        self.clear_shortcut_gesture()
        self.hands_free = False
        self.pill_text = ""
        self.update_pill()
        self.window.feedback(message, error)
        self.window.refresh_status()
        if error:
            LOG.warning("Dictation: %s", message)
            if not self.window.get_visible():
                notice = Gio.Notification.new("Revoice dictation")
                notice.set_body(message)
                notice.set_default_action("app.show")
                self.send_notification("dictation-error", notice)
        else:
            self.withdraw_notification("dictation-error")

    def update_pill(self):
        if self.pill is None:
            return
        state = "idle" if self.dashboard_recording else self.state
        settings = self.store.settings
        live = bool(settings.get("live_pill")) and state in ("recording", "processing")
        tone = web_appearance(settings)
        text = ""
        if live:
            text = self.live_text or self.pill_text
        self.pill.update(
            state, self.hands_free,
            polishing=getattr(self, "polishing", False),
            waveform=settings.get("waveform", "bars"),
            pill_size=settings.get("pill_size", "compact"),
            live=live,
            text=text if isinstance(text, str) else "",
            paper=settings.get("pill_surface") == "paper",
            surface=settings.get("pill_surface", "charcoal"),
            position=settings.get("pill_position", "bottom"),
            accent=tone["vars"]["--color-accent"],
            ink=tone["vars"]["--color-ink"],
            sheet=tone["vars"]["--color-sheet"],
        )

    def copy(self, text):
        try:
            copy_text(text)
        except (ClipboardError, OSError, subprocess.SubprocessError):
            self.window.feedback("The desktop clipboard couldn’t be reached.", error=True)
            return False
        return True

    def quit(self):
        if self.quitting:
            return
        self.quitting = True
        if self.recording or (self.paste and self.paste.busy):
            self.cancel()
        if self.paste and self.paste.busy:
            def finish():
                if self.paste.busy:
                    return True
                super(App, self).quit()
                return False
            GLib.timeout_add(60, finish)
        else:
            super().quit()

    def do_shutdown(self):
        if self.recording:
            self.recording.cancel()
        if self.shortcuts:
            self.shortcuts.close()
        if self.focus:
            self.focus.close()
        if self.paste:
            self.paste.close()
        if self.pill:
            self.pill.destroy()
        from . import polish
        polish.close_connections()
        Gtk.Application.do_shutdown(self)


def main():
    logging.basicConfig(level=logging.WARNING, format="%(levelname)s %(message)s")
    GLib.set_prgname(APP_ID)
    GLib.set_application_name("Revoice")
    return App().run(sys.argv)


if __name__ == "__main__":
    raise SystemExit(main())
