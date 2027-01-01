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
import shutil
import sys
import time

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
    __slots__ = ("y", "speed", "last_row")

    def __init__(self, y, speed):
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

    def _spawn(self, initial):
        if initial:
            y = self.rng.uniform(-self.rows, self.rows)
        else:
            y = -self.rng.uniform(0.5, 6.0)
        return Drop(y, self.rng.uniform(6.0, 15.0))

    def init_drops(self):
        cfg = DENSITIES[self.density_idx]
        self.drops = []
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
    def rebuild_palette(self):
        th = THEMES[self.theme_idx]
        self.sgr = []
        if th.get("rainbow"):
            for c in range(self.cols):
                hue = (c * 0.618033988749895 + 0.13) % 1.0
                col = []
                for i in range(LEVELS):
                    t = i / (LEVELS - 1)
                    r, g, b = colorsys.hsv_to_rgb(hue, 0.82, 0.30 + 0.70 * t)
                    col.append(f"\x1b[38;2;{int(r * 255)};{int(g * 255)};{int(b * 255)}m")
                col.append("\x1b[1;38;2;255;255;255m")
                self.sgr.append(col)
        else:
            grad = th["grad"]
            head = th["head"]
            col = [f"\x1b[38;2;{r};{g};{b}m" for r, g, b in grad]
            col.append(f"\x1b[1;38;2;{head[0]};{head[1]};{head[2]}m")
            self.sgr = [col] * self.cols
        self._rebuild_ui_sgr()

    def _rebuild_ui_sgr(self):
        th = THEMES[self.theme_idx]
        acc = th["accent"]
        bg = th["bg"]
        head = th["head"]
        grad = th.get("grad")
        label = grad[int(LEVELS * 0.72)] if grad else acc

        def mix(a, b, t):
            return tuple(int(round(a[k] + (b[k] - a[k]) * t)) for k in range(3))

        dim = mix((150, 150, 150), acc, 0.25)
        text = mix((235, 235, 235), acc, 0.10)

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
                        ch[i] = rng.randrange(alpha_len)
                        energy[i] = 1.0
                        head[i] = 1
                if d.y > rows + 2:
                    d.y = -rng.uniform(0.5, 6.0)
                    d.speed = rng.uniform(6.0, 15.0)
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
        rainbow = bool(THEMES[self.theme_idx].get("rainbow"))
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

    def shuffle(self):
        """Switch to a random other theme and a random other letter wall."""
        for row, (key, _label) in enumerate(OPTIONS):
            if key in ("theme", "charset"):
                self.cycle_option(row, self.rng.randrange(1, len(OPTION_TABLES[key])))

    def save_changes(self):
        """Remember the options changed since the last save."""
        if self.settings_file and self.changed:
            if save_settings(self.settings_file,
                             {k: self.option_index(k) for k in self.changed}):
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
            if nxt == ord("["):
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
                             [--screensaver]

options:
  --theme NAME     Ghost, Matrix, Amber, Cyan, Crimson, Violet, Fire, Rainbow, Cobalt
  --wall NAME      Obfuscation, Hex, Binary, Base64, Alphanumeric, Katakana, ASCII, Symbols
  --speed NAME     Slow, Normal, Fast, Overdrive
  --density NAME   Light, Normal, Heavy, Wall
  --screensaver    any key quits
  -h, --help       show this help

Settings changed while it runs are remembered for the next start. The options
above apply to one run only.

keys:
  M                open / close the customize menu
  UP / DOWN        choose a setting        (menu open)
  LEFT / RIGHT     change the value        (menu open; Enter/Space also cycles)
  R                shuffle: random theme and letter wall
  P                pause / resume the rain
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
        if arg == "--screensaver":
            if val is not None:
                raise SystemExit(f"{arg} takes no value\n\n{USAGE}")
            app.screensaver = True
            i += 1
            continue
        if arg not in CLI_FLAGS:
            raise SystemExit(f"unknown option: {arg}\n\n{USAGE}")
        if val is None:
            i += 1
            if i >= len(args):
                raise SystemExit(f"{arg} needs a value\n\n{USAGE}")
            val = args[i]
        field, table = CLI_FLAGS[arg]
        idx = _pick(table, val, arg)
        app.set_option(field, idx)
        i += 1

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



