"""Verify smooth sidebar collapse/expand animation and label clipping."""

import os
import tempfile
import time
import unittest
from pathlib import Path
from unittest.mock import patch

import gi

gi.require_version("Gtk", "3.0")
gi.require_version("Gdk", "3.0")
from gi.repository import Gdk, Gio, GLib, Gtk

from revoice_app.appearance import stylesheet
from revoice_app.config import Store
from revoice_app.ui import SIDEBAR_COLLAPSED, SIDEBAR_EXPANDED, SidebarClip, Window


class _StubApp(Gtk.Application):
    def __init__(self, store, css):
        super().__init__(flags=Gio.ApplicationFlags.NON_UNIQUE)
        self.store = store
        self.css = css
        self.ready = True
        self.state = "idle"
        self.shortcut_label = "Ctrl+Super"
        self.shortcut_error = ""
        self.shortcut_can_hold = True
        self.last_text = ""
        self.live_text = ""
        self.key = ""

    def copy(self, _text):
        return True

    def cancel(self):
        pass

    def toggle(self, dashboard=False):
        pass

    def load_key(self):
        pass


def _pump_until(predicate, timeout=1.5):
    ctx = GLib.MainContext.default()
    deadline = time.monotonic() + timeout
    while not predicate():
        while ctx.pending():
            ctx.iteration(False)
        if time.monotonic() >= deadline:
            return False
        time.sleep(0.005)
    return True


@unittest.skipUnless(os.environ.get("DISPLAY") or os.environ.get("WAYLAND_DISPLAY"), "Requires a display")
class SidebarAnimationTests(unittest.TestCase):
    def test_sidebar_clip_does_not_force_minimum_or_natural_width(self):
        lbl = Gtk.Label(label="Sign in to Codex", xalign=0)
        clip = SidebarClip(lbl)
        clip.show_all()
        self.assertEqual(clip.get_preferred_width(), (0, 0))
        min_h, nat_h = lbl.get_preferred_height()
        self.assertEqual(clip.get_preferred_height(), (min_h, nat_h))

        detail_lbl = Gtk.Label(label="Sign in to Codex", xalign=0)
        detail_clip = SidebarClip(detail_lbl, keep_height=False)
        detail_clip.show_all()
        detail_clip.set_height_scale(0.0)
        self.assertEqual(detail_clip.get_preferred_height(), (0, 0))

    def test_sidebar_animates_smoothly_between_expanded_and_collapsed(self):
        with tempfile.TemporaryDirectory() as tmp:
            with patch.multiple("revoice_app.config", SETTINGS=Path(tmp) / "s.json", HISTORY=Path(tmp) / "h.json"):
                store = Store()
                css = Gtk.CssProvider()
                css.load_from_data(stylesheet(store.settings).encode())
                Gtk.StyleContext.add_provider_for_screen(
                    Gdk.Screen.get_default(), css, Gtk.STYLE_PROVIDER_PRIORITY_APPLICATION,
                )
                app = _StubApp(store, css)
                app.register()
                win = Window(app)
                try:
                    win.get_settings().props.gtk_enable_animations = True
                    self.assertTrue(_pump_until(lambda: win.get_mapped() and win.sidebar.get_allocated_width() == SIDEBAR_EXPANDED))

                    widths = []
                    handler_id = win.sidebar.connect("size-allocate", lambda _w, rect: widths.append(rect.width))

                    # Collapse smoothly through intermediate widths down to SIDEBAR_COLLAPSED.
                    win.sidebar_toggle.clicked()
                    self.assertTrue(win.sidebar_collapsed)
                    self.assertTrue(_pump_until(lambda: not win.sidebar_animating))
                    self.assertEqual(win.sidebar.get_allocated_width(), SIDEBAR_COLLAPSED)
                    self.assertTrue(all(not item.get_visible() for item in win.sidebar_labels))
                    self.assertTrue(any(SIDEBAR_COLLAPSED < w < SIDEBAR_EXPANDED for w in widths), widths)
                    self.assertEqual(widths, sorted(widths, reverse=True))

                    # Expand smoothly back up to SIDEBAR_EXPANDED.
                    widths.clear()
                    win.sidebar_toggle.clicked()
                    self.assertFalse(win.sidebar_collapsed)
                    self.assertTrue(_pump_until(lambda: not win.sidebar_animating))
                    self.assertEqual(win.sidebar.get_allocated_width(), SIDEBAR_EXPANDED)
                    self.assertTrue(all(item.get_visible() for item in win.sidebar_labels))
                    self.assertTrue(any(SIDEBAR_COLLAPSED < w < SIDEBAR_EXPANDED for w in widths), widths)
                    self.assertEqual(widths, sorted(widths))

                    # Mid-animation reversal smoothly reverses from current progress.
                    win.sidebar_toggle.clicked()
                    self.assertTrue(_pump_until(lambda: win._sidebar_progress < 0.75))
                    win.sidebar_toggle.clicked()
                    self.assertFalse(win.sidebar_collapsed)
                    self.assertTrue(_pump_until(lambda: not win.sidebar_animating))
                    self.assertEqual(win.sidebar.get_allocated_width(), SIDEBAR_EXPANDED)
                    self.assertTrue(all(item.get_visible() for item in win.sidebar_labels))

                    # Reduced-motion setting snaps cleanly without starting a tick callback.
                    win.sidebar.disconnect(handler_id)
                    win.get_settings().props.gtk_enable_animations = False
                    win.sidebar_toggle.clicked()
                    self.assertFalse(win.sidebar_animating)
                    self.assertTrue(win.sidebar_collapsed)
                    self.assertTrue(all(not item.get_visible() for item in win.sidebar_labels))
                    self.assertTrue(_pump_until(lambda: win.sidebar.get_allocated_width() == SIDEBAR_COLLAPSED))
                finally:
                    win.destroy()
