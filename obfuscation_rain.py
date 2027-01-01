#!/usr/bin/env python3
"""
OBSCURA RAIN - a falling wall of obfuscated characters for your terminal.

Run:
    python obfuscation_rain.py
    .\\rain.cmd                      (Windows wrapper)

Keys:
    M          open / close the customize menu
    UP / DOWN  choose a setting        (menu open)
    LEFT/RIGHT change the value        (menu open; Enter / Space also cycles)
    R          shuffle: random theme and letter wall
    P          pause / resume the rain
    C          show / hide a clock made of rain
    D          depth: dimmer, slower rain in the background
    Q or Esc   quit

Settings changed while it runs are remembered for the next start.

No third-party packages are required.
"""

from __future__ import annotations

import colorsys
import json
import math
import os
import random
import re
import shutil
import sys
import textwrap
import time
import unicodedata

IS_WIN = os.name == "nt"

if IS_WIN:
    import msvcrt
else:
    import select
    import termios
    import tty

# --------------------------------------------------------------------------
# Tunables
# --------------------------------------------------------------------------
FPS = 30
SAVE_DELAY = 0.5     # seconds between the last change and saving the settings
SAVE_RETRY = 2.0     # seconds until a failed save is tried again
FADE_TIME = 2.0      # seconds an automatic theme change takes
MIN_CYCLE = 5.0      # shortest allowed time between automatic theme changes
MAX_NAME = 16        # longest name of a custom theme or wall (fits the menu)
LEVELS = 16          # brightness buckets between background glow and bright trail
HEAD = LEVELS        # style id for the leading character of a falling drop

# --------------------------------------------------------------------------
# Character sets ("letter walls")
# --------------------------------------------------------------------------
HEX = "0123456789ABCDEF"
UPPER = "ABCDEFGHIJKLMNOPQRSTUVWXYZ"
LOWER = "abcdefghijklmnopqrstuvwxyz"
DIGITS = "0123456789"
SYMBOLS = "!@#$%^&*()_+-=[]{}|;:',.<>/?`~\"\\"
KANA = "ｱｲｳｴｵｶｷｸｹｺｻｼｽｾｿﾀﾁﾂﾃﾄﾅﾆﾇﾈﾉﾊﾋﾌﾍﾎﾏﾐﾑﾒﾓﾔﾕﾖﾗﾘﾙﾚﾛﾜﾝ"

# (id, display name, characters used for the wall)
CHARSETS = [
    ("obfuscation", "Obfuscation Wall", HEX + UPPER[6:] + SYMBOLS + " " * 10),
    ("hex", "Hex Dump", HEX + " " * 2),
    ("binary", "Binary", "01"),
    ("base64", "Base64", UPPER + LOWER + DIGITS + "+/="),
    ("alnum", "Alphanumeric", UPPER + LOWER + DIGITS),
    ("katakana", "Katakana", KANA + DIGITS),
    ("ascii", "ASCII Chaos", "".join(chr(c) for c in range(33, 127))),
    ("symbols", "Symbols Only", SYMBOLS),
]

# --------------------------------------------------------------------------
# Color themes
# --------------------------------------------------------------------------
def _grad(stops, n=LEVELS):
    """Build an n-step color gradient from [(position, (r, g, b)), ...] stops."""
    if len(stops) == 1:
        c = tuple(stops[0][1])
        return [c for _ in range(n)]
    out = []
    for i in range(n):
        t = i / (n - 1)
        for j in range(len(stops) - 1):
            p0, c0 = stops[j]
            p1, c1 = stops[j + 1]
            if t <= p1 or j == len(stops) - 2:
                f = 0.0 if p1 <= p0 else (t - p0) / (p1 - p0)
                f = max(0.0, min(1.0, f))
                out.append(tuple(int(round(c0[k] + (c1[k] - c0[k]) * f)) for k in range(3)))
                break
    return out


THEMES = [
    {
        "id": "ghost", "name": "Ghost",
        "grad": _grad([(0.0, (62, 62, 62)), (1.0, (238, 238, 238))]),
        "head": (255, 255, 255), "accent": (235, 235, 235), "bg": (10, 10, 10),
    },
    {
        "id": "matrix", "name": "Matrix Green",
        "grad": _grad([(0.0, (0, 38, 8)), (1.0, (0, 255, 80))]),
        "head": (190, 255, 200), "accent": (60, 255, 120), "bg": (1, 12, 4),
    },
    {
        "id": "amber", "name": "Amber CRT",
        "grad": _grad([(0.0, (44, 20, 0)), (1.0, (255, 176, 0))]),
        "head": (255, 240, 200), "accent": (255, 176, 0), "bg": (14, 8, 0),
    },
    {
        "id": "cyan", "name": "Cyan Ice",
        "grad": _grad([(0.0, (0, 35, 48)), (1.0, (0, 225, 255))]),
        "head": (220, 250, 255), "accent": (80, 225, 255), "bg": (0, 10, 14),
    },
    {
        "id": "crimson", "name": "Crimson",
        "grad": _grad([(0.0, (48, 0, 4)), (1.0, (255, 55, 55))]),
        "head": (255, 220, 210), "accent": (255, 90, 90), "bg": (14, 3, 4),
    },
    {
        "id": "violet", "name": "Ultraviolet",
        "grad": _grad([(0.0, (30, 0, 50)), (1.0, (196, 96, 255))]),
        "head": (242, 224, 255), "accent": (196, 110, 255), "bg": (10, 3, 16),
    },
    {
        "id": "fire", "name": "Solar Fire",
        "grad": _grad([(0.0, (52, 4, 0)), (0.45, (190, 28, 0)),
                       (0.75, (255, 130, 0)), (1.0, (255, 232, 130))]),
        "head": (255, 250, 220), "accent": (255, 150, 30), "bg": (14, 5, 0),
    },
    {
        "id": "rainbow", "name": "Rainbow", "rainbow": True,
        "head": (255, 255, 255), "accent": (205, 225, 255), "bg": (8, 8, 14),
    },
    {
        "id": "cobalt", "name": "Cobalt",
        "grad": _grad([(0.0, (4, 14, 52)), (1.0, (96, 156, 255))]),
        "head": (222, 236, 255), "accent": (110, 165, 255), "bg": (2, 6, 16),
    },
]

# (id, display name, speed multiplier)
SPEEDS = [
    ("slow", "Slow", 0.55),
    ("normal", "Normal", 1.0),
    ("fast", "Fast", 1.8),
    ("overdrive", "Overdrive", 3.0),
]

DENSITIES = [
    {"id": "light", "name": "Light", "col_prob": 0.45, "drops": 1,
     "decay": 1.20, "base": (0.07, 0.22), "mutate": 0.15},
    {"id": "normal", "name": "Normal", "col_prob": 0.75, "drops": 1,
     "decay": 0.90, "base": (0.09, 0.28), "mutate": 0.30},
    {"id": "heavy", "name": "Heavy", "col_prob": 1.00, "drops": 1,
     "decay": 0.65, "base": (0.10, 0.33), "mutate": 0.50},
    {"id": "wall", "name": "Wall", "col_prob": 1.00, "drops": 2,
     "decay": 0.50, "base": (0.12, 0.36), "mutate": 0.80},
]

OPTIONS = [
    ("theme", "Color theme"),
    ("charset", "Letter wall"),
    ("speed", "Speed"),
    ("density", "Density"),
]

OPTION_TABLES = {
    "theme": THEMES,
    "charset": CHARSETS,
    "speed": SPEEDS,
    "density": DENSITIES,
}

# --------------------------------------------------------------------------
# UI style ids (rain styles are 0..LEVELS; menu styles start at 100)
# --------------------------------------------------------------------------
BOX_BORDER = 100
BOX_TITLE = 101
BOX_TEXT = 102
BOX_DIM = 103
BOX_SELECTED = 104
BOX_LABEL = 105
BOX_VALUE = 106

SHORT_FOOTER = "  UP/DOWN  LEFT/RIGHT  M/Esc  Q quit"

_WIN_KEYS = {"H": "UP", "P": "DOWN", "K": "LEFT", "M": "RIGHT"}
_POSIX_KEYS = {"A": "UP", "B": "DOWN", "C": "RIGHT", "D": "LEFT"}

# Hidden message: seconds hidden, appearing, readable, dissolving
MSG_HIDDEN, MSG_IN, MSG_HOLD, MSG_OUT = 5.0, 3.0, 5.0, 3.0

# Depth: (brightness and speed factor, share of the columns) per layer.
# The first is the normal rain, which stays as it is.
DEPTH_LAYERS = [(1.0, 1.0), (0.7, 0.6), (0.45, 0.9)]

# 3x5 clock font, one string per row
CLOCK_FONT = {
    "0": ("###", "# #", "# #", "# #", "###"),
    "1": (" # ", "## ", " # ", " # ", "###"),
    "2": ("###", "  #", "###", "#  ", "###"),
    "3": ("###", "  #", "###", "  #", "###"),
    "4": ("# #", "# #", "###", "  #", "  #"),
    "5": ("###", "#  ", "###", "  #", "###"),
    "6": ("###", "#  ", "###", "# #", "###"),
    "7": ("###", "  #", "  #", "  #", "  #"),
    "8": ("###", "# #", "###", "# #", "###"),
    "9": ("###", "# #", "###", "  #", "###"),
    ":": (" ", "#", " ", "#", " "),
}


def _mix(a, b, t):
    return tuple(int(round(a[k] + (b[k] - a[k]) * t)) for k in range(3))


def _bad_char(text):
    """Return the first character that doesn't take exactly one cell, or None."""
    for ch in text:
        if (not ch.isprintable() or unicodedata.east_asian_width(ch) in "WF"
                or unicodedata.category(ch) in ("Mn", "Me")):
            return ch
    return None


# --------------------------------------------------------------------------
# Custom themes and walls: custom.json next to the settings file
# --------------------------------------------------------------------------
BUILTIN_THEMES = len(THEMES)
BUILTIN_CHARSETS = len(CHARSETS)


def _custom_name(entry, kind, table):
    name = entry.get("name") if isinstance(entry, dict) else None
    if not isinstance(name, str) or not name.strip():
        raise ValueError(f"every {kind} needs a name")
    name = name.strip()
    if len(name) > MAX_NAME or _bad_char(name) is not None:
        raise ValueError(f"{kind} {name!r}: use at most {MAX_NAME} normal-width characters")
    for opt in table:
        taken = (opt["id"], opt["name"]) if isinstance(opt, dict) else opt[:2]
        if name.lower() in (t.lower() for t in taken):
            raise ValueError(f"{kind} {name!r}: this name is already used")
    return name


def _custom_color(value, where):
    if not isinstance(value, str) or not re.fullmatch("#?[0-9a-fA-F]{6}", value):
        raise ValueError(f"{where}: {value!r} is not a color like \"#00ff80\"")
    value = value.lstrip("#")
    return tuple(int(value[k:k + 2], 16) for k in (0, 2, 4))


def load_custom(path):
    """Add the themes and walls in the file to the tables.

    Replaces those added by an earlier call. A missing file is fine; raise
    ValueError if it can't be used, leaving only the built-in options.
    """
    del THEMES[BUILTIN_THEMES:]
    del CHARSETS[BUILTIN_CHARSETS:]
    if not path:
        return
    try:
        with open(path, encoding="utf-8-sig") as f:
            data = json.load(f)
    except FileNotFoundError:
        return
    except OSError as e:
        raise ValueError(f"can't read it ({e.strerror})") from None
    except RecursionError:
        raise ValueError("too deeply nested") from None
    if not isinstance(data, dict):
        raise ValueError('expected {"themes": [...], "walls": [...]}')
    themes = data.get("themes", [])
    walls = data.get("walls", [])
    if not isinstance(themes, list) or not isinstance(walls, list):
        raise ValueError('"themes" and "walls" must be lists')
    new_themes = []
    new_walls = []
    for entry in themes:
        name = _custom_name(entry, "theme", THEMES + new_themes)
        colors = entry.get("colors")
        if not isinstance(colors, list) or not colors:
            raise ValueError(f"theme {name!r}: \"colors\" must list colors from dark to bright")
        rgb = [_custom_color(c, f"theme {name!r}") for c in colors]
        last = max(1, len(rgb) - 1)
        head = entry.get("head")
        new_themes.append({
            "id": name.lower(), "name": name,
            "grad": _grad([(i / last, c) for i, c in enumerate(rgb)]),
            "head": (_mix(rgb[-1], (255, 255, 255), 0.75) if head is None
                     else _custom_color(head, f"theme {name!r}")),
            "accent": rgb[-1], "bg": _mix((0, 0, 0), rgb[0], 0.25),
        })
    for entry in walls:
        name = _custom_name(entry, "wall", CHARSETS + new_walls)
        chars = entry.get("chars")
        if not isinstance(chars, str) or not chars.strip():
            raise ValueError(f"wall {name!r}: \"chars\" must be the characters to use")
        bad = _bad_char(chars)
        if bad is not None:
            raise ValueError(f"wall {name!r}: {bad!r} doesn't have normal width")
        new_walls.append((name.lower(), name, chars))
    THEMES.extend(new_themes)
    CHARSETS.extend(new_walls)


# --------------------------------------------------------------------------
# Remembered settings: a small JSON file, {"theme": "matrix", ...}
# --------------------------------------------------------------------------
def default_settings_file():
    if IS_WIN:
        base = os.environ.get("APPDATA")
    else:
        base = os.environ.get("XDG_CONFIG_HOME")
    if not base:
        base = os.path.join(os.path.expanduser("~"), ".config")
    return os.path.join(base, "obscura-rain", "settings.json")


def _option_id(opt):
    return opt["id"] if isinstance(opt, dict) else opt[0]


def _read_settings(path):
    """Like load_settings, but raise OSError if the file exists and can't be read."""
    try:
        with open(path, encoding="utf-8") as f:
            data = json.load(f)
    except (FileNotFoundError, ValueError, RecursionError):
        return {}
    if not isinstance(data, dict):
        return {}
    found = {}
    for key, table in OPTION_TABLES.items():
        for i, opt in enumerate(table):
            if data.get(key) == _option_id(opt):
                found[key] = i
    return found


def load_settings(path):
    """Return {option: index}; a missing, broken or unknown value is skipped."""
    try:
        return _read_settings(path)
    except OSError:
        return {}


def save_settings(path, changes):
    """Merge {option: index} into the file. Return False if that fails."""
    try:
        merged = _read_settings(path)
    except OSError:
        return False    # saving now would drop the settings we can't see
    merged.update(changes)
    data = {k: _option_id(OPTION_TABLES[k][i]) for k, i in merged.items()}
    tmp = f"{path}.{os.getpid()}.tmp"
    try:
        os.makedirs(os.path.dirname(path) or ".", exist_ok=True)
        with open(tmp, "w", encoding="utf-8") as f:
            json.dump(data, f, indent=2)
        os.replace(tmp, path)
        return True
    except OSError:
        try:
            os.remove(tmp)
        except OSError:
            pass
        return False


class Drop:
    __slots__ = ("y", "speed", "last_row", "layer")

    def __init__(self, y, speed, layer=1.0):
        self.layer = layer        # brightness; below 1.0 = further away
        self.y = y
        self.speed = speed
        self.last_row = math.floor(y)


class App:
    """Holds all animation state and settings for one rain session."""

    def __init__(self, cols, rows, seed=None):
        self.rng = random.Random(seed)
        self.cols = max(1, int(cols))
        self.rows = max(1, int(rows))
        self.theme_idx = 0        # Ghost
        self.charset_idx = 0      # Obfuscation Wall
        self.speed_idx = 1        # Normal
        self.density_idx = 2      # Heavy
        self.paused = False
        self.screensaver = False  # any key quits
        self.settings_file = None  # None: settings are not remembered
        self.changed = set()      # options changed by the user, not saved yet
        self.picked = {}          # the values the user gave them
        self.depth = False
        self.clock = False
        self.message = ""
        self.msg_time = MSG_HIDDEN - 2.0    # first appears after 2 s
        self.msg_order = []       # when each letter appears, 0..1
        self.cycle = 0.0          # seconds between theme changes, 0 = off
        self.cycle_time = 0.0
        self.fade_from = None     # colors an automatic change started from
        self.fade_time = 0.0
        self.overlay = {}         # cell -> (glyph or "", lowest, highest style)
        self.overlay_key = None
        self.menu_open = False
        self.menu_row = 0
        self.preview = ""
        self.menu_rect = (0, 0, 0, 0)
        self.menu_cells = {}
        self.sgr = []
        self.ui_sgr = {}
        self.base = []
        self.energy = []
        self.ch = []
        self.head = bytearray()
        self.prev_ch = []
        self.prev_st = []
        self.drops = []
        self.init_grid()
        self.rebuild_palette()
        self.init_drops()
        self.build_preview()

    # ---------------------------------------------------------------- setup
    def init_grid(self):
        n = self.cols * self.rows
        rng = self.rng
        lo, hi = DENSITIES[self.density_idx]["base"]
        self.base = [rng.uniform(lo, hi) for _ in range(n)]
        self.energy = self.base.copy()
        alpha_len = len(CHARSETS[self.charset_idx][2])
        self.ch = [rng.randrange(alpha_len) for _ in range(n)]
        self.head = bytearray(n)
        self.prev_ch = ["\x00"] * n
        self.prev_st = [-1] * n

    def invalidate(self):
        n = self.cols * self.rows
        self.prev_ch = ["\x00"] * n
        self.prev_st = [-1] * n

    def resize(self, cols, rows):
        cols = max(1, int(cols))
        rows = max(1, int(rows))
        if cols == self.cols and rows == self.rows:
            return
        self.cols = cols
        self.rows = rows
        self.init_grid()
        self.rebuild_palette()
        self.init_drops()
        self.build_overlay()

    def _spawn(self, initial):
        if initial:
            y = self.rng.uniform(-self.rows, self.rows)
        else:
            y = -self.rng.uniform(0.5, 6.0)
        return Drop(y, self.rng.uniform(6.0, 15.0))

    def init_drops(self):
        cfg = DENSITIES[self.density_idx]
        self.drops = []
        if self.depth:
            rng = self.rng
            for _ in range(self.cols):
                col = []
                for layer, share in DEPTH_LAYERS:
                    if rng.random() < cfg["col_prob"] * share:
                        for _ in range(cfg["drops"]):
                            d = self._spawn(True)
                            d.layer = layer
                            d.speed *= layer
                            col.append(d)
                self.drops.append(col)
            return
        for _ in range(self.cols):
            if self.rng.random() < cfg["col_prob"]:
                self.drops.append([self._spawn(True) for _ in range(cfg["drops"])])
            else:
                self.drops.append([])

    def apply_density(self):
        cfg = DENSITIES[self.density_idx]
        n = self.cols * self.rows
        lo, hi = cfg["base"]
        rng = self.rng
        self.base = [rng.uniform(lo, hi) for _ in range(n)]
        energy = self.energy
        for i in range(n):
            if energy[i] < self.base[i]:
                energy[i] = self.base[i]
        self.init_drops()

    def build_preview(self):
        alpha = CHARSETS[self.charset_idx][2]
        self.preview = "".join(self.rng.choice(alpha) for _ in range(96))

    # -------------------------------------------------------------- palette
    def _theme_rgb(self):
        """Colors of the current theme: per column, LEVELS + 1 (r, g, b)."""
        th = THEMES[self.theme_idx]
        if not th.get("rainbow"):
            return [list(th["grad"]) + [th["head"]]] * self.cols
        out = []
        for c in range(self.cols):
            hue = (c * 0.618033988749895 + 0.13) % 1.0
            col = []
            for i in range(LEVELS):
                t = i / (LEVELS - 1)
                r, g, b = colorsys.hsv_to_rgb(hue, 0.82, 0.30 + 0.70 * t)
                col.append((int(r * 255), int(g * 255), int(b * 255)))
            col.append((255, 255, 255))
            out.append(col)
        return out

    def _set_rain_colors(self, columns):
        self.rgb = columns
        self.sgr = []
        last = None
        for col in columns:
            if col is not last:       # columns of most themes share one list
                sgr = [f"\x1b[38;2;{r};{g};{b}m" for r, g, b in col[:LEVELS]]
                r, g, b = col[HEAD]
                sgr.append(f"\x1b[1;38;2;{r};{g};{b}m")
                last = col
            self.sgr.append(sgr)

    def rebuild_palette(self):
        self.fade_from = None
        self._set_rain_colors(self._theme_rgb())
        self._rebuild_ui_sgr()

    def _update_cycle(self, dt):
        """Fade to a random other theme every self.cycle seconds."""
        self.cycle_time += dt     # also during a fade, which is part of the interval
        if self.menu_open:
            self.cycle_time = 0.0     # a full interval passes after it closes
        if self.fade_from is not None:
            step = int(self.fade_time * 10)
            self.fade_time += dt
            if self.fade_time >= FADE_TIME:
                self.rebuild_palette()
                self.invalidate()
            elif int(self.fade_time * 10) != step:    # 10 color steps a second
                t = self.fade_time / FADE_TIME
                columns = []
                last = None
                for old, new in zip(self.fade_from, self._theme_rgb()):
                    if last is None or old is not last[0] or new is not last[1]:
                        last = (old, new, [_mix(x, y, t) for x, y in zip(old, new)])
                    columns.append(last[2])
                self._set_rain_colors(columns)
                self.invalidate()
            return
        if self.cycle_time >= self.cycle:
            self.cycle_time = 0.0
            self.fade_time = 0.0
            self.fade_from = self.rgb
            self.theme_idx = (self.theme_idx
                              + self.rng.randrange(1, len(THEMES))) % len(THEMES)
            self._rebuild_ui_sgr()

    def _rebuild_ui_sgr(self):
        th = THEMES[self.theme_idx]
        acc = th["accent"]
        bg = th["bg"]
        head = th["head"]
        grad = th.get("grad")
        label = grad[int(LEVELS * 0.72)] if grad else acc

        dim = _mix((150, 150, 150), acc, 0.25)
        text = _mix((235, 235, 235), acc, 0.10)

        def sgr(fg, bold=False, back=None):
            b = bg if back is None else back
            pre = "1;" if bold else ""
            return (f"\x1b[{pre}38;2;{fg[0]};{fg[1]};{fg[2]};"
                    f"48;2;{b[0]};{b[1]};{b[2]}m")

        self.ui_sgr = {
            BOX_BORDER: sgr(acc),
            BOX_TITLE: sgr(head, bold=True),
            BOX_TEXT: sgr(text),
            BOX_DIM: sgr(dim, bold=False, back=bg),
            BOX_SELECTED: sgr((0, 0, 0), bold=True, back=acc),
            BOX_LABEL: sgr(label),
            BOX_VALUE: sgr(acc),
        }

    # ------------------------------------------------------------ animation
    def update(self, dt):
        cols = self.cols
        rows = self.rows
        n = cols * rows
        cfg = DENSITIES[self.density_idx]
        rng = self.rng
        alpha_len = len(CHARSETS[self.charset_idx][2])
        ch = self.ch
        energy = self.energy
        base = self.base
        head = self.head = bytearray(n)
        speed_mult = SPEEDS[self.speed_idx][2]

        if self.cycle:
            self._update_cycle(dt)
        if self.message or self.clock:
            self._update_message(dt)
            self.build_overlay()

        # 1) background "static": chars flicker and re-roll their dim glow
        k = cfg["mutate"] * n * dt
        k_int = int(k)
        if rng.random() < (k - k_int):
            k_int += 1
        lo, hi = cfg["base"]
        for _ in range(k_int):
            i = rng.randrange(n)
            ch[i] = rng.randrange(alpha_len)
            b = rng.uniform(lo, hi)
            base[i] = b
            if energy[i] < b:
                energy[i] = b

        # 2) drops fall, rewriting cells they enter and flagging the head
        for c, dl in enumerate(self.drops):
            for d in dl:
                d.y += d.speed * speed_mult * dt
                row = math.floor(d.y)
                while d.last_row < row:
                    d.last_row += 1
                    rr = d.last_row
                    if 0 <= rr < rows:
                        i = rr * cols + c
                        if d.layer < 1.0:
                            # far away: no bright head, hidden by nearer trails
                            if energy[i] < d.layer:
                                ch[i] = rng.randrange(alpha_len)
                                energy[i] = d.layer
                            continue
                        ch[i] = rng.randrange(alpha_len)
                        energy[i] = 1.0
                        head[i] = 1
                if d.y > rows + 2:
                    d.y = -rng.uniform(0.5, 6.0)
                    d.speed = rng.uniform(6.0, 15.0) * d.layer
                    d.last_row = math.floor(d.y)

        # 3) everything above its baseline cools down (trail gradient)
        dec = cfg["decay"] * speed_mult * dt
        for i in range(n):
            e = energy[i]
            b = base[i]
            if e > b:
                e -= dec
                if e < b:
                    e = b
                energy[i] = e

    # ---------------------------------------------------- message and clock
    def _update_message(self, dt):
        if not self.message:
            return
        before = self.msg_time
        self.msg_time = (before + dt) % (MSG_HIDDEN + MSG_IN + MSG_HOLD + MSG_OUT)
        if not self.msg_order or self.msg_time < before:
            self.msg_order = [self.rng.random() for _ in self.message]

    def _message_level(self):
        """How much of the message is there, 0..1."""
        t = self.msg_time - MSG_HIDDEN
        if t < MSG_IN:
            return max(0.0, t / MSG_IN)
        return min(1.0, max(0.0, 1.0 - (t - MSG_IN - MSG_HOLD) / MSG_OUT))

    def _message_lines(self):
        width = max(1, self.cols - 4)
        spaced = " ".join(self.message)
        if len(spaced) <= width:
            return [spaced]
        return textwrap.wrap(self.message, width)[:self.rows]

    def _clock_rows(self, text, max_rows):
        """The time as rows of "#" pixels, or as plain text if that won't fit."""
        units = sum(len(CLOCK_FONT[ch][0]) for ch in text) + len(text) - 1
        if max_rows < 5 or units > self.cols - 2:
            return [text]
        size = 1
        while (units * 2 * (size + 1) <= self.cols * 0.7
               and 5 * (size + 1) <= min(max_rows, self.rows * 0.5)):
            size += 1
        wide = 2 * size if units * 2 * size <= self.cols - 2 else 1
        rows = []
        for y in range(5):
            line = " ".join(CLOCK_FONT[ch][y] for ch in text)
            rows += ["".join(px * wide for px in line)] * size
        return rows

    def build_overlay(self):
        """Work out which cells the message and the clock take over."""
        text = time.strftime("%H:%M") if self.clock else ""
        level = self._message_level() if self.message else 0.0
        key = (text, level, self.cols, self.rows)
        if key == self.overlay_key:
            return
        self.overlay_key = key
        self.overlay = overlay = {}
        cols = self.cols
        rows = self.rows
        lines = self._message_lines() if self.message else []
        # the message keeps its place while hidden, so the clock doesn't move
        below = len(lines) + 1 if lines else 0
        clock = self._clock_rows(text, rows - 2 - below) if text else []
        gap = 1 if clock and lines else 0
        top = max(0, (rows - len(clock) - gap - len(lines)) // 2)

        lit = {}        # (row, column) -> (glyph or "", dimming around it 0..1)
        pixels = len(clock) > 1
        for y, line in enumerate(clock):
            left = (cols - len(line)) // 2
            for x, px in enumerate(line):
                if px != " ":
                    lit[top + y, left + x] = ("" if pixels else px, 1.0)
        if level > 0.0:
            n = 0
            for y, line in enumerate(lines):
                left = (cols - len(line)) // 2
                for x, letter in enumerate(line):
                    if letter == " ":
                        continue
                    # a letter first glows as rain, then settles
                    age = level * 1.15 - self.msg_order[n]
                    n += 1
                    if age >= 0.0:
                        glyph = letter if age >= 0.15 else ""
                        lit[top + len(clock) + gap + y, left + x] = (glyph, level)
        for (r, c), (glyph, dim) in lit.items():
            highest = int(HEAD - dim * (HEAD - 4))
            for rr in range(max(0, r - 1), min(rows, r + 2)):
                for cc in range(max(0, c - 2), min(cols, c + 3)):
                    if (rr, cc) not in lit:
                        old = overlay.get(rr * cols + cc)
                        if old is None or old[2] > highest:
                            overlay[rr * cols + cc] = ("", 0, highest)
            if 0 <= r < rows and 0 <= c < cols:
                overlay[r * cols + c] = (glyph, HEAD, HEAD)

    # ------------------------------------------------------------ menu / UI
    def _option_values(self):
        return [
            THEMES[self.theme_idx]["name"],
            CHARSETS[self.charset_idx][1],
            SPEEDS[self.speed_idx][1],
            DENSITIES[self.density_idx]["name"],
        ]

    def _menu_lines(self, W, compact=False, max_lines=None):
        def fit(segs, pad_style=BOX_TEXT):
            out = []
            used = 0
            for text, st in segs:
                if used >= W:
                    break
                take = min(len(text), W - used)
                if take > 0:
                    out.append((text[:take], st))
                    used += take
            if used < W:
                out.append((" " * (W - used), pad_style))
            return out

        values = self._option_values()
        tagged = []
        title = "OBSCURA RAIN // CUSTOMIZE"
        if compact and len(title) > W:
            for candidate in ("OBSCURA RAIN", "OBSCURA"):
                if len(candidate) <= W:
                    title = candidate
                    break
        pad = max(0, (W - len(title)) // 2)
        tagged.append(("title", fit([(" " * pad + title, BOX_TITLE)])))
        tagged.append(("blank", fit([])))
        lab_w = 15
        if compact:
            max_val = max((len(v) for v in values), default=0)
            lab_w = min(15, max(0, W - 8 - max_val))
        for idx, (key, label) in enumerate(OPTIONS):
            value = values[idx]
            if idx == self.menu_row:
                style = BOX_SELECTED
                if compact:
                    s = f" > {label:<{lab_w}} < {value} >"
                    if len(s) > W:
                        s = f" > {value} >"
                    if len(s) > W:
                        s = value
                else:
                    s = f" > {label:<15} < {value} >"
                tagged.append((f"option:{idx}",
                               fit([(s, style)], pad_style=style)))
            else:
                if compact:
                    head = f"   {label:<{lab_w}}"
                    tail = f" < {value} >"
                    if len(head) + len(tail) > W:
                        head, tail = "   ", value
                else:
                    head = f"   {label:<15}"
                    tail = f" < {value} >"
                tagged.append((f"option:{idx}", fit([
                    (head, BOX_LABEL),
                    (tail, BOX_VALUE),
                ])))
        tagged.append(("blank", fit([])))
        pref = "  Preview: "
        sample = self.preview[: max(0, W - len(pref))]
        tagged.append(("preview", fit([(pref, BOX_DIM), (sample, BOX_VALUE)])))
        tagged.append(("blank", fit([])))
        foot = "  UP/DOWN move   LEFT/RIGHT change   M/Esc close   Q quit"
        if len(foot) > W:
            foot = SHORT_FOOTER
        if compact and len(foot) > W:
            for candidate in ("  UP/DOWN  M/Esc  Q quit", "  M/Esc  Q quit",
                              "Q quit", "Q"):
                if len(candidate) <= W:
                    foot = candidate
                    break
        tagged.append(("footer", fit([(foot, BOX_DIM)])))
        if max_lines is not None:
            limit = max(0, int(max_lines))

            def drop_tag(tag):
                for i, (t, _ln) in enumerate(tagged):
                    if t == tag:
                        del tagged[i]
                        return True
                return False

            while len(tagged) > limit:
                if drop_tag("blank"):
                    continue
                if drop_tag("preview"):
                    continue
                if drop_tag("title"):
                    continue
                opts = [(i, t) for i, (t, _ln) in enumerate(tagged)
                        if t.startswith("option:")]
                rem = None
                for i, t in reversed(opts):
                    if int(t.split(":", 1)[1]) != self.menu_row:
                        rem = i
                        break
                if rem is None and opts:
                    rem = opts[-1][0]
                if rem is not None:
                    del tagged[rem]
                    continue
                if drop_tag("footer"):
                    continue
                if tagged:
                    tagged.pop()
                else:
                    break
        return [ln for _tag, ln in tagged]

    def build_menu(self):
        cols = self.cols
        rows = self.rows
        base_w = max(24, min(58, cols - 4))
        max_w = max(0, cols - 2)
        W = min(base_w, max_w)
        values = self._option_values()
        max_val = max((len(v) for v in values), default=0)
        classic_need = max(len("OBSCURA RAIN // CUSTOMIZE"), 8 + 15 + max_val)
        if W < classic_need:
            W = min(classic_need, max_w)
        W = max(0, W)
        # compact also enables the footers that are shorter than SHORT_FOOTER
        compact = W < max(classic_need, len(SHORT_FOOTER))
        if rows >= 2:
            lines = self._menu_lines(W, compact=compact, max_lines=rows - 2)
        else:
            lines = []
        inner_h = len(lines)
        box_w = W + 2
        if box_w > cols:
            box_w = max(1, cols)
        box_h = inner_h + 2
        if box_h > rows:
            box_h = max(1, rows)
        top = max(0, (rows - box_h) // 2)
        left = max(0, (cols - box_w) // 2)
        self.menu_rect = (top, left, box_h, box_w)
        cells = {}
        right = left + box_w - 1
        bottom = top + box_h - 1
        if top < rows:
            for x in range(box_w):
                c = left + x
                if c >= cols:
                    break
                glyph = "┌" if x == 0 else ("┐" if x == box_w - 1 else "─")
                cells[(top, c)] = (glyph, BOX_BORDER)
        if bottom < rows:
            for x in range(box_w):
                c = left + x
                if c >= cols:
                    break
                glyph = "└" if x == 0 else ("┘" if x == box_w - 1 else "─")
                cells[(bottom, c)] = (glyph, BOX_BORDER)
        for r in range(inner_h):
            rr = top + 1 + r
            if rr >= rows:
                break
            if left < cols:
                cells.setdefault((rr, left), ("│", BOX_BORDER))
            if right < cols:
                cells.setdefault((rr, right), ("│", BOX_BORDER))
            c = left + 1
            for text, st in lines[r]:
                for glyph in text:
                    if c >= cols:
                        break
                    cells[(rr, c)] = (glyph, st)
                    c += 1
        return cells

    # -------------------------------------------------------------- drawing
    def draw(self):
        cols = self.cols
        rows = self.rows
        alpha = CHARSETS[self.charset_idx][2]
        ch = self.ch
        energy = self.energy
        head = self.head
        prev_ch = self.prev_ch
        prev_st = self.prev_st
        sgr = self.sgr
        overlay = self.overlay if self.message or self.clock else None
        solid = alpha.replace(" ", "")    # spaces would leave holes in the digits
        # do the columns have their own colors?
        rainbow = (bool(THEMES[self.theme_idx].get("rainbow"))
                   or self.fade_from is not None)
        parts = []
        append = parts.append
        pen = None
        last_r = -2
        last_c = -2

        box = self.build_menu() if self.menu_open else None
        if box is not None:
            self.menu_cells = box
            bt, bl, bh, bw = self.menu_rect
            bt_end = bt + bh
            bl_end = bl + bw
        else:
            bt = bl = bt_end = bl_end = -1

        # rain cells (the menu rectangle is skipped while the menu is open)
        for r in range(rows):
            base_i = r * cols
            skip_row = bt <= r < bt_end
            for c in range(cols):
                if skip_row and bl <= c < bl_end:
                    continue
                i = base_i + c
                if head[i]:
                    st = HEAD
                else:
                    lv = int(energy[i] * LEVELS)
                    if lv >= LEVELS:
                        lv = LEVELS - 1
                    elif lv < 0:
                        lv = 0
                    st = lv
                glyph = alpha[ch[i]]
                if overlay and i in overlay:
                    shown, lowest, highest = overlay[i]
                    if shown:
                        glyph = shown
                    elif lowest and glyph == " ":
                        glyph = solid[ch[i] % len(solid)]
                    st = max(lowest, min(highest, st))
                if glyph == prev_ch[i] and st == prev_st[i]:
                    continue
                if last_r != r or last_c != c - 1:
                    append(f"\x1b[{r + 1};{c + 1}H")
                key = (st, c) if rainbow else st
                if pen != key:
                    # SGR attributes accumulate: reset so menu background and
                    # head bold do not leak into the next colour
                    append("\x1b[0m")
                    append(sgr[c][st])
                    pen = key
                append(glyph)
                prev_ch[i] = glyph
                prev_st[i] = st
                last_r = r
                last_c = c

        # menu overlay on top
        if box is not None:
            ui = self.ui_sgr
            for (r, c), (glyph, st) in sorted(box.items()):
                i = r * cols + c
                if glyph == prev_ch[i] and st == prev_st[i]:
                    continue
                if last_r != r or last_c != c - 1:
                    append(f"\x1b[{r + 1};{c + 1}H")
                if pen != st:
                    append("\x1b[0m")
                    append(ui[st])
                    pen = st
                append(glyph)
                prev_ch[i] = glyph
                prev_st[i] = st
                last_r = r
                last_c = c

        return "".join(parts)

    # ---------------------------------------------------------------- input
    def handle_key(self, key):
        if self.screensaver:
            return False
        if key in ("q", "Q", "\x03", "\x04"):
            return False
        if key in ("m", "M"):
            self.menu_open = not self.menu_open
            if self.menu_open:
                self.menu_row = 0
                self.build_preview()
            return True
        if key in ("r", "R"):
            self.shuffle()
            return True
        if key in ("p", "P"):
            self.paused = not self.paused
            return True
        if key in ("c", "C"):
            self.clock = not self.clock
            self.build_overlay()
            return True
        if key in ("d", "D"):
            self.depth = not self.depth
            self.init_drops()
            return True
        if key == "ESC":
            if self.menu_open:
                self.menu_open = False
                return True
            return False
        if not self.menu_open:
            return True
        n = len(OPTIONS)
        if key == "UP":
            self.menu_row = (self.menu_row - 1) % n
        elif key == "DOWN":
            self.menu_row = (self.menu_row + 1) % n
        elif key in ("LEFT", "RIGHT", "\r", "\n", " "):
            self.cycle_option(self.menu_row, -1 if key == "LEFT" else 1)
        elif key in ("1", "2", "3", "4"):
            self.menu_row = int(key) - 1
        return True

    def option_index(self, key):
        return {"theme": self.theme_idx, "charset": self.charset_idx,
                "speed": self.speed_idx, "density": self.density_idx}[key]

    def set_option(self, key, idx):
        if key == "theme":
            self.theme_idx = idx
            self.cycle_time = 0.0
            self.rebuild_palette()
            self.invalidate()
        elif key == "charset":
            self.charset_idx = idx
            n = self.cols * self.rows
            a = len(CHARSETS[idx][2])
            self.ch = [self.rng.randrange(a) for _ in range(n)]
            self.build_preview()
            self.invalidate()
        elif key == "speed":
            self.speed_idx = idx
        elif key == "density":
            self.density_idx = idx
            self.apply_density()

    def cycle_option(self, row, delta):
        key = OPTIONS[row][0]
        idx = (self.option_index(key) + delta) % len(OPTION_TABLES[key])
        self.set_option(key, idx)
        self.changed.add(key)
        self.picked[key] = idx

    def shuffle(self):
        """Switch to a random other theme and a random other letter wall."""
        for row, (key, _label) in enumerate(OPTIONS):
            if key in ("theme", "charset"):
                self.cycle_option(row, self.rng.randrange(1, len(OPTION_TABLES[key])))

    def save_changes(self):
        """Remember the options changed since the last save."""
        if self.settings_file and self.changed:
            # not simply the current theme: --cycle may have moved on since
            if save_settings(self.settings_file,
                             {k: self.picked.get(k, self.option_index(k))
                              for k in self.changed}):
                self.changed.clear()

    # ------------------------------------------------------------ main loop
    def run(self):
        out = sys.stdout
        last_t = time.perf_counter()
        budget = 1.0 / FPS
        save_at = None
        running = True
        while running:
            now = time.perf_counter()
            dt = now - last_t
            last_t = now
            if dt > 0.12:
                dt = 0.12
            elif dt < 0.0:
                dt = 0.0

            try:
                size = shutil.get_terminal_size(fallback=(120, 34))
                cols, rows = size.columns, size.lines
            except Exception:
                cols, rows = self.cols, self.rows
            if cols >= 1 and rows >= 1 and (cols != self.cols or rows != self.rows):
                self.resize(cols, rows)
                out.write("\x1b[2J\x1b[H")

            keys = read_keys(any_key=True) if self.screensaver else read_keys()
            for key in keys:
                if not self.handle_key(key):
                    running = False
                    break
            if not running:
                break

            # save shortly after the last key press, so that closing the
            # window keeps the settings without a write per key
            if keys and self.changed:
                save_at = now + SAVE_DELAY
            elif save_at is not None and now >= save_at:
                self.save_changes()
                save_at = now + SAVE_RETRY if self.changed else None

            if not self.paused:
                self.update(dt)
            frame = self.draw()
            if frame:
                out.write(frame)
                out.flush()

            spent = time.perf_counter() - now
            if spent < budget:
                time.sleep(budget - spent)

_POSIX_PENDING = b""


def _parse_posix_keys(buf):
    """Parse key tokens from raw bytes; return (keys, incomplete_tail)."""
    keys = []
    i = 0
    n = len(buf)
    while i < n:
        b = buf[i]
        if b == 0x1b:
            if i + 1 >= n:
                break
            nxt = buf[i + 1]
            if buf[i + 1:i + 3] == b"[[":
                # Linux console F1..F5: ESC [ [ A..E
                if i + 3 >= n:
                    break
                i += 4
            elif nxt == ord("["):
                j = i + 2
                while j < n and not (0x40 <= buf[j] <= 0x7e):
                    j += 1
                if j >= n:
                    break
                final = buf[j]
                params = buf[i + 2:j]
                if not params:
                    k = _POSIX_KEYS.get(chr(final))
                    if k:
                        keys.append(k)
                i = j + 1
            elif nxt == ord("O"):
                if i + 2 >= n:
                    break
                final = buf[i + 2]
                k = _POSIX_KEYS.get(chr(final))
                if k:
                    keys.append(k)
                i += 3
            else:
                keys.append("ESC")
                i += 1
        else:
            j = i
            while j < n and buf[j] != 0x1b:
                j += 1
            keys.extend(buf[i:j].decode("utf-8", "ignore"))
            i = j
    return keys, buf[i:]


def _win_second_half_pending():
    """True if getwch() still holds the code letter of a special key.

    kbhit() does not report it.  It sits in the one-character pushback buffer,
    so ungetwch() fails while it is there.  A typed "\u00e0" looks like a prefix
    but has no second half; calling getwch() for it would block the animation.
    """
    try:
        msvcrt.ungetwch(" ")
    except OSError:
        return True
    except AttributeError:      # no ungetwch(): assume a special key
        return True
    msvcrt.getwch()             # take the probe character back
    return False


def read_keys(any_key=False):
    """Return a list of pending key tokens: chars, or UP/DOWN/LEFT/RIGHT/ESC.

    Keys without a token (F5, Delete, ...) are dropped; with any_key they are
    reported as "OTHER".
    """
    keys = []
    pressed = False
    if IS_WIN:
        while msvcrt.kbhit():
            ch = msvcrt.getwch()
            pressed = True
            if ch in ("\x00", "\xe0"):
                if _win_second_half_pending():
                    code = msvcrt.getwch()
                    k = _WIN_KEYS.get(code)
                    if k:
                        keys.append(k)
            elif ch == "\x1b":
                keys.append("ESC")
            else:
                keys.append(ch)
    else:
        global _POSIX_PENDING
        buf = _POSIX_PENDING
        try:
            while select.select([sys.stdin], [], [], 0)[0]:
                data = os.read(sys.stdin.fileno(), 64)
                if not data:
                    break
                pressed = True
                buf += data
                parsed, buf = _parse_posix_keys(buf)
                keys.extend(parsed)
        except Exception:
            pass
        if buf == b"\x1b":
            keys.append("ESC")
            buf = b""
        _POSIX_PENDING = buf
    if any_key and pressed and not keys:
        keys.append("OTHER")
    return keys


class Terminal:
    """Full-screen alternate-buffer terminal session (restored on exit)."""

    def __init__(self):
        self._win = None
        self._fd = None
        self._attrs = None

    def __enter__(self):
        if IS_WIN:
            try:
                import ctypes

                self.k32 = ctypes.windll.kernel32
                h = self.k32.GetStdHandle(-11)
                mode = ctypes.c_uint32()
                if self.k32.GetConsoleMode(h, ctypes.byref(mode)):
                    self._win = (h, mode.value)
                    self.k32.SetConsoleMode(h, mode.value | 0x0004)
            except Exception:
                self._win = None
        else:
            try:
                fd = sys.stdin.fileno()
                attrs = termios.tcgetattr(fd)
                tty.setraw(fd)
                self._fd = fd
                self._attrs = attrs
            except Exception:
                self._fd = None
                self._attrs = None
        try:
            sys.stdout.write("\x1b[?1049h\x1b[?25l\x1b[2J\x1b[H")
            sys.stdout.flush()
        except Exception:
            pass
        return self

    def __exit__(self, exc_type, exc, tb):
        try:
            sys.stdout.write("\x1b[0m\x1b[?25h\x1b[?1049l")
            sys.stdout.flush()
        except Exception:
            pass
        if self._win is not None:
            try:
                self.k32.SetConsoleMode(self._win[0], self._win[1])
            except Exception:
                pass
        if self._attrs is not None:
            try:
                termios.tcsetattr(self._fd, termios.TCSADRAIN, self._attrs)
            except Exception:
                pass
        return False


# --------------------------------------------------------------------------
# CLI
# --------------------------------------------------------------------------
USAGE = """OBSCURA RAIN - a falling wall of obfuscated characters for your terminal

usage:
  python obfuscation_rain.py [--theme NAME] [--wall NAME] [--speed NAME] [--density NAME]
                             [--message TEXT] [--cycle SECONDS] [--clock] [--depth]
                             [--screensaver]

options:
  --theme NAME     Ghost, Matrix, Amber, Cyan, Crimson, Violet, Fire, Rainbow, Cobalt
  --wall NAME      Obfuscation, Hex, Binary, Base64, Alphanumeric, Katakana, ASCII, Symbols
  --speed NAME     Slow, Normal, Fast, Overdrive
  --density NAME   Light, Normal, Heavy, Wall
  --message TEXT   words that appear out of the rain and dissolve again
  --cycle SECONDS  fade to another theme every SECONDS seconds (5 or more)
  --clock          show the time in large digits made of rain
  --depth          dimmer, slower rain in the background
  --screensaver    any key quits
  -h, --help       show this help

Settings changed while it runs are remembered for the next start. The options
above apply to one run only.

Your own themes and walls: put a file named custom.json next to settings.json, in
  Windows          %APPDATA%\\obscura-rain
  Linux, macOS     ~/.config/obscura-rain
and list the colors from dark to bright ("head" is optional):
  {"themes": [{"name": "Mint", "colors": ["#003322", "#66ffcc"], "head": "#ffffff"}],
   "walls": [{"name": "Dots", "chars": ".:oO "}]}

keys:
  M                open / close the customize menu
  UP / DOWN        choose a setting        (menu open)
  LEFT / RIGHT     change the value        (menu open; Enter/Space also cycles)
  R                shuffle: random theme and letter wall
  P                pause / resume the rain
  C                show / hide the clock
  D                depth on / off
  Q or Esc         quit
"""

CLI_FLAGS = {
    "--theme": ("theme", THEMES),
    "--wall": ("charset", CHARSETS),
    "--letters": ("charset", CHARSETS),
    "--speed": ("speed", SPEEDS),
    "--density": ("density", DENSITIES),
}


def _pick(options, value, what):
    v = value.strip().lower()
    if not v:
        raise SystemExit(f"unknown {what}: {value!r}")

    def ids(opt):
        if isinstance(opt, tuple):
            return opt[0], opt[1].lower()
        return opt["id"], opt["name"].lower()

    for i, opt in enumerate(options):
        oid, name = ids(opt)
        if v == oid or v == name:
            return i
    hits = []
    for i, opt in enumerate(options):
        oid, name = ids(opt)
        if oid.startswith(v) or name.startswith(v):
            hits.append(i)
    if len(hits) == 1:
        return hits[0]
    if len(hits) > 1:
        names = ", ".join(ids(options[i])[0] for i in hits)
        raise SystemExit(f"ambiguous {what}: {value!r} matches {names}")
    raise SystemExit(f"unknown {what}: {value!r}")


def _message_arg(value):
    text = " ".join(unicodedata.normalize("NFC", value).split())
    if not text:
        raise SystemExit("--message needs some text")
    bad = _bad_char(text)
    if bad is not None:
        raise SystemExit(f"--message: {bad!a} doesn't have normal width")
    return text


def _cycle_arg(value):
    try:
        seconds = float(value)
    except ValueError:
        seconds = 0.0
    if not MIN_CYCLE <= seconds < math.inf:
        raise SystemExit(f"--cycle needs a number of seconds, {MIN_CYCLE:.0f} or more")
    return seconds


def main(argv=None, settings_file=None):
    args = list(sys.argv[1:] if argv is None else argv)
    if any(a in ("-h", "--help", "/?") for a in args):
        print(USAGE)
        return 0
    try:
        sys.stdout.reconfigure(encoding="utf-8", errors="replace", newline="")
    except Exception:
        pass
    try:
        size = shutil.get_terminal_size(fallback=(120, 34))
        cols, rows = size.columns, size.lines
    except Exception:
        cols, rows = 120, 34
    custom = None
    if settings_file:
        custom = os.path.join(os.path.dirname(settings_file), "custom.json")
    try:
        load_custom(custom)
    except ValueError as e:
        raise SystemExit(f"{custom}: {e}")
    app = App(cols, rows)
    if settings_file:
        app.settings_file = settings_file
        for key, idx in load_settings(settings_file).items():
            app.set_option(key, idx)

    i = 0
    while i < len(args):
        arg = args[i]
        val = None
        if arg.startswith("--") and "=" in arg:
            arg, val = arg.split("=", 1)
        if arg in ("--screensaver", "--clock", "--depth"):
            if val is not None:
                raise SystemExit(f"{arg} takes no value\n\n{USAGE}")
            setattr(app, arg[2:], True)
            i += 1
            continue
        if arg not in CLI_FLAGS and arg not in ("--message", "--cycle"):
            raise SystemExit(f"unknown option: {arg}\n\n{USAGE}")
        if val is None:
            i += 1
            if i >= len(args):
                raise SystemExit(f"{arg} needs a value\n\n{USAGE}")
            val = args[i]
        if arg == "--message":
            app.message = _message_arg(val)
        elif arg == "--cycle":
            app.cycle = _cycle_arg(val)
        else:
            field, table = CLI_FLAGS[arg]
            app.set_option(field, _pick(table, val, arg))
        i += 1
    if app.depth:
        app.init_drops()

    try:
        with Terminal():
            app.run()
    except KeyboardInterrupt:
        pass
    finally:
        app.save_changes()
    return 0


if __name__ == "__main__":
    sys.exit(main(settings_file=default_settings_file()))



