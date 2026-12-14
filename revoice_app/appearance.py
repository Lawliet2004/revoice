"""App appearance: desktop themes, accents, type, and floating pill style.

The GTK shell, the home WebView, and the floating dictation pill all read these choices.
Audio and sign-in state are not part of appearance.
"""

import re
from pathlib import Path

THEME = Path(__file__).with_name("theme.css")

TONES = ("snow", "neutral", "warm", "cool", "obsidian", "graphite", "midnight", "espresso")
LIGHT_TONES = ("snow", "neutral", "warm", "cool")
DARK_TONES_ORDERED = ("obsidian", "graphite", "midnight", "espresso")
DARK_TONES = frozenset(DARK_TONES_ORDERED)
ACCENTS = ("ink", "cobalt", "sea", "teal", "emerald", "forest", "copper", "amber", "coral", "rose", "plum", "violet")
TEXT_SIZES = ("compact", "regular", "large")
CORNERS = ("sharp", "soft", "round")
WAVEFORMS = ("bars", "ink", "ribbon", "dots")
PILL_SIZES = ("compact", "regular", "large")
PILL_SURFACES = ("charcoal", "obsidian", "paper", "tinted", "frosted")
PILL_POSITIONS = ("bottom", "top")
BORDER_STYLES = ("subtle", "crisp")
DENSITIES = ("compact", "regular", "roomy")
READING_FACES = ("sans", "book", "mono")

TONE_LABELS = {
    "snow": "Light",
    "neutral": "Stone",
    "warm": "Warm Paper",
    "cool": "Mist",
    "obsidian": "Dark",
    "graphite": "Graphite",
    "midnight": "Midnight",
    "espresso": "Espresso",
}

ACCENT_LABELS = {
    "ink": "Graphite",
    "cobalt": "Blue",
    "sea": "Slate",
    "teal": "Teal",
    "emerald": "Green",
    "forest": "Sage",
    "copper": "Bronze",
    "amber": "Amber",
    "coral": "Coral",
    "rose": "Rose",
    "plum": "Plum",
    "violet": "Indigo",
}

APPEARANCE_PRESETS = (
    (
        "apple_light",
        "Light",
        {"tone": "snow", "accent": "violet", "reading_face": "sans", "corners": "soft",
         "waveform": "bars", "pill_surface": "charcoal", "border_style": "subtle"},
    ),
    (
        "apple_dark",
        "Dark",
        {"tone": "obsidian", "accent": "violet", "reading_face": "sans", "corners": "soft",
         "waveform": "bars", "pill_surface": "obsidian", "border_style": "subtle"},
    ),
    (
        "editorial",
        "Warm Paper",
        {"tone": "warm", "accent": "ink", "reading_face": "book", "corners": "soft",
         "waveform": "ink", "pill_surface": "charcoal", "border_style": "subtle"},
    ),
    (
        "graphite",
        "Graphite Blue",
        {"tone": "graphite", "accent": "cobalt", "reading_face": "sans", "corners": "soft",
         "waveform": "bars", "pill_surface": "charcoal", "border_style": "subtle"},
    ),
    (
        "mono_dark",
        "Studio Mono",
        {"tone": "obsidian", "accent": "sea", "reading_face": "mono", "corners": "sharp",
         "waveform": "bars", "pill_surface": "obsidian", "border_style": "crisp"},
    ),
)

DENSITY_SCALE = {"compact": "0.88", "regular": "1", "roomy": "1.14"}
FONT_SERIF = {
    "sans": '-apple-system, "SF Pro Text", "Inter", "Segoe UI Variable Text", "Segoe UI", ui-sans-serif, system-ui, sans-serif',
    "book": '"Iowan Old Style", "New York", Charter, "Bitstream Charter", Georgia, ui-serif, serif',
    "mono": '"SF Mono", "Cascadia Mono", "JetBrains Mono", "Source Code Pro", ui-monospace, monospace',
}
PREVIEW_FAMILY = {
    "sans": "sans-serif",
    "book": 'Charter, "Bitstream Charter", "Noto Serif", serif',
    "mono": "monospace",
}
PREVIEW_PX = {"compact": 22, "regular": 26, "large": 32}

PAPER = {
    "snow": {
        "base": "#f5f6fb", "base2": "#e9ebf4", "surface": "#ffffff", "surface3": "#f1f2f8",
        "line": "#e1e3ee", "line_soft": "#edeef5", "well": "#f5f6fb",
        "ink": "#202238", "ink2": "#464965", "muted": "#646782",
        "titlebar": "#f5f6fb", "titlebar_top": "#f5f6fb", "titlebar_bottom": "#f5f6fb",
        "selection": "#d8e6fb", "scrollbar": "#c7c7cc", "ink_rgb": "32, 34, 56",
        "web_surface": "#ffffff", "web_surface_3": "#f5f6fb", "web_line": "#e1e3ee",
        "web_line_soft": "#edeef5", "web_muted": "#646782", "web_faint": "#8e8e93",
        "web_glow": "transparent", "web_sheet": "#ffffff",
        "web_head_a": "#ffffff", "web_head_b": "#ffffff", "web_head_c": "#ffffff",
        "web_foot": "#fafafa",
        "action_fg": "#ffffff", "card_bg": "#ffffff", "card_hover": "#f9f9fb",
        "badge_bg": "#f1f2f8", "success": "#248a3d", "success_bg": "#edf8f0",
        "backdrop_alpha": "0.26",
    },
    "neutral": {
        "base": "#f1f1ef", "base2": "#e5e5e2", "surface": "#fafaf9", "surface3": "#eeeeec",
        "line": "#e2e2de", "line_soft": "#ecece9", "well": "#f4f4f2",
        "ink": "#1c1c1a", "ink2": "#40403d", "muted": "#6c6c67",
        "titlebar": "#f1f1ef", "titlebar_top": "#f1f1ef", "titlebar_bottom": "#f1f1ef",
        "selection": "#e0e0db", "scrollbar": "#c5c5bf", "ink_rgb": "28, 28, 26",
        "web_surface": "#fafaf9", "web_surface_3": "#eeeeec", "web_line": "#e2e2de",
        "web_line_soft": "#ecece9", "web_muted": "#6c6c67", "web_faint": "#8a8a84",
        "web_glow": "transparent", "web_sheet": "#ffffff",
        "web_head_a": "#ffffff", "web_head_b": "#ffffff", "web_head_c": "#ffffff",
        "web_foot": "#f9f9f7",
        "action_fg": "#ffffff", "card_bg": "#ffffff", "card_hover": "#f7f7f5",
        "badge_bg": "#eeeeec", "success": "#248a3d", "success_bg": "#edf7f0",
        "backdrop_alpha": "0.28",
    },
    "warm": {
        "base": "#f3f0ea", "base2": "#e8e3da", "surface": "#fcfbf8", "surface3": "#f0ece4",
        "line": "#e4ded3", "line_soft": "#eee9e0", "well": "#f6f3ed",
        "ink": "#211e1a", "ink2": "#464038", "muted": "#70685e",
        "titlebar": "#f3f0ea", "titlebar_top": "#f3f0ea", "titlebar_bottom": "#f3f0ea",
        "selection": "#e7decb", "scrollbar": "#cac2b6", "ink_rgb": "33, 30, 26",
        "web_surface": "#fcfbf8", "web_surface_3": "#f0ece4", "web_line": "#e4ded3",
        "web_line_soft": "#eee9e0", "web_muted": "#70685e", "web_faint": "#8d8478",
        "web_glow": "transparent", "web_sheet": "#ffffff",
        "web_head_a": "#ffffff", "web_head_b": "#ffffff", "web_head_c": "#ffffff",
        "web_foot": "#faf8f4",
        "action_fg": "#ffffff", "card_bg": "#ffffff", "card_hover": "#f8f6f1",
        "badge_bg": "#f0ece4", "success": "#247a45", "success_bg": "#ecf6ef",
        "backdrop_alpha": "0.28",
    },
    "cool": {
        "base": "#e7eef2", "base2": "#dae4ea", "surface": "#f8fafb", "surface3": "#ebf1f5",
        "line": "#d6e0e6", "line_soft": "#e5edf2", "well": "#eff4f7",
        "ink": "#1a232a", "ink2": "#3a4852", "muted": "#61707a",
        "titlebar": "#e7eef2", "titlebar_top": "#e7eef2", "titlebar_bottom": "#e7eef2",
        "selection": "#d1e1ec", "scrollbar": "#bac8d1", "ink_rgb": "26, 35, 42",
        "web_surface": "#f8fafb", "web_surface_3": "#ebf1f5", "web_line": "#d6e0e6",
        "web_line_soft": "#e5edf2", "web_muted": "#61707a", "web_faint": "#7d8c96",
        "web_glow": "transparent", "web_sheet": "#ffffff",
        "web_head_a": "#ffffff", "web_head_b": "#ffffff", "web_head_c": "#ffffff",
        "web_foot": "#f6f9fb",
        "action_fg": "#ffffff", "card_bg": "#ffffff", "card_hover": "#f2f6f9",
        "badge_bg": "#ebf1f5", "success": "#207a4d", "success_bg": "#eaf6ef",
        "backdrop_alpha": "0.28",
    },
    "obsidian": {
        "base": "#141416", "base2": "#242428", "surface": "#1c1c1e", "surface3": "#262629",
        "line": "#303034", "line_soft": "#26262a", "well": "#202023",
        "ink": "#f5f5f7", "ink2": "#c7c7cc", "muted": "#8e8e93",
        "titlebar": "#141416", "titlebar_top": "#141416", "titlebar_bottom": "#141416",
        "selection": "#2f3a4f", "scrollbar": "#424247", "ink_rgb": "245, 245, 247",
        "web_surface": "#1c1c1e", "web_surface_3": "#262629", "web_line": "#303034",
        "web_line_soft": "#26262a", "web_muted": "#98989d", "web_faint": "#6e6e73",
        "web_glow": "transparent", "web_sheet": "#202023",
        "web_head_a": "#202023", "web_head_b": "#202023", "web_head_c": "#202023",
        "web_foot": "#1d1d20",
        "action_fg": "#141416", "card_bg": "#222225", "card_hover": "#28282c",
        "badge_bg": "#2c2c30", "success": "#30d158", "success_bg": "#1a2b20",
        "backdrop_alpha": "0.52",
    },
    "graphite": {
        "base": "#181817", "base2": "#282725", "surface": "#201f1e", "surface3": "#2b2a28",
        "line": "#363532", "line_soft": "#2c2b29", "well": "#242321",
        "ink": "#f2f1ee", "ink2": "#c7c5bf", "muted": "#918e87",
        "titlebar": "#181817", "titlebar_top": "#181817", "titlebar_bottom": "#181817",
        "selection": "#3a3834", "scrollbar": "#484642", "ink_rgb": "242, 241, 238",
        "web_surface": "#201f1e", "web_surface_3": "#2b2a28", "web_line": "#363532",
        "web_line_soft": "#2c2b29", "web_muted": "#96938c", "web_faint": "#73706a",
        "web_glow": "transparent", "web_sheet": "#242321",
        "web_head_a": "#242321", "web_head_b": "#242321", "web_head_c": "#242321",
        "web_foot": "#21201e",
        "action_fg": "#181817", "card_bg": "#262523", "card_hover": "#2d2c29",
        "badge_bg": "#302f2c", "success": "#34c759", "success_bg": "#1d2b21",
        "backdrop_alpha": "0.54",
    },
    "midnight": {
        "base": "#10141d", "base2": "#1d2433", "surface": "#161b26", "surface3": "#202736",
        "line": "#2a3346", "line_soft": "#21293a", "well": "#1a202d",
        "ink": "#eef1f7", "ink2": "#bdc5d6", "muted": "#8590a6",
        "titlebar": "#10141d", "titlebar_top": "#10141d", "titlebar_bottom": "#10141d",
        "selection": "#283652", "scrollbar": "#38445e", "ink_rgb": "238, 241, 247",
        "web_surface": "#161b26", "web_surface_3": "#202736", "web_line": "#2a3346",
        "web_line_soft": "#21293a", "web_muted": "#8a95ab", "web_faint": "#68738a",
        "web_glow": "transparent", "web_sheet": "#1a202d",
        "web_head_a": "#1a202d", "web_head_b": "#1a202d", "web_head_c": "#1a202d",
        "web_foot": "#171d29",
        "action_fg": "#10141d", "card_bg": "#1c2331", "card_hover": "#222a3b",
        "badge_bg": "#252e40", "success": "#30d158", "success_bg": "#152b25",
        "backdrop_alpha": "0.56",
    },
    "espresso": {
        "base": "#140f0c", "base2": "#251d18", "surface": "#1c1612", "surface3": "#28201b",
        "line": "#3a2f27", "line_soft": "#2d241e", "well": "#211a16",
        "ink": "#f5efe9", "ink2": "#d1c5ba", "muted": "#9d8a78",
        "titlebar": "#140f0c", "titlebar_top": "#140f0c", "titlebar_bottom": "#140f0c",
        "selection": "#423328", "scrollbar": "#4d3d32", "ink_rgb": "245, 239, 233",
        "web_surface": "#1c1612", "web_surface_3": "#28201b", "web_line": "#3a2f27",
        "web_line_soft": "#2d241e", "web_muted": "#a08e7e", "web_faint": "#7a6b5e",
        "web_glow": "transparent", "web_sheet": "#211a16",
        "web_head_a": "#211a16", "web_head_b": "#211a16", "web_head_c": "#211a16",
        "web_foot": "#1e1814",
        "action_fg": "#140f0c", "card_bg": "#231c17", "card_hover": "#2b231d",
        "badge_bg": "#2f2620", "success": "#34c759", "success_bg": "#1a2a20",
        "backdrop_alpha": "0.56",
    },
}

ACCENT_COLORS = {
    "ink":     {"accent": "#1d1d1f", "record": "#1d1d1f", "hover": "#333336", "dark": "#f5f5f7", "on_accent": "#ffffff"},
    "cobalt":  {"accent": "#0071e3", "record": "#0071e3", "hover": "#0077ed", "dark": "#0a84ff", "on_accent": "#ffffff"},
    "sea":     {"accent": "#1f5275", "record": "#1a4664", "hover": "#26628a", "dark": "#5aa6d6", "on_accent": "#ffffff"},
    "teal":    {"accent": "#0e7474", "record": "#0c6363", "hover": "#118787", "dark": "#2dd4bf", "on_accent": "#ffffff"},
    "emerald": {"accent": "#248a3d", "record": "#1f7835", "hover": "#2a9e46", "dark": "#30d158", "on_accent": "#ffffff"},
    "forest":  {"accent": "#346949", "record": "#2b593d", "hover": "#3d7a55", "dark": "#56ab78", "on_accent": "#ffffff"},
    "copper":  {"accent": "#79501b", "record": "#684722", "hover": "#8c5c20", "dark": "#d4964c", "on_accent": "#ffffff"},
    "amber":   {"accent": "#b4690e", "record": "#9e5c0c", "hover": "#c77614", "dark": "#f59e0b", "on_accent": "#ffffff"},
    "coral":   {"accent": "#c94638", "record": "#b53d30", "hover": "#d95243", "dark": "#ff6961", "on_accent": "#ffffff"},
    "rose":    {"accent": "#b03258", "record": "#992a4c", "hover": "#c23c64", "dark": "#ff6482", "on_accent": "#ffffff"},
    "plum":    {"accent": "#6b3f5e", "record": "#5b3450", "hover": "#7a496c", "dark": "#c084b2", "on_accent": "#ffffff"},
    "violet":  {"accent": "#6052d8", "record": "#6052d8", "hover": "#5041c8", "dark": "#b0a6ff", "on_accent": "#ffffff"},
}

FONT_PX = {"compact": 13, "regular": 14, "large": 16}
RADII = {
    "sharp": {"window": 8, "card": 10, "control": 6, "dialog": 12, "panel": 8},
    "soft": {"window": 12, "card": 14, "control": 8, "dialog": 16, "panel": 12},
    "round": {"window": 16, "card": 18, "control": 10, "dialog": 20, "panel": 16},
}

ACCOUNTS = {
    "codex": {
        "title": "Codex",
        "sign": "Sign in with Codex",
        "connected": "Connected via Codex",
        "missing": "Sign in to Codex",
        "ready": "Speech uses the ChatGPT sign-in saved by Codex. Audio is sent to OpenAI and is not saved here.",
        "found": "A Codex sign-in is already on this computer. Use it, or sign in with Codex.",
        "absent": "Sign in with Codex, or choose an auth.json from another profile.",
        "picker": "Choose Codex auth.json",
        "disconnected": "Codex disconnected from Revoice.",
    },
    "claude": {
        "title": "Claude",
        "sign": "Sign in with Claude",
        "connected": "Connected via Claude",
        "missing": "Sign in to Claude",
        "ready": "Speech uses the Claude.ai sign-in saved by Claude Code. Audio is sent to Anthropic and is not saved here.",
        "found": "Claude Code is already signed in on this computer. Use that sign-in, or sign in with Claude.",
        "absent": "Sign in with Claude Code. Revoice uses that Claude.ai sign-in, not an API key.",
        "picker": "Choose Claude credentials",
        "disconnected": "Claude disconnected from Revoice.",
    },
    "openai": {
        "title": "OpenAI API",
        "sign": "Add API key",
        "connected": "Connected via OpenAI",
        "missing": "Sign in to OpenAI",
        "ready": "Speech uses your API key and separate billing. The key stays in your desktop keyring, and audio is not saved here.",
        "found": "",
        "absent": "Add an API key. Revoice stores it in your desktop keyring.",
        "picker": "",
        "disconnected": "OpenAI key removed from Revoice.",
    },
}


def choice(settings, key, allowed, fallback):
    value = settings.get(key) if isinstance(settings, dict) else None
    return value if value in allowed else fallback


def resolved(settings):
    tone = choice(settings, "tone", TONES, "snow")
    accent = choice(settings, "accent", ACCENTS, "ink")
    size = choice(settings, "text_size", TEXT_SIZES, "regular")
    corners = choice(settings, "corners", CORNERS, "soft")
    return tone, accent, size, corners


def is_dark(settings):
    tone = choice(settings, "tone", TONES, "snow")
    return tone in DARK_TONES


def reading(settings):
    """Density and the face used for dictated words."""
    density = choice(settings, "density", DENSITIES, "regular")
    face = choice(settings, "reading_face", READING_FACES, "sans")
    return density, face


def listening(settings):
    """Waveform, pill size, and pill surface."""
    waveform = choice(settings, "waveform", WAVEFORMS, "bars")
    size = choice(settings, "pill_size", PILL_SIZES, "compact")
    surface = choice(settings, "pill_surface", PILL_SURFACES, "charcoal")
    return waveform, size, surface


def pill_position(settings):
    return choice(settings, "pill_position", PILL_POSITIONS, "bottom")


def border_style(settings):
    return choice(settings, "border_style", BORDER_STYLES, "subtle")


def _hex_to_rgb(hex_color):
    return tuple(int(hex_color[index:index + 2], 16) / 255 for index in (1, 3, 5))


def icon_rgb(settings):
    tone, *_rest = resolved(settings)
    return _hex_to_rgb(PAPER[tone]["ink2"])


def surface_rgb(settings):
    tone, *_rest = resolved(settings)
    return _hex_to_rgb(PAPER[tone]["web_surface"])


def accent_rgb(name, dark=False):
    entry = ACCENT_COLORS[name if name in ACCENT_COLORS else "ink"]
    return _hex_to_rgb(entry["dark"] if dark else entry["accent"])


def tone_preview_colors(tone_name, accent_name="ink"):
    """RGB tuples for drawing a miniature theme preview card in Appearance."""
    tone = PAPER.get(tone_name, PAPER["snow"])
    dark = tone_name in DARK_TONES
    accent = ACCENT_COLORS.get(accent_name, ACCENT_COLORS["ink"])
    return {
        "base": _hex_to_rgb(tone["base"]),
        "surface": _hex_to_rgb(tone["surface"]),
        "card": _hex_to_rgb(tone["card_bg"]),
        "line": _hex_to_rgb(tone["line"]),
        "ink": _hex_to_rgb(tone["ink"]),
        "muted": _hex_to_rgb(tone["muted"]),
        "accent": _hex_to_rgb(accent["dark"] if dark else accent["accent"]),
    }


def _resolved_accent(accent_name, dark):
    entry = ACCENT_COLORS[accent_name]
    if not dark:
        return entry["accent"], entry["record"], entry["hover"], entry["on_accent"]
    color = entry["dark"]
    on_accent = "#141416"
    return color, color, color, on_accent


def stylesheet(settings):
    """Theme CSS with this desk's colors, type size, and corners filled in."""
    tone_name, accent_name, size_name, corner_name = resolved(settings)
    dark = tone_name in DARK_TONES
    face = reading(settings)[1]
    crisp = border_style(settings) == "crisp"
    tone = PAPER[tone_name]
    accent, _record, _hover, on_accent = _resolved_accent(accent_name, dark)
    radii = RADII[corner_name]
    text = THEME.read_text(encoding="utf-8")
    colors = {
        "base": tone["base"],
        "base2": tone["base2"],
        "surface": tone["surface"],
        "surface3": tone["surface3"],
        "line": tone["muted"] if crisp else tone["line"],
        "line_soft": tone["line"] if crisp else tone["line_soft"],
        "well": tone["well"],
        "ink": tone["ink"],
        "ink2": tone["ink2"],
        "muted": tone["muted"],
        "accent": accent,
        "on_accent": on_accent,
        "card_bg": tone["card_bg"],
        "card_hover": tone["card_hover"],
        "badge_bg": tone["badge_bg"],
        "action_fg": tone["action_fg"],
        "success": tone["success"],
        "success_bg": tone["success_bg"],
        "danger": "#ff453a" if dark else "#d70015",
    }
    for name, value in colors.items():
        text = re.sub(rf"(@define-color {name} )#[0-9A-Fa-f]+;", rf"\g<1>{value};", text, count=1)
    text = (text.replace("#f2d98d", tone["titlebar"]).replace("#f7e4a8", tone["titlebar_top"])
            .replace("#f1d78e", tone["titlebar_bottom"]).replace("#ead089", tone["selection"])
            .replace("#cdc0ad", tone["scrollbar"]).replace("41, 35, 30", tone["ink_rgb"])
            .replace("0.34", tone["backdrop_alpha"]))
    text = text.replace("font-size: 14px", f"font-size: {FONT_PX[size_name]}px", 1)
    window = radii["window"]
    control = radii["control"]
    dialog = radii["dialog"]
    panel = radii["panel"]
    text += f"""
window.revoice decoration {{ border-radius: {window}px; }}
#revoice-shell {{ border-radius: 0 0 {window}px {window}px; }}
#revoice-titlebar, #settings-titlebar-backdrop {{ border-radius: {window}px {window}px 0 0; }}
#canvas {{ border-radius: {radii["card"]}px; }}
#settings-dialog {{ border-radius: {dialog}px; }}
#settings-rail {{ border-radius: {dialog - 1}px 0 0 {dialog - 1}px; }}
#settings-panel, #panel, #account-card, #account-hero, #account-summary, #shortcut-hero, #pill-preview-card {{ border-radius: {panel}px; }}
#theme-card {{ border-radius: {max(8, panel - 2)}px; }}
button.action, button.secondary, button.minimal, combobox button, button#dropdown-trigger, entry {{ border-radius: {control}px; }}
#accent-chip, #preset-chip {{ border-radius: 999px; }}
#segmented {{ border-radius: {control + 1}px; }}
#choice-chip {{ border-radius: {max(4, control - 2)}px; }}
#appearance-preview {{ font-family: {PREVIEW_FAMILY[face]}; font-size: {PREVIEW_PX[size_name]}px; }}
#manuscript-text {{ font-family: {PREVIEW_FAMILY[face]}; }}
"""
    return text


def web_appearance(settings):
    tone_name, accent_name, size_name, corner_name = resolved(settings)
    dark = tone_name in DARK_TONES
    density, face = reading(settings)
    crisp = border_style(settings) == "crisp"
    tone = PAPER[tone_name]
    accent, record, hover, on_accent = _resolved_accent(accent_name, dark)
    radii = RADII[corner_name]
    return {
        "tone": tone_name,
        "dark": dark,
        "accent": accent_name,
        "corners": corner_name,
        "fontSize": f"{FONT_PX[size_name]}px",
        "radiusCard": f"{radii['panel']}px",
        "radiusControl": f"{radii['control']}px",
        "vars": {
            "--color-surface": tone["web_surface"],
            "--color-surface-3": tone["web_surface_3"],
            "--color-line": tone["web_muted"] if crisp else tone["web_line"],
            "--color-line-soft": tone["web_line"] if crisp else tone["web_line_soft"],
            "--color-muted": tone["web_muted"],
            "--color-faint": tone["web_faint"],
            "--color-ink": tone["ink"],
            "--color-glow": tone["web_glow"],
            "--color-sheet": tone["web_sheet"],
            "--color-head-a": tone["web_head_a"],
            "--color-head-b": tone["web_head_b"],
            "--color-head-c": tone["web_head_c"],
            "--color-foot": tone["web_foot"],
            "--color-accent": accent,
            "--color-record": record,
            "--color-record-hover": hover,
            "--color-on-record": on_accent,
            "--color-action": tone["ink"],
            "--color-on-action": tone["action_fg"],
            "--color-card-bg": tone["card_bg"],
            "--color-card-hover": tone["card_hover"],
            "--color-success": tone["success"],
            "--color-success-soft": tone["success_bg"],
            "--color-danger": "#ff453a" if dark else "#d70015",
            "--density": DENSITY_SCALE[density],
            "--font-serif": FONT_SERIF[face],
        },
    }


def short_path(path):
    text = str(path or "")
    if not text:
        return ""
    home = str(Path.home())
    if text == home or text.startswith(home + "/"):
        text = "~" + text[len(home):]
    return text


def account_view(provider, ready, active, saved, found):
    """Text and buttons for one sign-in card. `found` is an existing login file, or None."""
    copy = ACCOUNTS[provider]
    saved_text = str(saved or "")
    found_text = str(found) if found else ""
    if ready:
        detail = copy["ready"]
    elif found_text and found_text != saved_text:
        detail = copy["found"]
    else:
        detail = copy["absent"]
    return {
        "title": copy["title"],
        "sign": copy["sign"],
        "status": copy["connected"] if ready else copy["missing"],
        "detail": detail,
        "path": short_path(saved_text),
        "picker": copy["picker"],
        "disconnected": copy["disconnected"],
        "active": active,
        "ready": bool(ready),
        "show_existing": bool(found_text) and found_text != saved_text,
        "show_disconnect": bool(saved_text) if provider != "openai" else bool(ready),
        "show_use": not active,
        "show_choose": provider != "openai",
    }
