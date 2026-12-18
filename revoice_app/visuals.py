"""Draw the nonactivating dictation pill, dashboard icons, theme swatches, and live pill preview."""

import math
from pathlib import Path

import gi
try:
    import cairo
except ImportError:
    raise SystemExit("Revoice needs the GTK Cairo bindings. Install python3-gi-cairo and try again.") from None

try:
    gi.require_foreign("cairo")
except ImportError:
    local_bridge = Path(__file__).resolve().parents[1] / "build/vendor/usr/lib/python3/dist-packages/gi"
    gi.__path__.append(str(local_bridge))
    try:
        gi.require_foreign("cairo")
    except ImportError:
        raise SystemExit("Revoice needs the GTK Cairo bindings. Install python3-gi-cairo and try again.") from None

gi.require_version("Gtk", "3.0")
gi.require_version("Gdk", "3.0")
from gi.repository import Gdk, GLib, Gtk

from .webview import LocalView

PEACH = (1.0, 0.69, 0.60)


def round_rect(cr, x, y, w, h, r):
    r = min(r, w / 2, h / 2)
    cr.new_sub_path()
    for cx, cy, angle in [(x + w - r, y + r, -90), (x + w - r, y + h - r, 0),
                          (x + r, y + h - r, 90), (x + r, y + r, 180)]:
        cr.arc(cx, cy, r, math.radians(angle), math.radians(angle + 90))
    cr.close_path()


def line(cr, points):
    cr.move_to(*points[0])
    for p in points[1:]:
        cr.line_to(*p)
    cr.stroke()


def draw_icon(cr, name, size=20.0):
    cr.save()
    cr.scale(size / 24, size / 24)
    cr.set_line_width(1.75)
    cr.set_line_cap(cairo.LINE_CAP_ROUND)
    cr.set_line_join(cairo.LINE_JOIN_ROUND)
    if name == "wave":
        for x, height in zip((4, 8, 12, 16, 20), (3, 10, 17, 10, 3)):
            line(cr, [(x, 12 - height / 2), (x, 12 + height / 2)])
    elif name == "mic":
        round_rect(cr, 9, 3, 6, 12, 3)
        cr.stroke()
        cr.arc(12, 12, 6, 0, math.pi)
        cr.stroke()
        line(cr, [(12, 18), (12, 21)])
        line(cr, [(9, 21), (15, 21)])
    elif name == "home":
        for x in (3, 14):
            for y in (3, 14):
                round_rect(cr, x, y, 7, 7, 1.5)
                cr.stroke()
    elif name == "book":
        round_rect(cr, 4, 3, 16, 18, 2)
        cr.stroke()
        line(cr, [(8, 3), (8, 21)])
        line(cr, [(11.5, 8), (16.5, 8)])
        line(cr, [(11.5, 12), (14.5, 12)])
    elif name == "history":
        cr.arc(12, 12, 8.25, -2.48, 3.60)
        cr.stroke()
        line(cr, [(12, 7), (12, 12), (15, 14)])
    elif name == "settings":
        cr.new_sub_path()
        for tooth in range(6):
            for offset, radius in ((-17, 7.5), (-12, 10), (12, 10), (17, 7.5)):
                angle = math.radians(60 * tooth + offset - 90)
                cr.line_to(12 + radius * math.cos(angle), 12 + radius * math.sin(angle))
        cr.close_path()
        cr.stroke()
        cr.arc(12, 12, 3.1, 0, math.tau)
        cr.stroke()
    elif name == "keys":
        round_rect(cr, 2, 5, 20, 14, 3)
        cr.stroke()
        for y, xs in ((9, (6, 10, 14, 18)), (13, (6, 10, 14, 18))):
            for x in xs:
                line(cr, [(x, y), (x + .3, y)])
        line(cr, [(9, 16), (15, 16)])
    elif name == "sparkle":
        cr.move_to(12, 3)
        cr.curve_to(12.8, 9.2, 14.8, 11.2, 21, 12)
        cr.curve_to(14.8, 12.8, 12.8, 14.8, 12, 21)
        cr.curve_to(11.2, 14.8, 9.2, 12.8, 3, 12)
        cr.curve_to(9.2, 11.2, 11.2, 9.2, 12, 3)
        cr.close_path()
        cr.stroke()
    elif name == "terminal":
        round_rect(cr, 3, 4, 18, 16, 3)
        cr.stroke()
        line(cr, [(7.5, 9.5), (10.5, 12), (7.5, 14.5)])
        line(cr, [(13, 14.5), (16.5, 14.5)])
    elif name == "key":
        cr.arc(8.5, 12, 4.2, 0, math.tau)
        cr.stroke()
        line(cr, [(12.7, 12), (20.5, 12)])
        line(cr, [(17.5, 12), (17.5, 15.2)])
        line(cr, [(20.5, 12), (20.5, 14.8)])
    elif name == "arrow":
        line(cr, [(4, 12), (20, 12), (15, 7)])
        line(cr, [(20, 12), (15, 17)])
    elif name == "copy":
        round_rect(cr, 7, 7, 12, 13, 2)
        cr.stroke()
        line(cr, [(15, 4), (4, 4), (4, 16)])
    elif name == "check":
        line(cr, [(5, 12), (10, 17), (20, 7)])
    elif name == "sidebar":
        round_rect(cr, 3, 3, 18, 18, 2)
        cr.stroke()
        line(cr, [(9, 3), (9, 21)])
    elif name == "minimize":
        line(cr, [(5, 12), (19, 12)])
    elif name == "maximize":
        cr.rectangle(6, 6, 12, 12)
        cr.stroke()
    elif name == "restore":
        line(cr, [(9, 5), (19, 5), (19, 15)])
        cr.rectangle(5, 9, 10, 10)
        cr.stroke()
    elif name == "close":
        line(cr, [(7, 7), (17, 17)])
        line(cr, [(17, 7), (7, 17)])
    elif name == "stop":
        round_rect(cr, 7, 7, 10, 10, 2)
        cr.fill()
    elif name == "alert":
        line(cr, [(12, 5), (12, 13)])
        line(cr, [(12, 17), (12, 17.4)])
    elif name == "look":
        cr.arc(12, 12, 7.2, 0, math.tau)
        cr.stroke()
        cr.arc(12, 12, 2.4, 0, math.tau)
        cr.fill()
    elif name == "trash":
        line(cr, [(4.5, 7), (19.5, 7)])
        line(cr, [(9, 7), (9, 4.5), (15, 4.5), (15, 7)])
        round_rect(cr, 6.5, 7, 11, 13, 2)
        cr.stroke()
    elif name == "globe":
        cr.arc(12, 12, 8.2, 0, math.tau)
        cr.stroke()
        line(cr, [(4, 12), (20, 12)])
        cr.save()
        cr.translate(12, 12)
        cr.scale(0.48, 1.0)
        cr.arc(0, 0, 8.2, 0, math.tau)
        cr.stroke()
        cr.restore()
    elif name == "clipboard":
        round_rect(cr, 5.5, 5, 13, 15.5, 2.2)
        cr.stroke()
        round_rect(cr, 9, 3, 6, 3.5, 1.2)
        cr.stroke()
        line(cr, [(8.5, 11.5), (15.5, 11.5)])
        line(cr, [(8.5, 15.5), (13.5, 15.5)])
    elif name == "refresh":
        cr.arc(12, 12, 7.2, math.radians(-55), math.radians(240))
        cr.stroke()
        line(cr, [(16.5, 4.8), (17.2, 8.4), (13.6, 8.8)])
    elif name == "reset":
        cr.arc_negative(12, 12, 7.2, math.radians(225), math.radians(-60))
        cr.stroke()
        line(cr, [(7.2, 5.2), (6.5, 8.8), (10.1, 9.2)])
    elif name == "shield":
        cr.move_to(12, 3.2)
        cr.line_to(19, 6.2)
        cr.line_to(19, 11.8)
        cr.curve_to(19, 16.4, 15.8, 19.3, 12, 20.8)
        cr.curve_to(8.2, 19.3, 5, 16.4, 5, 11.8)
        cr.line_to(5, 6.2)
        cr.close_path()
        cr.stroke()
    elif name == "chevron":
        line(cr, [(6.5, 9.5), (12, 15), (17.5, 9.5)])
    cr.restore()


class Swatch(Gtk.DrawingArea):
    def __init__(self, color):
        super().__init__()
        self.color = color
        self.set_size_request(14, 14)
        self.connect("draw", self.paint)

    def paint(self, _area, cr):
        cr.set_source_rgb(*self.color)
        cr.arc(7, 7, 5.4, 0, math.tau)
        cr.fill()
        cr.set_source_rgba(1, 1, 1, 0.25)
        cr.set_line_width(1.0)
        cr.arc(7, 7, 4.9, 0, math.tau)
        cr.stroke()
        return False


class StatusDot(Gtk.DrawingArea):
    def __init__(self, active=False):
        super().__init__()
        self.active = active
        self.set_size_request(8, 8)
        self.connect("draw", self.paint)

    def set_active(self, active):
        self.active = bool(active)
        self.queue_draw()

    def paint(self, _area, cr):
        if self.active:
            cr.set_source_rgb(0.18, 0.72, 0.38)
        else:
            cr.set_source_rgb(0.62, 0.62, 0.65)
        cr.arc(4, 4, 3.1, 0, math.tau)
        cr.fill()
        return False


class ThemePreview(Gtk.DrawingArea):
    """Mini window thumbnail showing a theme's surface, sidebar, card, and accent."""

    def __init__(self, colors):
        super().__init__()
        self.colors = colors
        self.set_size_request(86, 52)
        self.connect("draw", self.paint)

    def set_colors(self, colors):
        self.colors = colors
        self.queue_draw()

    def paint(self, _area, cr):
        w, h = 86, 52
        c = self.colors
        # Outer window frame
        round_rect(cr, 0.5, 0.5, w - 1, h - 1, 7)
        cr.set_source_rgb(*c["base"])
        cr.fill_preserve()
        cr.set_source_rgb(*c["line"])
        cr.set_line_width(1)
        cr.stroke()

        # Sidebar dots
        cr.set_source_rgb(*c["accent"])
        cr.arc(8.5, 9.5, 2.2, 0, math.tau)
        cr.fill()
        for idx, y in enumerate((18, 25, 32)):
            cr.set_source_rgb(*(c["ink"] if idx == 0 else c["muted"]))
            round_rect(cr, 5.5, y, 12, 2.6, 1.3)
            cr.fill()

        # Main canvas sheet
        round_rect(cr, 22, 5, w - 26, h - 10, 5)
        cr.set_source_rgb(*c["surface"])
        cr.fill_preserve()
        cr.set_source_rgb(*c["line"])
        cr.set_line_width(0.8)
        cr.stroke()

        # Inner card + accent button + text lines
        round_rect(cr, 27, 10, w - 36, 16, 3.5)
        cr.set_source_rgb(*c["card"])
        cr.fill_preserve()
        cr.set_source_rgb(*c["line"])
        cr.set_line_width(0.6)
        cr.stroke()

        cr.set_source_rgb(*c["accent"])
        cr.arc(34, 18, 4.2, 0, math.tau)
        cr.fill()

        cr.set_source_rgb(*c["ink"])
        round_rect(cr, 42, 14.5, 22, 2.6, 1.3)
        cr.fill()
        cr.set_source_rgb(*c["muted"])
        round_rect(cr, 42, 19.5, 16, 2, 1)
        cr.fill()

        # Bottom lines
        cr.set_source_rgb(*c["muted"])
        round_rect(cr, 27, 31, 34, 2.2, 1.1)
        cr.fill()
        round_rect(cr, 27, 36.5, 24, 2.2, 1.1)
        cr.fill()
        return False


class PillPreview(Gtk.DrawingArea):
    """Live miniature preview of the floating dictation pill inside the Appearance tab."""

    def __init__(self):
        super().__init__()
        self.waveform = "bars"
        self.surface = "charcoal"
        self.pill_size = "compact"
        self.position = "bottom"
        self.live = False
        self.accent = (0.11, 0.11, 0.12)
        self.sheet = (1.0, 1.0, 1.0)
        self.ink = (0.12, 0.13, 0.16)
        self.set_size_request(264, 78)
        self.connect("draw", self.paint)

    def configure(self, waveform, surface, pill_size, live, accent, sheet, ink, position="bottom"):
        self.waveform = waveform
        self.surface = surface
        self.pill_size = pill_size
        self.position = position if position in ("bottom", "top") else "bottom"
        self.live = bool(live)
        self.accent = accent
        self.sheet = sheet
        self.ink = ink
        self.queue_draw()

    def paint(self, _area, cr):
        alloc = self.get_allocation()
        cx = alloc.width / 2
        cy = alloc.height / 2 + (3 if self.position == "bottom" else -3)

        if self.live:
            pw, ph, rad = min(alloc.width - 12, 240), 56, 14
        else:
            dims = {"compact": (122, 34), "regular": (160, 42), "large": (200, 50)}
            pw, ph = dims.get(self.pill_size, (122, 34))
            rad = ph / 2

        x = cx - pw / 2
        y = cy - ph / 2

        # Subtle screen-edge anchor indicator (top or bottom)
        edge_y = alloc.height - 4 if self.position == "bottom" else 4
        cr.set_source_rgba(*self.ink, 0.14)
        round_rect(cr, cx - 34, edge_y - 1.2, 68, 2.4, 1.2)
        cr.fill()

        # Soft drop shadow
        round_rect(cr, x, y + 3, pw, ph, rad)
        cr.set_source_rgba(0, 0, 0, 0.16)
        cr.fill()

        # Capsule body (Wispr Flow sleek monochrome surfaces)
        round_rect(cr, x, y, pw, ph, rad)
        if self.surface == "paper":
            cr.set_source_rgb(*self.sheet)
            cr.fill_preserve()
            cr.set_source_rgba(*self.ink, 0.16)
            cr.set_line_width(1.0)
            cr.stroke()
            fg = self.ink
            close_col = (*self.ink, 0.42)
        elif self.surface == "frosted":
            cr.set_source_rgba(self.sheet[0], self.sheet[1], self.sheet[2], 0.86)
            cr.fill_preserve()
            cr.set_source_rgba(*self.ink, 0.18)
            cr.set_line_width(1.0)
            cr.stroke()
            fg = self.ink
            close_col = (*self.ink, 0.44)
        elif self.surface == "obsidian":
            cr.set_source_rgb(0.0, 0.0, 0.0)
            cr.fill_preserve()
            cr.set_source_rgba(1, 1, 1, 0.18)
            cr.set_line_width(1.0)
            cr.stroke()
            fg = (1.0, 1.0, 1.0)
            close_col = (1, 1, 1, 0.42)
        elif self.surface == "tinted":
            r, g, b = self.accent
            cr.set_source_rgb(r * 0.12 + 0.05, g * 0.12 + 0.05, b * 0.12 + 0.06)
            cr.fill_preserve()
            cr.set_source_rgba(1, 1, 1, 0.16)
            cr.set_line_width(1.0)
            cr.stroke()
            fg = (0.98, 0.98, 1.0)
            close_col = (1, 1, 1, 0.42)
        else:  # charcoal (Wispr Flow matte black)
            cr.set_source_rgb(0.05, 0.05, 0.06)
            cr.fill_preserve()
            cr.set_source_rgba(1, 1, 1, 0.14)
            cr.set_line_width(1.0)
            cr.stroke()
            fg = (0.98, 0.98, 0.99)
            close_col = (1, 1, 1, 0.40)

        top_y = y + (16 if self.live else ph / 2)

        # Centered waveform (no left-side dot)
        wx = x + (16 if self.live else 22)
        ww = pw - (48 if self.live else 44)
        cr.set_source_rgb(*fg)
        cr.set_line_cap(cairo.LINE_CAP_ROUND)
        if self.waveform == "bars":
            weights = (0.28, 0.56, 0.92, 0.70, 1.0, 0.70, 0.88, 0.52, 0.28)
            step = ww / (len(weights) + 1)
            cr.set_line_width(2.2)
            for idx, wt in enumerate(weights):
                bx = wx + step * (idx + 1)
                bh = 3 + wt * (9 if self.live else min(15, ph * 0.40))
                cr.move_to(bx, top_y - bh / 2)
                cr.line_to(bx, top_y + bh / 2)
                cr.stroke()
        elif self.waveform == "dots":
            count = 9
            step = ww / (count + 1)
            for idx in range(count):
                dx = wx + step * (idx + 1)
                dy = top_y + math.sin(idx * 0.85) * (3.2 if self.live else 4.8)
                cr.arc(dx, dy, 1.8, 0, math.tau)
                cr.fill()
        elif self.waveform == "ribbon":
            cr.set_line_width(1.75)
            for step in range(25):
                t = step / 24
                px = wx + t * ww
                amp = math.sin(math.pi * t) * (4.8 if self.live else 7.2)
                py = top_y + math.sin(t * math.tau * 2.1) * amp
                if step == 0:
                    cr.move_to(px, py)
                else:
                    cr.line_to(px, py)
            cr.stroke()
        else:  # ink (clean monochrome dual-wave)
            cr.set_source_rgba(*fg, 0.30)
            cr.set_line_width(2.6)
            for step in range(25):
                t = step / 24
                px = wx + t * ww
                amp = math.sin(math.pi * t) * (4.4 if self.live else 6.6)
                py = top_y + math.sin(t * math.tau * 1.6 + 0.6) * amp
                cr.move_to(px, py) if step == 0 else cr.line_to(px, py)
            cr.stroke()
            cr.set_source_rgb(*fg)
            cr.set_line_width(1.65)
            for step in range(25):
                t = step / 24
                px = wx + t * ww
                amp = math.sin(math.pi * t) * (4.0 if self.live else 6.2)
                py = top_y + math.sin(t * math.tau * 1.6) * amp
                cr.move_to(px, py) if step == 0 else cr.line_to(px, py)
            cr.stroke()

        # Subtle cancel icon on right
        cx_btn = x + pw - 14
        cr.set_source_rgba(*close_col)
        cr.set_line_width(1.4)
        cr.move_to(cx_btn - 2.8, top_y - 2.8)
        cr.line_to(cx_btn + 2.8, top_y + 2.8)
        cr.move_to(cx_btn + 2.8, top_y - 2.8)
        cr.line_to(cx_btn - 2.8, top_y + 2.8)
        cr.stroke()

        # Live transcript sample line if live mode enabled
        if self.live:
            light_pill = self.surface in ("paper", "frosted")
            cr.set_source_rgba(*(self.ink if light_pill else (1, 1, 1)), 0.14)
            cr.set_line_width(1.0)
            cr.move_to(x + 12, y + 29)
            cr.line_to(x + pw - 12, y + 29)
            cr.stroke()
            cr.set_source_rgba(*(self.ink if light_pill else (0.94, 0.95, 0.98)), 0.72)
            round_rect(cr, x + 14, y + 36, pw * 0.62, 3.2, 1.6)
            cr.fill()
            cr.set_source_rgba(*(self.ink if light_pill else (0.94, 0.95, 0.98)), 0.42)
            round_rect(cr, x + 14, y + 43, pw * 0.38, 3.0, 1.5)
            cr.fill()

        return False


class Icon(Gtk.DrawingArea):
    def __init__(self, name, size=18, color=PEACH):
        super().__init__()
        self.name, self.size, self.color = name, size, color
        self.follows_ink = True
        self.set_size_request(size, size)
        self.connect("draw", self.paint)

    def paint(self, _area, cr):
        rect = self.get_allocation()
        cr.translate((rect.width - self.size) / 2, (rect.height - self.size) / 2)
        cr.set_source_rgb(*self.color)
        draw_icon(cr, self.name, self.size)
        return False


PILL_WINDOWS = {
    "compact": (108, 40),  # HUD 100×32, today's pill. Do not change these two numbers.
    "regular": (164, 52),  # HUD 156×44
    "large": (220, 68),    # HUD 212×60
}
LIVE_PILL_WINDOW = (640, 196)  # HUD 632×188


def pill_window(pill_size, live):
    if live:
        return LIVE_PILL_WINDOW
    return PILL_WINDOWS.get(pill_size, PILL_WINDOWS["compact"])


class Pill(Gtk.Window):
    BOTTOM_MARGIN = 14

    def __init__(self, toggle, cancel):
        super().__init__(type=Gtk.WindowType.TOPLEVEL)
        self.set_name("window-pill")
        self.set_title("Revoice dictation indicator")
        self.set_resizable(True)
        self.set_decorated(False)
        self.set_accept_focus(False)
        self.set_focus_on_map(False)
        self.set_skip_taskbar_hint(True)
        self.set_skip_pager_hint(True)
        self.set_keep_above(True)
        self.set_app_paintable(True)
        visual = self.get_screen().get_rgba_visual()
        if visual:
            self.set_visual(visual)
        self.layer = None
        try:
            gi.require_version("GtkLayerShell", "0.1")
            from gi.repository import GtkLayerShell
            if GtkLayerShell.is_supported():
                self.layer = GtkLayerShell
                self.layer.init_for_window(self)
                self.layer.set_namespace(self, "revoice")
                self.layer.set_layer(self, self.layer.Layer.OVERLAY)
                self.layer.set_keyboard_mode(self, self.layer.KeyboardMode.NONE)
                self.layer.set_anchor(self, self.layer.Edge.BOTTOM, True)
                self.layer.set_margin(self, self.layer.Edge.BOTTOM, self.BOTTOM_MARGIN)
        except (ValueError, AttributeError):
            pass
        if self.layer is None:
            self.set_type_hint(Gdk.WindowTypeHint.NOTIFICATION)
        self.state = "idle"
        self.energy = self.smoothed = 0.0
        self.hands_free = False
        self.look = {}
        self.polishing = False
        self._size = pill_window("compact", False)
        self.toggle, self.cancel = toggle, cancel
        self.area = LocalView("pill", self.on_action, transparent=True)
        self.area.set_can_focus(False)
        self._use_size(self._size)
        self.area.connect("size-allocate", lambda *_: self.set_shape())
        self.add(self.area)
        self.connect("realize", self.realized)
        self.connect("delete-event", lambda *_: True)
        GLib.timeout_add(45, self.animate)

    def realized(self, *_args):
        self._deny_focus()
        GLib.idle_add(self.position)

    def _deny_focus(self):
        self.set_accept_focus(False)
        self.area.set_can_focus(False)
        native = self.get_window()
        if native is not None:
            native.set_accept_focus(False)

    def _use_size(self, size):
        self._size = size
        width, height = size
        # Keep window resizable so GTK3/Wayland layer-shell shrinks cleanly from live card back to pill.
        self.set_resizable(True)
        geom = Gdk.Geometry()
        geom.min_width = geom.max_width = width
        geom.min_height = geom.max_height = height
        self.set_geometry_hints(None, geom, Gdk.WindowHints.MIN_SIZE | Gdk.WindowHints.MAX_SIZE)
        self.area.set_size_request(width, height)
        self.set_size_request(width, height)
        self.set_default_size(width, height)
        self.resize(width, height)
        self.queue_resize()
        self._deny_focus()

    def position(self):
        display = self.get_display()
        seat = display.get_default_seat()
        if not seat:
            return False
        pointer = seat.get_pointer()
        if not pointer:
            return False
        _, x, y = pointer.get_position()
        monitor = display.get_monitor_at_point(x, y)
        top = self.look.get("position") == "top"
        if self.layer and monitor:
            self.layer.set_monitor(self, monitor)
            self.layer.set_anchor(self, self.layer.Edge.TOP, top)
            self.layer.set_anchor(self, self.layer.Edge.BOTTOM, not top)
            self.layer.set_margin(self, self.layer.Edge.TOP, self.BOTTOM_MARGIN if top else 0)
            self.layer.set_margin(self, self.layer.Edge.BOTTOM, 0 if top else self.BOTTOM_MARGIN)
        elif monitor:
            geometry = monitor.get_workarea()
            width, height = self._size
            target_y = (geometry.y + self.BOTTOM_MARGIN) if top else (
                geometry.y + geometry.height - height - self.BOTTOM_MARGIN
            )
            self.move(geometry.x + (geometry.width - width) // 2, target_y)
        self.set_shape()
        return False

    def set_shape(self):
        native = self.get_window()
        if not native:
            return
        region = cairo.Region()
        if self.state in ("recording", "processing"):
            width, height = self._size
            if self.look.get("live"):
                hud_w, hud_h = width - 8, height - 8
                radius = 20
                for row in range(hud_h):
                    if row < radius:
                        dy = radius - row - .5
                    elif row >= hud_h - radius:
                        dy = row + .5 - (hud_h - radius)
                    else:
                        dy = None
                    inset = 0 if dy is None else round(radius - math.sqrt(radius ** 2 - dy ** 2))
                    region.union(cairo.RectangleInt(4 + inset, 4 + row, hud_w - 2 * inset, 1))
            elif (width, height) == PILL_WINDOWS["compact"]:
                radius = 16
                for row in range(32):
                    inset = round(radius - math.sqrt(radius ** 2 - (radius - row - .5) ** 2))
                    region.union(cairo.RectangleInt(4 + inset, 4 + row, 100 - 2 * inset, 1))
            else:
                hud_w, hud_h = width - 8, height - 8
                radius = hud_h / 2
                for row in range(hud_h):
                    inset = round(radius - math.sqrt(radius ** 2 - (radius - row - .5) ** 2))
                    region.union(cairo.RectangleInt(4 + inset, 4 + row, hud_w - 2 * inset, 1))
        native.input_shape_combine_region(region, 0, 0)

    def update(self, state, hands_free=False, **look):
        changed = state != self.state
        prev_pos = self.look.get("position")
        self.state = state
        self.hands_free = hands_free
        self.polishing = bool(look.get("polishing", False)) and state == "processing"
        for key in ("waveform", "live", "text", "paper", "surface", "position", "accent", "ink", "sheet", "pill_size"):
            if key in look:
                self.look[key] = look[key]
        pos_changed = self.look.get("position") != prev_pos
        size = pill_window(self.look.get("pill_size", "compact"), bool(self.look.get("live")))
        resized = size != self._size
        if state == "idle":
            self.render()
            self.hide()
            if resized or pos_changed:
                self._use_size(size)
                self.position()
                self.set_shape()
            return
        self.render()
        if resized:
            self._use_size(size)
        if changed:
            self.energy = self.smoothed = 0.0
            self.show_all()
            self._deny_focus()
        if resized or changed or pos_changed:
            self.position()
            self.set_shape()
            GLib.idle_add(self.position)

    def on_action(self, action, _value):
        if self.state != "idle":
            if action == "cancel":
                self.cancel()
            elif action == "stop" and self.state == "recording":
                self.toggle()

    def render(self):
        surface = self.look.get("surface")
        if not surface:
            surface = "paper" if self.look.get("paper") else "charcoal"
        self.area.render({
            "listening": self.state == "recording",
            "active": self.state != "idle",
            "handsFree": self.hands_free,
            "polishing": self.polishing,
            "level": self.smoothed,
            "reducedMotion": not self.get_settings().props.gtk_enable_animations,
            "waveform": self.look.get("waveform", "bars"),
            "live": self.look.get("live", False),
            "text": self.look.get("text", ""),
            "paper": surface == "paper",
            "surface": surface,
            "accent": self.look.get("accent", "#1d1d1f"),
            "ink": self.look.get("ink", "#1d1d1f"),
            "sheet": self.look.get("sheet", "#ffffff"),
            "pillSize": self.look.get("pill_size", "compact"),
        })

    def animate(self):
        if self.get_visible() and self.state == "recording":
            self.smoothed = self.smoothed * .62 + self.energy * .38
            self.render()
        return True
