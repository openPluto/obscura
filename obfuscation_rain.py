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
    LEFT/RIGHT change the theme        (menu closed)
    UP / DOWN  faster / slower         (menu closed)
    R          shuffle: random theme and letter wall
    U          undo the last shuffle; again for the one before
    P          pause / resume the rain
    C          show / hide a clock made of rain
    D          depth: dimmer, slower rain in the background
    G          glitches on / off
    T          typing mode: every key sends a ripple (Tab: menu, Esc: leave)
    K          show / hide the bar with the keys on the bottom row
    Q          quit (or press Esc twice)

The menu has several pages: Tab or a mouse click switches between them.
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
from collections import deque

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

DIRECTIONS = [("down", "Down"), ("up", "Up"), ("left", "Left"), ("right", "Right")]
TIMERS = [("off", "Off"), ("countdown", "Countdown"), ("pomodoro", "Pomodoro")]

# Values the menu steps through; the command line allows others too
CYCLE_STEPS = [0, 10, 20, 30, 60, 300, 900]                     # seconds
MINUTE_STEPS = [1, 3, 5, 10, 15, 20, 25, 30, 45, 60, 90, 120]
FOCUS_STEPS = [15, 20, 25, 30, 40, 45, 50, 60, 90]
BREAK_STEPS = [3, 5, 10, 15, 20, 30]
MAX_MINUTES = 24 * 60
POMODOROS = 4            # focus rounds before the long break (3x as long)
TIMER_FLASH = 6.0        # seconds the digits blink when a phase ends

RIPPLE_LIFE = 1.6        # seconds
RIPPLE_SPEED = 14.0      # rows per second
MAX_RIPPLES = 24
MAX_TEXT = 200           # longest text that can be typed in the menu
TOAST_TIME = 1.5         # seconds a short message about a key press stays
TOAST_LONG = 3.0         # the same, if it says what to press next
MAX_UNDO = 50            # shuffles that can be undone

# Menu pages after the first one: (title, [(option, label), ...])
MENU_PAGES = [
    ("Look", None),
    ("Effects", [("direction", "Direction"), ("depth", "Depth"),
                 ("glitch", "Glitches"), ("ripples", "Typing mode"),
                 ("clock", "Clock"), ("cycle", "Change theme"),
                 ("keybar", "Key bar")]),
    ("Words", [("message", "Hidden message"), ("source", "Live text file")]),
    ("Timer", [("timer", "Timer"), ("minutes", "Countdown"),
               ("focus", "Focus"), ("rest", "Break"), ("restart", "Start again")]),
]
PAGE_HINTS = {
    "ripples": "  Every key makes a ripple. Tab: menu, Esc: leave",
    "message": "  Enter: type it. Put | between several messages",
    "source": "  Enter: type the path of a text or log file",
    "timer": "  Pomodoro: focus and breaks. P pauses it",
    "cycle": "  Fades to another theme by itself",
    "keybar": "  Shows the keys on the bottom row",
}
# Options remembered in effects.json, next to settings.json
REMEMBERED = ("direction", "depth", "glitch", "clock", "cycle", "message",
              "source", "minutes", "focus", "rest", "keybar")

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
    return _write_json(path, {k: _option_id(OPTION_TABLES[k][i])
                              for k, i in merged.items()})


def _write_json(path, data):
    """Replace the file in one step. Return False if that fails."""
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


def effects_file(settings_file):
    return os.path.join(os.path.dirname(settings_file), "effects.json")


def _read_effects(path):
    """Return the remembered effects as {option: value}, skipping bad values.

    Raises OSError if the file exists and can't be read.
    """
    try:
        with open(path, encoding="utf-8") as f:
            data = json.load(f)
    except (FileNotFoundError, ValueError, RecursionError):
        return {}
    if not isinstance(data, dict):
        return {}

    def number(v, lowest, highest):
        return (isinstance(v, (int, float)) and not isinstance(v, bool)
                and lowest <= v <= highest)

    found = {}
    for key in REMEMBERED:
        v = data.get(key)
        if key == "direction":
            good = v in [d[0] for d in DIRECTIONS]
        elif key in ("depth", "glitch", "clock", "keybar"):
            good = isinstance(v, bool)
        elif key == "cycle":
            good = v == 0 and v is not False or number(v, MIN_CYCLE, 1e9)
        elif key == "message":
            good = isinstance(v, list) and all(
                isinstance(m, str) and m.strip() and _bad_char(m) is None for m in v)
        elif key == "source":
            good = isinstance(v, str)
        else:
            good = number(v, 1 / 60, MAX_MINUTES)
        if good:
            found[key] = v
    return found


def load_effects(path):
    try:
        return _read_effects(path)
    except OSError:
        return {}


def save_effects(path, changes):
    try:
        merged = _read_effects(path)
    except OSError:
        return False
    merged.update(changes)
    return _write_json(path, merged)


class LiveText:
    """The lines of a text file, kept up to date while the file changes."""

    TAIL = 65536

    def __init__(self, path):
        """Raises OSError if the file can't be read."""
        self.path = os.path.abspath(os.path.expanduser(path))
        self.lines = deque(maxlen=500)
        self.fresh = deque(maxlen=100)     # new lines, shown first
        self.alpha = []                    # every character seen so far
        self.index = {}
        self.wait = 0.0
        self.first = 0                     # where in the file self.data starts
        self.data = b""                    # the last part of the file, as read
        self.unfinished = 0                # how many of the last lines are half a line
        self.stamp = None
        self._read()

    def _read(self):
        if not os.path.isfile(self.path):
            raise FileNotFoundError(f"no such file: {self.path}")
        with open(self.path, "rb") as f:
            st = os.fstat(f.fileno())
            if self.data and 0 <= st.st_size - self.first - len(self.data) <= self.TAIL:
                f.seek(self.first)
                data = f.read(st.st_size - self.first)
                if data.startswith(self.data):
                    self.stamp = (st.st_size, st.st_mtime_ns)
                    self._append(data)
                    return
            # new, or not just longer: start over
            first = max(0, st.st_size - self.TAIL)
            f.seek(first)
            data = f.read(self.TAIL)
        self.stamp = (st.st_size, st.st_mtime_ns)
        if first and b"\n" in data:        # don't start in the middle of a line
            cut = data.index(b"\n") + 1
            first += cut
            data = data[cut:]
        self.first = first
        self.data = data
        self.lines.clear()
        self.fresh.clear()
        end = data.rfind(b"\n") + 1
        self.lines.extend(self._parse(data[:end]))
        half = self._parse(data[end:])
        self.lines.extend(half)
        self.unfinished = min(len(half), len(self.lines))   # \r can split it

    def _append(self, data):
        """data is self.data with something added."""
        start = self.data.rfind(b"\n") + 1
        end = data.rfind(b"\n") + 1
        if end > start:                    # otherwise wait for the whole line
            for _ in range(self.unfinished):
                self.lines.pop()
            self.unfinished = 0
            new = self._parse(data[start:end])
            self.lines.extend(new)
            self.fresh.extend(new)
        cut = max(0, len(data) - self.TAIL)
        self.first += cut
        self.data = data[cut:]

    def _parse(self, data):
        out = []
        for raw in data.decode("utf-8", "replace").splitlines():
            line = "".join(c if _bad_char(c) is None else " " for c in raw)
            line = " ".join(line.split())
            if line:
                out.append(line)
                for c in line:
                    if c not in self.index:
                        self.index[c] = len(self.alpha)
                        self.alpha.append(c)
        return out

    def update(self, dt):
        """Look for changes once a second."""
        self.wait += dt
        if self.wait < 1.0:
            return
        self.wait = 0.0
        try:
            st = os.stat(self.path)
            if (st.st_size, st.st_mtime_ns) != self.stamp:
                self._read()
        except OSError:
            pass                           # keep showing what we have

    def next_line(self, rng):
        if self.fresh:
            return self.fresh.popleft()
        return rng.choice(self.lines)


class Drop:
    __slots__ = ("y", "speed", "last_row", "layer", "text")

    def __init__(self, y, speed, layer=1.0):
        self.text = None          # what is left of its line of live text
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
        self.keybar = False       # keys on the bottom row; main() turns it on
        self.bar_keys = {}        # column on the bottom row -> key to press
        # Short messages about key presses, and what relies on them: arrow keys
        # without the menu, and Esc asking before it quits. main() turns it on.
        self.toasts = False
        self.toast = ""
        self.toast_left = 0.0     # seconds
        self.quit_asked = False   # Esc was pressed once
        self.undo = deque(maxlen=MAX_UNDO)    # (theme, wall) before each shuffle
        self.message = ""
        self.msg_time = MSG_HIDDEN - 2.0    # first appears after 2 s
        self.msg_order = []       # when each letter appears, 0..1
        self.cycle = 0.0          # seconds between theme changes, 0 = off
        self.cycle_time = 0.0
        self.fade_from = None     # colors an automatic change started from
        self.fade_time = 0.0
        self.overlay = {}         # cell -> (glyph or "", lowest, highest style)
        self.overlay_key = None
        self.overlay_end = 0      # the row below the clock and the message
        self.messages = []        # shown in turn, if there are several
        self.message_no = 0
        self.direction = "down"
        self.live = None          # LiveText
        self.source = ""
        self.ripples = False      # typing mode
        self.waves = []           # [row, column, age]
        self.glitch = False
        self.glitch_rows = {}     # row -> columns it is shifted by
        self.glitch_wait = 3.0
        self.glitch_left = 0.0
        self.timer = "off"
        self.minutes = 25
        self.focus = 25
        self.rest = 5
        self.timer_phase = ""
        self.timer_left = 0.0
        self.timer_round = 1
        self.timer_flash = 0.0
        self.bell = False
        self.effects_changed = set()
        self.page = 0
        self.page_row = 0
        self.editing = None       # text being typed in the menu
        self.notice = ""          # problem with the last typed text
        self.line_tags = []
        self.tab_cells = {}       # column on the top border -> page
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
        alpha_len = len(self._alpha())
        self.ch = [rng.randrange(alpha_len) for _ in range(n)]
        self.head = bytearray(n)
        self.prev_ch = ["\x00"] * n
        self.prev_st = [-1] * n

    def _alpha(self):
        """The characters the rain is made of; self.ch holds indexes into it."""
        if self.live is not None and self.live.lines:
            return self.live.alpha
        return CHARSETS[self.charset_idx][2]

    def _reroll(self):
        a = len(self._alpha())
        self.ch = [self.rng.randrange(a) for _ in range(self.cols * self.rows)]
        for lane in self.drops:
            for d in lane:
                d.text = None
        self.invalidate()

    def _lanes(self):
        """(number of lanes, their length) for the current direction."""
        if self.direction in ("left", "right"):
            return self.rows, self.cols
        return self.cols, self.rows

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
            length = self._lanes()[1]
            y = self.rng.uniform(-length, length)
        else:
            y = -self.rng.uniform(0.5, 6.0)
        return Drop(y, self.rng.uniform(6.0, 15.0))

    def init_drops(self):
        cfg = DENSITIES[self.density_idx]
        self.drops = []
        if self.depth:
            rng = self.rng
            for _ in range(self._lanes()[0]):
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
        for _ in range(self._lanes()[0]):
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
        alpha = self._alpha()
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
        if self.live is not None:
            had_text = bool(self.live.lines)
            self.live.update(dt)
            if bool(self.live.lines) != had_text:
                self._reroll()
        live = self.live if self.live is not None and self.live.lines else None
        alpha_len = len(self._alpha())
        ch = self.ch
        energy = self.energy
        base = self.base
        head = self.head = bytearray(n)
        speed_mult = SPEEDS[self.speed_idx][2]

        if self.cycle:
            self._update_cycle(dt)
        if self.message or self.clock or self.timer_phase:
            self._update_message(dt)
            self.build_overlay()
        if self.glitch:
            self._update_glitch(dt)

        # 1) background "static": chars flicker and re-roll their dim glow
        k = cfg["mutate"] * n * dt
        k_int = int(k)
        if rng.random() < (k - k_int):
            k_int += 1
        lo, hi = cfg["base"]
        for _ in range(k_int):
            i = rng.randrange(n)
            if live is None:          # live text should stay readable
                ch[i] = rng.randrange(alpha_len)
            b = rng.uniform(lo, hi)
            base[i] = b
            if energy[i] < b:
                energy[i] = b

        # 2) drops fall, rewriting cells they enter and flagging the head
        length = self._lanes()[1]
        fall_mult = speed_mult
        if self.direction == "down":
            origin, along, across = 0, cols, 1
        elif self.direction == "up":
            origin, along, across = (rows - 1) * cols, -cols, 1
        else:
            fall_mult *= 2            # cells are about twice as high as wide
            if self.direction == "right":
                origin, along, across = 0, 1, cols
            else:
                origin, along, across = cols - 1, -1, cols
        for c, dl in enumerate(self.drops):
            for d in dl:
                d.y += d.speed * fall_mult * dt
                row = math.floor(d.y)
                while d.last_row < row:
                    d.last_row += 1
                    rr = d.last_row
                    if 0 <= rr < length:
                        i = origin + rr * along + c * across
                        if d.layer < 1.0:
                            # far away: no bright head, hidden by nearer trails
                            if energy[i] < d.layer:
                                ch[i] = (rng.randrange(alpha_len) if live is None
                                         else self._live_char(d))
                                energy[i] = d.layer
                            continue
                        ch[i] = (rng.randrange(alpha_len) if live is None
                                 else self._live_char(d))
                        energy[i] = 1.0
                        head[i] = 1
                if d.y > length + 2:
                    d.text = None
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

        if self.waves:
            self._update_ripples(dt)

    def _live_char(self, drop):
        """Each drop spells a line of the live text."""
        if not drop.text:
            drop.text = self.live.next_line(self.rng) + " "
            if self.direction in ("left", "up"):
                drop.text = drop.text[::-1]    # drawn from its end, so it reads normally
        c = drop.text[0]
        drop.text = drop.text[1:]
        if c not in self.live.index:       # the space after a one-word line
            self.live.index[c] = len(self.live.alpha)
            self.live.alpha.append(c)
        return self.live.index[c]

    # ------------------------------------------------------------- effects
    def add_ripple(self, row=None, col=None):
        if row is None:
            row = self.rng.randrange(self.rows)
            col = self.rng.randrange(self.cols)
        self.waves.append([row, col, 0.0])
        del self.waves[:-MAX_RIPPLES]

    def _update_ripples(self, dt):
        cols = self.cols
        alive = []
        for wave in self.waves:
            row, col, age = wave
            age += dt
            if age >= RIPPLE_LIFE:
                continue
            wave[2] = age
            alive.append(wave)
            inner = max(0.0, (age - dt)) * RIPPLE_SPEED - 0.5
            outer = age * RIPPLE_SPEED + 0.5
            glow = 1.0 - age / RIPPLE_LIFE
            for r in range(max(0, int(row - outer)), min(self.rows, int(row + outer) + 2)):
                dy = abs(r - row)
                if dy > outer:
                    continue
                far = int(2 * math.sqrt(outer * outer - dy * dy))
                near = int(2 * math.sqrt(inner * inner - dy * dy)) if inner > dy else 0
                for dx in range(near, far + 1):
                    for c in {col - dx, col + dx}:
                        if 0 <= c < cols:
                            i = r * cols + c
                            if self.energy[i] < glow:
                                self.energy[i] = glow
                            if glow > 0.5:
                                self.head[i] = 1
        self.waves = alive

    def _update_glitch(self, dt):
        """Now and then, shift a few bands of rows sideways for a moment."""
        rng = self.rng
        if self.glitch_left > 0.0:
            self.glitch_left -= dt
            if self.glitch_left <= 0.0:
                self.glitch_rows = {}
                self.glitch_wait = rng.uniform(2.0, 8.0)
                return
        else:
            self.glitch_wait -= dt
            if self.glitch_wait > 0.0:
                return
            self.glitch_left = rng.uniform(0.15, 0.45)
        if self.glitch_rows and rng.random() < 0.5:
            return                         # hold the picture for a few frames
        self.glitch_rows = {}
        for _ in range(rng.randint(1, 4)):
            top = rng.randrange(self.rows)
            shift = rng.choice((-1, 1)) * rng.randint(2, 12)
            for r in range(top, min(self.rows, top + rng.randint(1, 4))):
                self.glitch_rows[r] = shift

    # --------------------------------------------------------------- timer
    def start_timer(self):
        """(Re)start the chosen timer, or stop it."""
        self.timer_round = 1
        self.timer_flash = 0.0
        if self.timer == "countdown":
            self.timer_phase = "TIMER"
            self.timer_left = self.minutes * 60.0
        elif self.timer == "pomodoro":
            self.timer_phase = "FOCUS"
            self.timer_left = self.focus * 60.0
        else:
            self.timer_phase = ""
        self.build_overlay()

    def tick_timer(self, seconds):
        """Real time has passed (unlike update(), which limits long frames)."""
        if not self.timer_phase or self.paused:
            return
        self.timer_flash = max(0.0, self.timer_flash - seconds)
        if self.timer_phase == "DONE":
            return
        self.timer_left -= seconds
        while self.timer_left <= 0.0:
            self.timer_flash = TIMER_FLASH
            self.bell = True
            if self.timer_phase == "TIMER":
                self.timer_phase = "DONE"
                self.timer_left = 0.0
                return
            if self.timer_phase == "FOCUS":
                last = self.timer_round >= POMODOROS
                self.timer_phase = "LONG BREAK" if last else "BREAK"
                self.timer_left += self.rest * 60.0 * (3 if last else 1)
            else:
                last = self.timer_phase == "LONG BREAK"
                self.timer_round = 1 if last else self.timer_round + 1
                self.timer_phase = "FOCUS"
                self.timer_left += self.focus * 60.0

    def _timer_text(self):
        left = math.ceil(self.timer_left)
        if left >= 3600:
            return f"{left // 3600}:{left // 60 % 60:02d}:{left % 60:02d}"
        return f"{left // 60:02d}:{left % 60:02d}"

    def _timer_label(self):
        if self.timer == "pomodoro" and self.timer_phase == "FOCUS":
            return f"FOCUS {self.timer_round}/{POMODOROS}"
        return self.timer_phase

    # ---------------------------------------------------- message and clock
    def _update_message(self, dt):
        if not self.message:
            return
        before = self.msg_time
        self.msg_time = (before + dt) % (MSG_HIDDEN + MSG_IN + MSG_HOLD + MSG_OUT)
        if self.msg_time < before and len(self.messages) > 1:
            self.message_no = (self.message_no + 1) % len(self.messages)
            self.message = self.messages[self.message_no]
        if len(self.msg_order) != len(self.message) or self.msg_time < before:
            self.msg_order = [self.rng.random() for _ in self.message]

    def set_messages(self, messages):
        self.messages = list(messages)
        self.message_no = 0
        self.message = self.messages[0] if self.messages else ""
        self.msg_time = MSG_HIDDEN - 2.0
        self.msg_order = []
        self.build_overlay()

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
        label = ""
        blink = False
        if self.timer_phase:
            text = self._timer_text()
            label = self._timer_label()
            blink = self.timer_flash > 0.0 and int(self.timer_flash * 4) % 2 == 1
        else:
            text = time.strftime("%H:%M") if self.clock else ""
        level = self._message_level() if self.message and self.msg_order else 0.0
        key = (text, label, blink, self.message, level, self.cols, self.rows)
        if key == self.overlay_key:
            return
        self.overlay_key = key
        self.overlay = overlay = {}
        cols = self.cols
        rows = self.rows
        lines = self._message_lines() if self.message else []
        # the message keeps its place while hidden, so the clock doesn't move
        below = len(lines) + 1 if lines else 0
        if label:
            below += 2
        clock = self._clock_rows(text, rows - 2 - below) if text else []
        gap = 1 if clock and lines else 0
        if label:
            gap += 2
        top = max(0, (rows - len(clock) - gap - len(lines)) // 2)
        self.overlay_end = top + len(clock) + gap + len(lines)

        lit = {}        # (row, column) -> (glyph or "", dimming around it 0..1)
        pixels = len(clock) > 1
        for y, line in enumerate(clock):
            left = (cols - len(line)) // 2
            for x, px in enumerate(line):
                if px != " " and not blink:
                    lit[top + y, left + x] = ("" if pixels else px, 1.0)
        for x, letter in enumerate(label):
            if letter != " ":
                lit[top + len(clock) + 1, (cols - len(label)) // 2 + x] = (letter, 1.0)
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
        return self._fit_height(tagged, max_lines, self.menu_row)

    def _fit_height(self, tagged, max_lines, selected):
        """Drop the least important lines until the menu fits."""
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
                    if int(t.split(":", 1)[1]) != selected:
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
        self.line_tags = [tag for tag, _ln in tagged]
        return [ln for _tag, ln in tagged]

    def _effect_value(self, key):
        """What the menu shows for an option on the other pages."""
        if key == "direction":
            return dict(DIRECTIONS)[self.direction]
        if key == "timer":
            return dict(TIMERS)[self.timer]
        if key == "cycle":
            if not self.cycle:
                return "Off"
            if self.cycle >= 60 and self.cycle % 60 == 0:
                return f"every {self.cycle / 60:g} min"
            return f"every {self.cycle:g} s"
        if key in ("minutes", "focus", "rest"):
            return f"{getattr(self, key):g} min"
        if key == "message":
            return " | ".join(self.messages or [self.message]) or "none"
        if key == "source":
            return self.source or "none"
        if key == "restart":
            return "Enter"
        return "On" if getattr(self, key) else "Off"

    def _page_lines(self, W, max_lines=None):
        """Like _menu_lines, for the pages after the first."""
        title, options = MENU_PAGES[self.page]

        def line(text, style):
            return [(text[:W].ljust(W), style)] if W else []

        tagged = [("title", line(f"OBSCURA RAIN // {title.upper()}".center(W), BOX_TITLE)),
                  ("blank", line("", BOX_TEXT))]
        if len(options) > 6:
            tagged.pop()                   # keep all pages the same height
        label_w = 15 if W >= 36 else 0
        for idx, (key, label) in enumerate(options):
            selected = idx == self.page_row
            text_row = key in ("message", "source")
            left, right = ("[", "]") if text_row or key == "restart" else ("<", ">")
            value = self._effect_value(key)
            if selected and self.editing is not None:
                value = self.editing + "_"
            if label_w:
                head = f" {'>' if selected else ' '} {label:<{label_w}} "
            else:
                head = f" {'>' if selected else ' '} "
                if not text_row or self.editing is None or not selected:
                    value = f"{label}: {value}"
            room = max(1, W - len(head) - 4)
            if len(value) > room:          # while typing, the end matters
                if selected and self.editing is not None:
                    value = value[-room:]
                elif key == "source" and room > 1:    # the file name matters
                    value = "~" + value[1 - room:]
                else:
                    value = value[:max(0, room - 1)] + "~"
            tail = f"{left} {value} {right}"
            if selected:
                row = line(head + tail, BOX_SELECTED)
            else:
                tail = tail[:max(0, W - len(head))].ljust(W - len(head))
                row = [(t, st) for t, st in ((head[:W], BOX_LABEL), (tail, BOX_VALUE)) if t]
            tagged.append((f"option:{idx}", row))
        for _ in range(6 - len(options)):
            tagged.append(("blank", line("", BOX_TEXT)))
        hint = self.notice or PAGE_HINTS.get(options[self.page_row][0], "")
        tagged.append(("preview", line(hint, BOX_VALUE)))
        if self.editing is not None:
            foots = ("  Type the text   Enter save   Esc cancel", "  Enter save  Esc cancel")
        else:
            foots = ("  UP/DOWN move   LEFT/RIGHT change   Tab page   Esc close",
                     "  Arrows  Enter  Tab page  Esc close", "  Tab page  Esc close",
                     "Esc close")
        foot = next((f for f in foots if len(f) <= W), foots[-1])
        tagged.append(("footer", line(foot, BOX_DIM)))
        return self._fit_height(tagged, max_lines, self.page_row)

    def _add_tabs(self, cells, top, left, box_w):
        """Write the page names on the top border."""
        self.tab_cells = {}
        names = [f" {title} " for title, _options in MENU_PAGES]
        if sum(len(n) + 1 for n in names) + 3 <= box_w:
            parts = [(n, k) for k, n in enumerate(names)]
        elif box_w >= 15:
            last = len(names)
            parts = [(" <", (self.page - 1) % last), (names[self.page], self.page),
                     ("> ", (self.page + 1) % last)]
        else:
            return
        c = left + 2
        for text, page in parts:
            for glyph in text:
                style = BOX_SELECTED if page == self.page else BOX_LABEL
                if (top, c) in cells:
                    cells[top, c] = (glyph, style)
                    self.tab_cells[c] = page
                c += 1
            if len(parts) == len(names):
                c += 1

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
            if self.page:
                lines = self._page_lines(W, max_lines=rows - 2)
            else:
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
        self._add_tabs(cells, top, left, box_w)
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

    # ------------------------------------------------------------- key bar
    def _bar_items(self):
        """(key to press or None, its name, what it does, is it on, rank).
        The items with the highest rank go first if there is no room."""
        if self.editing is not None:
            return [("\r", "Enter", "save", False, 0), ("ESC", "Esc", "cancel", False, 0)]
        if self.ripples and not self.menu_open:
            return [(None, "Any key", "ripple", False, 1), ("\t", "Tab", "menu", False, 0),
                    ("ESC", "Esc", "leave", False, 0)]
        if self.menu_open:
            return [(None, "Up/Down", "move", False, 2),
                    (None, "Left/Right", "change", False, 3),
                    ("\t", "Tab", "page", False, 1), ("m", "M", "close", False, 0),
                    ("k", "K", "hide", False, 4), ("q", "Q", "quit", False, 0)]
        undo = [("u", "U", "undo", False, 4)] if self.undo else []
        return [("m", "M", "menu", False, 0), ("r", "R", "shuffle", False, 3), *undo,
                ("p", "P", "resume" if self.paused else "pause", self.paused, 2),
                ("c", "C", "clock", self.clock, 5), ("d", "D", "depth", self.depth, 6),
                ("g", "G", "glitch", self.glitch, 7), ("t", "T", "type", False, 4),
                ("k", "K", "hide", False, 1), ("q", "Q", "quit", False, 0)]

    def build_bar(self):
        """Cells of the bar with the keys, like build_menu."""
        self.bar_keys = {}
        cols = self.cols
        row = self.rows - 1
        if not self.keybar or self.screensaver or self.rows < 5:
            return {}
        if (self.message or self.clock or self.timer_phase) and self.overlay_end > row:
            return {}                      # so do the clock and the message
        if self.menu_open:
            self.build_menu()
            if self.menu_rect[0] + self.menu_rect[2] > row:
                return {}                  # the menu needs the bottom row
        items = self._bar_items()
        while (len(items) > 1 and max(item[4] for item in items)
               and 1 + sum(len(i[1]) + len(i[2]) + 3 for i in items) - 2 > cols):
            items.remove(max(items, key=lambda item: item[4]))
        cells = {(row, c): (" ", BOX_DIM) for c in range(cols)}
        c = 1
        for press, name, what, on, _rank in items:
            for n, glyph in enumerate(f"{name} {what}"):
                if c < cols:
                    style = (BOX_DIM if n >= len(name) else
                             BOX_SELECTED if on else BOX_TITLE)
                    cells[row, c] = (glyph, style)
                    if press:
                        self.bar_keys[c] = press
                c += 1
            c += 2
        return cells

    # ------------------------------------------------------- short messages
    def show_toast(self, text, seconds=TOAST_TIME):
        if self.toasts:
            self.toast = text
            self.toast_left = seconds

    def tick_toast(self, seconds):
        """Real time has passed; also called while the rain is paused."""
        if self.toast:
            self.toast_left -= seconds
            if self.toast_left <= 0.0:
                self.toast = ""
                self.quit_asked = False

    def build_toast(self, bar):
        """Cells of the short message: on the bottom row, or above the bar."""
        row = self.rows - (2 if bar else 1)
        if not self.toast or self.screensaver:
            return {}
        if self.menu_open:
            self.build_menu()
            top, _left, height, _width = self.menu_rect
            if top <= row < top + height:
                return {}
        text = f" {self.toast} "[:self.cols]
        left = (self.cols - len(text)) // 2
        return {(row, left + n): (glyph, BOX_TITLE) for n, glyph in enumerate(text)}

    # -------------------------------------------------------------- drawing
    def draw(self):
        cols = self.cols
        rows = self.rows
        alpha = self._alpha()
        ch = self.ch
        glitch = self.glitch_rows if self.glitch else None
        energy = self.energy
        head = self.head
        prev_ch = self.prev_ch
        prev_st = self.prev_st
        sgr = self.sgr
        overlay = (self.overlay if self.message or self.clock or self.timer_phase
                   else None)
        if overlay:       # spaces would leave holes in the digits
            solid = [glyph for glyph in alpha if glyph != " "] or ["#"]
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
        bar = self.build_bar()
        rain_rows = rows - 1 if bar else rows
        if bar:
            box = {**bar, **(box or {})}
        toast = self.build_toast(bar)
        toast_row = -1
        if toast:
            box = {**(box or {}), **toast}
            toast_row = min(toast)[0]

        # rain cells (the menu rectangle is skipped while the menu is open)
        for r in range(rain_rows):
            base_i = r * cols
            skip_row = bt <= r < bt_end
            shift = glitch.get(r, 0) if glitch else 0
            for c in range(cols):
                if skip_row and bl <= c < bl_end:
                    continue
                if r == toast_row and (r, c) in toast:
                    continue
                i = k = base_i + c
                if shift:                 # show another cell of this row
                    k = base_i + (c + shift) % cols
                if head[k]:
                    st = HEAD
                else:
                    lv = int(energy[k] * LEVELS)
                    if lv >= LEVELS:
                        lv = LEVELS - 1
                    elif lv < 0:
                        lv = 0
                    st = lv
                glyph = alpha[ch[k]]
                if overlay and k in overlay:
                    shown, lowest, highest = overlay[k]
                    if shown:
                        glyph = shown
                    elif lowest and glyph == " ":
                        glyph = solid[ch[k] % len(solid)]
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

        # menu, key bar and short message on top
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
        if self.screensaver or key in ("\x03", "\x04"):
            return False
        quit_asked = self.quit_asked
        if quit_asked:                     # any other key means no
            self.quit_asked = False
            self.toast = ""
        if isinstance(key, tuple):
            if key[0] == "CLICK" and key[2] == self.rows - 1:
                self.build_bar()
                if key[1] in self.bar_keys:
                    return self.handle_key(self.bar_keys[key[1]])
            self.handle_mouse(key)
            return True
        if self.editing is not None:
            self._edit_key(key)
            return True
        if self.ripples and not self.menu_open:
            if key == "ESC":
                self.ripples = False
                self.show_toast("Typing mode off")
            elif key == "\t":
                self.menu_open = True
            else:
                self.add_ripple()
            return True
        if key in ("q", "Q", "\x03", "\x04"):
            return False
        if key in ("m", "M"):
            self.menu_open = not self.menu_open
            self.notice = ""
            if self.menu_open:
                self.menu_row = 0
                self.build_preview()
            return True
        if key in ("r", "R"):
            self.shuffle()
            theme, wall = self._option_values()[:2]
            self.show_toast(f"{theme} + {wall}   U: undo", TOAST_LONG)
            return True
        if key in ("u", "U"):
            if self.undo_shuffle():
                theme, wall = self._option_values()[:2]
                self.show_toast(f"Back to {theme} + {wall}")
            else:
                self.show_toast("No shuffle to undo")
            return True
        if key in ("p", "P"):
            self.paused = not self.paused
            if self.paused:
                self.show_toast("Paused   P: resume", TOAST_LONG)
            else:
                self.show_toast("Resumed")
            return True
        if key in ("c", "C"):
            self.set_effect("clock", not self.clock)
            self.show_toast("Clock " + ("on" if self.clock else "off"))
            return True
        if key in ("d", "D"):
            self.set_effect("depth", not self.depth)
            self.show_toast("Depth " + ("on" if self.depth else "off"))
            return True
        if key in ("g", "G"):
            self.set_effect("glitch", not self.glitch)
            self.show_toast("Glitches " + ("on" if self.glitch else "off"))
            return True
        if key in ("k", "K"):
            self.set_effect("keybar", not self.keybar)
            if self.keybar:
                self.show_toast("Key bar on")
            else:
                self.show_toast("Key bar hidden   K: show", TOAST_LONG)
            return True
        if key in ("t", "T"):
            self.ripples = not self.ripples
            self.menu_open = self.menu_open and not self.ripples
            if self.ripples:
                self.show_toast("Typing mode on   Esc: leave", TOAST_LONG)
            else:
                self.show_toast("Typing mode off")
            return True
        if key == "ESC":
            if self.menu_open:
                self.menu_open = False
                return True
            if quit_asked or not self.toasts:
                return False
            self.quit_asked = True
            self.show_toast("Press Esc again to quit" if self.cols >= 25
                            else "Esc again: quit", TOAST_LONG)
            return True
        if not self.menu_open:
            if self.toasts:
                self._quick_key(key)
            return True
        if key == "\t":
            self.show_page((self.page + 1) % len(MENU_PAGES))
            return True
        if self.page:
            self._page_key(key)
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

    def _quick_key(self, key):
        """Arrow keys while the menu is closed."""
        if key in ("LEFT", "RIGHT"):
            self.cycle_option(0, -1 if key == "LEFT" else 1)
            self.show_toast(f"Theme: {THEMES[self.theme_idx]['name']}")
        elif key in ("UP", "DOWN"):
            # unlike in the menu, stop at the ends: UP should never slow it down
            delta = 1 if key == "UP" else -1
            end = ""
            if 0 <= self.speed_idx + delta < len(SPEEDS):
                self.cycle_option(2, delta)
            else:
                end = " (fastest)" if delta > 0 else " (slowest)"
            self.show_toast(f"Speed: {SPEEDS[self.speed_idx][1]}{end}")

    # ------------------------------------------------ the other menu pages
    def show_page(self, page):
        self.page = page
        self.page_row = 0
        self.editing = None
        self.notice = ""

    def _page_key(self, key):
        options = MENU_PAGES[self.page][1]
        if key in ("UP", "DOWN"):
            self.page_row = (self.page_row + (1 if key == "DOWN" else -1)) % len(options)
            self.notice = ""
        elif key in ("LEFT", "RIGHT", "\r", "\n", " "):
            self.change_effect(options[self.page_row][0], -1 if key == "LEFT" else 1,
                               enter=key in ("\r", "\n", " "))
        elif key in "1234567" and int(key) <= len(options):
            self.page_row = int(key) - 1
            self.notice = ""

    def change_effect(self, key, delta, enter=True):
        """Step to the next value, or start typing a text."""
        self.notice = ""
        if key in ("message", "source"):
            if enter:
                self.editing = (self.source if key == "source"
                                else " | ".join(self.messages or [self.message]))
        elif key == "restart":
            if enter:
                if self.timer == "off":
                    self.timer = "countdown"
                self.start_timer()
        elif key == "ripples":
            self.ripples = not self.ripples
        elif key in ("depth", "glitch", "clock", "keybar"):
            self.set_effect(key, not getattr(self, key))
        elif key in ("direction", "timer"):
            ids = [o[0] for o in (DIRECTIONS if key == "direction" else TIMERS)]
            now = ids.index(getattr(self, key))
            self.set_effect(key, ids[(now + delta) % len(ids)])
        else:
            steps = {"cycle": CYCLE_STEPS, "minutes": MINUTE_STEPS,
                     "focus": FOCUS_STEPS, "rest": BREAK_STEPS}[key]
            now = getattr(self, key)
            if delta > 0:
                value = next((v for v in steps if v > now), steps[0])
            else:
                value = next((v for v in reversed(steps) if v < now), steps[-1])
            self.set_effect(key, value)

    def set_effect(self, key, value, remember=True):
        """Change an option of the other pages. OSError: unreadable source."""
        if key == "source":
            self.live = LiveText(value) if value else None
            self.source = self.live.path if value else ""
            self._reroll()
            self.build_preview()
        elif key == "message":
            self.set_messages(value)
        else:
            setattr(self, key, value)
        if key in ("direction", "depth"):
            self.init_drops()
        elif key == "cycle":
            self.cycle_time = 0.0
            if self.fade_from is not None:
                self.rebuild_palette()
                self.invalidate()
        elif key == "glitch":
            self.glitch_rows = {}
            self.glitch_left = 0.0
            self.glitch_wait = 1.0
        elif key == "clock":
            self.build_overlay()
        elif (key == "timer" or (key == "minutes" and self.timer == "countdown")
              or (key in ("focus", "rest") and self.timer == "pomodoro")):
            self.start_timer()
        if remember and key in REMEMBERED:
            self.effects_changed.add(key)

    def _edit_key(self, key):
        """A key press while a text is being typed."""
        option = MENU_PAGES[self.page][1][self.page_row][0]
        if key == "ESC":
            self.editing = None
        elif key in ("\r", "\n"):
            text = self.editing.strip()
            self.editing = None
            self.notice = ""
            if option == "message":
                parts = [" ".join(part.split()) for part in text.split("|")]
                self.set_effect("message", [part for part in parts if part])
            else:
                try:
                    self.set_effect("source", text.strip('"'))
                except (OSError, ValueError):
                    self.notice = "  Can't read that file"
        elif key in ("\x08", "\x7f"):
            self.editing = self.editing[:-1]
        elif len(key) == 1 and _bad_char(key) is None and len(self.editing) < MAX_TEXT:
            self.editing += key

    def handle_mouse(self, event):
        """("CLICK", column, row) or ("WHEEL", -1 for up / 1 for down)."""
        if event[0] == "WHEEL":
            if self.menu_open and self.editing is None:
                self.handle_key("UP" if event[1] < 0 else "DOWN")
            return
        _kind, col, row = event
        if not self.menu_open:
            if self.ripples and 0 <= row < self.rows and 0 <= col < self.cols:
                self.add_ripple(row, col)
            return
        cells = self.build_menu()
        top, left, height, width = self.menu_rect
        if not (top <= row < top + height and left <= col < left + width):
            return
        if row == top:
            if col in self.tab_cells:
                if self.editing is not None:
                    self._edit_key("\r")       # keep the text
                    if self.notice:
                        return                 # stay, to show what is wrong
                self.show_page(self.tab_cells[col])
            return
        line = row - top - 1
        if not (0 <= line < len(self.line_tags)
                and self.line_tags[line].startswith("option:")):
            return
        if self.editing is not None:
            self._edit_key("\r")           # clicking elsewhere keeps the text
        chosen = int(self.line_tags[line].split(":")[1])
        text = "".join(cells[row, c][0] for c in range(left + 1, left + width - 1))
        back = text.find("<")
        delta = -1 if back >= 0 and abs(col - (left + 1 + back)) <= 1 else 1
        if self.page:
            self.page_row = chosen
            self.change_effect(MENU_PAGES[self.page][1][chosen][0], delta)
        else:
            self.menu_row = chosen
            self.cycle_option(chosen, delta)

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
            a = len(self._alpha())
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
        self.undo.append((self.theme_idx, self.charset_idx))
        for row, (key, _label) in enumerate(OPTIONS):
            if key in ("theme", "charset"):
                self.cycle_option(row, self.rng.randrange(1, len(OPTION_TABLES[key])))

    def undo_shuffle(self):
        """Bring back the theme and wall from before the last shuffle."""
        if not self.undo:
            return False
        for key, idx in zip(("theme", "charset"), self.undo.pop()):
            self.set_option(key, idx)
            self.changed.add(key)
            self.picked[key] = idx
        return True

    def save_changes(self):
        """Remember the options changed since the last save."""
        if self.settings_file and self.changed:
            # not simply the current theme: --cycle may have moved on since
            if save_settings(self.settings_file,
                             {k: self.picked.get(k, self.option_index(k))
                              for k in self.changed}):
                self.changed.clear()
        if self.settings_file and self.effects_changed:
            values = {k: getattr(self, k) for k in self.effects_changed if k != "message"}
            if "message" in self.effects_changed:
                values["message"] = self.messages
            if save_effects(effects_file(self.settings_file), values):
                self.effects_changed.clear()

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
            self.tick_timer(max(0.0, dt))
            self.tick_toast(max(0.0, dt))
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
            if keys and (self.changed or self.effects_changed):
                save_at = now + SAVE_DELAY
            elif save_at is not None and now >= save_at:
                self.save_changes()
                save_at = (now + SAVE_RETRY if self.changed or self.effects_changed
                           else None)

            if not self.paused:
                self.update(dt)
            frame = self.draw()
            if self.bell:
                self.bell = False
                frame += "\a"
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
            elif buf[i + 1:i + 3] == b"[<":
                # mouse: ESC [ < button ; column ; row M (pressed) or m (released)
                m = re.match(rb"\x1b\[<(\d+);(\d+);(\d+)([Mm])", buf[i:])
                if m is None:
                    if re.fullmatch(rb"\x1b\[<[\d;]{0,20}", buf[i:]):
                        break
                    i += 3
                    continue
                button, x, y = (int(v) for v in m.groups()[:3])
                if button in (64, 65):
                    keys.append(("WHEEL", -1 if button == 64 else 1))
                elif button == 0 and m.group(4) == b"M":
                    keys.append(("CLICK", x - 1, y - 1))
                i += m.end()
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


_MOUSE = None        # the active WinMouse


class WinMouse:
    """Mouse clicks from the Windows console.

    msvcrt throws mouse events away, so while this is active every event is
    looked at first, and only key presses are left for msvcrt.
    """

    def __init__(self):
        import ctypes
        from ctypes import wintypes

        class Record(ctypes.Structure):
            # KEY_EVENT: key down flag first. MOUSE_EVENT: x, y, buttons, keys, flags
            _fields_ = [("type", wintypes.WORD), ("pad", wintypes.WORD),
                        ("x", ctypes.c_short), ("y", ctypes.c_short),
                        ("buttons", wintypes.DWORD), ("keys", wintypes.DWORD),
                        ("flags", wintypes.DWORD)]

        self.byref = ctypes.byref
        self.record = Record()
        self.count = wintypes.DWORD()
        self.mode = wintypes.DWORD()
        self.k32 = k32 = ctypes.WinDLL("kernel32")
        k32.GetStdHandle.restype = wintypes.HANDLE
        k32.GetConsoleMode.argtypes = [wintypes.HANDLE, ctypes.POINTER(wintypes.DWORD)]
        k32.SetConsoleMode.argtypes = [wintypes.HANDLE, wintypes.DWORD]
        for name in ("PeekConsoleInputW", "ReadConsoleInputW"):
            getattr(k32, name).argtypes = [wintypes.HANDLE, ctypes.POINTER(Record),
                                           wintypes.DWORD, ctypes.POINTER(wintypes.DWORD)]
        self.handle = k32.GetStdHandle(wintypes.DWORD(-10 & 0xFFFFFFFF))

    def start(self):
        global _MOUSE
        if self.k32.GetConsoleMode(self.handle, self.byref(self.mode)):
            # mouse input on; QuickEdit off, or clicks would select text
            mode = (self.mode.value | 0x0010 | 0x0080) & ~0x0040
            if self.k32.SetConsoleMode(self.handle, mode):
                _MOUSE = self

    def stop(self):
        global _MOUSE
        if _MOUSE is self:
            _MOUSE = None
            self.k32.SetConsoleMode(self.handle, self.mode.value | 0x0080)

    def _next(self, read):
        call = self.k32.ReadConsoleInputW if read else self.k32.PeekConsoleInputW
        return bool(call(self.handle, self.byref(self.record), 1,
                         self.byref(self.count))) and self.count.value > 0

    def key_waiting(self, keys):
        """Add mouse events to keys; True once a key press is next."""
        while self._next(read=False):
            ev = self.record
            if ev.type == 1 and ev.x and msvcrt.kbhit():
                return True
            if not self._next(read=True):
                return False
            if ev.type == 2:
                if ev.flags == 4:         # the high word is the signed distance
                    keys.append(("WHEEL", 1 if ev.buttons & 0x80000000 else -1))
                elif ev.flags in (0, 2) and ev.buttons & 1:
                    keys.append(("CLICK", ev.x, ev.y))
        return False


class Mouse:
    """Turns mouse input on for a while, if the terminal supports it."""

    def __init__(self, enabled=True):
        self.enabled = enabled
        self.win = None

    def _write(self, text):
        try:
            sys.stdout.write(text)
            sys.stdout.flush()
        except Exception:
            pass

    def __enter__(self):
        if self.enabled:
            if IS_WIN:
                try:
                    self.win = WinMouse()
                    self.win.start()
                except Exception:
                    self.win = None
            else:
                self._write("\x1b[?1000h\x1b[?1006h")
        return self

    def __exit__(self, *exc):
        if self.win is not None:
            self.win.stop()
        elif self.enabled and not IS_WIN:
            self._write("\x1b[?1006l\x1b[?1000l")
        return False


def _win_key_waiting(keys):
    return msvcrt.kbhit() if _MOUSE is None else _MOUSE.key_waiting(keys)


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

    Mouse events are tuples, see App.handle_mouse.

    Keys without a token (F5, Delete, ...) are dropped; with any_key they are
    reported as "OTHER".
    """
    keys = []
    pressed = False
    if IS_WIN:
        while _win_key_waiting(keys):
            ch = msvcrt.getwch()
            pressed = True
            if ch in ("\x00", "\xe0"):
                if _win_second_half_pending():
                    code = msvcrt.getwch()
                    k = _WIN_KEYS.get(code)
                    if k:
                        keys.append(k)
                elif ch == "\xe0":
                    keys.append(ch)        # a typed a-grave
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
                             [--direction NAME] [--message TEXT]... [--messages FILE]
                             [--source FILE] [--timer TIME | --pomodoro FOCUS/BREAK]
                             [--cycle SECONDS] [--clock] [--depth] [--glitch]
                             [--ripples] [--no-keys] [--screensaver]

options:
  --theme NAME     Ghost, Matrix, Amber, Cyan, Crimson, Violet, Fire, Rainbow, Cobalt
  --wall NAME      Obfuscation, Hex, Binary, Base64, Alphanumeric, Katakana, ASCII, Symbols
  --speed NAME     Slow, Normal, Fast, Overdrive
  --density NAME   Light, Normal, Heavy, Wall
  --direction NAME Down, Up, Left, Right
  --message TEXT   words that appear out of the rain and dissolve again; use it
                   several times to show several messages in turn
  --messages FILE  the same, with one message per line of a text file
  --source FILE    make the rain from a text or log file, also while it changes
  --timer TIME     countdown in large digits, such as 25m, 90s or 1h30m
  --pomodoro F/B   study timer: F minutes of focus, B minutes of break, such as
                   25/5; the break after every 4th round is 3 times as long
  --glitch         parts of the screen tear for a moment now and then
  --ripples        typing mode: every key sends a ripple through the rain
  --cycle SECONDS  fade to another theme every SECONDS seconds (5 or more)
  --clock          show the time in large digits made of rain
  --depth          dimmer, slower rain in the background
  --no-keys        hide the bar with the keys on the bottom row
  --screensaver    any key quits; the bar is hidden too
  -h, --help       show this help

Settings changed while it runs are remembered for the next start. The options
above apply to one run only.

Your own themes and walls: put a file named custom.json next to settings.json, in
  Windows          %APPDATA%\\obscura-rain
  Linux, macOS     ~/.config/obscura-rain
and list the colors from dark to bright ("head" is optional):
  {"themes": [{"name": "Mint", "colors": ["#003322", "#66ffcc"], "head": "#ffffff"}],
   "walls": [{"name": "Dots", "chars": ".:oO "}]}

keys and mouse:
  M                open / close the customize menu
  Tab              next page of the menu: Look, Effects, Words, Timer
  Mouse            click a page, an option, or < to go back; wheel to move
  UP / DOWN        choose a setting        (menu open)
  LEFT / RIGHT     change the value        (menu open; Enter/Space also cycles)
  LEFT / RIGHT     change the theme        (menu closed)
  UP / DOWN        faster / slower         (menu closed)
  R                shuffle: random theme and letter wall
  U                undo the last shuffle; again for the one before
  P                pause / resume the rain
  C                show / hide the clock
  D                depth on / off
  G                glitches on / off
  T                typing mode on / off (in it, Tab opens the menu, Esc leaves)
  K                show / hide the bar with the keys; its keys can be clicked
  Q                quit (or press Esc twice)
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


def _messages_arg(path):
    try:
        with open(path, encoding="utf-8-sig") as f:
            lines = [line for line in f.read().splitlines() if line.strip()]
    except (OSError, ValueError) as e:
        raise SystemExit(f"--messages: can't read {path!r} ({e})")
    if not lines:
        raise SystemExit(f"--messages: {path!r} is empty")
    return [_message_arg(line) for line in lines]


def _timer_arg(value):
    """25, 25m, 90s or 1h30m, in minutes."""
    m = re.fullmatch(r"(?:(\d{1,6})h)?(?:(\d{1,6})(?:m|$))?(?:(\d{1,6})s)?",
                     value.strip().lower(), re.ASCII)
    hours, minutes, seconds = (int(v or 0) for v in m.groups()) if m else (0, 0, 0)
    total = hours * 60 + minutes + seconds / 60
    if not 0 < total <= MAX_MINUTES:
        raise SystemExit("--timer needs a time such as 25m, 90s or 1h30m, up to 24h")
    return total


def _pomodoro_arg(value):
    m = re.fullmatch(r"\s*(\d{1,4})\s*/\s*(\d{1,4})\s*", value, re.ASCII)
    focus, rest = (int(v) for v in m.groups()) if m else (0, 0)
    if not (0 < focus <= MAX_MINUTES and 0 < rest <= MAX_MINUTES):
        raise SystemExit("--pomodoro needs minutes of focus and break, such as 25/5")
    return focus, rest


TEXT_FLAGS = ("--message", "--messages", "--cycle", "--direction", "--source",
              "--timer", "--pomodoro")


def main(argv=None, settings_file=None, mouse=False):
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
    app.keybar = True
    app.toasts = True
    if settings_file:
        app.settings_file = settings_file
        for key, idx in load_settings(settings_file).items():
            app.set_option(key, idx)
        for key, value in load_effects(effects_file(settings_file)).items():
            try:
                app.set_effect(key, value, remember=False)
            except (OSError, ValueError):
                pass                       # the live text file is gone

    messages = []
    i = 0
    while i < len(args):
        arg = args[i]
        val = None
        if arg.startswith("--") and "=" in arg:
            arg, val = arg.split("=", 1)
        if arg in ("--screensaver", "--clock", "--depth", "--glitch", "--ripples",
                   "--no-keys"):
            if val is not None:
                raise SystemExit(f"{arg} takes no value\n\n{USAGE}")
            if arg == "--no-keys":
                app.keybar = False
            else:
                setattr(app, arg[2:], True)
            i += 1
            continue
        if arg not in CLI_FLAGS and arg not in TEXT_FLAGS:
            raise SystemExit(f"unknown option: {arg}\n\n{USAGE}")
        if val is None:
            i += 1
            if i >= len(args):
                raise SystemExit(f"{arg} needs a value\n\n{USAGE}")
            val = args[i]
        if arg == "--message":
            messages.append(_message_arg(val))
        elif arg == "--messages":
            messages += _messages_arg(val)
        elif arg == "--direction":
            app.direction = DIRECTIONS[_pick(DIRECTIONS, val, arg)][0]
        elif arg == "--source":
            try:
                app.set_effect("source", val, remember=False)
            except (OSError, ValueError) as e:
                raise SystemExit(f"--source: can't read {val!r} ({e})")
        elif arg == "--timer":
            app.timer, app.minutes = "countdown", _timer_arg(val)
        elif arg == "--pomodoro":
            app.timer = "pomodoro"
            app.focus, app.rest = _pomodoro_arg(val)
        elif arg == "--cycle":
            app.cycle = _cycle_arg(val)
        else:
            field, table = CLI_FLAGS[arg]
            app.set_option(field, _pick(table, val, arg))
        i += 1
    if messages:
        app.set_messages(messages)
    if app.depth or app.direction != "down":
        app.init_drops()
    app.start_timer()

    try:
        with Terminal(), Mouse(mouse):
            app.run()
    except KeyboardInterrupt:
        pass
    finally:
        app.save_changes()
    return 0


def cli():
    """The obscura command."""
    return main(settings_file=default_settings_file(), mouse=True)


if __name__ == "__main__":
    sys.exit(cli())



