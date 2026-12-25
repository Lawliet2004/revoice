"""Revoice's dashboard, transcript history, and settings."""

import json
import threading
from datetime import datetime
from pathlib import Path
from types import SimpleNamespace

from gi.repository import Gdk, GLib, Gtk, Pango

from . import agy, polish
from .appearance import (
    ACCENTS, ACCENT_LABELS, ACCOUNTS, APPEARANCE_PRESETS, DARK_TONES_ORDERED, LIGHT_TONES,
    PAPER as THEMES, TONE_LABELS, account_view, accent_rgb, border_style, icon_rgb, is_dark,
    listening, pill_position, reading, resolved, stylesheet, surface_rgb, tone_preview_colors, web_appearance,
)
from .config import (
    DEFAULTS, MODES, PROVIDER_NAMES, HISTORY_DAYS, VERSION, candidate_logins,
    codex_token, connection_label, kept_until,
)
from .desktop import KDE, MODIFIER_ORDER, MODIFIERS, NAMED_KEYS, WAYLAND, X11_KEYSYMS, shortcut_backend_name, sources
from .speech import clean_transcript
from .visuals import Icon, PillPreview, StatusDot, Swatch, ThemePreview
from .webview import LocalView

INK = (.29, .25, .22)
PAPER = (.984, .973, .949)
SIDEBAR_EXPANDED = 228
SIDEBAR_COLLAPSED = 62
SIDEBAR_ANIMATION_MS = 220


class SidebarClip(Gtk.Bin):
    """Clip a sidebar label smoothly without forcing a minimum width."""

    def __init__(self, child, keep_height=True):
        super().__init__()
        self.set_has_window(False)
        self._keep_height = keep_height
        self._height_scale = 1.0
        self._cached_height = (0, 0)
        self.add(child)

    def set_height_scale(self, scale):
        scale = max(0.0, min(1.0, float(scale)))
        if scale != self._height_scale:
            self._height_scale = scale
            self.queue_resize()

    def do_get_preferred_width(self):
        return (0, 0)

    def do_get_preferred_width_for_height(self, _height):
        return self.do_get_preferred_width()

    def do_get_preferred_height(self):
        child = self.get_child()
        if child and child.get_visible():
            min_h, nat_h = child.get_preferred_height()
            self._cached_height = (min_h, nat_h)
            if self._keep_height:
                return (min_h, nat_h)
            return (round(min_h * self._height_scale), round(nat_h * self._height_scale))
        if self._keep_height:
            return self._cached_height
        return (0, 0)

    def do_get_preferred_height_for_width(self, _width):
        return self.do_get_preferred_height()

    def do_size_allocate(self, allocation):
        self.set_allocation(allocation)
        child = self.get_child()
        if child and child.get_visible():
            _, nat_w = child.get_preferred_width()
            _, nat_h = child.get_preferred_height()
            child_alloc = Gdk.Rectangle()
            child_alloc.x = allocation.x
            child_alloc.y = allocation.y
            child_alloc.width = max(allocation.width, nat_w)
            child_alloc.height = max(allocation.height, nat_h)
            child.size_allocate(child_alloc)

    def do_draw(self, cr):
        alloc = self.get_allocation()
        if alloc.width <= 0 or alloc.height <= 0:
            return False
        cr.save()
        cr.rectangle(0, 0, alloc.width, alloc.height)
        cr.clip()
        result = Gtk.Bin.do_draw(self, cr)
        cr.restore()
        return result


def box(vertical=True, spacing=0, name=None):
    widget = Gtk.Box(orientation=Gtk.Orientation.VERTICAL if vertical else Gtk.Orientation.HORIZONTAL,
                     spacing=spacing)
    if name:
        widget.set_name(name)
    return widget


def label(text, name=None, wrap=False):
    widget = Gtk.Label(label=text, xalign=0)
    if name:
        widget.set_name(name)
    if wrap:
        widget.set_line_wrap(True)
        widget.set_line_wrap_mode(Pango.WrapMode.WORD_CHAR)
    return widget


def pad(widget, top=17, right=18, bottom=17, left=18):
    widget.set_margin_top(top)
    widget.set_margin_end(right)
    widget.set_margin_bottom(bottom)
    widget.set_margin_start(left)
    return widget


def button(text, action, style="secondary", glyph=None, color=None):
    widget = Gtk.Button()
    widget.get_style_context().add_class(style)
    row = box(False, 7)
    if glyph:
        icon_color = color if color is not None else (PAPER if style == "action" else INK)
        icon = Icon(glyph, 16, icon_color)
        icon.follows_ink = style != "action"
        row.pack_start(icon, False, False, 0)
    row.pack_start(label(text), False, False, 0)
    widget.add(row)
    widget.connect("clicked", action)
    return widget


class Dropdown(Gtk.MenuButton):
    """Apple-style popover dropdown replacing GtkComboBoxText (eliminates popup whitespace)."""

    def __init__(self, choices, active_id, on_change, color=INK):
        super().__init__()
        self.set_name("dropdown-trigger")
        self.set_size_request(164, -1)
        self._on_change = on_change
        self._color = color
        self._active_id = None
        self._choices = []
        self._items = {}

        trigger_row = box(False, 8)
        self._label = label("")
        self._label.set_ellipsize(Pango.EllipsizeMode.END)
        self._chevron = Icon("chevron", 13, color)
        self._chevron.set_valign(Gtk.Align.CENTER)
        trigger_row.pack_start(self._label, True, True, 0)
        trigger_row.pack_end(self._chevron, False, False, 0)
        self.add(trigger_row)

        self._popover = Gtk.Popover()
        self._popover.set_name("dropdown-popover")
        self._popover.set_position(Gtk.PositionType.BOTTOM)
        self._popover.set_constrain_to(Gtk.PopoverConstraint.WINDOW)
        self._scroller = Gtk.ScrolledWindow()
        self._scroller.set_policy(Gtk.PolicyType.NEVER, Gtk.PolicyType.AUTOMATIC)
        self._scroller.set_propagate_natural_height(True)
        self._scroller.set_max_content_height(260)
        self._scroller.set_size_request(200, -1)
        self._list = box(spacing=2, name="dropdown-list")
        self._scroller.add(self._list)
        self._popover.add(self._scroller)
        self.set_popover(self._popover)

        self.set_choices(choices, active_id)

    def set_choices(self, choices, active_id=None):
        self._choices = list(choices)
        self._items.clear()
        for child in self._list.get_children():
            child.destroy()
        for identifier, name in self._choices:
            item = Gtk.Button()
            item.set_name("dropdown-item")
            inner = box(False, 10)
            text = label(name)
            text.set_ellipsize(Pango.EllipsizeMode.END)
            check = Icon("check", 13, self._color)
            check.set_valign(Gtk.Align.CENTER)
            inner.pack_start(text, True, True, 0)
            inner.pack_end(check, False, False, 0)
            item.add(inner)
            item.connect("clicked", self._picked, identifier)
            self._list.pack_start(item, False, False, 0)
            self._items[identifier] = (item, check, name)
        self._scroller.show_all()
        target = self._active_id if active_id is None else active_id
        if not self.set_active_id(target, notify=False) and self._choices:
            self.set_active_id(self._choices[0][0], notify=False)

    def _picked(self, _btn, identifier):
        self._popover.popdown()
        self.set_active_id(identifier, notify=True)

    def set_active_id(self, identifier, notify=False):
        if identifier not in self._items:
            return False
        changed = identifier != self._active_id
        self._active_id = identifier
        for key, (item, check, name) in self._items.items():
            selected = key == identifier
            ctx = item.get_style_context()
            (ctx.add_class if selected else ctx.remove_class)("selected")
            check.set_opacity(1.0 if selected else 0.0)
            if selected:
                self._label.set_text(name)
        if notify and changed and self._on_change:
            self._on_change(identifier)
        return True

    def choices(self):
        return self._choices

    def get_active_id(self):
        return self._active_id

    def set_icon_color(self, color):
        self._color = color
        self._chevron.color = color
        self._chevron.queue_draw()
        for _item, check, _name in self._items.values():
            check.color = color
            check.queue_draw()


def simple_set_text(widget, text):
    widget.get_child().get_children()[-1].set_text(text)


def header(title, desc):
    area = box(spacing=6)
    area.pack_start(label(title, "page-title"), False, False, 0)
    area.pack_start(label(desc, "page-subtitle", True), False, False, 0)
    return area


def group():
    return box(name="settings-panel")


def row(parent, title, description, control, icon=None):
    outer = box(name="settings-row")
    area = pad(box(False, 14), 13, 16, 13, 16)
    area.set_valign(Gtk.Align.CENTER)
    if icon:
        badge = box(False, name="section-icon")
        badge.set_size_request(40, 40)
        badge.set_valign(Gtk.Align.CENTER)
        badge.pack_start(Icon(icon, 19, INK), True, True, 0)
        area.pack_start(badge, False, False, 0)
    body = box(spacing=4)
    body.pack_start(label(title, "row-title"), False, False, 0)
    if description:
        body.pack_start(label(description, "subtle", True), False, False, 0)
    area.pack_start(body, True, True, 0)
    if control:
        control.set_valign(Gtk.Align.CENTER)
        area.pack_end(control, False, False, 0)
    outer.pack_start(area, True, True, 0)
    parent.pack_start(outer, False, False, 0)
    return body.get_children()[1] if description else None


def small_time(value):
    try:
        when = datetime.fromisoformat(value)
    except (TypeError, ValueError):
        return ""
    now = datetime.now()
    return when.strftime("%I:%M %p").lstrip("0") if when.date() == now.date() else when.strftime("%b %d, %I:%M %p")


class Window(Gtk.ApplicationWindow):
    def __init__(self, app):
        super().__init__(application=app)
        self.app = app
        self.store = app.store
        self.current = "overview"
        self.feedback_message = ""
        self.feedback_error = False
        self.feedback_timer = 0
        self.draft_cleared = False
        self.draft_revision = 0
        self.dropdowns = []
        self.shortcut_description = ""
        self.set_title("Revoice")
        self.set_default_size(1112, 735)
        self.set_size_request(850, 610)
        self.set_icon_from_file(str(Path(__file__).with_name("icon.svg")))
        self.get_style_context().add_class("revoice")
        self.connect("delete-event", self.on_close)
        self.connect("key-press-event", self.on_key)
        self.sidebar_collapsed = False
        self.sidebar_labels = []
        self._sidebar_progress = 1.0
        self._sidebar_width = SIDEBAR_EXPANDED
        self._sidebar_tick = 0
        self.make_titlebar()
        self.dashboard = Gtk.Overlay()
        self.add(self.dashboard)
        self.shell = box(False, name="revoice-shell")
        self.dashboard.add(self.shell)
        self.sidebar = box(name="navigation")
        self.sidebar.set_size_request(SIDEBAR_EXPANDED, -1)
        self.shell.pack_start(self.sidebar, False, False, 0)
        self.pages = Gtk.Stack()
        self.pages.set_name("canvas")
        self.pages.set_margin_end(8)
        self.pages.set_margin_bottom(8)
        self.pages.set_transition_type(Gtk.StackTransitionType.CROSSFADE)
        self.pages.set_transition_duration(145)
        self.shell.pack_start(self.pages, True, True, 0)
        self.nav = {}
        self.make_sidebar()
        self.make_overview()
        self.make_history()
        self.make_dictionary()
        self.make_settings()
        self.show_all()
        self.refresh_status()
        self.refresh_recent()
        self.sync_clear_buttons()
        self.navigate("overview")

    def make_titlebar(self):
        titlebar = Gtk.HeaderBar()
        titlebar.set_name("revoice-titlebar")
        titlebar.set_show_close_button(False)
        titlebar.set_has_subtitle(False)
        titlebar.set_custom_title(Gtk.Box())
        toggle = self.icon_button("sidebar", "Collapse sidebar", self.toggle_sidebar)
        self.sidebar_toggle = toggle
        titlebar.pack_start(toggle)
        controls = box(False)
        controls.pack_start(self.icon_button("minimize", "Minimize", self.iconify), False, False, 0)
        maximize = self.icon_button("maximize", "Maximize", self.toggle_maximize)
        controls.pack_start(maximize, False, False, 0)
        close = self.icon_button("close", "Close window", self.close)
        close.get_style_context().add_class("titlebar-close")
        controls.pack_start(close, False, False, 0)
        titlebar.pack_end(controls)
        self.connect("notify::is-maximized", self.update_maximize, maximize)
        self.titlebar = titlebar
        titlebar_layer = Gtk.Overlay()
        titlebar_layer.add(titlebar)
        self.titlebar_backdrop = self.settings_backdrop()
        self.titlebar_backdrop.set_name("settings-titlebar-backdrop")
        self.titlebar_backdrop.set_no_show_all(True)
        titlebar_layer.add_overlay(self.titlebar_backdrop)
        self.set_titlebar(titlebar_layer)

    def icon_button(self, glyph, name, callback):
        control = Gtk.Button()
        control.set_relief(Gtk.ReliefStyle.NONE)
        control.add(Icon(glyph, 16, INK))
        control.set_tooltip_text(name)
        control.get_accessible().set_name(name)
        control.connect("clicked", lambda _: callback())
        return control

    def update_maximize(self, _window, _property, control):
        icon = control.get_child()
        icon.name = "restore" if self.is_maximized() else "maximize"
        icon.queue_draw()
        name = "Restore window" if self.is_maximized() else "Maximize"
        control.set_tooltip_text(name)
        control.get_accessible().set_name(name)

    def toggle_maximize(self):
        if self.is_maximized():
            self.unmaximize()
        else:
            self.maximize()

    @property
    def sidebar_animating(self):
        return bool(self._sidebar_tick)

    def _set_sidebar_labels_visible(self, visible):
        for item in self.sidebar_labels:
            item.set_no_show_all(not visible)
            item.set_visible(visible)

    def _apply_sidebar_progress(self, progress):
        self._sidebar_progress = max(0.0, min(1.0, float(progress)))
        width = round(SIDEBAR_COLLAPSED + (SIDEBAR_EXPANDED - SIDEBAR_COLLAPSED) * self._sidebar_progress)
        if width != self._sidebar_width:
            self._sidebar_width = width
            self.sidebar.set_size_request(width, -1)
        alpha = max(0.0, min(1.0, (self._sidebar_progress - 0.35) / 0.60))
        for item in self.sidebar_labels:
            item.set_opacity(alpha)
        self.sidebar_detail_clip.set_height_scale(self._sidebar_progress / 0.65)

    def toggle_sidebar(self):
        self.sidebar_collapsed = not self.sidebar_collapsed
        name = "Expand sidebar" if self.sidebar_collapsed else "Collapse sidebar"
        self.sidebar_toggle.set_tooltip_text(name)
        self.sidebar_toggle.get_accessible().set_name(name)
        target = 0.0 if self.sidebar_collapsed else 1.0
        if self._sidebar_tick:
            self.sidebar.remove_tick_callback(self._sidebar_tick)
            self._sidebar_tick = 0
        if not self.get_mapped() or not self.get_settings().props.gtk_enable_animations:
            self._set_sidebar_labels_visible(not self.sidebar_collapsed)
            self._apply_sidebar_progress(target)
            return
        if not self.sidebar_collapsed:
            self._set_sidebar_labels_visible(True)
        start = self._sidebar_progress
        distance = abs(target - start)
        if distance <= 0.0:
            self._set_sidebar_labels_visible(not self.sidebar_collapsed)
            self._apply_sidebar_progress(target)
            return
        duration_us = max(1, round(SIDEBAR_ANIMATION_MS * 1000 * distance))
        clock = self.sidebar.get_frame_clock()
        start_time = clock.get_frame_time() if clock else None

        def step(_widget, frame_clock):
            nonlocal start_time
            now = frame_clock.get_frame_time()
            if start_time is None:
                start_time = now
            u = min(1.0, max(0.0, (now - start_time) / duration_us))
            eased = 1.0 - (1.0 - u) ** 3
            self._apply_sidebar_progress(start + (target - start) * eased)
            if u >= 1.0:
                if self.sidebar_collapsed:
                    self._set_sidebar_labels_visible(False)
                self._sidebar_tick = 0
                return False
            return True

        self._sidebar_tick = self.sidebar.add_tick_callback(step)

    def make_sidebar(self):
        brand = pad(box(False, 0), 23, 15, 26, 17)
        icon = Gtk.Image.new_from_file(str(Path(__file__).with_name("icon.svg")))
        from gi.repository import GdkPixbuf
        icon.set_from_pixbuf(GdkPixbuf.Pixbuf.new_from_file_at_scale(str(Path(__file__).with_name("icon.svg")), 28, 28, True))
        brand.pack_start(icon, False, False, 0)
        title = label("Revoice", "brand-name")
        title.set_margin_start(10)
        self.sidebar_labels.append(title)
        brand.pack_start(SidebarClip(title), True, True, 0)
        self.sidebar.pack_start(brand, False, False, 0)
        nav = pad(box(spacing=4), 0, 10, 0, 10)
        for key, title, glyph in [("overview", "Dictate", "mic"), ("history", "Library", "history"),
                                  ("dictionary", "Dictionary", "book"),
                                  ("settings", "Settings", "settings")]:
            control = Gtk.Button()
            control.set_name("nav-button")
            content = box(False, 0)
            content.pack_start(Icon(glyph, 19, INK), False, False, 0)
            item = label(title)
            item.set_margin_start(11)
            self.sidebar_labels.append(item)
            content.pack_start(SidebarClip(item), True, True, 0)
            control.set_tooltip_text(title)
            control.get_accessible().set_name(title)
            control.add(content)
            control.connect("clicked", lambda _, page=key: self.navigate(page))
            self.nav[key] = control
            if key == "settings":
                self.sidebar.pack_end(pad(control, 0, 10, 10, 10), False, False, 0)
            else:
                nav.pack_start(control, False, False, 0)
        self.sidebar.pack_start(nav, False, False, 0)
        self.recent = box(spacing=2)
        self.sidebar_labels.append(self.recent)
        self.sidebar.pack_start(pad(SidebarClip(self.recent), 26, 10, 0, 10), False, False, 0)
        status_card = pad(Gtk.Button(), 0, 10, 4, 10)
        status_card.set_name("sidebar-footer")
        status_card.connect("clicked", lambda _: self.open_settings("speech"))
        self.provider_button = status_card
        status_inner = pad(box(False, 0), 10, 12, 10, 12)
        self.side_dot = StatusDot(False)
        self.side_dot.set_valign(Gtk.Align.CENTER)
        status_inner.pack_start(self.side_dot, False, False, 0)
        detail = box(spacing=2)
        detail.set_margin_start(10)
        self.sidebar_labels.append(detail)
        self.side_provider = label("Codex", "footer-title")
        self.side_status = label("Sign in to Codex", "footer-desc")
        detail.pack_start(self.side_provider, False, False, 0)
        detail.pack_start(self.side_status, False, False, 0)
        self.sidebar_detail_clip = SidebarClip(detail, keep_height=False)
        status_inner.pack_start(self.sidebar_detail_clip, True, True, 0)
        status_card.add(status_inner)
        self.sidebar.pack_end(status_card, False, False, 0)

    def refresh_recent(self):
        for child in self.recent.get_children():
            child.destroy()
        if not self.store.history:
            return
        self.recent.pack_start(pad(label("Recent", "recent-title"), 0, 0, 6, 12), False, False, 0)
        for entry in self.store.history[:4]:
            row = box(False)
            item = Gtk.Button()
            item.set_name("recent-entry")
            text = entry["text"]
            words = label(" ".join(text.split()), "recent-text")
            words.set_ellipsize(Pango.EllipsizeMode.END)
            words.set_max_width_chars(18)
            line = box(spacing=3)
            line.pack_start(words, False, False, 0)
            line.pack_start(label(small_time(entry.get("at")), "recent-time"), False, False, 0)
            item.add(line)
            item.set_tooltip_text("Open in editor")
            item.connect("clicked", lambda _, value=text: self.edit_transcript(value))
            row.pack_start(item, True, True, 0)
            copy = self.icon_button("copy", "Copy transcript", lambda value=text: self.copy_recent(value))
            copy.set_name("recent-copy")
            copy.get_child().color = icon_rgb(self.store.settings)
            copy.set_valign(Gtk.Align.CENTER)
            row.pack_end(copy, False, False, 0)
            self.recent.pack_start(row, False, False, 0)
        for child in self.recent.get_children():
            child.show_all()

    def copy_recent(self, text):
        if self.app.copy(text):
            self.feedback("Transcript copied.")

    def edit_transcript(self, text):
        if self.app.state != "idle":
            self.navigate("overview")
            return
        self.app.last_text = text
        self.draft_revision += 1
        self.draft_cleared = False
        self.navigate("overview")
        self.feedback("")
        self.home.grab_focus()

    def page(self, name):
        scroller = Gtk.ScrolledWindow()
        scroller.set_policy(Gtk.PolicyType.NEVER, Gtk.PolicyType.AUTOMATIC)
        content = pad(box(spacing=22), 30, 36, 30, 36)
        viewport = Gtk.Viewport()
        viewport.set_shadow_type(Gtk.ShadowType.NONE)
        viewport.set_name("content")
        viewport.add(content)
        scroller.add(viewport)
        self.pages.add_named(scroller, name)
        return content

    def make_overview(self):
        self.home = LocalView("home", self.home_action, appearance=web_appearance(self.store.settings))
        self.pages.add_named(self.home, "overview")

    def update_meter(self, level):
        if self.current == "overview" and self.home.get_mapped() and self.home.loaded:
            self.home.evaluate_javascript(f"window.updateMeter({level:.3f})", -1)

    def home_action(self, action, value):
        if action == "record":
            self.record_action(None)
        elif action == "shortcut":
            self.shortcut_dialog()
        elif action == "device" and isinstance(value, str):
            self.source_combo.set_active_id(value, notify=True)
        elif action == "cancel" and self.app.state != "idle":
            self.app.cancel()
        elif action == "clear":
            self.draft_cleared = True
            self.app.last_text = ""
        elif action == "clean" and isinstance(value, str) and self.app.state == "idle":
            cleaned = clean_transcript(value)
            self.home.evaluate_javascript(
                f"window.showCleanup({json.dumps(value)}, {json.dumps(cleaned)})", -1,
            )
        elif action == "copy" and isinstance(value, str) and value.strip():
            if self.app.copy(value):
                self.home.evaluate_javascript("window.copyConfirmed()", -1)
        elif action == "mode" and isinstance(value, str) and value in MODES and self.app.state == "idle":
            if self.save("gemini_mode", value):
                self.refresh_home()
        elif action == "language" and isinstance(value, str):
            self.language_combo.set_active_id(value, notify=True)
        elif action == "polish" and isinstance(value, bool):
            self.toggle_polish(value, open_on_missing=True)

    def visible_transcript(self):
        if self.app.state != "idle":
            return self.app.live_text
        if self.draft_cleared:
            return ""
        return self.app.last_text or (self.store.history[0].get("text", "") if self.store.history else "")

    def refresh_home(self):
        ready = self.app.ready
        idle = self.app.state == "idle"
        if self.recent.get_sensitive() != idle and self.current == "history":
            self.refresh_history()
        self.recent.set_sensitive(idle)
        self.home.render({
            "state": self.app.state,
            "ready": ready,
            "revision": self.draft_revision,
            "device": self.store.settings["device"],
            "devices": self.source_combo.choices(),
            "reducedMotion": not self.get_settings().props.gtk_enable_animations,
            "keys": self.app.shortcut_label.split("+") if self.app.shortcut_label else [],
            "hold": self.app.shortcut_can_hold and self.store.settings["hold"],
            "description": self.shortcut_description,
            "appearance": web_appearance(self.store.settings),
            "language": self.store.settings["language"],
            "languages": self.desktop_languages,
            "provider": PROVIDER_NAMES[self.store.settings["provider"]],
            "mode": self.store.settings["gemini_mode"],
            "polishing": getattr(self.app, "polishing", False),
            "polish": bool(self.store.settings["polish_enabled"]),
            "polishProvider": polish.PROVIDERS[self.store.settings["polish_provider"]][0],
            "polishModel": self.store.settings["polish_model"],
            "text": self.visible_transcript(),
            "feedback": self.feedback_message,
            "error": self.feedback_error,
        })

    def make_history(self):
        page = self.page("history")
        mast = box(False, 12)
        mast.pack_start(header(
            "Library",
            f"Text is kept on this device for {HISTORY_DAYS} days. Audio is never saved.",
        ), True, True, 0)
        self.clear_library_btn = button("Clear library", lambda _: self.confirm_clear(), "secondary", "trash")
        self.clear_library_btn.set_valign(Gtk.Align.START)
        mast.pack_start(self.clear_library_btn, False, False, 0)
        page.pack_start(mast, False, False, 0)

        toolbar = box(False, 12)
        self.search = Gtk.SearchEntry()
        self.search.set_name("library-search")
        self.search.set_placeholder_text("Search transcripts…")
        self.search.connect("search-changed", lambda _: self.refresh_history())
        toolbar.pack_start(self.search, True, True, 0)
        stats_box = box(False, name="stats-pill")
        stats_box.set_valign(Gtk.Align.CENTER)
        self.library_count = label("", "subtle")
        stats_box.pack_start(self.library_count, False, False, 0)
        toolbar.pack_end(stats_box, False, False, 0)
        page.pack_start(toolbar, False, False, 0)

        self.history_list = box(spacing=0)
        page.pack_start(self.history_list, False, False, 0)

    def make_dictionary(self):
        page = self.page("dictionary")
        page.pack_start(header("Dictionary", "Fix recurring mistakes in names and phrases before Revoice saves or pastes a transcript."), False, False, 0)
        form = box(spacing=12)
        fields = box(False, 12)
        self.heard = Gtk.Entry()
        self.corrected = Gtk.Entry()
        for entry, title, example in ((self.heard, "When you see", "re voice"),
                                      (self.corrected, "Replace with", "Revoice")):
            column = box(spacing=7)
            entry.set_width_chars(10)
            entry.set_max_length(100)
            entry.set_placeholder_text(example)
            entry.get_accessible().set_name(title)
            entry.connect("activate", lambda _: self.save_term())
            entry.connect("changed", lambda _: self.validate_term())
            column.pack_start(label(title, "row-title"), False, False, 0)
            column.pack_start(entry, False, False, 0)
            fields.pack_start(column, True, True, 0)
        self.add_term = button("Add rule", lambda _: self.save_term(), "action")
        self.add_term.set_valign(Gtk.Align.END)
        fields.pack_end(self.add_term, False, False, 0)
        self.cancel_term = button("Cancel", lambda _: self.reset_term(), "minimal")
        self.cancel_term.set_valign(Gtk.Align.END)
        self.cancel_term.set_no_show_all(True)
        self.cancel_term.get_child().show_all()
        fields.pack_end(self.cancel_term, False, False, 0)
        form.pack_start(fields, False, False, 0)
        self.term_note = label("", "subtle", True)
        form.pack_start(self.term_note, False, False, 0)
        page.pack_start(form, False, False, 0)
        self.editing_term = None
        self.term_list = box()
        page.pack_start(self.term_list, False, False, 0)
        self.validate_term()
        self.refresh_terms()

    def reset_term(self):
        self.editing_term = None
        self.cancel_term.hide()
        self.heard.set_text("")
        self.corrected.set_text("")
        self.heard.grab_focus()

    def validate_term(self):
        source, target = self.heard.get_text().strip(), self.corrected.get_text().strip()
        terms = self.store.settings["dictionary"]
        match = next((key for key in terms if key.casefold() == source.casefold()), None)
        simple_set_text(self.add_term, "Update rule" if match or self.editing_term else "Add rule")
        self.add_term.set_sensitive(bool(source and target and terms.get(match) != target))
        self.term_note.set_name("subtle")
        self.term_note.set_text("Rules match whole phrases, ignore capitalization and stay on this device.")
        if self.editing_term and match and self.editing_term != match:
            self.term_note.set_text("A rule already exists for that phrase.")
            self.add_term.set_sensitive(False)
        return match

    def save_term(self, remove=None):
        match = self.validate_term()
        previous = self.store.settings["dictionary"]
        terms = previous.copy()
        if remove is not None:
            terms.pop(remove)
        else:
            if not self.add_term.get_sensitive():
                return
            terms.pop(self.editing_term or match, None)
            terms[self.heard.get_text().strip()] = self.corrected.get_text().strip()
        try:
            self.store.set("dictionary", terms)
        except OSError:
            self.store.settings["dictionary"] = previous
            self.term_note.set_name("status-error")
            self.term_note.set_text("Couldn’t save the dictionary. Check your settings folder permissions.")
            return
        if remove is None or remove == match or remove == self.editing_term:
            self.reset_term()
        self.validate_term()
        self.refresh_terms()

    def refresh_terms(self):
        terms = self.store.settings["dictionary"]
        for child in self.term_list.get_children():
            child.destroy()
        if terms:
            self.term_list.pack_start(pad(label("Saved rules", "panel-title-large"), 12, 0, 10, 0), False, False, 0)
        for source, target in sorted(terms.items(), key=lambda pair: pair[0].casefold()):
            item = box(False, 12, "rule")
            for value in (source, target):
                phrase = label(value, "row-title", True)
                phrase.set_width_chars(12)
                item.pack_start(phrase, True, True, 0)
            def edit(_, before=source, after=target):
                self.editing_term = before
                self.cancel_term.show()
                self.heard.set_text(before)
                self.corrected.set_text(after)
                self.corrected.grab_focus()
            item.pack_end(button("Remove", lambda _, key=source: self.save_term(key), "minimal", "trash",
                                 color=icon_rgb(self.store.settings)), False, False, 0)
            item.pack_end(button("Edit", edit, "minimal"), False, False, 0)
            self.term_list.pack_start(item, False, False, 0)
        self.term_list.show_all()

    def make_settings(self):
        self.settings_layer = Gtk.Overlay()
        self.dashboard.add_overlay(self.settings_layer)
        self.settings_layer.add(self.settings_backdrop())

        panel = pad(Gtk.EventBox(), 24, 28, 28, 28)
        panel.set_name("settings-dialog")
        self.settings_layer.add_overlay(panel)
        shell = box(False)
        panel.add(shell)
        rail = box(name="settings-rail")
        rail.set_size_request(214, -1)
        rail.pack_start(pad(label("Settings", "settings-title"), 24, 16, 16, 20), False, False, 0)
        shell.pack_start(rail, False, False, 0)
        pane = Gtk.Overlay()
        shell.pack_start(pane, True, True, 0)
        right = box()
        pane.add(right)
        self.settings_close = self.icon_button("close", "Close settings", self.close_settings)
        self.settings_close.set_name("settings-close")
        self.settings_close.set_halign(Gtk.Align.END)
        self.settings_close.set_valign(Gtk.Align.START)
        pane.add_overlay(pad(self.settings_close, 12, 12, 0, 0))
        self.settings_pages = Gtk.Stack()
        right.pack_start(self.settings_pages, True, True, 0)
        self.settings_nav = {}
        for key, title, glyph in (
            ("speech", "Accounts", "key"),
            ("general", "Dictation", "mic"),
            ("polish", "AI polish", "sparkle"),
            ("appearance", "Appearance", "look"),
            ("history", "Privacy & Library", "history"),
        ):
            item = button(title, lambda _, selected=key: self.navigate_settings(selected), "minimal", glyph)
            item.set_name("nav-button")
            rail.pack_start(pad(item, 0, 10, 3, 10), False, False, 0)
            self.settings_nav[key] = item
        rail_foot = pad(box(spacing=2), 0, 20, 18, 20)
        rail_foot.pack_start(label("Revoice", "rail-foot-title"), False, False, 0)
        version = label(f"Version {VERSION}", "rail-foot")
        version.set_max_width_chars(22)
        rail_foot.pack_start(version, False, False, 0)
        rail.pack_end(rail_foot, False, False, 0)

        # Accounts
        page = self.settings_page(
            "speech", "Accounts",
            "Choose where to send your next recording.",
        )
        self.accounts = {}
        cards = box(spacing=12)
        providers = group()
        self.agy_check = 0
        self.agy_usage = ""

        def provider_changed():
            self.refresh_status()
            self.check_agy_account()

        self.provider_combo = self.combo(
            [("codex", "Codex"), ("gemini_web", "Gemini Web"),
             ("agy", "Antigravity CLI"), ("gemini", "Gemini API")],
            "provider", provider_changed)
        self.provider_hint = row(providers, "Voice typing", "Choose a provider.", self.provider_combo, "mic")
        cards.pack_start(providers, False, False, 0)
        self.provider_panels = Gtk.Stack(homogeneous=False)
        cards.pack_start(self.provider_panels, False, False, 0)
        web_panel = group()

        def open_web(widget):
            from .gemini_web import open_login
            try:
                process = open_login()
            except (OSError, ValueError) as error:
                self.feedback(str(error), error=True)
                return
            widget.set_sensitive(False)
            self.web_note.set_text("Sign in to Gemini in the new Chrome window. Close that window when you’re done.")

            def finished():
                if process.poll() is None:
                    return True
                widget.set_sensitive(True)
                self.refresh_status()
                return False

            GLib.timeout_add(750, finished)

        self.web_note = row(web_panel, "Gemini Web · Experimental",
                            "Use a separate Chrome profile.", button("Open Gemini", open_web, "action"))
        self.provider_panels.add_named(web_panel, "gemini_web")
        agy_panel = group()

        def connect_agy(_, manual=False):
            self.agy_check += 1
            login_controls.set_sensitive(False)
            self.provider_combo.set_sensitive(False)
            self.agy_note.set_text("Follow the prompts in the terminal and browser. Keep the terminal open until sign-in finishes.")

            def finish(values, error):
                login_controls.set_sensitive(True)
                self.provider_combo.set_sensitive(True)
                if error:
                    self.save("agy_connected", False)
                    self.refresh_status()
                    self.agy_note.set_text(error)
                    return False
                try:
                    self.store.update(values)
                except OSError:
                    self.feedback("Couldn’t save the Antigravity connection.", error=True)
                    return False
                self.provider_combo.set_active_id("agy")
                self.refresh_status()
                self.check_agy_account()
                self.feedback("Antigravity signed in.")
                return False

            def authorize():
                try:
                    values = agy.login(manual=manual)
                except ValueError as error:
                    GLib.idle_add(finish, None, str(error))
                else:
                    GLib.idle_add(finish, values, "")

            threading.Thread(target=authorize, daemon=True).start()

        login_controls = box(False, 6)
        login_controls.pack_start(button("Use a code", lambda btn: connect_agy(btn, True)), False, False, 0)
        login_controls.pack_start(button("Connect Antigravity", connect_agy, "action"), False, False, 0)
        self.agy_actions = Gtk.Stack(homogeneous=False)
        self.agy_actions.add_named(login_controls, "login")
        self.agy_actions.add_named(button("Refresh usage", lambda _: self.check_agy_account()), "usage")
        self.agy_note = row(agy_panel, "Antigravity CLI", "Connect your CLI account.", self.agy_actions)
        self.provider_panels.add_named(agy_panel, "agy")
        gemini_panel = group()
        key = Gtk.Entry(visibility=False, placeholder_text="Gemini API key")
        key.set_input_purpose(Gtk.InputPurpose.PASSWORD)
        key.get_accessible().set_name("Gemini API key")
        key.set_width_chars(15)

        def save_key(_, remove=False):
            value = "" if remove else key.get_text().strip()
            if not remove and (not value or not value.isascii() or not value.isprintable()):
                self.feedback("Enter a valid Gemini API key.", error=True)
                return
            controls.set_sensitive(False)

            def finish(error):
                controls.set_sensitive(True)
                if error:
                    self.feedback(error, error=True)
                    return False
                key.set_text("")
                self.refresh_status()
                self.check_polish_key()
                message = "Gemini key saved for this session." if polish.session_only() else "Gemini key saved."
                self.feedback("Gemini key removed." if remove else message)
                return False

            def update():
                try:
                    polish.gemini_key(value)
                except ValueError as error:
                    GLib.idle_add(finish, str(error))
                else:
                    GLib.idle_add(finish, "")

            threading.Thread(target=update, daemon=True).start()

        controls = box(False, 6)
        controls.pack_start(key, True, True, 0)
        controls.pack_start(button("Save", save_key), False, False, 0)
        controls.pack_start(button("Remove", lambda btn: save_key(btn, True)), False, False, 0)
        key.connect("activate", save_key)
        storage = "This session only." if polish.session_only() else "Saved in your keyring."
        row(gemini_panel, "Gemini API key", storage + " Shared with Gemini AI polish.", controls)
        self.provider_panels.add_named(gemini_panel, "gemini")
        self.provider_panels.add_named(self.account_card("codex"), "codex")
        page.pack_start(cards, False, False, 0)

        self.make_polish_settings()

        # Dictation
        page = self.settings_page("general", "Dictation", "How you start dictating, what Revoice listens to, and where the words go.")
        shortcut_card = box(name="shortcut-hero")
        shortcut_top = pad(box(False, 14), 16, 18, 16, 18)
        shortcut_icon = box(False, name="section-icon")
        shortcut_icon.set_size_request(42, 42)
        shortcut_icon.set_valign(Gtk.Align.START)
        shortcut_icon.pack_start(Icon("keys", 19, INK), True, True, 0)
        shortcut_top.pack_start(shortcut_icon, False, False, 0)

        shortcut_body = box(spacing=7)
        shortcut_head = box(False, 8)
        shortcut_head.pack_start(label("Global shortcut", "row-title"), False, False, 0)
        self.shortcut_backend_pill = label(shortcut_backend_name(getattr(self.app, "shortcuts", None)), "backend-pill")
        self.shortcut_backend_pill.set_valign(Gtk.Align.CENTER)
        shortcut_head.pack_start(self.shortcut_backend_pill, False, False, 0)
        shortcut_body.pack_start(shortcut_head, False, False, 0)
        self.shortcut_keys_box = box(False, 5)
        shortcut_body.pack_start(self.shortcut_keys_box, False, False, 0)
        self.settings_shortcut = label("", "subtle", True)
        shortcut_body.pack_start(self.settings_shortcut, False, False, 0)
        shortcut_top.pack_start(shortcut_body, True, True, 0)

        change_btn = button("Change shortcut", lambda _: self.shortcut_dialog(), "secondary")
        change_btn.set_valign(Gtk.Align.CENTER)
        shortcut_top.pack_end(change_btn, False, False, 0)
        shortcut_card.pack_start(shortcut_top, False, False, 0)
        row(shortcut_card, "Hold and double-press",
            "Hold to talk, double-press for hands-free. Off means tap to start, tap to stop.",
            self.switch("hold", self.refresh_shortcut), "wave")

        listening_box = group()
        self.desktop_languages = [("", "Auto-detect"), ("en", "English"), ("bn", "Bengali"), ("hi", "Hindi"),
                             ("fr", "French"), ("de", "German"), ("es", "Spanish"), ("ta", "Tamil"),
                             ("te", "Telugu"), ("ja", "Japanese"), ("ko", "Korean"), ("zh", "Chinese"),
                             ("ar", "Arabic"), ("pt", "Portuguese"), ("it", "Italian"), ("ur", "Urdu")]
        self.language_combo = self.combo(self.desktop_languages, "language", self.refresh_home)
        self.source_combo = self.combo([("", "System default"), *sources()], "device", self.refresh_home)
        mic_controls = box(False, 6)
        mic_controls.pack_start(self.source_combo, False, False, 0)
        refresh_mics = Gtk.Button()
        refresh_mics.get_style_context().add_class("secondary")
        refresh_mics.set_tooltip_text("Refresh audio input devices")
        refresh_mics.get_accessible().set_name("Refresh audio input devices")
        refresh_mics.add(Icon("refresh", 15, INK))
        refresh_mics.connect("clicked", lambda _: self.refresh_sources())
        mic_controls.pack_start(refresh_mics, False, False, 0)
        row(listening_box, "Microphone", "Use the default audio input or choose a specific device.", mic_controls, "mic")
        row(listening_box, "Spoken language", "Hint a primary language for better accuracy, or auto-detect.", self.language_combo, "globe")
        page.pack_start(self.named_group("INPUT", listening_box), False, False, 0)

        page.pack_start(shortcut_card, False, False, 0)
        output = group()
        row(output, "Paste into the focused app",
            "Off keeps text in Revoice. Turn on to paste into the original field if focus stays there.",
            self.switch("auto_paste", lambda: self.refresh_status()), "clipboard")
        row(output, "Paste key", "Automatic uses Ctrl+Shift+V in known terminals.",
            self.combo([("auto", "Automatic"), ("regular", "Ctrl+V"), ("terminal", "Ctrl+Shift+V")], "paste_key"), "terminal")
        page.pack_start(self.named_group("OUTPUT", output), False, False, 0)

        # Privacy & Library
        page = self.settings_page("history", "Privacy & Library", "What Revoice keeps on this computer, and for how long.")
        data = group()
        row(data, "Keep a text library",
            f"Saves the words for {HISTORY_DAYS} days, up to 150 texts.",
            self.switch("save_history"), "history")
        self.settings_clear_btn = button("Clear…", lambda _: self.confirm_clear(), "secondary")
        row(data, "Clear library", "Remove every saved transcript now.",
            self.settings_clear_btn, "trash")
        page.pack_start(self.named_group("LIBRARY", data), False, False, 0)
        facts = group()
        row(facts, "Recordings are never saved", "Audio stays in memory while you dictate and is dropped afterwards.", None, "mic")
        row(facts, "Sign-ins stay where they are", "Revoice stores the path to your Codex sign-in. API keys use the keyring when available.", None, "key")
        page.pack_start(self.named_group("PRIVACY", facts), False, False, 0)

        page = self.settings_page(
            "appearance", "Appearance",
            "Pick a look, then fine-tune text, layout, and the floating dictation pill.",
        )
        self.appearance_chips = {}
        self.theme_previews = {}
        self.accent_swatches = {}
        self.preset_swatches = {}

        # 1. Live preview — every choice below updates this card instantly.
        preview_card = box(False, 16, "pill-preview-card")
        preview_left = pad(box(spacing=8), 18, 8, 18, 20)
        preview_left.pack_start(label("Dictation", "appearance-preview"), False, False, 0)
        self.appearance_note = label(self.pill_caption(), "muted", True)
        preview_left.pack_start(self.appearance_note, False, False, 0)
        preview_tags = box(False, 8)
        self.preview_theme_tag = label("", "preview-badge")
        preview_tags.pack_start(self.preview_theme_tag, False, False, 0)
        preview_left.pack_start(preview_tags, False, False, 0)
        preview_card.pack_start(preview_left, True, True, 0)
        stage = box(False, name="preview-stage")
        stage.set_valign(Gtk.Align.CENTER)
        self.pill_preview = PillPreview()
        self.pill_preview.set_valign(Gtk.Align.CENTER)
        stage.pack_start(self.pill_preview, True, True, 0)
        preview_card.pack_end(pad(stage, 14, 16, 14, 4), False, False, 0)
        page.pack_start(preview_card, False, False, 0)

        # 2. Quick looks — one-click presets, with Reset in the section header.
        presets_flow = Gtk.FlowBox()
        presets_flow.set_selection_mode(Gtk.SelectionMode.NONE)
        presets_flow.set_column_spacing(8)
        presets_flow.set_row_spacing(8)
        presets_flow.set_max_children_per_line(6)
        for preset_id, preset_name, preset_vals in APPEARANCE_PRESETS:
            chip = Gtk.Button()
            chip.set_name("preset-chip")
            inner = box(False, 7)
            dot = Swatch(accent_rgb(preset_vals["accent"], preset_vals["tone"] in DARK_TONES_ORDERED))
            dot.set_valign(Gtk.Align.CENTER)
            self.preset_swatches[preset_id] = dot
            inner.pack_start(dot, False, False, 0)
            inner.pack_start(label(preset_name), False, False, 0)
            chip.add(inner)
            chip.set_tooltip_text(f"Apply the {preset_name} look")
            chip.connect("clicked", lambda _b, values=preset_vals: self.apply_preset(values))
            presets_flow.add(chip)
        reset_btn = button("Reset to default", lambda _: self.reset_appearance(), "minimal", "reset")
        reset_btn.set_tooltip_text("Restore default appearance settings")
        page.pack_start(self.named_group("QUICK LOOKS", presets_flow, reset_btn), False, False, 0)

        # 3. Theme gallery
        theme_stack = box(spacing=14)
        tone_chips = {}
        for sub_title, group_tones in (("Light", LIGHT_TONES), ("Dark", DARK_TONES_ORDERED)):
            sub_block = box(spacing=8)
            sub_block.pack_start(label(sub_title, "theme-subhead"), False, False, 0)
            theme_flow = Gtk.FlowBox()
            theme_flow.set_selection_mode(Gtk.SelectionMode.NONE)
            theme_flow.set_column_spacing(10)
            theme_flow.set_row_spacing(10)
            theme_flow.set_min_children_per_line(4)
            theme_flow.set_max_children_per_line(4)
            theme_flow.set_homogeneous(True)
            for tone_key in group_tones:
                card_btn = Gtk.Button()
                card_btn.set_name("theme-card")
                card_btn.set_tooltip_text(TONE_LABELS[tone_key])
                inner = box(spacing=7)
                thumb = ThemePreview(tone_preview_colors(tone_key, self.store.settings["accent"]))
                thumb.set_halign(Gtk.Align.CENTER)
                self.theme_previews[tone_key] = thumb
                inner.pack_start(thumb, False, False, 0)
                caption = label(TONE_LABELS[tone_key])
                caption.set_halign(Gtk.Align.CENTER)
                inner.pack_start(caption, False, False, 0)
                card_btn.add(inner)
                card_btn.connect("clicked", lambda _b, selected=tone_key: self.choose_appearance("tone", selected))
                tone_chips[tone_key] = card_btn
                theme_flow.add(card_btn)
            sub_block.pack_start(theme_flow, False, False, 0)
            theme_stack.pack_start(sub_block, False, False, 0)
        self.appearance_chips["tone"] = tone_chips
        theme_panel = group()
        theme_panel.pack_start(pad(theme_stack, 14, 16, 16, 16), False, False, 0)
        advanced = Gtk.Expander(label="Customize colors and layout")
        custom = box(spacing=16)
        advanced.add(custom)
        custom.pack_start(self.named_group("THEME", theme_panel), False, False, 0)

        # 4. Accent colour
        accent_panel = group()
        accent_flow = Gtk.FlowBox()
        accent_flow.set_selection_mode(Gtk.SelectionMode.NONE)
        accent_flow.set_column_spacing(8)
        accent_flow.set_row_spacing(8)
        accent_flow.set_min_children_per_line(4)
        accent_flow.set_max_children_per_line(4)
        accent_flow.set_homogeneous(True)
        accent_chips = {}
        for accent_key in ACCENTS:
            chip = Gtk.Button()
            chip.set_name("accent-chip")
            content = box(False, 7)
            dot = Swatch(accent_rgb(accent_key, is_dark(self.store.settings)))
            dot.set_valign(Gtk.Align.CENTER)
            self.accent_swatches[accent_key] = dot
            content.pack_start(dot, False, False, 0)
            content.pack_start(label(ACCENT_LABELS[accent_key]), False, False, 0)
            chip.add(content)
            chip.connect("clicked", lambda _b, selected=accent_key: self.choose_appearance("accent", selected))
            accent_chips[accent_key] = chip
            accent_flow.add(chip)
        self.appearance_chips["accent"] = accent_chips
        accent_panel.pack_start(pad(accent_flow, 14, 16, 14, 16), False, False, 0)
        custom.pack_start(self.named_group("ACCENT", accent_panel, hint="Switches, highlights, and the record button"), False, False, 0)

        # 5. Text
        text_panel = group()
        self.choice_row(text_panel, "Text size", "Scales the interface and transcripts together.",
                        "text_size", (("compact", "Small"), ("regular", "Regular"), ("large", "Large")), icon="look")
        self.choice_row(text_panel, "Reading face", "Typeface used for dictated text.",
                        "reading_face", (("book", "Book"), ("sans", "Sans"), ("mono", "Mono")), icon="clipboard")
        page.pack_start(self.named_group("TEXT", text_panel), False, False, 0)

        # 6. Layout
        layout_panel = group()
        self.choice_row(layout_panel, "Density", "How much breathing room pages get.",
                        "density", (("compact", "Tight"), ("regular", "Regular"), ("roomy", "Roomy")), icon="sidebar")
        self.choice_row(layout_panel, "Corners", "Roundness of cards and controls.",
                        "corners", (("sharp", "Sharp"), ("soft", "Soft"), ("round", "Round")), icon="maximize")
        self.choice_row(layout_panel, "Borders", "Edge definition on cards and panels.",
                        "border_style", (("subtle", "Subtle"), ("crisp", "Crisp")), icon="copy")
        custom.pack_start(self.named_group("LAYOUT", layout_panel), False, False, 0)
        page.pack_start(advanced, False, False, 0)

        # 7. Floating pill
        listening_pill = group()
        self.choice_row(listening_pill, "Position", "Screen edge where the pill floats.",
                        "pill_position", (("bottom", "Bottom"), ("top", "Top")), icon="arrow")
        self.choice_row(listening_pill, "Size", "Pill size while you speak.",
                        "pill_size", (("compact", "Compact"), ("regular", "Regular"), ("large", "Large")), icon="maximize")
        self.choice_row(listening_pill, "Finish", "Surface colour of the pill.",
                        "pill_surface", (("charcoal", "Black"), ("obsidian", "Jet"), ("paper", "Light"), ("tinted", "Slate"), ("frosted", "Frosted")), icon="look")
        self.choice_row(listening_pill, "Waveform", "Animation inside the pill.",
                        "waveform", (("bars", "Bars"), ("ink", "Ink"), ("ribbon", "Ribbon"), ("dots", "Dots")), icon="wave")
        self.live_pill_switch = self.switch("live_pill", self.on_live_pill_toggled)
        row(listening_pill, "Live words",
            "Grow the pill into a live transcript card while you speak.",
            self.live_pill_switch, "sparkle")
        page.pack_start(self.named_group("FLOATING PILL", listening_pill, hint="Shown while you dictate"), False, False, 0)

        self.settings_feedback = label("", "status-attention", True)
        self.settings_feedback_bar = box(False, name="settings-feedback")
        self.settings_feedback_bar.pack_start(pad(self.settings_feedback, 10, 14, 10, 14), True, True, 0)
        right.pack_end(pad(self.settings_feedback_bar, 0, 24, 16, 24), False, False, 0)
        self.settings_layer.show_all()
        self.settings_feedback_bar.set_no_show_all(True)
        self.settings_feedback_bar.hide()
        self.settings_layer.hide()
        self.settings_layer.set_no_show_all(True)
        self.navigate_settings("speech")
        self.apply_appearance()

    def make_polish_settings(self):
        page = self.settings_page(
            "polish", "AI polish",
            "Send finished text to a second provider for editing. Audio stays with your speech provider. "
            "Free Gemini requests may be reviewed. Avoid sensitive text.",
        )
        settings = self.store.settings
        fields = group()
        page.pack_start(fields, False, False, 0)
        self._syncing_polish = False
        enabled = Gtk.Switch(active=settings["polish_enabled"])
        self.polish_enabled_switch = enabled
        row(fields, "Polish after dictation",
            "Send the transcript for a second editing step. Turn this off to keep verbatim wording.",
            enabled)
        model = Gtk.Entry(text=settings["polish_model"], width_chars=24)
        url = Gtk.Entry(text=settings["polish_url"], placeholder_text="https://example.com/v1", width_chars=24)
        key = Gtk.Entry(visibility=False, placeholder_text="Leave blank to reuse", width_chars=24)
        key.set_input_purpose(Gtk.InputPurpose.PASSWORD)
        note = label("", "subtle", True)
        drafts = {}

        def choices(title, options, selected, changed=None):
            strip = box(False, 2, "segmented")
            buttons = {}
            def select(value):
                for name, chip in buttons.items():
                    style = chip.get_style_context()
                    if name == value:
                        style.add_class("active")
                    else:
                        style.remove_class("active")
                if changed:
                    changed(value)
            for value, caption in options:
                chip = Gtk.RadioButton.new_with_label_from_widget(next(iter(buttons.values()), None), caption)
                chip.set_mode(False)
                chip.set_name("choice-chip")
                strip.pack_start(chip, True, True, 0)
                buttons[value] = chip
            buttons[selected].set_active(True)
            buttons[selected].get_style_context().add_class("active")
            for name, chip in buttons.items():
                chip.connect("toggled", lambda widget, k=name: select(k) if widget.get_active() else None)
            row(fields, title, "", strip)
            return buttons

        current = settings["polish_provider"]

        def changed(name):
            nonlocal current
            drafts[current] = (model.get_text(), selected_effort())
            current = name
            _, _, suggested, default = polish.PROVIDERS[name]
            value, level = drafts.get(name, (suggested, default))
            model.set_text(value)
            efforts[level].set_active(True)
            custom_row.set_visible(name == "custom")
            key.set_text("")
            check_key()

        choices("Provider", [(k, v[0]) for k, v in polish.PROVIDERS.items()], current, changed)
        row(fields, "Base URL", "Include the API version.", url)
        custom_row = fields.get_children()[-1]
        custom_row.show_all()
        custom_row.set_no_show_all(True)
        custom_row.set_visible(current == "custom")
        url.connect("changed", lambda _: key.set_text(""))
        row(fields, "Model", "Enter the provider’s model ID.", model)
        efforts = choices("Reasoning effort", [(e, "None" if e == "none" else e.title()) for e in polish.EFFORTS],
                          settings["polish_effort"])
        efforts["none"].set_tooltip_text("Request no reasoning")
        efforts["auto"].set_tooltip_text("Use the provider default")
        def selected_effort():
            return next(k for k, chip in efforts.items() if chip.get_active())
        key_box = box(False, 6)
        key_box.pack_start(key, True, True, 0)
        key_box.pack_start(button("Forget", lambda _: run("forget"), "minimal"), False, False, 0)
        key_status = row(fields, "API key", "Checking keyring…", key_box)

        def check_key():
            name, base = current, url.get_text()
            if name == "custom":
                key_status.set_text("Keys are saved per base URL.")
                key.set_placeholder_text("Leave blank to reuse")
                return
            def display(saved):
                if name == current:
                    storage = "Available this session" if polish.session_only() else "Saved in your keyring"
                    key_status.set_text(storage if saved else "Enter a key for this provider.")
                    key.set_placeholder_text("Leave blank to reuse" if saved else "Enter API key")
                return False
            def lookup():
                try:
                    saved = bool(polish.credential(dict(polish_provider=name, polish_url=base)))
                except ValueError:
                    saved = False
                GLib.idle_add(display, saved)
            threading.Thread(target=lookup, daemon=True).start()

        self.check_polish_key = check_key
        editor = box(spacing=8)
        title = box(False)
        title.pack_start(label("Editing prompt", "row-title"), True, True, 0)
        prompt = Gtk.TextView(wrap_mode=Gtk.WrapMode.WORD_CHAR)
        prompt.set_left_margin(12)
        prompt.set_right_margin(12)
        prompt.set_top_margin(10)
        prompt.set_bottom_margin(10)
        buffer = prompt.get_buffer()
        buffer.set_text(settings["polish_prompt"] or polish.PROMPT)
        title.pack_end(button("Reset prompt", lambda _: buffer.set_text(polish.PROMPT), "minimal"), False, False, 0)
        editor.pack_start(title, False, False, 0)
        scroll = Gtk.ScrolledWindow()
        scroll.set_policy(Gtk.PolicyType.NEVER, Gtk.PolicyType.AUTOMATIC)
        scroll.set_shadow_type(Gtk.ShadowType.IN)
        scroll.set_min_content_height(140)
        scroll.add(prompt)
        editor.pack_start(scroll, False, False, 0)
        page.pack_start(editor, False, False, 0)
        actions = box(False, 8)
        actions.pack_end(button("Save changes", lambda _: run("save"), "action"), False, False, 0)
        actions.pack_end(button("Test with sample", lambda _: run("test")), False, False, 0)
        actions.pack_start(note, True, True, 0)
        page.pack_start(actions, False, False, 0)

        def run(action):
            instructions = buffer.get_text(*buffer.get_bounds(), False).strip()
            values = dict(polish_enabled=enabled.get_active(), polish_provider=current,
                          polish_url=url.get_text().strip() if current == "custom" else settings["polish_url"],
                          polish_model=model.get_text().strip(),
                          polish_effort=selected_effort(),
                          polish_prompt="" if instructions == polish.PROMPT else instructions)
            secret = key.get_text().strip()
            page.set_sensitive(False)
            note.set_text("Testing…" if action == "test" else "Updating…")

            def finish(message, success):
                page.set_sensitive(True)
                if success and action == "forget" and settings["polish_enabled"]:
                    if polish.endpoint(values) == polish.endpoint(settings):
                        enabled.set_active(False)
                        self.save("polish_enabled", False)
                if success and action == "save":
                    try:
                        self.store.update(values)
                    except OSError:
                        message = "Couldn’t save settings."
                    else:
                        self.sync_polish_controls()
                if success and action != "test":
                    key.set_text("")
                    check_key()
                    self.refresh_status()
                note.set_text(message)
                return False

            def work():
                try:
                    if action == "test":
                        output, error = polish.attempt(polish.SAMPLE, values, secret)
                        GLib.idle_add(finish, error or "Connected. " + output[:120], not error)
                        return
                    if action == "forget":
                        polish.credential(values, "")
                        message = "Key removed."
                    else:
                        polish.prepare(values, secret)
                        message = "Changes saved."
                    GLib.idle_add(finish, message, True)
                except ValueError as error:
                    GLib.idle_add(finish, str(error), False)

            threading.Thread(target=work, daemon=True).start()

        def on_polish_switch(widget, _param):
            if self._syncing_polish:
                return
            want = widget.get_active()
            if not want:
                if self.save("polish_enabled", False):
                    note.set_text("AI polish off. Only transcription is enabled.")
                    self.sync_polish_controls()
                return
            instructions = buffer.get_text(*buffer.get_bounds(), False).strip()
            values = dict(polish_enabled=True, polish_provider=current,
                          polish_url=url.get_text().strip() if current == "custom" else settings["polish_url"],
                          polish_model=model.get_text().strip(),
                          polish_effort=selected_effort(),
                          polish_prompt="" if instructions == polish.PROMPT else instructions)
            secret = key.get_text().strip()

            def apply_toggle(error_msg):
                if error_msg:
                    note.set_text(error_msg)
                    return False
                try:
                    self.store.update(values)
                except OSError:
                    note.set_text("Couldn’t save settings.")
                    self.sync_polish_controls()
                    return False
                if secret:
                    key.set_text("")
                    check_key()
                note.set_text("AI polish enabled.")
                self.sync_polish_controls()
                return False

            def verify():
                try:
                    polish.prepare(values, secret)
                    GLib.idle_add(apply_toggle, "")
                except ValueError as error:
                    GLib.idle_add(apply_toggle, str(error))

            threading.Thread(target=verify, daemon=True).start()

        enabled.connect("notify::active", on_polish_switch)

    def sync_polish_controls(self):
        active = bool(self.store.settings["polish_enabled"])
        self._syncing_polish = True
        try:
            sw = getattr(self, "polish_enabled_switch", None)
            if sw is not None and sw.get_active() != active:
                sw.set_active(active)
        finally:
            self._syncing_polish = False
        if hasattr(self.app, "sync_tray_polish"):
            self.app.sync_tray_polish()
        if getattr(self, "home", None):
            self.refresh_home()

    def toggle_polish(self, active, open_on_missing=False):
        if not active:
            if self.save("polish_enabled", False):
                self.sync_polish_controls()
                self.feedback("AI polish off. Only transcription is enabled.")
            return
        values = self.store.settings.copy()
        values["polish_enabled"] = True

        def finish(error_msg):
            if error_msg:
                self.sync_polish_controls()
                self.feedback(error_msg, error=True)
                if open_on_missing:
                    self.open_settings("polish")
                return False
            if self.save("polish_enabled", True):
                self.sync_polish_controls()
                provider_name = polish.PROVIDERS[self.store.settings["polish_provider"]][0]
                self.feedback(f"AI polish on ({provider_name}).")
            return False

        def check():
            try:
                polish.prepare(values, "")
                GLib.idle_add(finish, "")
            except ValueError as error:
                GLib.idle_add(finish, str(error))

        threading.Thread(target=check, daemon=True).start()

    def settings_page(self, key, title, description):
        scroller = Gtk.ScrolledWindow()
        scroller.set_policy(Gtk.PolicyType.NEVER, Gtk.PolicyType.AUTOMATIC)
        page = pad(box(spacing=24), 28, 32, 24, 32)
        page.pack_start(header(title, description), False, False, 0)
        scroller.add(page)
        self.settings_pages.add_named(scroller, key)
        return page

    def check_agy_account(self):
        self.agy_check += 1
        check = self.agy_check
        if self.store.settings["provider"] != "agy":
            return

        self.agy_note.set_text("Checking Antigravity sign-in…")

        def display(connected, note):
            if check != self.agy_check or self.store.settings["provider"] != "agy":
                return False
            if connected != self.store.settings["agy_connected"]:
                self.save("agy_connected", connected)
            self.agy_usage = note
            self.refresh_status()
            return False

        def check_status():
            try:
                connected = agy.signed_in()
            except ValueError as error:
                GLib.idle_add(display, False, str(error))
                return
            GLib.idle_add(display, connected, "Signed in. Checking usage…" if connected else "")
            if connected:
                GLib.idle_add(display, True, agy.quota_note())

        threading.Thread(target=check_status, daemon=True).start()

    def navigate_settings(self, page):
        if page == "speech":
            self.check_agy_account()
        if page == "polish":
            self.check_polish_key()
        self.settings_pages.set_visible_child_name(page)
        for key, item in self.settings_nav.items():
            style = item.get_style_context()
            if key == page:
                style.add_class("active")
            else:
                style.remove_class("active")

    def settings_backdrop(self):
        backdrop = Gtk.EventBox()
        backdrop.get_style_context().add_class("settings-backdrop")
        backdrop.connect("button-press-event", self.dismiss_settings)
        return backdrop

    def dismiss_settings(self, _backdrop, _event):
        self.close_settings()
        return True

    def close_settings(self):
        if self.settings_layer.get_visible():
            self.settings_layer.hide()
            self.titlebar_backdrop.hide()
            self.shell.set_sensitive(True)
            self.titlebar.set_sensitive(True)
            self.nav["settings"].grab_focus()

    def combo(self, choices, key, after=None):
        def changed(value):
            if value is not None and self.save(key, value):
                if after:
                    after()

        control = Dropdown(choices, self.store.settings[key], changed, color=icon_rgb(self.store.settings))
        self.dropdowns.append(control)
        return control

    def save(self, key, value):
        try:
            self.store.set(key, value)
        except OSError:
            self.feedback("Couldn’t save that setting. Check that your config folder is writable.", error=True)
            return False
        return True

    def switch(self, key, after=None):
        control = Gtk.Switch(active=self.store.settings[key])
        control.set_halign(Gtk.Align.END)
        def changed(widget, _param):
            if self.save(key, widget.get_active()) and after:
                after()
        control.connect("notify::active", changed)
        return control

    def record_action(self, _button):
        if self.app.state == "idle" and not self.app.ready:
            self.open_settings("speech")
        else:
            self.app.toggle(dashboard=True)

    def navigate(self, page):
        if page == "settings":
            self.open_settings("speech")
            return
        self.close_settings()
        self.current = page
        self.pages.set_visible_child_name(page)
        for key, control in self.nav.items():
            style = control.get_style_context()
            if key == page:
                style.add_class("active")
            else:
                style.remove_class("active")
        if page == "history":
            self.refresh_history()

    def open_settings(self, page):
        if self.feedback_message and not self.feedback_error and self.app.state == "idle":
            self.feedback("")
        self.refresh_status()
        self.sync_clear_buttons()
        self.navigate_settings(page)
        self.settings_layer.show()
        self.titlebar_backdrop.show()
        self.shell.set_sensitive(False)
        self.titlebar.set_sensitive(False)
        self.settings_close.grab_focus()

    def sync_clear_buttons(self):
        has_items = bool(self.store.history)
        for name in ("clear_library_btn", "settings_clear_btn"):
            btn = getattr(self, name, None)
            if btn is not None:
                btn.set_sensitive(has_items)

    def refresh_status(self):
        provider = self.store.settings["provider"]
        ready = self.app.ready
        self.side_provider.set_text(PROVIDER_NAMES[provider])
        self.provider_panels.set_visible_child_name(provider)
        self.provider_hint.set_text({
            "codex": "Use your ChatGPT account through Codex.",
            "gemini_web": "Upload audio to Google in a temporary chat. Google may retain it for safety.",
            "agy": "Use your Antigravity account. Audio may appear in CLI history.",
            "gemini": "Send audio to Google with an API key. Usage charges may apply.",
        }[provider])
        if provider == "agy":
            self.side_status.set_text("Connected" if ready else "Connect account")
            self.agy_actions.set_visible_child_name("usage" if self.store.settings["agy_connected"] else "login")
            self.agy_note.set_text(self.agy_usage or (
                "Signed in. Revoice uses your current CLI account." if ready else
                "Connect your existing login or sign in. If browser sign-in fails, choose Use a code."))
        elif provider == "gemini_web":
            self.side_status.set_text("Browser profile" if ready else "Set up Chrome")
            self.web_note.set_text("Close the setup window before recording. Open Gemini to check your sign-in."
                                   if ready else "Sign in once in a separate Chrome profile. No API key required.")
        elif provider == "gemini":
            self.side_status.set_text("API key set" if ready else "Add API key")
        else:
            self.side_status.set_text("Connected" if ready else "Connect account")
        self.provider_button.set_tooltip_text(connection_label(provider, ready))
        self.provider_button.get_accessible().set_name(connection_label(provider, ready))
        if getattr(self, "side_dot", None) is not None:
            self.side_dot.set_active(ready)
        if getattr(self, "accounts", None):
            self.refresh_accounts()
        self.refresh_shortcut()

    def render_keycaps(self, container, keys):
        for child in container.get_children():
            child.destroy()
        if not keys:
            cap = label("Not assigned", "keycap-empty")
            container.pack_start(cap, False, False, 0)
        else:
            for idx, key in enumerate(keys):
                if idx > 0:
                    plus = label("+", "keycap-plus")
                    plus.set_valign(Gtk.Align.CENTER)
                    container.pack_start(plus, False, False, 0)
                cap = label(key, "keycap")
                cap.set_valign(Gtk.Align.CENTER)
                container.pack_start(cap, False, False, 0)
        container.show_all()

    def refresh_shortcut(self):
        shortcut = self.app.shortcut_label
        if not shortcut:
            description = self.app.shortcut_error or "Assign a shortcut to dictate from another app."
        elif not self.app.shortcut_can_hold or not self.store.settings["hold"]:
            description = "Tap once to start and again to stop."
        else:
            description = "Hold to speak and release to paste. Double-press for hands-free."
        self.shortcut_description = description
        if getattr(self, "shortcut_backend_pill", None) is not None:
            self.shortcut_backend_pill.set_text(shortcut_backend_name(getattr(self.app, "shortcuts", None)))
        if getattr(self, "shortcut_keys_box", None) is not None:
            self.render_keycaps(self.shortcut_keys_box, shortcut.split("+") if shortcut else [])
        self.settings_shortcut.set_text(description)
        self.refresh_home()

    def refresh_sources(self):
        current = self.store.settings["device"]
        self.source_combo.set_choices([("", "System default"), *sources()], active_id=current)
        self.feedback("Audio input devices refreshed.")

    def refresh_history(self):
        for child in self.history_list.get_children():
            child.destroy()
        self.sync_clear_buttons()
        query = self.search.get_text().strip().casefold()
        records = [entry for entry in self.store.history if query in entry.get("text", "").casefold()]
        count = len(records)
        noun = "transcript" if count == 1 else "transcripts"
        self.library_count.set_text(f"{count} {noun}")
        ink = icon_rgb(self.store.settings)
        if not records:
            empty = box(spacing=8, name="empty-state")
            empty_inner = pad(box(spacing=6), 34, 24, 34, 24)
            badge = box(False, name="section-icon")
            badge.set_size_request(44, 44)
            badge.set_halign(Gtk.Align.CENTER)
            badge.pack_start(Icon("history", 20, ink), True, True, 0)
            empty_inner.pack_start(badge, False, False, 0)
            title = label("No matching transcripts" if query else "Your library is empty", "row-title")
            title.set_halign(Gtk.Align.CENTER)
            empty_inner.pack_start(title, False, False, 0)
            details = "Try a different search term." if query else "Dictated text appears here automatically for quick copy."
            if not query and not self.store.settings["save_history"]:
                details = "Saving is off. You can enable it in Privacy & Library."
            sub = label(details, "muted")
            sub.set_halign(Gtk.Align.CENTER)
            empty_inner.pack_start(sub, False, False, 0)
            empty.pack_start(empty_inner, True, True, 0)
            self.history_list.pack_start(empty, False, False, 0)
        for entry in records:
            card = box(spacing=0, name="transcript-card")
            inner = pad(box(spacing=10), 14, 16, 15, 16)
            top = box(False, 8)
            total = round(entry.get("duration", 0))
            words_count = len(entry.get("text", "").split())
            removal = kept_until(entry.get("at")).replace("Removed ", "Expires ", 1)
            meta = [label(small_time(entry.get("at")), "transcript-time"),
                    label(f"{total // 60}:{total % 60:02d}", "meta-pill"),
                    label(f"{words_count} {'word' if words_count == 1 else 'words'}", "meta-pill")]
            if removal:
                meta.append(label(removal, "subtle"))
            for item in meta:
                item.set_valign(Gtk.Align.CENTER)
                top.pack_start(item, False, False, 0)
            action = button("Copy", lambda control, text=entry["text"]: self.copy(control, text), "minimal", "copy", color=ink)
            action.set_valign(Gtk.Align.CENTER)
            top.pack_end(action, False, False, 0)
            edit = button("Open", lambda _, text=entry["text"]: self.edit_transcript(text), "minimal")
            edit.set_valign(Gtk.Align.CENTER)
            edit.set_sensitive(self.app.state == "idle")
            top.pack_end(edit, False, False, 0)
            if entry.get("original"):
                original = button("Original", lambda _, text=entry["original"]: self.edit_transcript(text), "minimal")
                original.set_sensitive(self.app.state == "idle")
                top.pack_end(original, False, False, 0)
            inner.pack_start(top, False, False, 0)
            message = label(entry["text"], "manuscript-text", wrap=True)
            message.set_selectable(True)
            message.set_can_focus(False)
            message.set_max_width_chars(78)
            inner.pack_start(message, False, False, 0)
            card.pack_start(inner, True, True, 0)
            self.history_list.pack_start(card, False, False, 0)
        self.history_list.show_all()

    def refresh_latest(self):
        self.refresh_recent()
        if self.app.last_text:
            self.draft_cleared = False
        self.sync_clear_buttons()
        self.refresh_home()

    def copy(self, click, text):
        if self.app.copy(text):
            simple_set_text(click, "Copied")
            def restore():
                if click.get_child() is not None:
                    simple_set_text(click, "Copy")
                return False
            GLib.timeout_add(1600, restore)

    def feedback(self, message, error=False):
        if self.feedback_timer:
            GLib.source_remove(self.feedback_timer)
            self.feedback_timer = 0
        self.feedback_message = message
        self.feedback_error = error
        self.settings_feedback.set_text(message)
        self.settings_feedback.set_name("status-error" if error else "status-attention")
        bar = self.settings_feedback_bar.get_style_context()
        (bar.add_class if error else bar.remove_class)("error")
        self.settings_feedback_bar.set_visible(bool(message))
        self.refresh_home()
        if message and not error and self.app.state == "idle":
            def clear_transient():
                self.feedback_timer = 0
                if self.feedback_message == message and not self.feedback_error and self.app.state == "idle":
                    self.feedback("")
                return False
            self.feedback_timer = GLib.timeout_add(4500, clear_transient)

    def dialog(self, title, desc):
        dialog = Gtk.Dialog(title=title, transient_for=self, modal=True, destroy_with_parent=True)
        dialog.set_name("revoice-dialog")
        dialog.set_default_size(480, -1)
        dialog.add_button("Close", Gtk.ResponseType.CLOSE).get_style_context().add_class("secondary")
        body = pad(box(spacing=13), 16, 18, 14, 18)
        body.pack_start(label(title, "panel-title-large"), False, False, 0)
        body.pack_start(label(desc, "muted", True), False, False, 0)
        dialog.get_content_area().pack_start(body, True, True, 0)
        return dialog, body

    def account_card(self, provider):
        copy = ACCOUNTS[provider]
        card = box(name="account-card")

        body_wrap = pad(box(spacing=10), 16, 18, 16, 18)
        head = box(False, 14)
        icon_badge = box(False, name="provider-badge")
        icon_badge.set_size_request(44, 44)
        icon_badge.set_valign(Gtk.Align.START)
        icon_badge.pack_start(Icon("terminal", 20, INK), True, True, 0)
        head.pack_start(icon_badge, False, False, 0)

        titles = box(spacing=5)
        titles.set_valign(Gtk.Align.CENTER)
        title_line = box(False, 8)
        title_line.pack_start(label(copy["title"], "account-title"), False, False, 0)
        mode_tag = label("Subscription", "provider-mode-tag")
        mode_tag.set_valign(Gtk.Align.CENTER)
        title_line.pack_start(mode_tag, False, False, 0)
        titles.pack_start(title_line, False, False, 0)

        detail = label(copy["absent"], "subtle", True)
        titles.pack_start(detail, False, False, 0)

        path = label("", "path-chip")
        path.set_halign(Gtk.Align.START)
        path.set_ellipsize(Pango.EllipsizeMode.MIDDLE)
        path.set_max_width_chars(48)
        titles.pack_start(path, False, False, 0)
        head.pack_start(titles, True, True, 0)

        right_slot = box(False, 8)
        right_slot.set_valign(Gtk.Align.START)
        status_pill = box(False, 6, "status-pill")
        status_pill.set_valign(Gtk.Align.CENTER)
        dot = StatusDot(False)
        dot.set_valign(Gtk.Align.CENTER)
        status = label("Not connected", "account-status")
        status_pill.pack_start(dot, False, False, 0)
        status_pill.pack_start(status, False, False, 0)
        badge = label("Active", "account-badge")
        badge.set_valign(Gtk.Align.CENTER)
        right_slot.pack_end(badge, False, False, 0)
        right_slot.pack_end(status_pill, False, False, 0)
        head.pack_end(right_slot, False, False, 0)
        body_wrap.pack_start(head, False, False, 0)
        card.pack_start(body_wrap, True, True, 0)

        footer = box(name="account-footer")
        foot = pad(box(False, 8), 10, 16, 10, 16)
        sign = button(copy["sign"], lambda _button, selected=provider: self.sign_in_provider(selected), "action")
        existing = button("Use existing", lambda _button, selected=provider: self.use_existing(selected), "action")
        choose = button("Choose profile…", lambda _button, selected=provider: self.choose_login(selected), "minimal")
        disconnect = button(
            "Disconnect",
            lambda _button, selected=provider: self.disconnect_provider(selected), "minimal",
        )
        disconnect.get_style_context().add_class("danger-link")
        foot.pack_start(sign, False, False, 0)
        foot.pack_start(existing, False, False, 0)
        foot.pack_start(choose, False, False, 0)
        foot.pack_end(disconnect, False, False, 0)
        footer.pack_start(foot, True, True, 0)
        card.pack_start(footer, False, False, 0)

        self.accounts[provider] = SimpleNamespace(
            card=card, status=status, status_pill=status_pill, dot=dot, detail=detail, path=path, badge=badge,
            existing=existing, choose=choose, disconnect=disconnect, sign=sign,
        )
        return card

    def choice_row(self, parent, title, description, key, choices, swatches=False, icon=None):
        wrap = box(False, 2, "segmented")
        chips = {}
        for value, name in choices:
            chip = Gtk.Button()
            chip.set_name("choice-chip")
            content = box(False, 6)
            if swatches:
                dot = Swatch(accent_rgb(value))
                dot.set_valign(Gtk.Align.CENTER)
                content.pack_start(dot, False, False, 0)
            content.pack_start(label(name), False, False, 0)
            chip.add(content)
            chip.connect("clicked", lambda _button, selected=value, setting=key: self.choose_appearance(setting, selected))
            chips[value] = chip
            wrap.pack_start(chip, False, False, 0)
        self.appearance_chips[key] = chips
        row(parent, title, description, wrap, icon)

    def choose_appearance(self, key, value):
        if self.store.settings.get(key) == value:
            self.mark_chips()
            return
        if self.save(key, value):
            self.apply_appearance()

    def apply_preset(self, values):
        for key, value in values.items():
            if not self.save(key, value):
                return
        self.apply_appearance()

    def reset_appearance(self):
        keys = (
            "tone", "accent", "text_size", "corners", "density", "reading_face",
            "border_style", "waveform", "pill_size", "pill_surface", "pill_position", "live_pill",
        )
        for key in keys:
            if not self.save(key, DEFAULTS[key]):
                return
        live_switch = getattr(self, "live_pill_switch", None)
        if live_switch is not None and live_switch.get_active() != DEFAULTS["live_pill"]:
            live_switch.set_active(DEFAULTS["live_pill"])
        self.apply_appearance()
        self.feedback("Appearance restored to defaults.")

    def mark_chips(self):
        for key, chips in getattr(self, "appearance_chips", {}).items():
            current = self.store.settings[key]
            for value, chip in chips.items():
                style = chip.get_style_context()
                if value == current:
                    style.add_class("active")
                else:
                    style.remove_class("active")

    def apply_appearance(self):
        provider = getattr(self.app, "css", None)
        if provider is None:
            provider = Gtk.CssProvider()
            self.app.css = provider
            Gtk.StyleContext.add_provider_for_screen(
                Gdk.Screen.get_default(), provider, Gtk.STYLE_PROVIDER_PRIORITY_APPLICATION,
            )
        provider.load_from_data(stylesheet(self.store.settings).encode())
        ink = icon_rgb(self.store.settings)
        dark = is_dark(self.store.settings)
        for widget in (*self.walk(self), *self.walk(self.get_titlebar())):
            if isinstance(widget, Icon) and widget.follows_ink:
                widget.color = ink
                widget.queue_draw()
        for dropdown in getattr(self, "dropdowns", ()):
            dropdown.set_icon_color(ink)
        # Keep theme preview thumbnails & accent swatches synced with current accent/mode
        tone_name, accent_name, _size_name, _corner_name = resolved(self.store.settings)
        _density, face_name = reading(self.store.settings)
        for tone_key, thumb in getattr(self, "theme_previews", {}).items():
            thumb.set_colors(tone_preview_colors(tone_key, accent_name))
        for accent_key, dot in getattr(self, "accent_swatches", {}).items():
            dot.color = accent_rgb(accent_key, dark)
            dot.queue_draw()
        theme_tag = getattr(self, "preview_theme_tag", None)
        if theme_tag is not None:
            face_labels = {"book": "Book", "sans": "Sans", "mono": "Mono"}
            theme_tag.set_text(f"{TONE_LABELS[tone_name]} · {face_labels[face_name]} · {ACCENT_LABELS[accent_name]}")
        if getattr(self, "home", None):
            red, green, blue = surface_rgb(self.store.settings)
            self.home.set_paper(red, green, blue)
            self.refresh_home()
        self.mark_chips()
        self.update_pill_preview()
        note = getattr(self, "appearance_note", None)
        if note is not None:
            note.set_text(self.pill_caption())
        if getattr(self.app, "pill", None) is not None:
            self.app.update_pill()

    def update_pill_preview(self):
        preview = getattr(self, "pill_preview", None)
        if preview is None:
            return
        tone_name, accent_name, *_rest = resolved(self.store.settings)
        waveform, pill_size, surface = listening(self.store.settings)
        tone = THEMES[tone_name]
        dark = is_dark(self.store.settings)
        preview.configure(
            waveform=waveform,
            surface=surface,
            pill_size=pill_size,
            live=bool(self.store.settings.get("live_pill")),
            accent=accent_rgb(accent_name, dark),
            sheet=tuple(int(tone["web_sheet"][i:i + 2], 16) / 255 for i in (1, 3, 5)),
            ink=tuple(int(tone["ink"][i:i + 2], 16) / 255 for i in (1, 3, 5)),
            position=pill_position(self.store.settings),
        )

    def on_live_pill_toggled(self):
        self.update_pill_preview()
        note = getattr(self, "appearance_note", None)
        if note is not None:
            note.set_text(self.pill_caption())
        self.sync_listening_pill()

    def named_group(self, title, body, action=None, hint=None):
        block = box(spacing=9)
        head = box(False, 8)
        title_label = label(title, "settings-group")
        title_label.set_valign(Gtk.Align.CENTER)
        head.pack_start(title_label, False, False, 0)
        if hint:
            hint_label = label(hint, "settings-group-hint")
            hint_label.set_valign(Gtk.Align.CENTER)
            head.pack_start(hint_label, False, False, 0)
        if action is not None:
            action.set_valign(Gtk.Align.CENTER)
            head.pack_end(action, False, False, 0)
        block.pack_start(head, False, False, 0)
        block.pack_start(body, False, False, 0)
        return block

    def pill_caption(self):
        waveform, pill_size, surface = listening(self.store.settings)
        pos = pill_position(self.store.settings)
        motion = {"bars": "Bars", "ribbon": "Ribbon", "ink": "Ink wave", "dots": "Dots"}
        pill = {
            "charcoal": "Black pill",
            "obsidian": "Jet pill",
            "paper": "Light pill",
            "tinted": "Slate pill",
            "frosted": "Frosted pill",
        }
        edge = "Top edge" if pos == "top" else "Bottom edge"
        mode = "Live words card" if self.store.settings.get("live_pill") else f"{pill_size.capitalize()} {pill[surface]}"
        return f"{motion[waveform]} · {mode} · {edge}"

    def sync_listening_pill(self):
        if hasattr(self.app, "update_pill") and getattr(self.app, "pill", None) is not None:
            self.app.update_pill()

    def walk(self, widget):
        if widget is None:
            return
        yield widget
        if isinstance(widget, Gtk.Container):
            for child in widget.get_children():
                yield from self.walk(child)

    def refresh_accounts(self):
        active = self.store.settings["provider"]
        for provider, widgets in self.accounts.items():
            ready = self.app.ready
            if active != provider:
                try:
                    ready = bool(codex_token(self.store.settings["codex_auth"]))
                except ValueError:
                    ready = False
            saved = self.store.settings["codex_auth"]
            found = next((path for path in candidate_logins() if path.is_file()), None)
            view = account_view(provider, ready, provider == active, saved, found)
            widgets.status.set_text("Connected" if ready else "Not connected")
            widgets.dot.set_active(ready)
            pill_style = widgets.status_pill.get_style_context()
            if ready:
                pill_style.add_class("connected")
            else:
                pill_style.remove_class("connected")
            sign_style = widgets.sign.get_style_context()
            if ready or provider != active or view["show_existing"]:
                sign_style.remove_class("action")
                sign_style.add_class("secondary")
            else:
                sign_style.remove_class("secondary")
                sign_style.add_class("action")
            widgets.detail.set_text(view["detail"])
            widgets.path.set_text(view["path"])
            widgets.path.set_visible(bool(view["path"]))
            widgets.badge.set_visible(view["active"])
            style = widgets.card.get_style_context()
            if view["active"]:
                style.add_class("active")
            else:
                style.remove_class("active")
            self.show_action(widgets.sign, not ready or not saved)
            self.show_action(widgets.existing, view["show_existing"])
            self.show_action(widgets.choose, view["show_choose"])
            self.show_action(widgets.disconnect, view["show_disconnect"])

    def show_action(self, widget, visible):
        widget.set_visible(visible)
        parent = widget.get_parent()
        if isinstance(parent, Gtk.FlowBoxChild):
            parent.set_visible(visible)

    def use_saved_login(self, provider, path):
        try:
            codex_token(str(path))
        except ValueError as error:
            self.feedback(str(error), error=True)
            return
        if not self.save("codex_auth", str(path)):
            return
        self.refresh_status()
        self.feedback(ACCOUNTS[provider]["connected"] + ".")

    def use_existing(self, provider):
        found = next((path for path in candidate_logins() if path.is_file()), None)
        if found:
            self.use_saved_login(provider, found)

    def choose_login(self, provider):
        picker = Gtk.FileChooserDialog(
            title=ACCOUNTS[provider]["picker"], transient_for=self, action=Gtk.FileChooserAction.OPEN,
        )
        picker.add_buttons("Cancel", Gtk.ResponseType.CANCEL, "Use sign-in", Gtk.ResponseType.OK)
        picker.set_show_hidden(True)
        current = self.store.settings["codex_auth"]
        folder = Path(current).parent if current else Path.home()
        picker.set_current_folder(str(folder if folder.is_dir() else Path.home()))
        if picker.run() == Gtk.ResponseType.OK:
            path = picker.get_filename()
            picker.destroy()
            if path:
                self.use_saved_login(provider, path)
        else:
            picker.destroy()

    def sign_in_provider(self, provider):
        message = self.app.start_login()
        folded = message.casefold()
        failed = folded.startswith("install") or folded.startswith("open a terminal") or "couldn’t" in message
        self.feedback(message, error=failed)

    def disconnect_provider(self, provider):
        if self.save("codex_auth", ""):
            self.refresh_status()
            self.feedback(ACCOUNTS[provider]["disconnected"])

    def shortcut_dialog(self):
        supports_mod_only = bool(getattr(getattr(self.app, "shortcuts", None), "supports_modifier_only", KDE))
        desc = (
            "Press any key combination you want, then release — including modifier-only combos "
            "like Ctrl+Super, modifier+key combos, or a function key like F9."
        ) if supports_mod_only else (
            "Press any modifier with a regular key or a standalone function key, then release. "
            "Modifier-only combos work on KDE Plasma, X11, or Wayland with input-group access."
        )
        dialog, body = self.dialog("Change shortcut", desc)

        capture_well = box(spacing=8, name="shortcut-capture-well")
        capture_inner = pad(box(spacing=6), 16, 16, 16, 16)
        capture_keys = box(False, 6)
        capture_keys.set_halign(Gtk.Align.CENTER)
        capture_prompt = label("Press any shortcut…", "muted")
        capture_prompt.set_halign(Gtk.Align.CENTER)
        capture_keys.pack_start(capture_prompt, False, False, 0)
        capture_inner.pack_start(capture_keys, False, False, 0)
        capture_well.pack_start(capture_inner, True, True, 0)
        body.pack_start(capture_well, False, False, 0)

        presets = (
            ("Ctrl+Super", "Shift+Super", "Ctrl+Alt+Space", "F9")
            if supports_mod_only else
            ("Ctrl+Alt+Space", "Ctrl+Shift+Space", "Alt+Shift+Space", "F9")
        )
        preset_block = box(spacing=6)
        preset_block.pack_start(label("SUGGESTIONS", "settings-group"), False, False, 0)
        examples = Gtk.FlowBox()
        examples.set_selection_mode(Gtk.SelectionMode.NONE)
        examples.set_column_spacing(6)
        examples.set_row_spacing(6)
        examples.set_max_children_per_line(4)
        for item in presets:
            chip = button(item, lambda _, value=item: apply(value), "secondary")
            chip.set_can_focus(False)
            examples.add(chip)
        preset_block.pack_start(examples, False, False, 0)
        body.pack_start(preset_block, False, False, 0)

        status = label("", "status-attention", True)
        body.pack_start(status, False, False, 0)

        pressed = set()
        modifiers = {
            "Control_L": "Ctrl", "Control_R": "Ctrl",
            "Shift_L": "Shift", "Shift_R": "Shift",
            "Alt_L": "Alt", "Alt_R": "Alt", "ISO_Level3_Shift": "Alt",
            "Meta_L": "Alt", "Meta_R": "Alt",
            "Super_L": "Super", "Super_R": "Super",
            "Hyper_L": "Super", "Hyper_R": "Super",
        }
        aliases = {sym: key for key, sym in X11_KEYSYMS.items()}
        aliases.update({
            "KP_Space": "Space",
            "KP_Enter": "Enter",
            "ISO_Left_Tab": "Tab",
            "Prior": "PageUp",
            "Next": "PageDown",
            "Sys_Req": "Print",
        })
        selected = []
        grabbed_seat = [None]
        self.app.shortcut_capturing = True

        def release_grab():
            if grabbed_seat[0] is not None:
                try:
                    grabbed_seat[0].ungrab()
                except Exception:
                    pass
                grabbed_seat[0] = None

        def grab_keyboard(_widget):
            if WAYLAND:
                return
            gdk_win = dialog.get_window()
            if gdk_win is None:
                return
            display = gdk_win.get_display()
            seat = display.get_default_seat() if display else None
            if seat is None:
                return
            if seat.grab(gdk_win, Gdk.SeatCapabilities.KEYBOARD, False, None, None, None) == Gdk.GrabStatus.SUCCESS:
                grabbed_seat[0] = seat

        def show_selected():
            if selected:
                self.render_keycaps(capture_keys, selected)
            else:
                for child in capture_keys.get_children():
                    child.destroy()
                hint = label("Press any shortcut…", "muted")
                hint.set_halign(Gtk.Align.CENTER)
                capture_keys.pack_start(hint, False, False, 0)
                capture_keys.show_all()

        def apply(value):
            error = self.app.assign_shortcut(value)
            if error:
                status.set_name("status-error")
                status.set_text(error)
                selected.clear()
                pressed.clear()
                show_selected()
            else:
                dialog.response(Gtk.ResponseType.OK)

        def normalize_name(name):
            if not name:
                return None
            if name in modifiers:
                return modifiers[name]
            if name in aliases:
                return aliases[name]
            if name in NAMED_KEYS:
                return name
            if len(name) == 1 and name.isascii() and name.isalnum():
                return name.upper()
            return None

        def resolve_key(event):
            # Resolve the unshifted base key first so Shift+Alt (Meta_L) or Shift+digit
            # captures the underlying physical key consistently across X11 and Wayland.
            keymap = Gdk.Keymap.get_default()
            if keymap is not None:
                ok, keyval, *_rest = keymap.translate_keyboard_state(
                    event.hardware_keycode, Gdk.ModifierType(0), event.group,
                )
                if ok and keyval:
                    resolved = normalize_name(Gdk.keyval_name(keyval))
                    if resolved is not None:
                        return resolved
            return normalize_name(Gdk.keyval_name(event.keyval))

        def ordered_combo(keys):
            mods = [m for m in MODIFIER_ORDER if m in keys]
            rest = [k for k in keys if k not in MODIFIERS]
            return "+".join([*mods, *rest])

        def press(_widget, event):
            value = resolve_key(event)
            if value == "Escape" and not selected and not pressed:
                dialog.response(Gtk.ResponseType.CANCEL)
                return True
            if value is None:
                return True
            if value in MODIFIERS or value in NAMED_KEYS or (len(value) == 1 and value.isascii() and value.isalnum()):
                pressed.add(event.hardware_keycode)
                if value not in selected:
                    selected.append(value)
                status.set_text("")
                show_selected()
            return True

        def release(_widget, event):
            pressed.discard(event.hardware_keycode)
            if not pressed and selected:
                value = ordered_combo(selected)
                selected.clear()
                apply(value)
            return True

        def focus_out(_widget, _event):
            # If the window manager intercepted a key, avoid stuck pressed state.
            pressed.clear()
            selected.clear()
            show_selected()
            return False

        dialog.connect("map", grab_keyboard)
        dialog.connect("unmap", lambda *_: release_grab())
        dialog.connect("key-press-event", press)
        dialog.connect("key-release-event", release)
        dialog.connect("focus-out-event", focus_out)
        dialog.show_all()
        dialog.run()
        release_grab()
        self.app.shortcut_capturing = False
        dialog.destroy()

    def confirm_clear(self):
        if not self.store.history:
            return
        dialog, body = self.dialog(
            "Clear the library?",
            f"This removes dictated text from this computer. Text is also removed on its own after {HISTORY_DAYS} days.",
        )
        body.pack_start(button("Clear library", lambda _: dialog.response(Gtk.ResponseType.OK), "action"), False, False, 0)
        dialog.show_all()
        confirmed = dialog.run() == Gtk.ResponseType.OK
        dialog.destroy()
        if confirmed:
            try:
                self.store.clear()
            except OSError:
                self.feedback("Couldn’t clear the library file.", error=True)
                return
            self.app.last_text = ""
            self.draft_cleared = True
            self.draft_revision += 1
            self.search.set_text("")
            self.refresh_history()
            self.refresh_latest()
            self.feedback("Library cleared.")

    def on_close(self, *_args):
        self.close_settings()
        self.hide()
        return True

    def on_key(self, _widget, event):
        if event.keyval == Gdk.KEY_Escape:
            if self.settings_layer.get_visible():
                self.close_settings()
                return True
            if self.app.state != "idle":
                self.app.cancel()
                return True
        return False
