"""Desktop shortcuts, focused window tracking, and clipboard-safe insertion."""

import ctypes
import ctypes.util
import json
import os
import re
import select
import shutil
import subprocess
import tempfile
import threading
import time
import uuid
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

import dbus
import dbus.service
from dbus.mainloop.glib import DBusGMainLoop
import gi

gi.require_version("Gdk", "3.0")
from gi.repository import Gdk, Gio, GLib

try:
    import evdev
    from evdev import InputDevice, UInput, ecodes
    from evdev.uinput import UInputError
except ImportError:
    evdev = InputDevice = UInput = ecodes = None

    class UInputError(OSError):
        pass

from .config import APP_ID, DATA

ROOT = Path(__file__).resolve().parent.parent
WAYLAND_CLIPBOARD = ROOT / "build/revoice-clipboard"
REMOTE_DESKTOP_TOKEN = DATA / "remote-desktop.token"
KDE = any(part.lower() in ("kde", "plasma")
          for part in os.environ.get("XDG_CURRENT_DESKTOP", "").split(":"))
WAYLAND = bool(os.environ.get("WAYLAND_DISPLAY"))
MODIFIER_ORDER = ("Ctrl", "Shift", "Alt", "Super")
MODIFIERS = {"Ctrl": 0x04000000, "Shift": 0x02000000,
             "Alt": 0x08000000, "Super": 0x10000000}
KWIN_MODIFIERS = {"Alt": 1 << 3, "Ctrl": 1 << 4, "Shift": 1 << 5, "Super": 1 << 6}
MODIFIER_CONFIRMATION_MS = 150
PASTE_CLIPBOARD_GRACE = .9
BROWSER_PASTE_GRACE = 2.0
PASTE_READ_TIMEOUT = 1.0
NAMED_KEYS = {
    "Space": 0x20,
    "Tab": 0x01000001,
    "Backspace": 0x01000003,
    "Enter": 0x01000004,
    "Escape": 0x01000000,
    "Insert": 0x01000006,
    "Delete": 0x01000007,
    "Pause": 0x01000008,
    "Print": 0x01000009,
    "Home": 0x01000010,
    "End": 0x01000011,
    "Left": 0x01000012,
    "Up": 0x01000013,
    "Right": 0x01000014,
    "Down": 0x01000015,
    "PageUp": 0x01000016,
    "PageDown": 0x01000017,
    "ScrollLock": 0x01000026,
    "Menu": 0x01000055,
    "Grave": 0x60,
    "Minus": 0x2D,
    "Equal": 0x3D,
    "BracketLeft": 0x5B,
    "BracketRight": 0x5D,
    "Backslash": 0x5C,
    "Semicolon": 0x3B,
    "Apostrophe": 0x27,
    "Comma": 0x2C,
    "Period": 0x2E,
    "Slash": 0x2F,
    **{f"F{index}": 0x0100002F + index for index in range(1, 25)},
}
STANDALONE_KEYS = frozenset({
    *(f"F{index}" for index in range(1, 25)),
    "Pause", "Insert", "ScrollLock", "Print", "Menu",
})
KWIN = "org.kde.KWin"
ACCEL = "org.kde.kglobalaccel"
COMPONENT = ACCEL + ".Component"
SET_PRESENT = 2
NO_AUTOLOAD = 4
MARKER = "application/x-revoice-paste-"
TEXT_MIMES = ("text/plain;charset=utf-8", "text/plain", "UTF8_STRING", "STRING", "TEXT")
TERMINAL = re.compile(
    r"terminal|konsole|alacritty|kitty|wezterm|foot|ghostty|xterm|terminator|tilix|ptyxis|yakuake|contour|rxvt|sakura|guake|tilda|\bst\b",
    re.I,
)
BROWSER = re.compile(r"chrom|firefox|brave|edge|vivaldi|librewolf|waterfox|epiphany|falkon|qutebrowser|opera|webkit", re.I)


def clipboard_grace(app_class):
    # Browser pages often read the clipboard after the paste event returns.
    if BROWSER.search(app_class or ""):
        return BROWSER_PASTE_GRACE
    return PASTE_CLIPBOARD_GRACE


def parse_shortcut(shortcut):
    """Parse any user-chosen shortcut into (ordered_modifiers, key_name, modifier_only)."""
    if not isinstance(shortcut, str) or not shortcut.strip():
        raise ValueError("Choose a key or key combination.")
    mods = []
    key = ""
    for raw_part in shortcut.split("+"):
        part = raw_part.strip()
        if not part:
            raise ValueError("Choose a valid key combination.")
        if part in MODIFIERS:
            if part not in mods:
                mods.append(part)
        elif not key and (part in NAMED_KEYS or (len(part) == 1 and part.isascii() and part.isalnum())):
            key = part if part in NAMED_KEYS else part.upper()
        else:
            raise ValueError("Use modifiers (Ctrl, Shift, Alt, Super) and/or a supported key.")
    ordered_mods = tuple(m for m in MODIFIER_ORDER if m in mods)
    if not key and len(ordered_mods) < 2:
        raise ValueError("Choose at least two modifier keys, a modifier with a regular key, or a function/special key.")
    if key and not ordered_mods and key not in STANDALONE_KEYS:
        raise ValueError("Add a modifier key (Ctrl, Shift, Alt, or Super), or choose a function/special key.")
    return ordered_mods, key, not key


def qt_key(shortcut):
    mods, key, modifier_only = parse_shortcut(shortcut)
    modifiers = sum(MODIFIERS[m] for m in mods)
    key_code = (NAMED_KEYS.get(key) or ord(key)) if key else 0
    return modifiers | key_code, modifier_only


class KdeShortcut:
    supports_modifier_only = True
    backend_name = "KDE Global Shortcuts"

    def __init__(self, bus, press, release, abort, report, external):
        self.bus = bus
        self.press = press
        self.release = release
        self.abort = abort
        self.report = report
        self.external = external
        self.action = [APP_ID, "dictate", "Revoice", "Start or stop dictation"]
        self.accel = dbus.Interface(bus.get_object(ACCEL, "/kglobalaccel"), "org.kde.KGlobalAccel")
        self.matches = []
        self.shortcut = ""
        self.binding_key = 0
        self.modifier_only = False
        self.component_path = ""
        self.modifier_mask = None
        self.modifier_chord = 0
        self.chord_down = False
        self.confirmed_at = 0.0
        self.validation_timer = 0
        self.monitor = None
        self.monitor_cancel = Gio.Cancellable()
        if WAYLAND:
            try:
                self.monitor = Gio.Subprocess.new(
                    [str(ROOT / "build/revoice-modifiers")],
                    Gio.SubprocessFlags.STDOUT_PIPE | Gio.SubprocessFlags.STDERR_SILENCE,
                )
                stream = Gio.DataInputStream.new(self.monitor.get_stdout_pipe())
                stream.read_line_async(GLib.PRIORITY_DEFAULT, self.monitor_cancel, self._read_modifiers)
            except GLib.Error:
                pass

    def assign(self, shortcut):
        key, modifier_only = qt_key(shortcut)
        if modifier_only:
            support = str(self.bus.get_object(KWIN, "/KWin").supportInformation(dbus_interface=KWIN))
            version = re.search(r"KWin version:\s*(\d+)\.(\d+)", support)
            if not version or tuple(map(int, version.groups())) < (6, 1):
                raise ValueError("Modifier-only shortcuts require KDE Plasma 6.1 or later.")
        seq = dbus.Struct((dbus.Array([key, 0, 0, 0], signature="i"),))
        if not self.accel.globalShortcutAvailable(seq, APP_ID):
            owners = self.accel.getGlobalShortcutsByKey(dbus.Int32(key))
            if not owners or any(owner[0] != "dictate" or owner[2] != APP_ID for owner in owners):
                raise ValueError("That shortcut is already assigned to another desktop action.")
        if not self.component_path:
            self.accel.doRegister(self.action)
        result = self.accel.setShortcutKeys(
            self.action, dbus.Array([seq], signature="(ai)"), dbus.UInt32(SET_PRESENT | NO_AUTOLOAD),
        )
        if not result or int(result[0][0][0]) != key:
            raise ValueError("KDE couldn’t apply that shortcut.")
        if not self.component_path:
            self.component_path = str(self.accel.getComponent(APP_ID))
            for signal, callback in (("globalShortcutPressed", self._press),
                                     ("globalShortcutReleased", self._release)):
                self.matches.append(self.bus.add_signal_receiver(
                    callback, signal_name=signal, dbus_interface=COMPONENT,
                    bus_name=ACCEL, path=self.component_path,
                ))
            self.matches.append(self.bus.add_signal_receiver(
                self._changed, signal_name="yourShortcutsChanged",
                dbus_interface="org.kde.KGlobalAccel", bus_name=ACCEL, path="/kglobalaccel",
            ))
        self._set_binding(shortcut, modifier_only, key)
        return shortcut

    def _set_binding(self, shortcut, modifier_only, key=0):
        self._reset_chord()
        self.shortcut, self.modifier_only = shortcut, modifier_only
        self.binding_key = key
        self.modifier_chord = 0
        if modifier_only:
            self.modifier_chord = sum(KWIN_MODIFIERS.get(name, 0) for name in set(shortcut.split("+")))
        self._report_binding()

    def _report_binding(self):
        if self.shortcut:
            can_hold = not self.modifier_only or (self.modifier_chord != 0 and self.modifier_mask is not None)
            self.report(self.shortcut, can_hold, "")

    def _read_modifiers(self, stream, result):
        if self.monitor_cancel.is_cancelled():
            return
        try:
            line, _ = stream.read_line_finish_utf8(result)
        except GLib.Error:
            line = None
        previous = self.modifier_mask
        if line is None:
            self.modifier_mask = None
            self._reset_chord()
            self._report_binding()
            return
        self.modifier_mask = int(line)
        if previous is None:
            self._report_binding()
        elif self.modifier_chord:
            self._modifier_changed(previous)
        stream.read_line_async(GLib.PRIORITY_DEFAULT, self.monitor_cancel, self._read_modifiers)

    def _modifier_changed(self, previous):
        mask, chord = self.modifier_mask, self.modifier_chord
        if mask == chord:
            if previous & chord != chord:
                if self.validation_timer:
                    self._reset_chord()
                self.chord_down = True
                self.press(provisional=True)
        elif self.chord_down:
            self.chord_down = False
            # KDE's activation on release confirms this was a standalone shortcut.
            # The D-Bus and Wayland notifications can arrive in either order.
            if mask & ~chord:
                self.confirmed_at = 0
                self.abort()
            elif time.monotonic() - self.confirmed_at < MODIFIER_CONFIRMATION_MS / 1000:
                self.confirmed_at = 0
                self.release()
            else:
                self.validation_timer = GLib.timeout_add(MODIFIER_CONFIRMATION_MS, self._unconfirmed)

    def _unconfirmed(self):
        self.validation_timer = 0
        self.abort()
        return False

    def _reset_chord(self):
        if self.validation_timer:
            GLib.source_remove(self.validation_timer)
        active = self.chord_down or self.validation_timer
        self.validation_timer, self.chord_down, self.confirmed_at = 0, False, 0
        if active:
            self.abort()

    def _press(self, component, action, _timestamp):
        if str(component).split("|")[0] == APP_ID and action == "dictate":
            if self.modifier_chord and self.modifier_mask is not None:
                if self.validation_timer:
                    GLib.source_remove(self.validation_timer)
                    self.validation_timer = 0
                    self.release()
                else:
                    self.confirmed_at = time.monotonic()
            else:
                self.press()

    def _release(self, component, action, _timestamp):
        if str(component).split("|")[0] == APP_ID and action == "dictate" and not self.modifier_only:
            self.release()

    def _changed(self, action, keys):
        if list(action)[:2] != self.action[:2]:
            return
        key = int(keys[0][0][0]) if keys and keys[0][0] else 0
        if not key:
            self._set_binding("", False)
            self.report("", False, "The desktop shortcut was cleared.")
            return
        if key == self.binding_key:
            return
        mods = [name for name in MODIFIER_ORDER if key & MODIFIERS[name]]
        base = key & 0x01FFFFFF
        name = next((name for name, code in NAMED_KEYS.items() if code == base), "")
        if not name and (48 <= base <= 57 or 65 <= base <= 90):
            name = chr(base)
        if (base and not name) or (not base and len(mods) < 2) or (base and not mods and name not in STANDALONE_KEYS):
            self._set_binding("Desktop binding", not base, key)
            return
        shortcut = "+".join([*mods, name] if name else mods)
        self._set_binding(shortcut, not base, key)
        self.external(shortcut)

    def close(self):
        self.monitor_cancel.cancel()
        if self.monitor:
            self.monitor.force_exit()
        if self.validation_timer:
            GLib.source_remove(self.validation_timer)
        if self.component_path:
            try:
                self.accel.setInactive(self.action)
            except dbus.DBusException:
                pass
        for match in self.matches:
            match.remove()


X11_KEY_PRESS = 2
X11_KEY_RELEASE = 3
X11_GENERIC_EVENT = 35
X11_GRAB_MODE_ASYNC = 1
X11_QUEUED_AFTER_READING = 1
X11_LOCK_MASK = 1 << 1
X11_MOD2_MASK = 1 << 4
XI_ALL_MASTER_DEVICES = 1
XI_RAW_KEY_PRESS = 13
XI_RAW_KEY_RELEASE = 14
XI_KEY_REPEAT = 1 << 16
X11_MODIFIER_MASKS = {
    "Shift": 1 << 0,
    "Ctrl": 1 << 2,
    "Alt": 1 << 3,
    "Super": 1 << 6,
}
X11_MODIFIER_KEYSYMS = {
    "Ctrl": ("Control_L", "Control_R"),
    "Shift": ("Shift_L", "Shift_R"),
    "Alt": ("Alt_L", "Alt_R", "Meta_L", "Meta_R"),
    "Super": ("Super_L", "Super_R", "Hyper_L", "Hyper_R"),
}
X11_KEYSYMS = {
    "Space": "space",
    "Tab": "Tab",
    "Enter": "Return",
    "Backspace": "BackSpace",
    "Escape": "Escape",
    "Insert": "Insert",
    "Delete": "Delete",
    "Pause": "Pause",
    "Print": "Print",
    "Home": "Home",
    "End": "End",
    "Left": "Left",
    "Up": "Up",
    "Right": "Right",
    "Down": "Down",
    "PageUp": "Page_Up",
    "PageDown": "Page_Down",
    "ScrollLock": "Scroll_Lock",
    "Menu": "Menu",
    "Grave": "grave",
    "Minus": "minus",
    "Equal": "equal",
    "BracketLeft": "bracketleft",
    "BracketRight": "bracketright",
    "Backslash": "backslash",
    "Semicolon": "semicolon",
    "Apostrophe": "apostrophe",
    "Comma": "comma",
    "Period": "period",
    "Slash": "slash",
    **{f"F{index}": f"F{index}" for index in range(1, 25)},
}


def portal_trigger(shortcut):
    """Format a Revoice shortcut using XDG GlobalShortcuts preferred_trigger syntax."""
    mods, key, modifier_only = parse_shortcut(shortcut)
    if modifier_only:
        raise ValueError("This Wayland portal requires a regular or function key (modifier-only shortcuts need KDE Plasma, X11, or input-group access).")
    mod_names = {"Ctrl": "CTRL", "Shift": "SHIFT", "Alt": "ALT", "Super": "LOGO"}
    parts = [mod_names[m] for m in mods]
    if key:
        parts.append(X11_KEYSYMS.get(key, key.lower() if len(key) == 1 else key))
    return "+".join(parts)


class PortalShortcut:
    """Portal-owned bindings for Wayland desktops outside KDE."""

    supports_modifier_only = False
    backend_name = "Desktop Portal"

    @staticmethod
    def is_available(bus):
        try:
            props = dbus.Interface(
                bus.get_object("org.freedesktop.portal.Desktop", "/org/freedesktop/portal/desktop"),
                "org.freedesktop.DBus.Properties",
            )
            props.Get("org.freedesktop.portal.GlobalShortcuts", "version")
            return True
        except dbus.DBusException:
            return False

    def __init__(self, bus, press, release, _abort, report, _external):
        self.bus, self.press, self.release, self.report = bus, press, release, report
        self.portal_name = "org.freedesktop.portal.Desktop"
        self.portal_path = "/org/freedesktop/portal/desktop"
        self.interface = "org.freedesktop.portal.GlobalShortcuts"
        self.portal = dbus.Interface(bus.get_object(self.portal_name, self.portal_path), self.interface)
        self.session = None
        self.shortcut = ""
        self.matches = [
            bus.add_signal_receiver(self._activated, signal_name="Activated",
                                    dbus_interface=self.interface, bus_name=self.portal_name),
            bus.add_signal_receiver(self._deactivated, signal_name="Deactivated",
                                    dbus_interface=self.interface, bus_name=self.portal_name),
        ]
        self.request_matches = []

    def request(self, method, args, done):
        token = "revoice" + uuid.uuid4().hex
        sender = self.bus.get_unique_name().lstrip(":").replace(".", "_")
        path = "/org/freedesktop/portal/desktop/request/" + sender + "/" + token

        def response(code, results):
            if match in self.request_matches:
                self.request_matches.remove(match)
            match.remove()
            if code:
                self.report("", False, "The desktop shortcut permission was declined.")
            else:
                done(results)

        match = self.bus.add_signal_receiver(response, signal_name="Response", path=path,
                                              dbus_interface="org.freedesktop.portal.Request",
                                              bus_name=self.portal_name)
        self.request_matches.append(match)
        options = {"handle_token": token}
        if method == "CreateSession":
            options["session_handle_token"] = "revoice" + uuid.uuid4().hex
        try:
            getattr(self.portal, method)(*args, dbus.Dictionary(options, signature="sv"))
        except dbus.DBusException:
            if match in self.request_matches:
                self.request_matches.remove(match)
            match.remove()
            self.report("", False, "This desktop did not offer global shortcuts.")
            raise ValueError("This desktop did not offer global shortcuts.") from None

    def assign(self, shortcut):
        trigger = portal_trigger(shortcut)
        self.shortcut = shortcut
        self._close_session()

        def created(results):
            self.session = dbus.ObjectPath(results["session_handle"])
            properties = dbus.Dictionary({"description": "Revoice dictation", "preferred_trigger": trigger},
                                         signature="sv")
            self.request("BindShortcuts", [self.session, [("dictate", properties)], ""], bound)

        def bound(results):
            actual = next((str(p.get("trigger_description", "")) for name, p in results.get("shortcuts", [])
                           if name == "dictate"), "")
            self.report(actual, bool(actual), "" if actual else "No shortcut was assigned by the desktop.")

        self.request("CreateSession", [], created)
        return shortcut

    def _activated(self, session, key, _timestamp, _options):
        if session == self.session and key == "dictate":
            self.press()

    def _deactivated(self, session, key, _timestamp, _options):
        if session == self.session and key == "dictate":
            self.release()

    def _close_session(self):
        if self.session:
            try:
                self.bus.get_object(self.portal_name, self.session).Close(dbus_interface="org.freedesktop.portal.Session")
            except dbus.DBusException:
                pass
            self.session = None

    def close(self):
        self._close_session()
        for match in [*self.matches, *self.request_matches]:
            match.remove()


class _RawKeyState:
    """Shared press/release/chord state machine for raw keycode streams (XInput2 and evdev)."""

    def __init__(self, mod_codes):
        self.mod_codes = {name: set(codes) for name, codes in mod_codes.items()}
        self.all_mod_codes = set().union(*self.mod_codes.values()) if self.mod_codes else set()
        self.down = set()
        self.binding = None  # (required_mod_mask, trigger_codes_set, modifier_only)
        self.active = False
        self.tainted = False

    @property
    def modifier_mask(self):
        mask = 0
        for name, codes in self.mod_codes.items():
            if self.down & codes:
                mask |= X11_MODIFIER_MASKS[name]
        return mask

    def set_binding(self, required_mask, trigger_codes, modifier_only):
        was_active = self.active
        self.binding = (required_mask, set(trigger_codes), bool(modifier_only))
        self.active = False
        self.tainted = False
        return "abort" if was_active else None

    def reset(self):
        was_active = self.active
        self.down.clear()
        self.active = False
        self.tainted = False
        return "abort" if was_active else None

    def on_key(self, keycode, pressed):
        if pressed:
            if keycode in self.down:
                return None
            self.down.add(keycode)
        else:
            if keycode not in self.down:
                return None
            self.down.discard(keycode)

        binding = self.binding
        if not binding:
            if not self.down:
                self.tainted = False
            return None

        required_mask, trigger_codes, modifier_only = binding
        current_mods = self.modifier_mask
        non_mod_down = self.down - self.all_mod_codes

        if modifier_only:
            if pressed:
                if self.active:
                    if non_mod_down or (current_mods & ~required_mask):
                        self.active = False
                        self.tainted = True
                        return "abort"
                elif not self.tainted and current_mods == required_mask and not non_mod_down:
                    self.active = True
                    return "press_provisional"
                elif non_mod_down or (current_mods & ~required_mask):
                    self.tainted = True
            else:
                result = None
                if self.active and (current_mods & required_mask) != required_mask:
                    self.active = False
                    result = "release"
                if not self.down:
                    self.tainted = False
                return result
            return None

        # Regular modifier+key or standalone key shortcut.
        if pressed:
            if not self.active and keycode in trigger_codes and current_mods == required_mask:
                self.active = True
                return "press"
        else:
            if self.active and keycode in trigger_codes:
                self.active = False
                return "release"
        return None


class _XKeyEvent(ctypes.Structure):
    _fields_ = [
        ("type", ctypes.c_int),
        ("serial", ctypes.c_ulong),
        ("send_event", ctypes.c_int),
        ("display", ctypes.c_void_p),
        ("window", ctypes.c_ulong),
        ("root", ctypes.c_ulong),
        ("subwindow", ctypes.c_ulong),
        ("time", ctypes.c_ulong),
        ("x", ctypes.c_int),
        ("y", ctypes.c_int),
        ("x_root", ctypes.c_int),
        ("y_root", ctypes.c_int),
        ("state", ctypes.c_uint),
        ("keycode", ctypes.c_uint),
        ("same_screen", ctypes.c_int),
    ]


class _XGenericEventCookie(ctypes.Structure):
    _fields_ = [
        ("type", ctypes.c_int),
        ("serial", ctypes.c_ulong),
        ("send_event", ctypes.c_int),
        ("display", ctypes.c_void_p),
        ("extension", ctypes.c_int),
        ("evtype", ctypes.c_int),
        ("cookie", ctypes.c_uint),
        ("data", ctypes.c_void_p),
    ]


class _XIValuatorState(ctypes.Structure):
    _fields_ = [
        ("mask_len", ctypes.c_int),
        ("mask", ctypes.POINTER(ctypes.c_ubyte)),
        ("values", ctypes.POINTER(ctypes.c_double)),
    ]


class _XIRawEvent(ctypes.Structure):
    _fields_ = [
        ("type", ctypes.c_int),
        ("serial", ctypes.c_ulong),
        ("send_event", ctypes.c_int),
        ("display", ctypes.c_void_p),
        ("extension", ctypes.c_int),
        ("evtype", ctypes.c_int),
        ("time", ctypes.c_ulong),
        ("deviceid", ctypes.c_int),
        ("sourceid", ctypes.c_int),
        ("detail", ctypes.c_int),
        ("flags", ctypes.c_int),
        ("valuators", _XIValuatorState),
        ("raw_values", ctypes.POINTER(ctypes.c_double)),
    ]


class _XIEventMask(ctypes.Structure):
    _fields_ = [
        ("deviceid", ctypes.c_int),
        ("mask_len", ctypes.c_int),
        ("mask", ctypes.POINTER(ctypes.c_ubyte)),
    ]


class _XEvent(ctypes.Union):
    _fields_ = [
        ("type", ctypes.c_int),
        ("xkey", _XKeyEvent),
        ("xcookie", _XGenericEventCookie),
        ("pad", ctypes.c_long * 24),
    ]


class _XErrorEvent(ctypes.Structure):
    _fields_ = [
        ("type", ctypes.c_int),
        ("display", ctypes.c_void_p),
        ("resourceid", ctypes.c_ulong),
        ("serial", ctypes.c_ulong),
        ("error_code", ctypes.c_ubyte),
        ("request_code", ctypes.c_ubyte),
        ("minor_code", ctypes.c_ubyte),
    ]


_X11_ERROR_HANDLER = ctypes.CFUNCTYPE(ctypes.c_int, ctypes.c_void_p, ctypes.POINTER(_XErrorEvent))


def _load_x11():
    lib_name = ctypes.util.find_library("X11") or "libX11.so.6"
    lib = ctypes.CDLL(lib_name)
    lib.XOpenDisplay.argtypes = [ctypes.c_char_p]
    lib.XOpenDisplay.restype = ctypes.c_void_p
    lib.XCloseDisplay.argtypes = [ctypes.c_void_p]
    lib.XCloseDisplay.restype = ctypes.c_int
    lib.XDefaultRootWindow.argtypes = [ctypes.c_void_p]
    lib.XDefaultRootWindow.restype = ctypes.c_ulong
    lib.XConnectionNumber.argtypes = [ctypes.c_void_p]
    lib.XConnectionNumber.restype = ctypes.c_int
    lib.XStringToKeysym.argtypes = [ctypes.c_char_p]
    lib.XStringToKeysym.restype = ctypes.c_ulong
    lib.XKeysymToKeycode.argtypes = [ctypes.c_void_p, ctypes.c_ulong]
    lib.XKeysymToKeycode.restype = ctypes.c_ubyte
    lib.XGrabKey.argtypes = [ctypes.c_void_p, ctypes.c_int, ctypes.c_uint, ctypes.c_ulong,
                             ctypes.c_int, ctypes.c_int, ctypes.c_int]
    lib.XGrabKey.restype = ctypes.c_int
    lib.XUngrabKey.argtypes = [ctypes.c_void_p, ctypes.c_int, ctypes.c_uint, ctypes.c_ulong]
    lib.XUngrabKey.restype = ctypes.c_int
    lib.XSync.argtypes = [ctypes.c_void_p, ctypes.c_int]
    lib.XSync.restype = ctypes.c_int
    lib.XFlush.argtypes = [ctypes.c_void_p]
    lib.XFlush.restype = ctypes.c_int
    lib.XPending.argtypes = [ctypes.c_void_p]
    lib.XPending.restype = ctypes.c_int
    lib.XNextEvent.argtypes = [ctypes.c_void_p, ctypes.POINTER(_XEvent)]
    lib.XNextEvent.restype = ctypes.c_int
    lib.XEventsQueued.argtypes = [ctypes.c_void_p, ctypes.c_int]
    lib.XEventsQueued.restype = ctypes.c_int
    lib.XPeekEvent.argtypes = [ctypes.c_void_p, ctypes.POINTER(_XEvent)]
    lib.XPeekEvent.restype = ctypes.c_int
    lib.XSetErrorHandler.argtypes = [ctypes.c_void_p]
    lib.XSetErrorHandler.restype = ctypes.c_void_p
    lib.XQueryExtension.argtypes = [ctypes.c_void_p, ctypes.c_char_p,
                                    ctypes.POINTER(ctypes.c_int), ctypes.POINTER(ctypes.c_int),
                                    ctypes.POINTER(ctypes.c_int)]
    lib.XQueryExtension.restype = ctypes.c_int
    lib.XGetEventData.argtypes = [ctypes.c_void_p, ctypes.POINTER(_XGenericEventCookie)]
    lib.XGetEventData.restype = ctypes.c_int
    lib.XFreeEventData.argtypes = [ctypes.c_void_p, ctypes.POINTER(_XGenericEventCookie)]
    lib.XFreeEventData.restype = None
    lib.XInternAtom.argtypes = [ctypes.c_void_p, ctypes.c_char_p, ctypes.c_int]
    lib.XInternAtom.restype = ctypes.c_ulong
    lib.XGetWindowProperty.argtypes = [
        ctypes.c_void_p, ctypes.c_ulong, ctypes.c_ulong, ctypes.c_long, ctypes.c_long,
        ctypes.c_int, ctypes.c_ulong, ctypes.POINTER(ctypes.c_ulong), ctypes.POINTER(ctypes.c_int),
        ctypes.POINTER(ctypes.c_ulong), ctypes.POINTER(ctypes.c_ulong), ctypes.POINTER(ctypes.c_void_p),
    ]
    lib.XGetWindowProperty.restype = ctypes.c_int
    lib.XFree.argtypes = [ctypes.c_void_p]
    lib.XFree.restype = ctypes.c_int
    lib.XQueryKeymap.argtypes = [ctypes.c_void_p, ctypes.c_char * 32]
    lib.XQueryKeymap.restype = ctypes.c_int
    if hasattr(lib, "XkbSetDetectableAutoRepeat"):
        lib.XkbSetDetectableAutoRepeat.argtypes = [ctypes.c_void_p, ctypes.c_int, ctypes.POINTER(ctypes.c_int)]
        lib.XkbSetDetectableAutoRepeat.restype = ctypes.c_int
    return lib


def _load_xi():
    lib_name = ctypes.util.find_library("Xi") or "libXi.so.6"
    lib = ctypes.CDLL(lib_name)
    lib.XIQueryVersion.argtypes = [ctypes.c_void_p, ctypes.POINTER(ctypes.c_int), ctypes.POINTER(ctypes.c_int)]
    lib.XIQueryVersion.restype = ctypes.c_int
    lib.XISelectEvents.argtypes = [ctypes.c_void_p, ctypes.c_ulong, ctypes.POINTER(_XIEventMask), ctypes.c_int]
    lib.XISelectEvents.restype = ctypes.c_int
    return lib


def _load_xtst():
    lib_name = ctypes.util.find_library("Xtst") or "libXtst.so.6"
    lib = ctypes.CDLL(lib_name)
    lib.XTestFakeKeyEvent.argtypes = [ctypes.c_void_p, ctypes.c_uint, ctypes.c_int, ctypes.c_ulong]
    lib.XTestFakeKeyEvent.restype = ctypes.c_int
    return lib


def parse_x11_shortcut(shortcut):
    """Validate and split a Revoice shortcut into (x11_mod_mask, x11_keysym_name)."""
    mods, key, _modifier_only = parse_shortcut(shortcut)
    mask = sum(X11_MODIFIER_MASKS[m] for m in mods)
    key_name = X11_KEYSYMS.get(key, key.lower() if len(key) == 1 else key) if key else ""
    return mask, key_name


class X11Shortcut:
    """Native X11 global hotkeys via XInput2 raw key events (with XGrabKey fallback)."""

    backend_name = "X11 Global Hotkey"

    def __init__(self, _bus, press, release, abort, report, _external):
        self.press = press
        self.release = release
        self.abort = abort
        self.report = report
        self.x11 = _load_x11()
        self.display = self.x11.XOpenDisplay(None)
        if not self.display:
            raise OSError("Could not open X11 display for global shortcuts.")
        self.root = self.x11.XDefaultRootWindow(self.display)
        self.lock = threading.Lock()
        self.wake_r, self.wake_w = os.pipe()
        self.stop_event = threading.Event()
        self.shortcut = ""
        self.binding = None  # XGrabKey fallback: (keycode, mod_mask)
        self.held = False
        self.xi_opcode = 0
        self.use_xi2 = False
        self.supports_modifier_only = False
        self._state = _RawKeyState(self._resolve_modifier_keycodes())
        self._init_xi2()
        self.thread = threading.Thread(target=self._loop, name="revoice-x11-shortcut", daemon=True)
        self.thread.start()

    @property
    def modifier_mask(self):
        return self._state.modifier_mask if self.use_xi2 else 0

    def _resolve_modifier_keycodes(self):
        mod_codes = {}
        for mod_name, keysyms in X11_MODIFIER_KEYSYMS.items():
            codes = set()
            for sym_name in keysyms:
                keysym = self.x11.XStringToKeysym(sym_name.encode("ascii"))
                if keysym:
                    code = int(self.x11.XKeysymToKeycode(self.display, keysym))
                    if code:
                        codes.add(code)
            mod_codes[mod_name] = codes
        return mod_codes

    def _init_xi2(self):
        try:
            xi = _load_xi()
            opcode = ctypes.c_int(0)
            first_ev = ctypes.c_int(0)
            first_err = ctypes.c_int(0)
            if not self.x11.XQueryExtension(
                self.display, b"XInputExtension",
                ctypes.byref(opcode), ctypes.byref(first_ev), ctypes.byref(first_err),
            ):
                return
            major, minor = ctypes.c_int(2), ctypes.c_int(0)
            if xi.XIQueryVersion(self.display, ctypes.byref(major), ctypes.byref(minor)) != 0 or major.value < 2:
                return
            mask_buf = (ctypes.c_ubyte * 4)(0, 0, 0, 0)
            mask_buf[XI_RAW_KEY_PRESS >> 3] |= 1 << (XI_RAW_KEY_PRESS & 7)
            mask_buf[XI_RAW_KEY_RELEASE >> 3] |= 1 << (XI_RAW_KEY_RELEASE & 7)
            ev_mask = _XIEventMask(XI_ALL_MASTER_DEVICES, 4, mask_buf)
            xi.XISelectEvents(self.display, self.root, ctypes.byref(ev_mask), 1)
            if hasattr(self.x11, "XkbSetDetectableAutoRepeat"):
                supported = ctypes.c_int(0)
                self.x11.XkbSetDetectableAutoRepeat(self.display, 1, ctypes.byref(supported))
            self.x11.XSync(self.display, 0)
            self.xi_opcode = opcode.value
            self.use_xi2 = True
            self.supports_modifier_only = True
        except OSError:
            self.use_xi2 = False
            self.supports_modifier_only = False

    def _wake(self):
        try:
            os.write(self.wake_w, b"w")
        except OSError:
            pass

    def _grab_variants(self, keycode, mask):
        for extra in (0, X11_LOCK_MASK, X11_MOD2_MASK, X11_LOCK_MASK | X11_MOD2_MASK):
            self.x11.XGrabKey(
                self.display, keycode, mask | extra, self.root,
                1, X11_GRAB_MODE_ASYNC, X11_GRAB_MODE_ASYNC,
            )

    def _ungrab_variants(self, keycode, mask):
        for extra in (0, X11_LOCK_MASK, X11_MOD2_MASK, X11_LOCK_MASK | X11_MOD2_MASK):
            self.x11.XUngrabKey(self.display, keycode, mask | extra, self.root)

    def assign(self, shortcut):
        mask, key_name = parse_x11_shortcut(shortcut)
        modifier_only = not key_name
        trigger_codes = set()
        keycode = 0
        if key_name:
            keysym = self.x11.XStringToKeysym(key_name.encode("ascii"))
            if not keysym:
                raise ValueError(f"Couldn’t map key '{key_name}' on this keyboard layout.")
            keycode = int(self.x11.XKeysymToKeycode(self.display, keysym))
            if not keycode:
                raise ValueError(f"Key '{key_name}' is not available on this X11 keyboard layout.")
            trigger_codes.add(keycode)

        if self.use_xi2:
            with self.lock:
                self._state.mod_codes = self._resolve_modifier_keycodes()
                self._state.all_mod_codes = set().union(*self._state.mod_codes.values())
                if modifier_only:
                    for mod_name, mod_bit in X11_MODIFIER_MASKS.items():
                        if (mask & mod_bit) and not self._state.mod_codes.get(mod_name):
                            raise ValueError(f"Modifier '{mod_name}' is not available on this keyboard layout.")
                action = self._state.set_binding(mask, trigger_codes, modifier_only)
                self.shortcut = shortcut
            if action == "abort":
                GLib.idle_add(self.abort)
            self._wake()
            self.report(shortcut, True, "")
            return shortcut

        if modifier_only:
            raise ValueError("Modifier-only shortcuts on X11 require the XInput2 extension (libXi).")

        errors = []

        @_X11_ERROR_HANDLER
        def on_error(_disp, err_ptr):
            errors.append(int(err_ptr.contents.error_code))
            return 0

        with self.lock:
            previous = self.binding
            prev_handler = self.x11.XSetErrorHandler(on_error)
            try:
                if previous:
                    self._ungrab_variants(*previous)
                self.x11.XSync(self.display, 0)
                errors.clear()
                self._grab_variants(keycode, mask)
                self.x11.XSync(self.display, 0)
                if errors:
                    self._ungrab_variants(keycode, mask)
                    if previous:
                        self._grab_variants(*previous)
                    self.x11.XSync(self.display, 0)
                    raise ValueError("That shortcut is already used by another app or your desktop. Try a different combo.")
                self.binding = (keycode, mask)
                self.shortcut = shortcut
                self.held = False
            finally:
                self.x11.XSetErrorHandler(prev_handler)
        self._wake()
        self.report(shortcut, True, "")
        return shortcut

    def _dispatch_action(self, action):
        if action == "press":
            GLib.idle_add(self.press)
        elif action == "press_provisional":
            GLib.idle_add(self.press, True)
        elif action == "release":
            GLib.idle_add(self.release)
        elif action == "abort":
            GLib.idle_add(self.abort)

    def _is_key_physically_down(self, keycode):
        if keycode <= 0 or keycode >= 256:
            return False
        keymap = (ctypes.c_char * 32)()
        self.x11.XQueryKeymap(self.display, keymap)
        return bool(keymap[keycode >> 3][0] & (1 << (keycode & 7)))

    def _loop(self):
        x_fd = self.x11.XConnectionNumber(self.display)
        event = _XEvent()
        peek = _XEvent()
        while not self.stop_event.is_set():
            try:
                readable, _, _ = select.select([x_fd, self.wake_r], [], [], 0.25)
            except (OSError, ValueError):
                break
            if self.wake_r in readable:
                try:
                    os.read(self.wake_r, 64)
                except OSError:
                    pass
            if self.stop_event.is_set():
                break
            with self.lock:
                while self.x11.XPending(self.display) > 0:
                    self.x11.XNextEvent(self.display, ctypes.byref(event))
                    if self.use_xi2 and event.type == X11_GENERIC_EVENT and event.xcookie.extension == self.xi_opcode:
                        if self.x11.XGetEventData(self.display, ctypes.byref(event.xcookie)):
                            try:
                                evtype = event.xcookie.evtype
                                if evtype in (XI_RAW_KEY_PRESS, XI_RAW_KEY_RELEASE) and event.xcookie.data:
                                    raw = ctypes.cast(event.xcookie.data, ctypes.POINTER(_XIRawEvent)).contents
                                    keycode = int(raw.detail)
                                    if evtype == XI_RAW_KEY_PRESS:
                                        if raw.flags & XI_KEY_REPEAT:
                                            continue
                                        action = self._state.on_key(keycode, True)
                                    else:
                                        # Guard against X11 auto-repeat bounce releases.
                                        if self._is_key_physically_down(keycode):
                                            continue
                                        action = self._state.on_key(keycode, False)
                                    if action:
                                        self._dispatch_action(action)
                            finally:
                                self.x11.XFreeEventData(self.display, ctypes.byref(event.xcookie))
                        continue
                    binding = self.binding
                    if not binding:
                        continue
                    keycode, _mask = binding
                    if event.type == X11_KEY_PRESS and event.xkey.keycode == keycode:
                        if not self.held:
                            self.held = True
                            GLib.idle_add(self.press)
                    elif event.type == X11_KEY_RELEASE and event.xkey.keycode == keycode:
                        if self.x11.XEventsQueued(self.display, X11_QUEUED_AFTER_READING) > 0:
                            self.x11.XPeekEvent(self.display, ctypes.byref(peek))
                            if (peek.type == X11_KEY_PRESS
                                    and peek.xkey.keycode == event.xkey.keycode
                                    and peek.xkey.time == event.xkey.time):
                                continue
                        if self.held:
                            self.held = False
                            GLib.idle_add(self.release)

    def close(self):
        self.stop_event.set()
        self._wake()
        if self.thread.is_alive():
            self.thread.join(timeout=1.0)
        with self.lock:
            if self.display:
                if self.binding:
                    self._ungrab_variants(*self.binding)
                    self.binding = None
                self.x11.XSync(self.display, 0)
                self.x11.XCloseDisplay(self.display)
                self.display = None
        for fd in (self.wake_r, self.wake_w):
            try:
                os.close(fd)
            except OSError:
                pass


def _evdev_code_map():
    if ecodes is None:
        return {}, {}
    mod_codes = {
        "Ctrl": {ecodes.KEY_LEFTCTRL, ecodes.KEY_RIGHTCTRL},
        "Shift": {ecodes.KEY_LEFTSHIFT, ecodes.KEY_RIGHTSHIFT},
        "Alt": {ecodes.KEY_LEFTALT, ecodes.KEY_RIGHTALT},
        "Super": {ecodes.KEY_LEFTMETA, ecodes.KEY_RIGHTMETA},
    }
    key_codes = {
        "Space": ecodes.KEY_SPACE,
        "Tab": ecodes.KEY_TAB,
        "Backspace": ecodes.KEY_BACKSPACE,
        "Enter": ecodes.KEY_ENTER,
        "Escape": ecodes.KEY_ESC,
        "Insert": ecodes.KEY_INSERT,
        "Delete": ecodes.KEY_DELETE,
        "Pause": ecodes.KEY_PAUSE,
        "Print": ecodes.KEY_SYSRQ,
        "Home": ecodes.KEY_HOME,
        "End": ecodes.KEY_END,
        "Left": ecodes.KEY_LEFT,
        "Up": ecodes.KEY_UP,
        "Right": ecodes.KEY_RIGHT,
        "Down": ecodes.KEY_DOWN,
        "PageUp": ecodes.KEY_PAGEUP,
        "PageDown": ecodes.KEY_PAGEDOWN,
        "ScrollLock": ecodes.KEY_SCROLLLOCK,
        "Menu": ecodes.KEY_COMPOSE,
        "Grave": ecodes.KEY_GRAVE,
        "Minus": ecodes.KEY_MINUS,
        "Equal": ecodes.KEY_EQUAL,
        "BracketLeft": ecodes.KEY_LEFTBRACE,
        "BracketRight": ecodes.KEY_RIGHTBRACE,
        "Backslash": ecodes.KEY_BACKSLASH,
        "Semicolon": ecodes.KEY_SEMICOLON,
        "Apostrophe": ecodes.KEY_APOSTROPHE,
        "Comma": ecodes.KEY_COMMA,
        "Period": ecodes.KEY_DOT,
        "Slash": ecodes.KEY_SLASH,
    }
    for ch in "ABCDEFGHIJKLMNOPQRSTUVWXYZ0123456789":
        code = getattr(ecodes, f"KEY_{ch}", None)
        if code is not None:
            key_codes[ch] = code
    for index in range(1, 25):
        code = getattr(ecodes, f"KEY_F{index}", None)
        if code is not None:
            key_codes[f"F{index}"] = code
    return mod_codes, key_codes


def _open_evdev_keyboards():
    if evdev is None or InputDevice is None or ecodes is None:
        return []
    devices = []
    for path in evdev.list_devices():
        try:
            dev = InputDevice(path)
        except OSError:
            continue
        try:
            if (dev.name or "").startswith("Revoice"):
                dev.close()
                continue
            keys = set(dev.capabilities().get(ecodes.EV_KEY, ()))
            if ecodes.KEY_A in keys and ecodes.KEY_SPACE in keys:
                devices.append(dev)
            else:
                dev.close()
        except OSError:
            dev.close()
    return devices


class EvdevShortcut:
    """Direct Linux evdev keyboard listener (used on Wayland when portal is absent or for modifier-only combos)."""

    supports_modifier_only = True
    backend_name = "Linux Input"

    @staticmethod
    def available():
        devs = _open_evdev_keyboards()
        for dev in devs:
            dev.close()
        return bool(devs)

    def __init__(self, _bus, press, release, abort, report, _external):
        self.press = press
        self.release = release
        self.abort = abort
        self.report = report
        self.devices = _open_evdev_keyboards()
        if not self.devices:
            raise OSError("No readable keyboard input devices found.")
        mod_codes, self.key_codes = _evdev_code_map()
        self._state = _RawKeyState(mod_codes)
        self.lock = threading.Lock()
        self.wake_r, self.wake_w = os.pipe()
        self.stop_event = threading.Event()
        self.shortcut = ""
        self.thread = threading.Thread(target=self._loop, name="revoice-evdev-shortcut", daemon=True)
        self.thread.start()

    @property
    def modifier_mask(self):
        return self._state.modifier_mask

    def _wake(self):
        try:
            os.write(self.wake_w, b"w")
        except OSError:
            pass

    def assign(self, shortcut):
        mods, key, modifier_only = parse_shortcut(shortcut)
        mask = sum(X11_MODIFIER_MASKS[m] for m in mods)
        trigger_codes = set()
        if key:
            code = self.key_codes.get(key)
            if code is None:
                raise ValueError(f"Key '{key}' is not supported by the Linux input backend.")
            trigger_codes.add(code)
        with self.lock:
            action = self._state.set_binding(mask, trigger_codes, modifier_only)
            self.shortcut = shortcut
        if action == "abort":
            GLib.idle_add(self.abort)
        self._wake()
        self.report(shortcut, True, "")
        return shortcut

    def _loop(self):
        while not self.stop_event.is_set():
            with self.lock:
                fds = {dev.fd: dev for dev in self.devices}
            if not fds:
                break
            try:
                readable, _, _ = select.select([*fds.keys(), self.wake_r], [], [], 0.25)
            except (OSError, ValueError):
                break
            if self.wake_r in readable:
                try:
                    os.read(self.wake_r, 64)
                except OSError:
                    pass
            if self.stop_event.is_set():
                break
            for fd in readable:
                if fd == self.wake_r:
                    continue
                dev = fds.get(fd)
                if dev is None:
                    continue
                try:
                    for ev in dev.read():
                        if ev.type != ecodes.EV_KEY or ev.value == 2:
                            continue
                        with self.lock:
                            action = self._state.on_key(ev.code, ev.value == 1)
                        if action == "press":
                            GLib.idle_add(self.press)
                        elif action == "press_provisional":
                            GLib.idle_add(self.press, True)
                        elif action == "release":
                            GLib.idle_add(self.release)
                        elif action == "abort":
                            GLib.idle_add(self.abort)
                except BlockingIOError:
                    continue
                except OSError:
                    with self.lock:
                        if dev in self.devices:
                            self.devices.remove(dev)
                    try:
                        dev.close()
                    except OSError:
                        pass

    def close(self):
        self.stop_event.set()
        self._wake()
        if self.thread.is_alive():
            self.thread.join(timeout=1.0)
        with self.lock:
            for dev in self.devices:
                try:
                    dev.close()
                except OSError:
                    pass
            self.devices.clear()
        for fd in (self.wake_r, self.wake_w):
            try:
                os.close(fd)
            except OSError:
                pass


class WaylandShortcut:
    """Adaptive Wayland shortcut manager: uses Desktop Portal by default and evdev when available."""

    def __init__(self, bus, press, release, abort, report, external):
        self.bus = bus
        self._callbacks = (press, release, abort, report, external)
        self.portal_available = PortalShortcut.is_available(bus)
        self.evdev_available = EvdevShortcut.available()
        self.supports_modifier_only = self.evdev_available
        self._active = None
        self._active_kind = ""
        self.shortcut = ""

    @property
    def backend_name(self):
        if self._active is not None:
            return self._active.backend_name
        if self.portal_available:
            return PortalShortcut.backend_name
        if self.evdev_available:
            return EvdevShortcut.backend_name
        return PortalShortcut.backend_name

    @property
    def modifier_mask(self):
        return getattr(self._active, "modifier_mask", 0) or 0

    def _switch(self, kind, cls):
        if self._active is not None and self._active_kind == kind:
            return self._active
        if self._active is not None:
            self._active.close()
            self._active = None
            self._active_kind = ""
        self._active = cls(self.bus, *self._callbacks)
        self._active_kind = kind
        return self._active

    def assign(self, shortcut):
        _mods, _key, modifier_only = parse_shortcut(shortcut)
        if modifier_only or not self.portal_available:
            if self.evdev_available:
                backend = self._switch("evdev", EvdevShortcut)
                self.shortcut = backend.assign(shortcut)
                return self.shortcut
            if modifier_only:
                raise ValueError("Modifier-only shortcuts on this Wayland desktop need input-group access, or choose a modifier with a regular/function key.")
            raise ValueError("This Wayland desktop does not expose the Global Shortcuts portal.")
        backend = self._switch("portal", PortalShortcut)
        self.shortcut = backend.assign(shortcut)
        return self.shortcut

    def close(self):
        if self._active is not None:
            self._active.close()
            self._active = None
            self._active_kind = ""


def shortcut_backend_name(shortcuts=None):
    if shortcuts is not None and getattr(shortcuts, "backend_name", ""):
        return shortcuts.backend_name
    if KDE:
        return "KDE Global Shortcuts"
    if not WAYLAND:
        return "X11 Global Hotkey"
    return "Desktop Portal"


class _X11FocusTracker:
    """Query the active X11 window ID and WM_CLASS without external tools."""

    def __init__(self):
        self.x11 = _load_x11()
        self.display = self.x11.XOpenDisplay(None)
        if not self.display:
            raise OSError("Could not open X11 display for focus tracking.")
        self.root = self.x11.XDefaultRootWindow(self.display)
        self.lock = threading.Lock()
        self.atom_active = self.x11.XInternAtom(self.display, b"_NET_ACTIVE_WINDOW", 0)
        self.atom_wm_class = self.x11.XInternAtom(self.display, b"WM_CLASS", 0)
        self.atom_wm_pid = self.x11.XInternAtom(self.display, b"_NET_WM_PID", 0)
        self._noop_handler = _X11_ERROR_HANDLER(lambda _d, _e: 0)

    def _get_prop(self, window, atom, max_words=64):
        actual_type = ctypes.c_ulong(0)
        actual_format = ctypes.c_int(0)
        nitems = ctypes.c_ulong(0)
        bytes_after = ctypes.c_ulong(0)
        prop_ptr = ctypes.c_void_p(0)
        status = self.x11.XGetWindowProperty(
            self.display, window, atom, 0, max_words, 0, 0,
            ctypes.byref(actual_type), ctypes.byref(actual_format),
            ctypes.byref(nitems), ctypes.byref(bytes_after), ctypes.byref(prop_ptr),
        )
        if status != 0 or not prop_ptr.value or nitems.value == 0:
            if prop_ptr.value:
                self.x11.XFree(prop_ptr)
            return None, 0
        try:
            fmt = actual_format.value
            count = nitems.value
            if fmt == 32:
                values = ctypes.cast(prop_ptr, ctypes.POINTER(ctypes.c_ulong))
                return [int(values[i]) for i in range(count)], 32
            if fmt == 8:
                return ctypes.string_at(prop_ptr.value, count), 8
            return None, fmt
        finally:
            self.x11.XFree(prop_ptr)

    def active_window(self):
        with self.lock:
            if not self.display:
                return ("", "")
            prev = self.x11.XSetErrorHandler(self._noop_handler)
            try:
                vals, fmt = self._get_prop(self.root, self.atom_active, 2)
                if fmt != 32 or not vals or not vals[0]:
                    return ("", "")
                wid = vals[0]
                pids, pfmt = self._get_prop(wid, self.atom_wm_pid, 2)
                if pfmt == 32 and pids and pids[0] == os.getpid():
                    return ("", "")
                raw_cls, cfmt = self._get_prop(wid, self.atom_wm_class, 64)
                app_class = ""
                if cfmt == 8 and raw_cls:
                    parts = [p.decode("utf-8", errors="replace") for p in raw_cls.split(b"\x00") if p]
                    app_class = parts[-1] if parts else ""
                return (f"x11:{wid}", app_class)
            finally:
                self.x11.XSetErrorHandler(prev)

    def close(self):
        with self.lock:
            if self.display:
                self.x11.XCloseDisplay(self.display)
                self.display = None


def _hyprland_active_window():
    try:
        res = subprocess.run(["hyprctl", "activewindow", "-j"], capture_output=True, text=True, timeout=0.4)
        if res.returncode != 0 or not res.stdout.strip():
            return ("", "")
        data = json.loads(res.stdout)
        if not isinstance(data, dict) or not data.get("address") or data.get("pid") == os.getpid():
            return ("", "")
        return (f"hypr:{data['address']}", str(data.get("class") or data.get("initialClass") or ""))
    except (OSError, subprocess.SubprocessError, ValueError):
        return ("", "")


def _sway_find_focused(node):
    if not isinstance(node, dict):
        return None
    if node.get("focused") and node.get("type") in ("con", "floating_con"):
        return node
    for key in ("nodes", "floating_nodes"):
        for child in node.get(key) or ():
            found = _sway_find_focused(child)
            if found is not None:
                return found
    return None


def _sway_active_window():
    try:
        res = subprocess.run(["swaymsg", "-t", "get_tree"], capture_output=True, text=True, timeout=0.4)
        if res.returncode != 0 or not res.stdout.strip():
            return ("", "")
        node = _sway_find_focused(json.loads(res.stdout))
        if not node or node.get("pid") == os.getpid():
            return ("", "")
        props = node.get("window_properties") or {}
        app_class = str(node.get("app_id") or props.get("class") or props.get("instance") or "")
        return (f"sway:{node.get('id', '')}", app_class)
    except (OSError, subprocess.SubprocessError, ValueError):
        return ("", "")


class FocusService(dbus.service.Object):
    def __init__(self, bus):
        self.bus = bus
        self.name = dbus.service.BusName(APP_ID + ".Focus", bus=bus, do_not_queue=True)
        super().__init__(self.name, "/io/github/revoice/Revoice/Focus")
        self._window = ("", "")
        self.locked = False
        self.editable = None  # True = text field, False = confirmed non-text, None = unknown
        self.scripting = None
        self.lock_matches = []
        self.a11y_listener = None
        self.revision = 0
        self._last_real_window = ""
        self._focus_identity = None
        self._editable_roles = ()
        self._non_editable_roles = ()
        self._editable_state = None
        self._x11_focus = None
        self._wm_query = None
        self.tracks_focus = False
        self._init_a11y()
        self._init_screensaver()
        if KDE:
            scripting = dbus.Interface(bus.get_object(KWIN, "/Scripting"), "org.kde.kwin.Scripting")
            try:
                scripting.unloadScript("revoice-focus")
                script_id = bus.call_blocking(
                    KWIN, "/Scripting", "org.kde.kwin.Scripting", "loadScript", "ss",
                    (str(Path(__file__).with_name("focus.js")), "revoice-focus"), timeout=3,
                )
                if script_id >= 0:
                    script = bus.get_object(KWIN, f"/Scripting/Script{script_id}")
                    script.run(dbus_interface="org.kde.kwin.Script")
                    self.scripting = scripting
                    self.tracks_focus = True
            except dbus.DBusException:
                pass
        elif not WAYLAND:
            try:
                self._x11_focus = _X11FocusTracker()
                self._wm_query = self._x11_focus.active_window
                self.tracks_focus = True
            except OSError:
                self.tracks_focus = False
        elif os.environ.get("HYPRLAND_INSTANCE_SIGNATURE") and shutil.which("hyprctl"):
            self._wm_query = _hyprland_active_window
            self.tracks_focus = True
        elif os.environ.get("SWAYSOCK") and shutil.which("swaymsg"):
            self._wm_query = _sway_active_window
            self.tracks_focus = True

    def _init_screensaver(self):
        for service, path in (
            ("org.freedesktop.ScreenSaver", "/ScreenSaver"),
            ("org.gnome.ScreenSaver", "/org/gnome/ScreenSaver"),
            ("org.xfce.ScreenSaver", "/"),
            ("org.cinnamon.ScreenSaver", "/org/cinnamon/ScreenSaver"),
        ):
            try:
                match = self.bus.add_signal_receiver(
                    self._lock_changed, signal_name="ActiveChanged",
                    dbus_interface=service, bus_name=service, path=path,
                )
                self.lock_matches.append(match)
            except dbus.DBusException:
                continue
            try:
                active = self.bus.call_blocking(service, path, service, "GetActive", "", (), timeout=.3)
                self.locked = bool(active)
                break
            except dbus.DBusException:
                continue

    @property
    def window(self):
        query = getattr(self, "_wm_query", None)
        if query is not None:
            current = query()
            if current[0] != self._window[0]:
                if current[0]:
                    last_real = getattr(self, "_last_real_window", "")
                    if last_real and current[0] != last_real:
                        self.revision = getattr(self, "revision", 0) + 1
                    self._last_real_window = current[0]
                    self.editable = None
                else:
                    self.editable = False
                self._focus_identity = None
            self._window = current
        return self._window

    @window.setter
    def window(self, value):
        self._window = value

    def _init_a11y(self):
        try:
            import gi
            gi.require_version("Atspi", "2.0")
            from gi.repository import Atspi
            self._editable_roles = frozenset({
                Atspi.Role.ENTRY,
                Atspi.Role.TEXT,
                Atspi.Role.PASSWORD_TEXT,
                Atspi.Role.TERMINAL,
                Atspi.Role.SPIN_BUTTON,
                Atspi.Role.COMBO_BOX,
                Atspi.Role.DOCUMENT_TEXT,
                Atspi.Role.DOCUMENT_EMAIL,
                Atspi.Role.AUTOCOMPLETE,
            })
            self._non_editable_roles = frozenset({
                Atspi.Role.PUSH_BUTTON,
                Atspi.Role.TOGGLE_BUTTON,
                Atspi.Role.CHECK_BOX,
                Atspi.Role.RADIO_BUTTON,
                Atspi.Role.MENU,
                Atspi.Role.MENU_BAR,
                Atspi.Role.MENU_ITEM,
                Atspi.Role.CHECK_MENU_ITEM,
                Atspi.Role.RADIO_MENU_ITEM,
                Atspi.Role.PAGE_TAB,
                Atspi.Role.LIST_ITEM,
                Atspi.Role.TREE_ITEM,
                Atspi.Role.SLIDER,
                Atspi.Role.SCROLL_BAR,
                Atspi.Role.LINK,
                Atspi.Role.TOOL_BAR,
                Atspi.Role.STATUS_BAR,
                Atspi.Role.DESKTOP_FRAME,
                Atspi.Role.DESKTOP_ICON,
                Atspi.Role.ICON,
                Atspi.Role.IMAGE,
                Atspi.Role.LABEL,
            })
            self._editable_state = Atspi.StateType.EDITABLE
            listener = Atspi.EventListener.new(self._on_a11y_focus)
            if listener.register("object:state-changed:focused"):
                self.a11y_listener = listener
        except Exception:
            self.a11y_listener = None

    @staticmethod
    def _is_descendant_pid(pid, ancestor_pid):
        if not pid or pid <= 0:
            return False
        if pid == ancestor_pid:
            return True
        current = pid
        for _ in range(6):
            try:
                stat = Path(f"/proc/{current}/stat").read_text(encoding="ascii", errors="ignore")
                close = stat.rfind(")")
                if close < 0:
                    return False
                ppid = int(stat[close + 2:].split()[1])
            except (OSError, ValueError, IndexError):
                return False
            if ppid == ancestor_pid:
                return True
            if ppid <= 1 or ppid == current:
                return False
            current = ppid
        return False

    def _ignore_a11y_app(self, app):
        if app is None:
            return False
        try:
            pid = int(app.get_process_id() or 0)
        except Exception:
            pid = 0
        if self._is_descendant_pid(pid, os.getpid()):
            return True
        try:
            name = (app.get_name() or "").casefold()
        except Exception:
            name = ""
        return name in {
            "revoice", "webkitwebprocess", "webkitnetworkprocess",
            "plasmashell", "kwin_wayland", "kwin_x11", "kded5", "kded6",
            "xdg-desktop-portal", "xdg-desktop-portal-kde", "org.kde.kglobalaccel",
        }

    def _classify_a11y_source(self, source):
        """Return True for editable text targets, False for confirmed non-text controls, None when ambiguous."""
        node = source
        first_role = None
        for _ in range(5):
            if node is None:
                break
            try:
                role = node.get_role()
                if first_role is None:
                    first_role = role
                if role in self._editable_roles:
                    return True
                states = node.get_state_set()
                if states is not None and self._editable_state is not None and states.contains(self._editable_state):
                    return True
                node = node.get_parent()
            except Exception:
                break
        if first_role in getattr(self, "_non_editable_roles", ()):
            return False
        return None

    def _on_a11y_focus(self, event):
        try:
            # Ignore blur (detail1 == 0) events: they arrive asynchronously out of order
            # across apps and fire on tooltips/menus, falsely marking text boxes non-editable.
            if not event or not event.detail1 or event.source is None:
                return
            source = event.source
            app = source.get_application()
            if self._ignore_a11y_app(app):
                return
            editable = self._classify_a11y_source(source)
            self.editable = editable
            try:
                pid = int(app.get_process_id() or 0) if app is not None else 0
            except Exception:
                pid = 0
            try:
                role = int(source.get_role())
            except Exception:
                role = -1
            try:
                name = source.get_name() or ""
            except Exception:
                name = ""
            identity = (pid, role, name)
            previous = getattr(self, "_focus_identity", None)
            if previous is not None and identity != previous and editable is not None:
                self.revision = getattr(self, "revision", 0) + 1
            self._focus_identity = identity
        except Exception:
            pass

    def has_text_target(self):
        """Return False when we can confirm no editable text box is focused."""
        token, app_class = self.window
        if KDE or getattr(self, "tracks_focus", False):
            if not token:
                return False
            if TERMINAL.search(app_class or ""):
                return True
        if self.editable is False:
            return False
        return True

    @dbus.service.method(APP_ID + ".Focus", in_signature="ss", out_signature="")
    def Changed(self, token, app_class):
        new_token, new_class = str(token), str(app_class)
        if new_token != self._window[0]:
            if new_token:
                last_real = getattr(self, "_last_real_window", "")
                if last_real and new_token != last_real:
                    self.revision = getattr(self, "revision", 0) + 1
                self._last_real_window = new_token
                self.editable = None
            else:
                self.editable = False
            self._focus_identity = None
        self._window = (new_token, new_class)

    def _lock_changed(self, locked):
        self.locked = bool(locked)

    def close(self):
        if self.a11y_listener:
            try:
                self.a11y_listener.deregister("object:state-changed:focused")
            except Exception:
                pass
            self.a11y_listener = None
        for match in getattr(self, "lock_matches", ()):
            match.remove()
        self.lock_matches = []
        if self.scripting:
            try:
                self.scripting.unloadScript("revoice-focus")
            except dbus.DBusException:
                pass
        if self._x11_focus:
            self._x11_focus.close()
            self._x11_focus = None
        self.remove_from_connection()


def session_bus():
    DBusGMainLoop(set_as_default=True)
    return dbus.SessionBus()


def sources():
    if shutil.which("pactl"):
        try:
            result = subprocess.run(["pactl", "list", "short", "sources"], capture_output=True,
                                    text=True, check=True, timeout=2)
            rows = []
            for line in result.stdout.splitlines():
                fields = line.split("\t")
                if len(fields) >= 2 and not fields[1].endswith(".monitor"):
                    name = fields[1].removeprefix("alsa_input.").split(".")[-1]
                    rows.append((fields[1], name.replace("__", " · ").replace("_", " ").removesuffix(" · source")))
            if rows:
                return rows
        except (OSError, subprocess.SubprocessError):
            pass
    if shutil.which("arecord"):
        try:
            result = subprocess.run(["arecord", "-l"], capture_output=True, text=True, check=True, timeout=2)
            rows = []
            for line in result.stdout.splitlines():
                match = re.match(r"^card\s+(\d+):\s+\S+\s+\[([^\]]+)\],\s+device\s+(\d+):\s+([^\[]+)", line)
                if match:
                    card, card_name, dev, dev_name = match.groups()
                    rows.append((f"alsa:plughw:{card},{dev}", f"{card_name.strip()} · {dev_name.strip()}"))
            return rows
        except (OSError, subprocess.SubprocessError):
            pass
    return []


class ClipboardError(Exception):
    pass


class ClipboardChanged(ClipboardError):
    pass


class _XTestKeyboard:
    """Send Ctrl+V / Ctrl+Shift+V on X11 via libXtst (zero permissions needed)."""

    def __init__(self):
        self.x11 = _load_x11()
        self.xtst = _load_xtst()
        self.display = self.x11.XOpenDisplay(None)
        if not self.display:
            raise OSError("Could not open X11 display for paste injection.")
        self.ctrl = int(self.x11.XKeysymToKeycode(self.display, self.x11.XStringToKeysym(b"Control_L")))
        self.shift = int(self.x11.XKeysymToKeycode(self.display, self.x11.XStringToKeysym(b"Shift_L")))
        self.v = int(self.x11.XKeysymToKeycode(self.display, self.x11.XStringToKeysym(b"v")))
        if not (self.ctrl and self.v):
            self.close()
            raise OSError("Could not map Ctrl+V keycodes on X11.")

    def send_paste(self, terminal):
        keys = [self.ctrl]
        if terminal and self.shift:
            keys.append(self.shift)
        keys.append(self.v)
        try:
            for code in keys:
                self.xtst.XTestFakeKeyEvent(self.display, code, 1, 0)
            self.x11.XFlush(self.display)
            time.sleep(.025)
        finally:
            for code in reversed(keys):
                self.xtst.XTestFakeKeyEvent(self.display, code, 0, 0)
            self.x11.XFlush(self.display)

    def close(self):
        if self.display:
            self.x11.XCloseDisplay(self.display)
            self.display = None


class _PortalRemoteDesktopKeyboard:
    """Send paste keystrokes on Wayland via org.freedesktop.portal.RemoteDesktop (no /dev/uinput needed)."""

    PORTAL = "org.freedesktop.portal.Desktop"
    PATH = "/org/freedesktop/portal/desktop"
    IFACE = "org.freedesktop.portal.RemoteDesktop"
    KEYSYM_CTRL_L = 0xFFE3
    KEYSYM_SHIFT_L = 0xFFE1
    KEYSYM_V = 0x0076

    def __init__(self, bus):
        self.bus = bus
        self.session = None
        self._start_session()

    def _run_on_main(self, fn, timeout=15.0):
        if threading.current_thread() is threading.main_thread():
            return fn()
        done = threading.Event()
        box = {}

        def wrapper():
            try:
                box["value"] = fn()
            except BaseException as error:
                box["error"] = error
            finally:
                done.set()
            return False

        GLib.idle_add(wrapper)
        if not done.wait(timeout):
            raise OSError("Timed out waiting for RemoteDesktop portal.")
        if "error" in box:
            raise box["error"]
        return box.get("value")

    def _portal_call(self, method, args, options, timeout=15.0):
        done = threading.Event()
        outcome = {}

        def start():
            token = "revoice" + uuid.uuid4().hex
            sender = self.bus.get_unique_name().lstrip(":").replace(".", "_")
            req_path = f"/org/freedesktop/portal/desktop/request/{sender}/{token}"
            opts = dict(options)
            opts["handle_token"] = token
            match = None

            def on_response(code, results):
                if match is not None:
                    match.remove()
                outcome["code"] = int(code)
                outcome["results"] = results
                done.set()

            match = self.bus.add_signal_receiver(
                on_response, signal_name="Response", path=req_path,
                dbus_interface="org.freedesktop.portal.Request", bus_name=self.PORTAL,
            )
            try:
                portal = dbus.Interface(self.bus.get_object(self.PORTAL, self.PATH), self.IFACE)
                getattr(portal, method)(*args, dbus.Dictionary(opts, signature="sv"))
            except dbus.DBusException as error:
                match.remove()
                outcome["error"] = error
                done.set()
            return False

        GLib.idle_add(start)
        if not done.wait(timeout):
            raise OSError("RemoteDesktop portal timed out.")
        if "error" in outcome:
            raise OSError(str(outcome["error"]))
        if outcome.get("code", 1) != 0:
            raise OSError("RemoteDesktop permission was declined.")
        return outcome.get("results", {})

    def _read_restore_token(self):
        try:
            return REMOTE_DESKTOP_TOKEN.read_text(encoding="utf-8").strip()
        except OSError:
            return ""

    def _save_restore_token(self, token):
        if not token:
            return
        try:
            REMOTE_DESKTOP_TOKEN.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
            fd = os.open(REMOTE_DESKTOP_TOKEN, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
            with os.fdopen(fd, "w", encoding="utf-8") as handle:
                handle.write(str(token))
        except OSError:
            pass

    def _start_session(self):
        created = self._portal_call("CreateSession", [], {"session_handle_token": "revoice" + uuid.uuid4().hex}, timeout=3.0)
        session = dbus.ObjectPath(created["session_handle"])
        try:
            select_opts = {"types": dbus.UInt32(1), "persist_mode": dbus.UInt32(2)}
            saved = self._read_restore_token()
            if saved:
                select_opts["restore_token"] = saved
            self._portal_call("SelectDevices", [session], select_opts, timeout=3.0)
            started = self._portal_call("Start", [session, ""], {}, timeout=20.0)
            token = started.get("restore_token")
            if token:
                self._save_restore_token(str(token))
            self.session = session
        except BaseException:
            self._close_path(session)
            raise

    def send_paste(self, terminal):
        keys = [self.KEYSYM_CTRL_L]
        if terminal:
            keys.append(self.KEYSYM_SHIFT_L)
        keys.append(self.KEYSYM_V)

        def press():
            portal = dbus.Interface(self.bus.get_object(self.PORTAL, self.PATH), self.IFACE)
            empty = dbus.Dictionary({}, signature="sv")
            for sym in keys:
                portal.NotifyKeyboardKeysym(self.session, empty, dbus.Int32(sym), dbus.UInt32(1))

        def release():
            portal = dbus.Interface(self.bus.get_object(self.PORTAL, self.PATH), self.IFACE)
            empty = dbus.Dictionary({}, signature="sv")
            for sym in reversed(keys):
                portal.NotifyKeyboardKeysym(self.session, empty, dbus.Int32(sym), dbus.UInt32(0))

        self._run_on_main(press, timeout=2.0)
        try:
            time.sleep(.025)
        finally:
            self._run_on_main(release, timeout=2.0)

    def _close_path(self, path):
        def do_close():
            try:
                self.bus.get_object(self.PORTAL, path).Close(dbus_interface="org.freedesktop.portal.Session")
            except dbus.DBusException:
                pass
        try:
            self._run_on_main(do_close, timeout=1.0)
        except OSError:
            pass

    def close(self):
        if self.session:
            session, self.session = self.session, None
            self._close_path(session)


class _CliPasteKeyboard:
    """Fallback paste injector using wtype, xdotool, or ydotool when available."""

    def __init__(self, tool):
        self.tool = tool

    def send_paste(self, terminal):
        if self.tool == "wtype":
            cmd = ["wtype", "-M", "ctrl", "-M", "shift", "-k", "v", "-m", "shift", "-m", "ctrl"] if terminal else [
                "wtype", "-M", "ctrl", "-k", "v", "-m", "ctrl"
            ]
        elif self.tool == "xdotool":
            cmd = ["xdotool", "key", "--clearmodifiers", "ctrl+shift+v" if terminal else "ctrl+v"]
        else:  # ydotool
            cmd = ["ydotool", "key", "29:1", "42:1", "47:1", "47:0", "42:0", "29:0"] if terminal else [
                "ydotool", "key", "29:1", "47:1", "47:0", "29:0"
            ]
        subprocess.run(cmd, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, timeout=2, check=True)

    def close(self):
        pass


def _gtk_clipboard_call(fn, timeout=1.5):
    from gi.repository import Gtk

    def run():
        clipboard = Gtk.Clipboard.get(Gdk.SELECTION_CLIPBOARD)
        return fn(clipboard)

    if threading.current_thread() is threading.main_thread():
        return run()
    done = threading.Event()
    box = {}

    def wrapper():
        try:
            box["value"] = run()
        except BaseException as error:
            box["error"] = error
        finally:
            done.set()
        return False

    GLib.idle_add(wrapper)
    if not done.wait(timeout):
        raise ClipboardError("The desktop clipboard timed out.")
    if "error" in box:
        raise box["error"]
    return box.get("value")


def _wayland_data_control_supported():
    if not WAYLAND_CLIPBOARD.is_file():
        return False
    try:
        subprocess.run([str(WAYLAND_CLIPBOARD), "--list-types"],
                       capture_output=True, timeout=1, check=True)
        return True
    except (OSError, subprocess.SubprocessError):
        return False


class Paste:
    def __init__(self, focus, modifiers_down=lambda: False):
        self.focus = focus
        self.modifiers_down = modifiers_down
        self.keyboard = None
        self._data_control = None
        self.lock = threading.Lock()

    @property
    def busy(self):
        return self.lock.locked()

    def check_target(self, original, allowed):
        if not allowed() or self.focus.locked:
            raise ClipboardError("Focus changed. The transcript is available to copy.")
        if getattr(self.focus, "tracks_focus", True):
            if original[0] != self.focus.window[0]:
                raise ClipboardError("Focus changed. The transcript is available to copy.")
            if not original[0]:
                raise ClipboardError("Revoice couldn’t verify the focused window. The transcript is available to copy.")

    def wait_for_release(self, original, allowed):
        deadline = time.monotonic() + 4
        self.check_target(original, allowed)
        while self.modifiers_down():
            if time.monotonic() >= deadline:
                raise ClipboardError("Release the shortcut keys before pasting. The transcript is available to copy.")
            time.sleep(.02)
            self.check_target(original, allowed)

    def wait_for_target(self, original, allowed):
        # A compositor can briefly report another surface while the HUD maps.
        # Only continue if the same window actually regains focus.
        if not getattr(self.focus, "tracks_focus", True):
            self.check_target(original, allowed)
            return
        deadline = time.monotonic() + .3
        while (original[0] and original[0] != self.focus.window[0]
               and allowed() and not self.focus.locked and time.monotonic() < deadline):
            time.sleep(.02)
        self.check_target(original, allowed)

    def prepare_keyboard(self, interactive=True):
        if self.keyboard:
            return
        if not WAYLAND:
            try:
                self.keyboard = _XTestKeyboard()
                return
            except OSError:
                pass
            if shutil.which("xdotool"):
                self.keyboard = _CliPasteKeyboard("xdotool")
                return
        if UInput is not None and ecodes is not None:
            keys = [ecodes.KEY_LEFTCTRL, ecodes.KEY_LEFTSHIFT, ecodes.KEY_V]
            try:
                self.keyboard = UInput({ecodes.EV_KEY: keys}, name="Revoice Paste")
                self.wait_for_keyboard()
                return
            except (OSError, UInputError):
                pass
        if WAYLAND:
            if not KDE and shutil.which("wtype"):
                self.keyboard = _CliPasteKeyboard("wtype")
                return
            if shutil.which("ydotool"):
                self.keyboard = _CliPasteKeyboard("ydotool")
                return
            bus = getattr(self.focus, "bus", None)
            if bus is not None and (interactive or REMOTE_DESKTOP_TOKEN.is_file()):
                try:
                    self.keyboard = _PortalRemoteDesktopKeyboard(bus)
                    return
                except OSError:
                    pass
        raise ClipboardError("Automatic paste needs XTest, wtype, or desktop input access. Transcript copied to clipboard.")

    def warm(self):
        """Best-effort pre-warm of clipboard probe and non-interactive paste keyboard."""
        if not self.lock.acquire(blocking=False):
            return
        try:
            if WAYLAND and self._data_control is None:
                self._data_control = _wayland_data_control_supported()
            try:
                self.prepare_keyboard(interactive=False)
            except (ClipboardError, OSError):
                pass
        finally:
            self.lock.release()

    def warm_async(self):
        threading.Thread(target=self.warm, name="revoice-paste-warm", daemon=True).start()

    def wait_for_keyboard(self):
        device = getattr(self.keyboard, "device", None)
        if KDE and WAYLAND and device:
            device_name = Path(device.path).name
            deadline = time.monotonic() + 1.5
            while time.monotonic() < deadline:
                try:
                    keyboards = self.focus.bus.call_blocking(
                        KWIN, "/org/kde/KWin/InputDevice", "org.kde.KWin.InputDeviceManager",
                        "ListKeyboards", "", (), timeout=.3,
                    )
                except dbus.DBusException:
                    break
                if device_name in keyboards:
                    return
                time.sleep(.03)
            else:
                self.close()
                raise ClipboardError("KDE didn’t register the paste keyboard. The transcript is available to copy.")
        time.sleep(.3)

    def close(self):
        if self.keyboard:
            self.keyboard.close()
            self.keyboard = None

    def send_keys(self, terminal):
        if hasattr(self.keyboard, "send_paste"):
            self.keyboard.send_paste(terminal)
            return
        modifiers = [ecodes.KEY_LEFTCTRL]
        if terminal:
            modifiers.append(ecodes.KEY_LEFTSHIFT)
        try:
            for key in modifiers:
                self.keyboard.write(ecodes.EV_KEY, key, 1)
                self.keyboard.syn()
            time.sleep(.008)
            self.keyboard.write(ecodes.EV_KEY, ecodes.KEY_V, 1)
            self.keyboard.syn()
            time.sleep(.025)
        finally:
            self.keyboard.write(ecodes.EV_KEY, ecodes.KEY_V, 0)
            self.keyboard.syn()
            time.sleep(.008)
            for key in reversed(modifiers):
                self.keyboard.write(ecodes.EV_KEY, key, 0)
                self.keyboard.syn()

    def insert(self, text, original, paste_key, done, allowed):
        if not self.lock.acquire(blocking=False):
            GLib.idle_add(done, "Another paste is still finishing. Copy the transcript from History.")
            return

        def work():
            detail = ""
            try:
                self.wait_for_target(original, allowed)
                self.wait_for_release(original, allowed)
                try:
                    self.prepare_keyboard()
                except ClipboardError as error:
                    try:
                        copy_text(text)
                    except (ClipboardError, OSError, subprocess.SubprocessError):
                        pass
                    raise error
                terminal = paste_key == "terminal" or (paste_key == "auto" and TERMINAL.search(original[1]))
                if WAYLAND:
                    self.wayland(text, terminal, original, allowed)
                else:
                    self.x11(text, terminal, original, allowed)
            except (ClipboardError, OSError, subprocess.SubprocessError) as error:
                detail = str(error) if isinstance(error, ClipboardError) else "Automatic paste is unavailable. Copy the transcript manually."
            finally:
                self.lock.release()
            GLib.idle_add(done, detail)

        threading.Thread(target=work, daemon=True).start()

    def wayland(self, text, terminal, original, allowed):
        if self._data_control is None:
            self._data_control = _wayland_data_control_supported()
        if not self._data_control:
            self._wayland_fallback(text, terminal, original, allowed)
            return
        helper = WAYLAND_CLIPBOARD
        marker = MARKER + uuid.uuid4().hex
        encoded = text.encode("utf-8")
        temp = [(mime, encoded) for mime in TEXT_MIMES[:3]] + [(marker, b""), ("x-kde-passwordManagerHint", b"secret")]
        previous = []

        def snapshot():
            try:
                previous.extend(read_wayland_clipboard())
            except (OSError, subprocess.SubprocessError) as error:
                raise ClipboardError("The previous clipboard couldn’t be read. The transcript is available to copy.") from error
            self.check_target(original, allowed)

        current = offer(helper, temp, before_publish=snapshot)
        try:
            time.sleep(.02)
            self.wait_for_release(original, allowed)
            if current.poll() is not None:
                raise ClipboardError("The clipboard changed before paste. The transcript is available to copy.")
            if select.select([current.stdout], [], [], 0)[0]:
                os.read(current.stdout.fileno(), 4096)
            self.check_target(original, allowed)
            self.send_keys(terminal)
            sent_at = time.monotonic()
            readable, _, _ = select.select([current.stdout], [], [], PASTE_READ_TIMEOUT)
            if not readable or b"read" not in os.read(current.stdout.fileno(), 4096):
                raise ClipboardError("Revoice couldn’t confirm that the app read the clipboard. The transcript is available to copy.")
            time.sleep(max(0, sent_at + clipboard_grace(original[1]) - time.monotonic()))
        finally:
            try:
                if previous:
                    offer(helper, previous, expected_marker=marker)
                else:
                    result = subprocess.run([str(helper), "--clear-if", marker], timeout=1.5,
                                            stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
                    if result.returncode != 4:
                        result.check_returncode()
            except ClipboardChanged:
                pass
            except (ClipboardError, OSError, subprocess.SubprocessError) as error:
                raise ClipboardError("The previous clipboard couldn’t be restored.") from error
            finally:
                current.stdout.close()
                if current.poll() is None:
                    current.terminate()
                current.wait(timeout=2)

    def _wayland_fallback(self, text, terminal, original, allowed):
        """Clipboard paste fallback for Wayland compositors without ext-data-control-v1 (e.g. GNOME)."""
        encoded = text.encode("utf-8")
        previous = None
        if shutil.which("wl-paste") and shutil.which("wl-copy"):
            types_res = subprocess.run(["wl-paste", "--list-types"], capture_output=True, timeout=1)
            mimes = types_res.stdout.decode(errors="replace").splitlines() if types_res.returncode == 0 else []
            if any(m.startswith("image/") or m == "text/uri-list" for m in mimes):
                raise ClipboardError("The clipboard contains an image or file. Copy the transcript manually.")
            prev_res = subprocess.run(["wl-paste", "--no-newline"], capture_output=True, timeout=1)
            if prev_res.returncode == 0:
                previous = prev_res.stdout
            subprocess.run(["wl-copy"], input=encoded, stdout=subprocess.DEVNULL,
                           stderr=subprocess.DEVNULL, timeout=1.5, check=True)
            time.sleep(0.08)
            self.wait_for_release(original, allowed)
            self.send_keys(terminal)
            time.sleep(clipboard_grace(original[1]))
            if previous is not None:
                cur_res = subprocess.run(["wl-paste", "--no-newline"], capture_output=True, timeout=1)
                if cur_res.returncode == 0 and cur_res.stdout == encoded:
                    subprocess.run(["wl-copy"], input=previous, stdout=subprocess.DEVNULL,
                                   stderr=subprocess.DEVNULL, timeout=1.5)
            return

        previous_text = _gtk_clipboard_call(lambda cb: cb.wait_for_text())
        _gtk_clipboard_call(lambda cb: (cb.set_text(text, -1), cb.store()))
        time.sleep(0.08)
        self.wait_for_release(original, allowed)
        self.send_keys(terminal)
        time.sleep(clipboard_grace(original[1]))
        if previous_text is not None:
            current_text = _gtk_clipboard_call(lambda cb: cb.wait_for_text())
            if current_text == text:
                _gtk_clipboard_call(lambda cb: (cb.set_text(previous_text, -1), cb.store()))

    def x11(self, text, terminal, original, allowed):
        encoded = text.encode("utf-8")
        if shutil.which("xclip"):
            formats = subprocess.run(["xclip", "-selection", "clipboard", "-o", "-t", "TARGETS"],
                                     capture_output=True, timeout=1)
            mime_names = formats.stdout.decode(errors="replace").splitlines() if formats.returncode == 0 else []
            if any(name.startswith("image/") or name == "text/uri-list" for name in mime_names):
                raise ClipboardError("The clipboard contains an image or file. Copy the transcript manually.")
            previous = subprocess.run(["xclip", "-selection", "clipboard", "-o", "-t", "UTF8_STRING"],
                                      capture_output=True, timeout=1)
            process = subprocess.Popen(["xclip", "-selection", "clipboard", "-quiet"],
                                       stdin=subprocess.PIPE, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
            process.stdin.write(encoded)
            process.stdin.close()
            time.sleep(0.07)
            try:
                self.wait_for_release(original, allowed)
                self.send_keys(terminal)
                time.sleep(clipboard_grace(original[1]))
                clip = subprocess.run(["xclip", "-selection", "clipboard", "-o"],
                                      capture_output=True, timeout=1)
                if clip.returncode == 0 and clip.stdout == encoded and previous.returncode == 0:
                    subprocess.run(["xclip", "-selection", "clipboard"], input=previous.stdout,
                                   stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, timeout=1)
            finally:
                if process.poll() is None:
                    process.terminate()
                    process.wait(timeout=1)
            return

        if shutil.which("xsel"):
            previous = subprocess.run(["xsel", "--clipboard", "--output"], capture_output=True, timeout=1)
            subprocess.run(["xsel", "--clipboard", "--input"], input=encoded,
                           stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, timeout=1, check=True)
            time.sleep(0.07)
            self.wait_for_release(original, allowed)
            self.send_keys(terminal)
            time.sleep(clipboard_grace(original[1]))
            clip = subprocess.run(["xsel", "--clipboard", "--output"], capture_output=True, timeout=1)
            if clip.returncode == 0 and clip.stdout == encoded and previous.returncode == 0:
                subprocess.run(["xsel", "--clipboard", "--input"], input=previous.stdout,
                               stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, timeout=1)
            return

        previous_text = _gtk_clipboard_call(lambda cb: cb.wait_for_text())
        _gtk_clipboard_call(lambda cb: (cb.set_text(text, -1), cb.store()))
        time.sleep(0.07)
        self.wait_for_release(original, allowed)
        self.send_keys(terminal)
        time.sleep(clipboard_grace(original[1]))
        if previous_text is not None:
            current_text = _gtk_clipboard_call(lambda cb: cb.wait_for_text())
            if current_text == text:
                _gtk_clipboard_call(lambda cb: (cb.set_text(previous_text, -1), cb.store()))


def wayland_types():
    # wl-paste falls back to a focused window on some KDE installations.
    result = subprocess.run([str(WAYLAND_CLIPBOARD), "--list-types"],
                            capture_output=True, text=True, timeout=1, check=True)
    return list(dict.fromkeys(result.stdout.splitlines()))


def read_wayland_clipboard():
    types = [mime for mime in wayland_types()
             if mime != "application/x-kde-onlyReplaceEmpty" and not mime.startswith(MARKER)]
    if len(types) > 16 and "image/png" in types:
        # Qt advertises the same image in dozens of interchangeable encodings.
        types = [mime for mime in types if mime == "image/png"
                 or not mime.startswith(("image/", "application/x-qt-image"))]
    if len(types) > 16:
        preferred = [mime for mime in types if mime in (*TEXT_MIMES, "text/html", "text/uri-list", "image/png")]
        remainder = [mime for mime in types if mime not in preferred]
        types = (preferred + remainder)[:16]
    def read(mime):
        return subprocess.run([str(WAYLAND_CLIPBOARD), "--read", mime],
                              capture_output=True, timeout=1, check=True).stdout
    with ThreadPoolExecutor(max_workers=4) as workers:
        data = list(workers.map(read, types))
    if sum(map(len, data)) > 16 * 1024 * 1024:
        raise ClipboardError("The clipboard is too large to restore safely.")
    return list(zip(types, data))


def offer(helper, entries, before_publish=None, expected_marker=None):
    directory = Path(tempfile.mkdtemp(prefix="revoice-clip-", dir=os.environ.get("XDG_RUNTIME_DIR")))
    process = None
    try:
        (directory / "manifest").write_text("".join(mime + "\n" for mime, _ in entries))
        for index, (_, content) in enumerate(entries):
            (directory / str(index)).write_bytes(content)
        args = [str(helper), str(directory)]
        if before_publish:
            args.append("--guarded-offer")
        if expected_marker:
            args.extend(("--expect-marker", expected_marker))
        process = subprocess.Popen(args, stdout=subprocess.PIPE, bufsize=0,
                                   stdin=subprocess.PIPE if before_publish else subprocess.DEVNULL,
                                   stderr=subprocess.DEVNULL, start_new_session=True)
        if before_publish:
            if offer_status(process) != b"watching":
                raise ClipboardError("This Wayland session couldn’t watch the clipboard.")
            before_publish()
            process.stdin.write(b"p")
            process.stdin.close()
        status = offer_status(process)
        if status == b"changed":
            raise ClipboardChanged("The clipboard changed before paste. The transcript is available to copy.")
        if status != b"ready":
            raise ClipboardError("This Wayland session couldn’t publish the clipboard.")
    except BaseException:
        if process:
            if process.stdin:
                process.stdin.close()
            if process.poll() is None:
                process.terminate()
            process.wait(timeout=2)
            process.stdout.close()
        raise
    finally:
        shutil.rmtree(directory, ignore_errors=True)
    if not before_publish:
        process.stdout.close()
    threading.Thread(target=process.wait, daemon=True).start()
    return process


def offer_status(process):
    readable, _, _ = select.select([process.stdout], [], [], 1)
    return process.stdout.readline().strip() if readable else b""


def copy_text(text):
    if WAYLAND:
        if WAYLAND_CLIPBOARD.is_file():
            encoded = text.encode("utf-8")
            try:
                offer(WAYLAND_CLIPBOARD, [(mime, encoded) for mime in TEXT_MIMES[:3]])
                return
            except ClipboardError:
                pass
        if shutil.which("wl-copy"):
            subprocess.run(["wl-copy"], input=text.encode("utf-8"), stdout=subprocess.DEVNULL,
                           stderr=subprocess.DEVNULL, timeout=2, check=True)
            return
        _gtk_clipboard_call(lambda cb: (cb.set_text(text, -1), cb.store()))
    else:
        try:
            _gtk_clipboard_call(lambda cb: (cb.set_text(text, -1), cb.store()))
        except Exception:
            if shutil.which("xclip"):
                subprocess.run(["xclip", "-selection", "clipboard"], input=text.encode("utf-8"),
                               stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, timeout=2, check=True)
            elif shutil.which("xsel"):
                subprocess.run(["xsel", "--clipboard", "--input"], input=text.encode("utf-8"),
                               stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, timeout=2, check=True)
            else:
                raise
