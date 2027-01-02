#!/usr/bin/env python3
"""
Test suite for obfuscation_rain.py  (OBSCURA RAIN)

Run from the project folder:
    python -m unittest test_obfuscation_rain -v
    python test_obfuscation_rain.py

Uses only the standard library (unittest) so no third-party packages are needed.
Tests marked with @unittest.expectedFailure document confirmed bugs: they assert
the *correct* behaviour and currently fail.  If the bug gets fixed, unittest
will report "unexpected success" and the marker can be removed.
"""

from __future__ import annotations

import contextlib
import copy
import io
import json
import math
import os
import random
import re
import sys
import tempfile
import types
import unittest
from unittest import mock

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import obfuscation_rain as rain  # noqa: E402


# ===========================================================================
# Shared helpers
# ===========================================================================
def make_app(cols=80, rows=24, seed=1234):
    return rain.App(cols, rows, seed=seed)


class VirtualTerminal:
    """Tiny ANSI interpreter for comparing App.draw() output with the model.

    Only understands the two escape sequences the program emits:
        ESC[row;colH   (cursor position, 1-based)
        ESC[...m       (SGR / colour)
    Every other printable character is written at the cursor and the cursor
    advances one column.
    """

    HOME_RE = re.compile(r"\x1b\[(\d+);(\d+)H")
    SGR_RE = re.compile(r"\x1b\[([0-9;]*)m")

    def __init__(self, cols, rows):
        self.cols = cols
        self.rows = rows
        self.cells = {}  # (row, col) -> (glyph, sgr_string)
        self.pen = None
        self.r = 0
        self.c = 0
        self.writes = 0

    def _check(self, r, c):
        if not (0 <= r < self.rows and 0 <= c < self.cols):
            raise AssertionError(
                f"cursor out of bounds ({r},{c}) for screen {self.cols}x{self.rows}")

    def feed(self, data):
        i = 0
        while i < len(data):
            if data[i] == "\x1b":
                m = self.HOME_RE.match(data, i)
                if m:
                    self.r = int(m.group(1)) - 1
                    self.c = int(m.group(2)) - 1
                    self._check(self.r, self.c)
                    i = m.end()
                    continue
                m = self.SGR_RE.match(data, i)
                if m:
                    self.pen = m.group(0)
                    i = m.end()
                    continue
                raise AssertionError(f"unexpected escape sequence: {data[i:i + 20]!r}")
            self._check(self.r, self.c)
            self.cells[(self.r, self.c)] = (data[i], self.pen)
            self.c += 1
            self.writes += 1
            i += 1


def expected_screen(app):
    """Model of what the terminal must show after App.draw()."""
    alpha = rain.CHARSETS[app.charset_idx][2]
    cols, rows = app.cols, app.rows
    menu = app.build_menu() if app.menu_open else None
    if menu is not None:
        top, left, bh, bw = app.menu_rect
        top_end, left_end = top + bh, left + bw
    cells = {}
    for r in range(rows):
        for c in range(cols):
            if menu is not None and top <= r < top_end and left <= c < left_end:
                glyph, st = menu[(r, c)]  # every on-screen rect cell must be painted
                cells[(r, c)] = (glyph, app.ui_sgr[st])
                continue
            i = r * cols + c
            if app.head[i]:
                st = rain.HEAD
            else:
                st = max(0, min(rain.LEVELS - 1, int(app.energy[i] * rain.LEVELS)))
            cells[(r, c)] = (alpha[app.ch[i]], app.sgr[c][st])
    return cells


def menu_rows_as_text(app):
    """Return the painted menu as {row: text} (for readable assertions)."""
    box = app.build_menu()
    rows = {}
    for (r, c), (glyph, _st) in box.items():
        rows.setdefault(r, {})[c] = glyph
    return {r: "".join(cols[c] for c in sorted(cols)) for r, cols in rows.items()}


class RecordingOut(io.StringIO):
    def __init__(self):
        super().__init__()
        self.flushes = 0

    def flush(self):
        self.flushes += 1
        super().flush()


class FakeClock:
    """Deterministic replacement for the time module inside App.run()."""

    def __init__(self, start=100.0):
        self.t = start
        self.sleeps = []
        self.before_key_read = None  # optional callable(frame_index)

    def perf_counter(self):
        return self.t

    def sleep(self, seconds):
        self.sleeps.append(seconds)
        self.t += seconds


# ===========================================================================
# 1. Static data tables
# ===========================================================================
class TestConstantsAndData(unittest.TestCase):

    def test_charsets_have_unique_ids_and_nonempty_alphabets(self):
        ids = [c[0] for c in rain.CHARSETS]
        self.assertEqual(len(ids), len(set(ids)))
        for cid, name, alpha in rain.CHARSETS:
            self.assertIsInstance(cid, str)
            self.assertTrue(cid)
            self.assertTrue(name)
            self.assertGreater(len(alpha), 0)

    def test_charset_alphabets_are_single_width_and_printable(self):
        for cid, _name, alpha in rain.CHARSETS:
            for ch in alpha:
                code = ord(ch)
                # printable ASCII incl. space, or halfwidth katakana (all terminal width 1)
                ok = 32 <= code <= 126 or 0xFF61 <= code <= 0xFF9F
                self.assertTrue(ok, f"{cid}: unexpected character {ch!r} U+{code:04X}")

    def test_expected_charsets_exist(self):
        ids = {c[0]: c for c in rain.CHARSETS}
        self.assertEqual(set(ids), {"obfuscation", "hex", "binary", "base64",
                                    "alnum", "katakana", "ascii", "symbols"})
        self.assertEqual(set(ids["binary"][2]), {"0", "1"})
        self.assertEqual(set(ids["hex"][2]), set("0123456789ABCDEF "))
        self.assertEqual(len(ids["ascii"][2]), 94)  # chr(33)..chr(126)
        self.assertIn(" ", ids["obfuscation"][2])  # spaces are part of the wall look

    def test_themes_are_well_formed(self):
        ids = [t["id"] for t in rain.THEMES]
        self.assertEqual(len(ids), len(set(ids)))
        for th in rain.THEMES:
            self.assertTrue(th["name"])
            for key in ("head", "accent", "bg"):
                rgb = th[key]
                self.assertEqual(len(rgb), 3)
                for v in rgb:
                    self.assertIsInstance(v, int)
                    self.assertTrue(0 <= v <= 255)
            if th.get("rainbow"):
                self.assertNotIn("grad", th)
            else:
                self.assertEqual(len(th["grad"]), rain.LEVELS)
                for rgb in th["grad"]:
                    self.assertEqual(len(rgb), 3)
                    for v in rgb:
                        self.assertIsInstance(v, int)
                        self.assertTrue(0 <= v <= 255)

    def test_speeds_table(self):
        ids = [s[0] for s in rain.SPEEDS]
        self.assertEqual(len(ids), len(set(ids)))
        mults = [s[2] for s in rain.SPEEDS]
        self.assertEqual(ids, ["slow", "normal", "fast", "overdrive"])
        self.assertTrue(all(m > 0 for m in mults))
        self.assertEqual(mults, sorted(mults))

    def test_densities_table(self):
        ids = [d["id"] for d in rain.DENSITIES]
        self.assertEqual(ids, ["light", "normal", "heavy", "wall"])
        for d in rain.DENSITIES:
            self.assertGreater(d["col_prob"], 0)
            self.assertLessEqual(d["col_prob"], 1)
            self.assertGreaterEqual(d["drops"], 1)
            self.assertGreater(d["decay"], 0)
            self.assertGreaterEqual(d["mutate"], 0)
            lo, hi = d["base"]
            self.assertGreater(lo, 0)
            self.assertLessEqual(lo, hi)
            self.assertLess(hi, 1)
        self.assertGreaterEqual(rain.DENSITIES[-1]["drops"], 2)  # "Wall" uses 2 drops

    def test_options_match_option_values_order(self):
        self.assertEqual([o[0] for o in rain.OPTIONS],
                         ["theme", "charset", "speed", "density"])
        self.assertEqual(len(rain.OPTIONS), 4)

    def test_style_ids(self):
        self.assertEqual(rain.HEAD, rain.LEVELS)
        menu_ids = [rain.BOX_BORDER, rain.BOX_TITLE, rain.BOX_TEXT, rain.BOX_DIM,
                    rain.BOX_SELECTED, rain.BOX_LABEL, rain.BOX_VALUE]
        self.assertEqual(len(set(menu_ids)), 7)
        self.assertTrue(all(i > rain.HEAD for i in menu_ids))


# ===========================================================================
# 2. _grad
# ===========================================================================
class TestGrad(unittest.TestCase):

    def test_length_defaults_to_levels(self):
        g = rain._grad([(0.0, (0, 0, 0)), (1.0, (255, 255, 255))])
        self.assertEqual(len(g), rain.LEVELS)

    def test_custom_length_and_endpoints(self):
        g = rain._grad([(0.0, (10, 20, 30)), (1.0, (110, 220, 230))], n=6)
        self.assertEqual(len(g), 6)
        self.assertEqual(g[0], (10, 20, 30))
        self.assertEqual(g[-1], (110, 220, 230))

    def test_two_stop_linear_interpolation(self):
        g = rain._grad([(0.0, (0, 0, 0)), (1.0, (255, 255, 255))], n=16)
        for i, rgb in enumerate(g):
            expected = int(round(255 * i / 15))
            self.assertEqual(rgb, (expected, expected, expected))
        # monotonic
        self.assertEqual([c[0] for c in g], sorted(c[0] for c in g))

    def test_multi_stop_interpolation(self):
        g = rain._grad([(0.0, (0, 0, 0)), (0.5, (100, 50, 25)), (1.0, (200, 100, 50))], n=5)
        self.assertEqual(g, [(0, 0, 0), (50, 25, 12), (100, 50, 25), (150, 75, 38), (200, 100, 50)])

    def test_stops_not_spanning_zero_one_are_clamped(self):
        g = rain._grad([(0.25, (0, 0, 0)), (0.75, (100, 100, 100))], n=5)
        self.assertEqual(g, [(0, 0, 0), (0, 0, 0), (50, 50, 50), (100, 100, 100), (100, 100, 100)])

    def test_zero_width_segment_does_not_divide_by_zero(self):
        g = rain._grad([(0.5, (10, 20, 30)), (0.5, (40, 50, 60)), (1.0, (70, 80, 90))], n=5)
        self.assertEqual(len(g), 5)
        self.assertEqual(g[0], (10, 20, 30))
        self.assertEqual(g[-1], (70, 80, 90))

    def test_single_stop_still_produces_n_colors(self):
        """BUG: _grad with a single stop returns [] instead of n copies of the stop color."""
        g = rain._grad([(0.5, (10, 20, 30))], n=8)
        self.assertEqual(g, [(10, 20, 30)] * 8)


# ===========================================================================
# 3. Drop
# ===========================================================================
class TestDrop(unittest.TestCase):

    def test_attributes_and_last_row(self):
        d = rain.Drop(3.9, 10.0)
        self.assertEqual(d.y, 3.9)
        self.assertEqual(d.speed, 10.0)
        self.assertEqual(d.last_row, 3)

    def test_last_row_uses_floor_for_negatives(self):
        self.assertEqual(rain.Drop(-0.5, 6.0).last_row, -1)
        self.assertEqual(rain.Drop(-1.0, 6.0).last_row, -1)
        self.assertEqual(rain.Drop(0.0, 6.0).last_row, 0)

    def test_uses_slots(self):
        d = rain.Drop(1.0, 2.0)
        with self.assertRaises(AttributeError):
            d.anything_else = 1


# ===========================================================================
# 4. App construction / grid / resize
# ===========================================================================
class TestAppInit(unittest.TestCase):

    def test_defaults(self):
        app = make_app(40, 20)
        self.assertEqual(app.theme_idx, 0)
        self.assertEqual(rain.THEMES[app.theme_idx]["id"], "ghost")
        self.assertEqual(app.charset_idx, 0)
        self.assertEqual(rain.CHARSETS[app.charset_idx][0], "obfuscation")
        self.assertEqual(app.speed_idx, 1)
        self.assertEqual(rain.SPEEDS[app.speed_idx][0], "normal")
        self.assertEqual(app.density_idx, 2)
        self.assertEqual(rain.DENSITIES[app.density_idx]["id"], "heavy")
        self.assertFalse(app.menu_open)
        self.assertEqual(app.menu_row, 0)
        self.assertEqual(app.menu_rect, (0, 0, 0, 0))
        self.assertEqual(app.menu_cells, {})
        self.assertEqual((app.cols, app.rows), (40, 20))

    def test_dimensions_are_clamped(self):
        app = make_app(0, -5)
        self.assertEqual((app.cols, app.rows), (1, 1))
        self.assertEqual(len(app.ch), 1)
        self.assertEqual(len(app.drops), 1)
        app2 = make_app(12.9, 7.2)
        self.assertEqual((app2.cols, app2.rows), (12, 7))

    def test_grid_arrays(self):
        app = make_app(10, 5, seed=7)
        n = 50
        self.assertEqual(len(app.base), n)
        self.assertEqual(len(app.energy), n)
        self.assertEqual(len(app.ch), n)
        self.assertEqual(len(app.head), n)
        self.assertEqual(len(app.prev_ch), n)
        self.assertEqual(len(app.prev_st), n)
        self.assertEqual(app.energy, app.base)
        self.assertIsNot(app.energy, app.base)
        lo, hi = rain.DENSITIES[app.density_idx]["base"]
        for b in app.base:
            self.assertTrue(lo <= b <= hi)
        alpha_len = len(rain.CHARSETS[app.charset_idx][2])
        for c in app.ch:
            self.assertTrue(0 <= c < alpha_len)
        self.assertEqual(bytes(app.head), b"\x00" * n)
        self.assertEqual(app.prev_ch, ["\x00"] * n)
        self.assertEqual(app.prev_st, [-1] * n)

    def test_preview(self):
        app = make_app(80, 24, seed=3)
        self.assertEqual(len(app.preview), 96)
        alpha = rain.CHARSETS[app.charset_idx][2]
        self.assertTrue(set(app.preview) <= set(alpha))

    def test_seed_determinism(self):
        a = make_app(30, 12, seed=99)
        b = make_app(30, 12, seed=99)
        c = make_app(30, 12, seed=100)
        self.assertEqual(a.base, b.base)
        self.assertEqual(a.ch, b.ch)
        self.assertEqual(a.preview, b.preview)
        self.assertEqual([(d.y, d.speed, d.last_row) for col in a.drops for d in col],
                         [(d.y, d.speed, d.last_row) for col in b.drops for d in col])
        self.assertNotEqual(a.ch, c.ch)

    def test_palette_structure_default_theme(self):
        app = make_app(12, 4, seed=1)
        self.assertEqual(len(app.sgr), app.cols)
        for col in app.sgr:
            self.assertEqual(len(col), rain.LEVELS + 1)
            for s in col[:rain.LEVELS]:
                self.assertTrue(s.startswith("\x1b[38;2;") and s.endswith("m"))
            self.assertTrue(col[rain.HEAD].startswith("\x1b[1;38;2;"))
            self.assertTrue(col[rain.HEAD].endswith("m"))
        # all columns identical in a non-rainbow theme
        for col in app.sgr[1:]:
            self.assertEqual(col, app.sgr[0])

    def test_ui_sgr_has_all_styles(self):
        app = make_app(12, 4)
        expected_keys = {rain.BOX_BORDER, rain.BOX_TITLE, rain.BOX_TEXT, rain.BOX_DIM,
                         rain.BOX_SELECTED, rain.BOX_LABEL, rain.BOX_VALUE}
        self.assertEqual(set(app.ui_sgr), expected_keys)
        for s in app.ui_sgr.values():
            self.assertTrue(s.startswith("\x1b[") and s.endswith("m"))


class TestInitGridInvalidateResize(unittest.TestCase):

    def test_init_grid_regenerates_arrays(self):
        app = make_app(8, 3, seed=5)
        app.ch = [0] * 24
        app.energy = [0.0] * 24
        app.head[0] = 1
        app.prev_st[0] = 3
        app.init_grid()
        self.assertEqual(app.energy, app.base)
        self.assertIsNot(app.energy, app.base)
        lo, hi = rain.DENSITIES[app.density_idx]["base"]
        self.assertTrue(all(lo <= b <= hi for b in app.base))
        alpha_len = len(rain.CHARSETS[app.charset_idx][2])
        self.assertTrue(all(0 <= c < alpha_len for c in app.ch))
        self.assertEqual(bytes(app.head), b"\x00" * 24)
        self.assertEqual(app.prev_st, [-1] * 24)

    def test_invalidate_only_resets_previous_frame_state(self):
        app = make_app(6, 4, seed=2)
        app.head[3] = 1
        ch_before = list(app.ch)
        energy_before = list(app.energy)
        app.invalidate()
        self.assertEqual(app.prev_ch, ["\x00"] * 24)
        self.assertEqual(app.prev_st, [-1] * 24)
        self.assertEqual(app.ch, ch_before)
        self.assertEqual(app.energy, energy_before)
        self.assertEqual(app.head[3], 1)

    def test_resize_to_same_size_is_noop(self):
        app = make_app(10, 5, seed=4)
        base = app.base
        drops = app.drops
        sgr = app.sgr
        state_before = app.rng.getstate()
        app.resize(10, 5)
        self.assertIs(app.base, base)
        self.assertIs(app.drops, drops)
        self.assertIs(app.sgr, sgr)
        self.assertEqual(app.rng.getstate(), state_before)

    def test_resize_rebuilds_everything_and_keeps_settings(self):
        app = make_app(10, 5, seed=4)
        app.theme_idx = 3
        app.charset_idx = 1
        app.speed_idx = 2
        app.density_idx = 3
        app.rebuild_palette()
        app.resize(20, 8)
        self.assertEqual((app.cols, app.rows), (20, 8))
        n = 160
        self.assertEqual(len(app.base), n)
        self.assertEqual(len(app.energy), n)
        self.assertEqual(len(app.ch), n)
        self.assertEqual(len(app.head), n)
        self.assertEqual(app.prev_ch, ["\x00"] * n)
        self.assertEqual(app.prev_st, [-1] * n)
        self.assertEqual(len(app.sgr), 20)
        self.assertEqual(len(app.drops), 20)
        self.assertEqual((app.theme_idx, app.charset_idx, app.speed_idx, app.density_idx),
                         (3, 1, 2, 3))
        lo, hi = rain.DENSITIES[3]["base"]
        self.assertTrue(all(lo <= b <= hi for b in app.base))
        alpha_len = len(rain.CHARSETS[1][2])
        self.assertTrue(all(0 <= c < alpha_len for c in app.ch))

    def test_resize_clamps_invalid_sizes(self):
        app = make_app(10, 5, seed=4)
        app.resize(0, -3)
        self.assertEqual((app.cols, app.rows), (1, 1))
        app.update(0.03)
        out = app.draw()
        self.assertIsInstance(out, str)


# ===========================================================================
# 5. Drops
# ===========================================================================
class TestDrops(unittest.TestCase):

    def test_spawn_initial(self):
        app = make_app(10, 8, seed=11)
        for _ in range(100):
            d = app._spawn(True)
            self.assertIsInstance(d, rain.Drop)
            self.assertTrue(-8 <= d.y <= 8)
            self.assertTrue(6.0 <= d.speed <= 15.0)
            self.assertEqual(d.last_row, math.floor(d.y))

    def test_spawn_non_initial(self):
        app = make_app(10, 8, seed=11)
        for _ in range(100):
            d = app._spawn(False)
            self.assertTrue(-6.0 <= d.y <= -0.5)
            self.assertTrue(6.0 <= d.speed <= 15.0)
            self.assertEqual(d.last_row, math.floor(d.y))

    def test_init_drops_obeys_density_probabilities(self):
        app = make_app(300, 10, seed=42)
        app.density_idx = 0  # light: col_prob .45, 1 drop
        app.init_drops()
        self.assertEqual(len(app.drops), 300)
        populated = [col for col in app.drops if col]
        self.assertTrue(0 < len(populated) < 300)
        self.assertTrue(all(len(col) <= 1 for col in app.drops))
        self.assertTrue(all(len(col) == 1 for col in populated))

        app.density_idx = 2  # heavy: col_prob 1.0, 1 drop
        app.init_drops()
        self.assertTrue(all(len(col) == 1 for col in app.drops))

        app.density_idx = 3  # wall: col_prob 1.0, 2 drops
        app.init_drops()
        self.assertTrue(all(len(col) == 2 for col in app.drops))
        for col in app.drops:
            for d in col:
                self.assertTrue(-10 <= d.y <= 10)

    def test_apply_density_resets_base_energy_and_drops(self):
        app = make_app(40, 10, seed=8)
        ch_before = app.ch
        app.density_idx = 0  # light
        app.apply_density()
        lo, hi = rain.DENSITIES[0]["base"]
        self.assertTrue(all(lo <= b <= hi for b in app.base))
        self.assertTrue(all(e >= b for e, b in zip(app.energy, app.base)))
        self.assertTrue(all(d.y >= -app.rows for col in app.drops for d in col))
        self.assertIs(app.ch, ch_before)

        app.density_idx = 3  # wall
        app.apply_density()
        lo, hi = rain.DENSITIES[3]["base"]
        self.assertTrue(all(lo <= b <= hi for b in app.base))
        self.assertTrue(all(e >= b for e, b in zip(app.energy, app.base)))
        self.assertTrue(all(len(col) == 2 for col in app.drops))

    def test_apply_density_never_lowers_energy(self):
        app = make_app(20, 6, seed=8)
        app.energy = [0.9] * 120
        app.base = [0.1] * 120
        app.density_idx = 1
        app.apply_density()
        self.assertTrue(all(e >= b for e, b in zip(app.energy, app.base)))
        self.assertTrue(all(e >= 0.9 for e in app.energy))


# ===========================================================================
# 6. Preview
# ===========================================================================
class TestPreview(unittest.TestCase):

    def test_build_preview_all_charsets(self):
        app = make_app(30, 10, seed=5)
        for i, (_cid, _name, alpha) in enumerate(rain.CHARSETS):
            app.charset_idx = i
            app.build_preview()
            self.assertEqual(len(app.preview), 96)
            self.assertTrue(set(app.preview) <= set(alpha), f"charset {i}")

    def test_build_preview_is_deterministic_from_rng_state(self):
        app = make_app(30, 10, seed=5)
        state = app.rng.getstate()
        app.build_preview()
        first = app.preview
        app.rng.setstate(state)
        app.build_preview()
        self.assertEqual(app.preview, first)


# ===========================================================================
# 7. Palette / UI colours
# ===========================================================================
class TestPalette(unittest.TestCase):

    def test_rebuild_palette_every_theme(self):
        app = make_app(15, 5, seed=1)
        for idx, th in enumerate(rain.THEMES):
            app.theme_idx = idx
            app.rebuild_palette()
            self.assertEqual(len(app.sgr), 15, th["id"])
            for col in app.sgr:
                self.assertEqual(len(col), rain.LEVELS + 1)
                for s in col:
                    self.assertTrue(s.startswith("\x1b[") and s.endswith("m"))
            if th.get("rainbow"):
                self.assertEqual(app.sgr[0][-1], "\x1b[1;38;2;255;255;255m")
                self.assertNotEqual(app.sgr[0][0], app.sgr[1][0])
                self.assertNotEqual(app.sgr[1][0], app.sgr[2][0])
                for c in range(15):
                    self.assertTrue(app.sgr[c][0].startswith("\x1b[38;2;"))
            else:
                for c in range(1, 15):
                    self.assertEqual(app.sgr[c], app.sgr[0])
                head = th["head"]
                self.assertEqual(app.sgr[0][rain.HEAD],
                                 f"\x1b[1;38;2;{head[0]};{head[1]};{head[2]}m")
        # switching back from rainbow to a normal theme restores the shared palette
        app.theme_idx = 1
        app.rebuild_palette()
        self.assertEqual(app.sgr[1], app.sgr[0])
        self.assertEqual(app.sgr[0][0], "\x1b[38;2;0;38;8m")

    def test_known_theme_gradients(self):
        ghost = rain.THEMES[0]
        self.assertEqual(ghost["grad"][0], (62, 62, 62))
        self.assertEqual(ghost["grad"][-1], (238, 238, 238))
        matrix = rain.THEMES[1]
        self.assertEqual(matrix["grad"][0], (0, 38, 8))
        self.assertEqual(matrix["grad"][-1], (0, 255, 80))
        fire = rain.THEMES[6]
        self.assertEqual(fire["grad"][0], (52, 4, 0))
        self.assertEqual(fire["grad"][-1], (255, 232, 130))

    def test_rebuild_palette_updates_ui_styles(self):
        app = make_app(10, 4)
        ui = app.ui_sgr
        self.assertEqual(ui[rain.BOX_BORDER], "\x1b[38;2;235;235;235;48;2;10;10;10m")
        self.assertEqual(ui[rain.BOX_TITLE], "\x1b[1;38;2;255;255;255;48;2;10;10;10m")
        self.assertEqual(ui[rain.BOX_SELECTED], "\x1b[1;38;2;0;0;0;48;2;235;235;235m")
        app.theme_idx = 1
        app.rebuild_palette()
        ui = app.ui_sgr
        self.assertEqual(ui[rain.BOX_BORDER], "\x1b[38;2;60;255;120;48;2;1;12;4m")
        self.assertEqual(ui[rain.BOX_SELECTED], "\x1b[1;38;2;0;0;0;48;2;60;255;120m")
        self.assertEqual(ui[rain.BOX_TITLE], "\x1b[1;38;2;190;255;200;48;2;1;12;4m")

    def test_rainbow_ui_styles_fall_back_to_accent(self):
        app = make_app(10, 4)
        app.theme_idx = [t["id"] for t in rain.THEMES].index("rainbow")
        app.rebuild_palette()
        ui = app.ui_sgr
        self.assertEqual(set(ui), {rain.BOX_BORDER, rain.BOX_TITLE, rain.BOX_TEXT,
                                  rain.BOX_DIM, rain.BOX_SELECTED, rain.BOX_LABEL,
                                  rain.BOX_VALUE})
        self.assertIn("38;2;205;225;255;", ui[rain.BOX_BORDER])
        self.assertIn("48;2;8;8;14m", ui[rain.BOX_BORDER])
        for s in ui.values():
            self.assertTrue(s.startswith("\x1b[") and s.endswith("m"))


# ===========================================================================
# 8. App.update
# ===========================================================================
class TestUpdate(unittest.TestCase):

    def _prep(self, cols=6, rows=4, density="normal", speed="normal", seed=7):
        app = rain.App(cols, rows, seed=seed)
        app.density_idx = [d["id"] for d in rain.DENSITIES].index(density)
        app.speed_idx = [s[0] for s in rain.SPEEDS].index(speed)
        app.init_grid()
        app.rebuild_palette()
        app.init_drops()
        app.build_preview()
        return app

    def test_update_invariants_over_many_frames(self):
        app = self._prep(30, 12, density="heavy", seed=5)
        rnd = random.Random(1)
        cfg = rain.DENSITIES[app.density_idx]
        lo, hi = cfg["base"]
        alpha_len = len(rain.CHARSETS[app.charset_idx][2])
        for _ in range(250):
            dt = rnd.choice([0.0, 0.005, 0.016, 0.033, 0.08, 0.15])
            self.assertIsNone(app.update(dt))
            self.assertEqual(len(app.drops), app.cols)
            for col in app.drops:
                self.assertLessEqual(len(col), cfg["drops"])
                self.assertGreaterEqual(len(col), 1)  # heavy/wall: every column populated
            for i in range(app.cols * app.rows):
                self.assertTrue(lo <= app.base[i] <= hi)
                self.assertTrue(lo <= app.energy[i] <= 1.0 + 1e-12)
                self.assertIn(app.head[i], (0, 1))
                self.assertTrue(0 <= app.ch[i] < alpha_len)

    def test_dt_zero_only_clears_head(self):
        app = self._prep(5, 3, density="normal")
        app.head[0] = 1
        ch = list(app.ch)
        energy = list(app.energy)
        drops_state = [(d.y, d.speed, d.last_row) for col in app.drops for d in col]
        app.update(0.0)
        self.assertEqual(bytes(app.head), b"\x00" * 15)
        self.assertEqual(app.ch, ch)
        self.assertEqual(app.energy, energy)
        self.assertEqual([(d.y, d.speed, d.last_row) for col in app.drops for d in col],
                         drops_state)

    def test_head_flags_cells_written_by_falling_drop(self):
        app = self._prep(4, 8, density="normal")
        with mock.patch.dict(rain.DENSITIES[app.density_idx], {"mutate": 0.0}):
            app.drops = [[rain.Drop(-0.01, 10.0)]] + [[] for _ in range(3)]
            app.rng = mock.MagicMock()
            app.rng.random.return_value = 1.0  # no stochastic mutation
            app.rng.randrange.side_effect = [3]
            app.update(0.05)  # y: -0.01 -> 0.49, crosses row 0; decay 0.9*0.05=0.045
            cell = 0 * 4 + 0
            self.assertEqual(app.head[cell], 1)
            self.assertAlmostEqual(app.energy[cell], 1.0 - 0.045)
            self.assertEqual(app.ch[cell], 3)
            self.assertEqual(sum(app.head), 1)
            app.rng.randrange.assert_called_once_with(len(rain.CHARSETS[app.charset_idx][2]))
            # second step stays in row 0: no new write, head cleared, trail decays
            app.update(0.05)
            self.assertEqual(sum(app.head), 0)
            self.assertAlmostEqual(app.energy[cell], 1.0 - 2 * 0.045)
            # third step enters row 1
            app.rng.randrange.side_effect = [2]
            app.update(0.05)
            self.assertEqual(sum(app.head), 1)
            self.assertEqual(app.head[1 * 4 + 0], 1)
            self.assertAlmostEqual(app.energy[1 * 4 + 0], 1.0 - 0.045)
            self.assertAlmostEqual(app.energy[cell], 1.0 - 3 * 0.045)
            self.assertEqual(app.ch[1 * 4 + 0], 2)

    def test_drop_crossing_several_rows_marks_each_row(self):
        app = self._prep(4, 8, density="normal")
        with mock.patch.dict(rain.DENSITIES[app.density_idx], {"mutate": 0.0}):
            app.drops = [[rain.Drop(-0.01, 10.0)]] + [[] for _ in range(3)]
            app.rng = mock.MagicMock()
            app.rng.random.return_value = 1.0
            app.rng.randrange.side_effect = [1, 2, 3, 4, 5]
            app.update(0.5)  # y: -0.01 -> 4.49, rows 0..4; decay 0.9*0.5=0.45
            self.assertEqual(app.rng.randrange.call_count, 5)
            for row in range(5):
                cell = row * 4 + 0
                self.assertEqual(app.head[cell], 1)
                self.assertAlmostEqual(app.energy[cell], 1.0 - 0.45)
                self.assertEqual(app.ch[cell], row + 1)
            self.assertEqual(sum(app.head), 5)

    def test_speed_multiplier_scales_fall_speed_and_decay(self):
        results = {}
        for speed in ("normal", "overdrive"):
            app = self._prep(3, 12, density="normal", speed=speed)
            with mock.patch.dict(rain.DENSITIES[app.density_idx], {"mutate": 0.0}):
                app.drops = [[rain.Drop(-0.5, 10.0)], [], []]
                app.energy[1] = 1.0
                app.base[1] = 0.0
                app.rng = mock.MagicMock()
                app.rng.random.return_value = 1.0
                app.update(0.1)
                results[speed] = (app.drops[0][0].y, app.energy[1])
        self.assertAlmostEqual(results["normal"][0], -0.5 + 10.0 * 1.0 * 0.1)
        self.assertAlmostEqual(results["overdrive"][0], -0.5 + 10.0 * 3.0 * 0.1)
        self.assertAlmostEqual(results["normal"][1], 1.0 - 0.9 * 1.0 * 0.1)
        self.assertAlmostEqual(results["overdrive"][1], 1.0 - 0.9 * 3.0 * 0.1)

    def test_decay_behaviour(self):
        app = self._prep(4, 2, density="normal")
        app.drops = []
        with mock.patch.dict(rain.DENSITIES[app.density_idx], {"mutate": 0.0}):
            app.rng = mock.MagicMock()
            app.rng.random.return_value = 1.0
            app.base = [0.5, 0.2, 0.25, 0.3, 0.1, 0.1, 0.1, 0.1]
            app.energy = [1.0, 0.3, 0.25, 1.0, 0.1, 0.1, 0.1, 0.1]
            app.update(0.2)  # dec = 0.9 * 1.0 * 0.2 = 0.18
            self.assertAlmostEqual(app.energy[0], 0.82)
            self.assertAlmostEqual(app.energy[1], 0.2)   # 0.3-0.18=0.12 -> clamped to base 0.2
            self.assertEqual(app.energy[2], 0.25)      # exactly base: untouched
            self.assertAlmostEqual(app.energy[3], 0.82)
            self.assertEqual(app.energy[4], 0.1)

    def test_decay_clamp_when_step_overshoots_base(self):
        app = self._prep(4, 1, density="normal")
        app.drops = []
        with mock.patch.dict(rain.DENSITIES[app.density_idx], {"mutate": 0.0}):
            app.rng = mock.MagicMock()
            app.rng.random.return_value = 1.0
            app.base = [0.3, 0.5, 0.1, 0.1]
            app.energy = [0.4, 1.0, 0.1, 0.1]
            app.update(0.5)  # dec = 0.45
            self.assertEqual(app.energy[0], 0.3)   # overshoot clamped to base
            self.assertAlmostEqual(app.energy[1], 0.55)
            self.assertEqual(app.energy[2], 0.1)

    def test_drop_respawns_after_leaving_screen(self):
        app = self._prep(3, 10, density="normal")
        with mock.patch.dict(rain.DENSITIES[app.density_idx], {"mutate": 0.0}):
            app.drops = [[rain.Drop(11.9, 20.0)], [], []]
            app.rng = mock.MagicMock()
            app.rng.random.return_value = 1.0
            app.rng.uniform.side_effect = [4.0, 9.0]
            app.update(0.05)  # 11.9 + 1.0 = 12.9 > rows+2
            d = app.drops[0][0]
            self.assertEqual(d.y, -4.0)
            self.assertEqual(d.speed, 9.0)
            self.assertEqual(d.last_row, -4)
            self.assertEqual(sum(app.head), 0)
            self.assertEqual(app.rng.uniform.call_args_list[0], mock.call(0.5, 6.0))
            self.assertEqual(app.rng.uniform.call_args_list[1], mock.call(6.0, 15.0))

    def test_background_mutation_stochastic_rounding_and_energy(self):
        # heavy: mutate .5, decay .5, n = 20 -> k = .5*20*.25 = 2.5
        app = self._prep(5, 4, density="heavy")
        app.drops = []
        app.rng = mock.MagicMock()
        app.rng.random.return_value = 0.0   # 0.0 < 0.5 -> round up to 3 events
        app.rng.uniform.return_value = 0.3
        app.rng.randrange.side_effect = [0, 1, 1, 1, 2, 1]  # (cell, char) x3
        app.base[:] = [0.1] * 20
        app.energy[:] = [0.3] * 20
        with mock.patch.dict(rain.DENSITIES[app.density_idx], {"mutate": 0.5, "decay": 0.5}):
            app.update(0.25)
        self.assertEqual(app.rng.random.call_count, 1)
        self.assertEqual(app.rng.randrange.call_count, 6)
        self.assertEqual(app.rng.uniform.call_count, 3)
        for i in (0, 1, 2):
            self.assertEqual(app.base[i], 0.3)
            self.assertEqual(app.ch[i], 1)
            self.assertEqual(app.energy[i], 0.3)  # raised/kept at new base, not decayed below it
        # 3rd mutation picks cell 2; cell 3 was never mutated and decays normally
        self.assertAlmostEqual(app.energy[3], 0.3 - 0.125)

        # random 0.5 is not < 0.5 -> only floor(2.5) = 2 events
        app2 = self._prep(5, 4, density="heavy")
        app2.drops = []
        app2.rng = mock.MagicMock()
        app2.rng.random.return_value = 0.5
        app2.rng.uniform.return_value = 0.3
        app2.rng.randrange.side_effect = [0, 1, 1, 1]
        app2.base[:] = [0.1] * 20
        app2.energy[:] = [0.3] * 20
        with mock.patch.dict(rain.DENSITIES[app2.density_idx], {"mutate": 0.5, "decay": 0.5}):
            app2.update(0.25)
        self.assertEqual(app2.rng.randrange.call_count, 4)
        self.assertEqual(app2.rng.uniform.call_count, 2)
        self.assertEqual(app2.base[0], 0.3)
        self.assertEqual(app2.base[1], 0.3)
        self.assertEqual(app2.base[2], 0.1)
        self.assertEqual(app2.energy[0], 0.3)
        self.assertEqual(app2.energy[1], 0.3)

    def test_mutation_raises_energy_only_when_new_base_is_higher(self):
        app = self._prep(5, 4, density="heavy")  # mutate .5, decay .5, base .10-.33
        app.drops = []
        app.rng = mock.MagicMock()
        app.rng.random.return_value = 0.0
        app.rng.uniform.return_value = 0.3
        app.rng.randrange.side_effect = [0, 1, 1, 1, 2, 1]
        app.base[:] = [0.1] * 20
        app.energy[:] = [0.1] * 20
        app.energy[0] = 0.9    # high trail above the new base
        app.energy[1] = 0.15   # below the new base
        with mock.patch.dict(rain.DENSITIES[app.density_idx], {"mutate": 0.5, "decay": 0.5}):
            app.update(0.25)
        self.assertEqual(app.base[0], 0.3)
        self.assertAlmostEqual(app.energy[0], 0.9 - 0.5 * 0.25)  # 0.775, not reset to base
        self.assertEqual(app.energy[1], 0.3)  # raised to new base, no decay below base
        self.assertEqual(app.energy[2], 0.3)


# ===========================================================================
# 9. Menu data: _option_values, _menu_lines
# ===========================================================================
class TestMenuLines(unittest.TestCase):

    def _app(self):
        return make_app(80, 24, seed=1)

    def test_option_values_reflect_current_indices(self):
        app = self._app()
        self.assertEqual(app._option_values(),
                         ["Ghost", "Obfuscation Wall", "Normal", "Heavy"])
        app.theme_idx = 6
        app.charset_idx = 3
        app.speed_idx = 0
        app.density_idx = 1
        self.assertEqual(app._option_values(),
                         ["Solar Fire", "Base64", "Slow", "Normal"])

    def test_menu_line_structure_for_various_widths(self):
        for W in (24, 30, 36, 40, 56, 58, 80):
            app = self._app()
            lines = app._menu_lines(W)
            self.assertEqual(len(lines), 10, f"W={W}")
            for ln in lines:
                self.assertEqual(sum(len(t) for t, _s in ln), W, f"W={W} line={ln}")
                for t, st in ln:
                    self.assertGreater(len(t), 0)
                    self.assertIn(st, app.ui_sgr)

    def test_wide_menu_contents(self):
        app = self._app()
        app.menu_row = 1
        lines = app._menu_lines(58)
        text = ["".join(t for t, _s in ln) for ln in lines]
        self.assertIn("OBSCURA RAIN // CUSTOMIZE", text[0])
        self.assertEqual(text[1].strip(), "")
        self.assertIn(f" > {'Letter wall':<15} < Obfuscation Wall >", text[3])
        self.assertIn(f"   {'Color theme':<15} < Ghost >", text[2])
        self.assertIn("  Preview: " + app.preview[:58 - 11], text[7])
        self.assertEqual("".join(t for t, _s in lines[9]).rstrip(),
                         "  UP/DOWN move   LEFT/RIGHT change   M/Esc close   Q quit")
        # selected row uses the selected style for the whole line
        self.assertTrue(all(st == rain.BOX_SELECTED for _t, st in lines[3]))
        self.assertTrue(any(st == rain.BOX_LABEL for _t, st in lines[2]))
        self.assertTrue(any(st == rain.BOX_VALUE for _t, st in lines[2]))

    def test_selection_moves_with_menu_row(self):
        for row in range(4):
            app = self._app()
            app.menu_row = row
            lines = app._menu_lines(58)
            for idx in range(4):
                styles = {st for _t, st in lines[2 + idx]}
                if idx == row:
                    self.assertEqual(styles, {rain.BOX_SELECTED})
                else:
                    self.assertNotIn(rain.BOX_SELECTED, styles)

    def test_selected_row_shows_every_option_value(self):
        app = self._app()
        labels = ["Color theme", "Letter wall", "Speed", "Density"]
        values = ["Ghost", "Obfuscation Wall", "Normal", "Heavy"]
        for row in range(4):
            app.menu_row = row
            lines = app._menu_lines(58)
            expected = f" > {labels[row]:<15} < {values[row]} >"
            self.assertEqual("".join(t for t, _s in lines[2 + row]).rstrip(), expected)

    def test_preview_is_clipped_to_menu_width(self):
        app = self._app()
        for W in (24, 30, 40, 58):
            lines = app._menu_lines(W)
            text = "".join(t for t, _s in lines[7])
            self.assertEqual(text, "  Preview: " + app.preview[:W - 11])
        app.preview = "XYZ" * 10
        lines = app._menu_lines(24)
        self.assertEqual("".join(t for t, _s in lines[7]), "  Preview: " + ("XYZ" * 10)[:13])

    def test_short_footer_used_when_long_one_does_not_fit(self):
        app = self._app()
        lines = app._menu_lines(40)
        self.assertEqual("".join(t for t, _s in lines[9]),
                         "  UP/DOWN  LEFT/RIGHT  M/Esc  Q quit    ")  # 36 chars + 4 pad
        lines = app._menu_lines(36)
        self.assertEqual("".join(t for t, _s in lines[9]), "  UP/DOWN  LEFT/RIGHT  M/Esc  Q quit")
        short = "  UP/DOWN  LEFT/RIGHT  M/Esc  Q quit"
        lines = app._menu_lines(24)
        self.assertEqual("".join(t for t, _s in lines[9]).rstrip(), short[:24].rstrip())

    def test_every_line_is_truncated_not_overflowing(self):
        app = self._app()
        lines = app._menu_lines(24)
        self.assertEqual(len(lines[0]), 1)
        self.assertEqual(lines[0][0][0], "OBSCURA RAIN // CUSTOMIZ")  # title cut (bug, see below)
        self.assertEqual(len("".join(t for t, _s in lines[0])), 24)


# ===========================================================================
# 10. build_menu
# ===========================================================================
class TestBuildMenu(unittest.TestCase):

    def test_centered_rectangle_is_fully_painted(self):
        app = make_app(120, 34, seed=1)
        app.menu_open = True
        box = app.build_menu()
        top, left, bh, bw = app.menu_rect
        self.assertEqual((bh, bw), (12, 60))
        self.assertEqual(top, (34 - 12) // 2)
        self.assertEqual(left, (120 - 60) // 2)
        expected_keys = {(r, c) for r in range(top, top + bh) for c in range(left, left + bw)}
        self.assertEqual(set(box), expected_keys)
        self.assertEqual(box[(top, left)], ("┌", rain.BOX_BORDER))
        self.assertEqual(box[(top, left + bw - 1)], ("┐", rain.BOX_BORDER))
        self.assertEqual(box[(top + bh - 1, left)], ("└", rain.BOX_BORDER))
        self.assertEqual(box[(top + bh - 1, left + bw - 1)], ("┘", rain.BOX_BORDER))
        # the page tabs are on the top border, the open page is highlighted
        tabs = {}
        column = left + 2
        for name, style in ((" Look ", rain.BOX_SELECTED), (" Effects ", rain.BOX_LABEL),
                            (" Words ", rain.BOX_LABEL), (" Timer ", rain.BOX_LABEL)):
            for glyph in name:
                tabs[column] = (glyph, style)
                column += 1
            column += 1
        for c in range(left + 1, left + bw - 1):
            self.assertEqual(box[(top, c)], tabs.get(c, ("─", rain.BOX_BORDER)))
            self.assertEqual(box[(top + bh - 1, c)], ("─", rain.BOX_BORDER))
        for r in range(top + 1, top + bh - 1):
            self.assertEqual(box[(r, left)], ("│", rain.BOX_BORDER))
            self.assertEqual(box[(r, left + bw - 1)], ("│", rain.BOX_BORDER))

    def test_menu_contains_title_options_preview_footer(self):
        app = make_app(120, 34, seed=1)
        app.menu_open = True
        rows = menu_rows_as_text(app)
        top, left, bh, bw = app.menu_rect
        lines = [rows[top + 1 + i] for i in range(10)]
        self.assertIn("OBSCURA RAIN // CUSTOMIZE", lines[0])
        for i, (key, label) in enumerate(rain.OPTIONS):
            self.assertIn(label, lines[2 + i], f"option {key}")
        self.assertIn("Ghost", lines[2])
        self.assertIn("Obfuscation Wall", lines[3])
        self.assertIn("Normal", lines[4])
        self.assertIn("Heavy", lines[5])
        self.assertIn("Preview: " + app.preview[:58 - 11], lines[7])
        self.assertIn("UP/DOWN move", lines[9])
        self.assertIn("Q quit", lines[9])

    def test_selected_row_is_highlighted_and_follows_menu_row(self):
        app = make_app(120, 34, seed=1)
        app.menu_open = True
        app.build_menu()
        top, left, bh, bw = app.menu_rect
        for row in range(4):
            app.menu_row = row
            box = app.build_menu()
            sel_cells = [(r, c) for (r, c), (g, st) in box.items()
                         if st == rain.BOX_SELECTED and top < r < top + bh - 1
                         and left < c < left + bw - 1]
            self.assertTrue(sel_cells)
            self.assertEqual({r for r, _c in sel_cells}, {top + 1 + 2 + row})

    def test_menu_rect_for_other_terminal_sizes(self):
        for cols, rows, exp_w in ((80, 24, 60), (60, 20, 58), (50, 15, 48), (200, 50, 60)):
            app = make_app(cols, rows, seed=1)
            app.menu_open = True
            app.build_menu()
            top, left, bh, bw = app.menu_rect
            self.assertEqual(bh, 12)
            self.assertEqual(bw, exp_w)
            self.assertEqual(left, max(0, (cols - bw) // 2))
            self.assertEqual(top, max(0, (rows - bh) // 2))

    def test_build_menu_is_deterministic(self):
        app = make_app(90, 30, seed=1)
        app.menu_open = True
        self.assertEqual(app.build_menu(), app.build_menu())

    def test_menu_cells_updated_by_draw(self):
        app = make_app(80, 24, seed=1)
        app.menu_open = True
        self.assertEqual(app.menu_cells, {})
        app.draw()
        self.assertEqual(app.menu_cells, app.build_menu())


# ===========================================================================
# 11. Rendering correctness (draw) with a virtual terminal
# ===========================================================================
class TestDraw(unittest.TestCase):

    def _pair(self, cols=40, rows=12, seed=1234):
        app = make_app(cols, rows, seed=seed)
        return app, VirtualTerminal(cols, rows)

    def test_first_frame_paints_every_cell_once(self):
        app, vt = self._pair()
        out = app.draw()
        vt.feed(out)
        self.assertEqual(vt.writes, app.cols * app.rows)
        self.assertEqual(vt.cells, expected_screen(app))

    def test_second_draw_without_changes_is_empty(self):
        app, vt = self._pair()
        first = app.draw()
        self.assertTrue(first)
        vt.feed(first)
        self.assertEqual(app.draw(), "")

    def test_draw_returns_str(self):
        app, _vt = self._pair()
        self.assertIsInstance(app.draw(), str)

    def test_incremental_frames_match_model(self):
        app, vt = self._pair(40, 12, seed=77)
        for frame in range(40):
            app.update(0.033)
            out = app.draw()
            vt.feed(out)
            self.assertEqual(vt.cells, expected_screen(app), f"frame {frame}")

    def test_menu_overlay_and_close_restores_rain(self):
        app, vt = self._pair(50, 16, seed=5)
        for _ in range(5):
            app.update(0.033)
            vt.feed(app.draw())
        self.assertTrue(app.handle_key("m"))
        app.update(0.033)
        out = app.draw()
        vt.feed(out)
        self.assertEqual(vt.cells, expected_screen(app))
        # menu is what is shown inside the rectangle
        top, left, bh, bw = app.menu_rect
        for r in range(top, top + bh):
            for c in range(left, left + bw):
                self.assertEqual(vt.cells[(r, c)][1], app.ui_sgr[
                    app.menu_cells[(r, c)][1]])
        # cycling inside the open menu keeps rendering consistent
        app.handle_key("DOWN")
        app.handle_key("RIGHT")
        app.update(0.033)
        vt.feed(app.draw())
        self.assertEqual(vt.cells, expected_screen(app))
        # close: whole old rectangle must be repainted with rain
        self.assertTrue(app.handle_key("m"))
        app.update(0.033)
        out = app.draw()
        vt.feed(out)
        self.assertEqual(vt.cells, expected_screen(app))
        for r in range(top, top + bh):
            for c in range(left, left + bw):
                self.assertNotIn(vt.cells[(r, c)][1], app.ui_sgr.values())

    def test_rainbow_theme_draws_per_column_colours(self):
        app, vt = self._pair(30, 10, seed=3)
        app.theme_idx = [t["id"] for t in rain.THEMES].index("rainbow")
        app.rebuild_palette()
        app.invalidate()
        app.update(0.033)
        vt.feed(app.draw())
        self.assertEqual(vt.cells, expected_screen(app))
        styles = {vt.cells[(r, c)][1] for r in range(app.rows) for c in range(app.cols)}
        self.assertGreater(len(styles), 5)

    def test_head_cell_uses_head_style(self):
        app, vt = self._pair(20, 6, seed=2)
        app.base = [0.1] * 120
        app.energy = [0.1] * 120
        app.head = bytearray(120)
        app.head[2 * 20 + 5] = 1
        app.invalidate()
        vt.feed(app.draw())
        self.assertEqual(vt.cells[(2, 5)], (rain.CHARSETS[app.charset_idx][2][app.ch[2 * 20 + 5]],
                                            app.sgr[5][rain.HEAD]))
        self.assertIn("1;38;2;", vt.cells[(2, 5)][1])

    def test_only_changed_cell_is_redrawn(self):
        app, vt = self._pair(20, 6, seed=2)
        vt.feed(app.draw())
        alpha = rain.CHARSETS[app.charset_idx][2]
        # the obfuscation alphabet contains duplicate glyphs (spaces), so pick an
        # index whose glyph actually differs from the current one
        old_glyph = alpha[app.ch[7]]
        new_idx = next(i for i, g in enumerate(alpha) if g != old_glyph)
        app.ch[7] = new_idx
        out = app.draw()
        vt2 = VirtualTerminal(app.cols, app.rows)
        vt2.feed(out)
        self.assertEqual(vt2.writes, 1)
        # index 7 on a 20-column grid is row 0, column 7
        self.assertEqual(vt2.cells, {(0, 7): (alpha[new_idx],
                                             app.sgr[7][int(app.energy[7] * rain.LEVELS)])})

    def test_energy_levels_map_to_palette_buckets(self):
        app, vt = self._pair(10, 3, seed=1)
        app.base = [0.0] * 30
        app.energy = [0.0] * 30
        app.head = bytearray(30)
        app.energy[0] = 0.0
        app.energy[1] = 0.49999
        app.energy[2] = 0.5
        app.energy[3] = 0.999
        app.invalidate()
        vt.feed(app.draw())
        self.assertEqual(vt.cells[(0, 0)][1], app.sgr[0][0])
        self.assertEqual(vt.cells[(0, 1)][1], app.sgr[1][7])
        self.assertEqual(vt.cells[(0, 2)][1], app.sgr[2][8])
        self.assertEqual(vt.cells[(0, 3)][1], app.sgr[3][15])  # clamped, never HEAD accidentally

    def test_energy_levels_are_clamped_in_draw(self):
        app, vt = self._pair(10, 3, seed=1)
        app.base = [0.0] * 30
        app.energy = [0.0] * 30
        app.head = bytearray(30)
        app.energy[0] = 1.0     # int(1.0*16) == 16 -> clamp to LEVELS-1
        app.energy[1] = 1.7
        app.energy[2] = -0.3    # negative -> clamp to 0
        app.energy[3] = 0.0
        app.invalidate()
        vt.feed(app.draw())
        self.assertEqual(vt.cells[(0, 0)][1], app.sgr[0][rain.LEVELS - 1])
        self.assertEqual(vt.cells[(0, 1)][1], app.sgr[1][rain.LEVELS - 1])
        self.assertEqual(vt.cells[(0, 2)][1], app.sgr[2][0])
        self.assertEqual(vt.cells[(0, 3)][1], app.sgr[3][0])

    def test_resize_repaints_full_new_screen(self):
        app, vt = self._pair(30, 8, seed=1)
        vt.feed(app.draw())
        app.resize(50, 20)
        vt = VirtualTerminal(50, 20)
        out = app.draw()
        vt.feed(out)
        self.assertEqual(vt.writes, 50 * 20)
        self.assertEqual(vt.cells, expected_screen(app))

    def test_tiny_terminals_never_write_out_of_bounds(self):
        for cols, rows in ((1, 1), (5, 3), (20, 5), (24, 8), (30, 12), (40, 15), (26, 12)):
            app = make_app(cols, rows, seed=4)
            app.menu_open = True
            app.update(0.033)
            vt = VirtualTerminal(cols, rows)
            with self.subTest(cols=cols, rows=rows):
                vt.feed(app.draw())
                self.assertEqual(vt.cells, expected_screen(app))
                app.handle_key("m")  # close menu, still fine
                app.update(0.033)
                vt.feed(app.draw())
                self.assertEqual(vt.cells, expected_screen(app))

    def test_fuzz_random_operations_keep_screen_consistent(self):
        safe_keys = ["m", "UP", "DOWN", "LEFT", "RIGHT", "\r", "\n", " ", "1", "2", "3", "4", "x"]
        for seed in range(4):
            rnd = random.Random(seed + 500)
            app = make_app(40, 14, seed=seed)
            vt = VirtualTerminal(app.cols, app.rows)
            for step in range(120):
                action = rnd.random()
                if action < 0.45:
                    app.update(rnd.choice([0.0, 0.01, 0.033, 0.07, 0.12]))
                elif action < 0.80:
                    res = app.handle_key(rnd.choice(safe_keys))
                    self.assertTrue(res)
                elif action < 0.90:
                    new_cols = rnd.randint(1, 60)
                    new_rows = rnd.randint(1, 24)
                    app.resize(new_cols, new_rows)
                    vt = VirtualTerminal(new_cols, new_rows)
                else:
                    app.cycle_option(rnd.randrange(4), rnd.choice([-2, -1, 1, 2]))
                out = app.draw()
                if out:
                    vt.feed(out)
                self.assertEqual(vt.cells, expected_screen(app), f"seed={seed} step={step}")


class SgrStateTerminal(VirtualTerminal):
    """VirtualTerminal that tracks accumulated SGR state like a real terminal.

    Attributes stay active until reset, so each cell stores (glyph, bold, bg)
    as really shown, not just the last SGR string that was sent.
    """

    def __init__(self, cols, rows):
        super().__init__(cols, rows)
        self.bold = False
        self.bg = None

    def _apply_sgr(self, params):
        codes = [int(p or 0) for p in params.split(";")]
        while codes:
            code = codes.pop(0)
            if code == 0:
                self.bold, self.bg = False, None
            elif code == 1:
                self.bold = True
            elif code == 22:
                self.bold = False
            elif code == 49:
                self.bg = None
            elif code in (38, 48):
                if codes[0] != 2:
                    raise AssertionError(f"unexpected colour mode in {params!r}")
                if code == 48:
                    self.bg = tuple(codes[1:4])
                del codes[:4]
            else:
                raise AssertionError(f"unexpected SGR code {code} in {params!r}")

    def feed(self, data):
        pos = 0
        for m in self.SGR_RE.finditer(data):
            self._feed_text(data[pos:m.start()])
            self._apply_sgr(m.group(1))
            pos = m.end()
        self._feed_text(data[pos:])

    def _feed_text(self, data):
        self.pen = (self.bold, self.bg)
        super().feed(data)


class TestSgrStateLeaks(unittest.TestCase):
    """Colour attributes must not leak from one kind of cell into another."""

    def test_menu_background_does_not_leak_into_rain(self):
        """BUG: rain colours never reset the background, so after the menu is
        painted the rain is drawn on the menu (or selected row) background."""
        app = make_app(60, 20)
        vt = SgrStateTerminal(60, 20)
        vt.feed(app.draw())
        for key in ("m", "DOWN"):
            app.handle_key(key)
            vt.feed(app.draw())
        app.update(0.1)
        vt.feed(app.draw())
        top, left, bh, bw = app.menu_rect
        leaked = [rc for rc, (_g, (_bold, bg)) in vt.cells.items()
                  if bg is not None and not (top <= rc[0] < top + bh
                                             and left <= rc[1] < left + bw)]
        self.assertEqual(len(leaked), 0, "rain cells with a menu background")

    def test_head_bold_does_not_leak_into_trail(self):
        """BUG: the head colour turns bold on and nothing turns it off, so all
        rain drawn after the first head is bold too."""
        app = make_app(20, 10)
        app.head = bytearray(200)
        app.head[0] = 1
        vt = SgrStateTerminal(20, 10)
        vt.feed(app.draw())
        self.assertTrue(vt.cells[(0, 0)][1][0], "the head itself is bold")
        bold = [rc for rc, (_g, (b, _bg)) in vt.cells.items() if b and rc != (0, 0)]
        self.assertEqual(len(bold), 0, "non-head cells drawn bold")


# ===========================================================================
# 12. Layout bugs (narrow / short terminals)  -- expected failures
# ===========================================================================
class TestLayoutBugs(unittest.TestCase):

    def test_40col_terminal_shows_selected_value_in_full(self):
        """BUG: on a 40-column terminal the selected value is truncated mid-word.

        W = max(24, min(58, cols - 4)) = 36, but the option line needs 39
        characters (" > Letter wall     < Obfuscation Wall >"), so the menu
        shows '... < Obfuscation Wal' without the closing '>'.
        """
        app = make_app(40, 20, seed=1)
        app.menu_open = True
        app.menu_row = 1
        rows = menu_rows_as_text(app)
        top = app.menu_rect[0]
        selected = rows[top + 1 + 2 + 1]
        self.assertIn("Obfuscation Wall >", selected)

    def test_narrow_terminal_menu_keeps_border_corners(self):
        """BUG: for cols <= 25 the minimum menu width (24 + borders = 26) is wider
        than the terminal, so the right border and right corners are missing."""
        app = make_app(24, 20, seed=1)
        app.menu_open = True
        box = app.build_menu()
        glyphs = {g for g, _st in box.values()}
        self.assertIn("┐", glyphs)
        self.assertIn("┘", glyphs)

    def test_short_terminal_menu_keeps_bottom_border(self):
        """BUG: on terminals shorter than 12 rows the menu is clipped and the
        bottom border (and footer/help line) disappear without any adaptation."""
        app = make_app(80, 8, seed=1)
        app.menu_open = True
        box = app.build_menu()
        glyphs = {g for g, _st in box.values()}
        self.assertIn("└", glyphs)
        self.assertIn("Q quit", "".join(g for g, _st in box.values()))

    def test_minimum_menu_width_fits_24_col_terminal(self):
        """BUG: the hard-coded minimum width 24 does not fit a 24-column terminal
        (box_w = 26 > cols).  Width should be capped at cols."""
        app = make_app(24, 20, seed=1)
        app.menu_open = True
        app.build_menu()
        _top, _left, _bh, bw = app.menu_rect
        self.assertLessEqual(bw, app.cols)


class TestCompactMenu(unittest.TestCase):
    """Round 1 regressions: menu adapts at cols 24-42 and rows 8-12."""

    def _menus(self, cols_range, rows_range):
        for cols in cols_range:
            for rows in rows_range:
                app = make_app(cols, rows, seed=1)
                app.menu_open = True
                for cs in range(len(rain.CHARSETS)):
                    app.charset_idx = cs
                    app.menu_row = cs % len(rain.OPTIONS)
                    yield app, f"{cols}x{rows} charset={rain.CHARSETS[cs][0]}"

    def test_box_is_complete_and_on_screen(self):
        for app, msg in self._menus(range(24, 43), (8, 10, 12)):
            box = app.build_menu()
            top, left, bh, bw = app.menu_rect
            self.assertLessEqual(top + bh, app.rows, msg)
            self.assertLessEqual(left + bw, app.cols, msg)
            self.assertEqual(len(box), bh * bw, msg)
            corners = [box[(r, c)][0] for r in (top, top + bh - 1)
                       for c in (left, left + bw - 1)]
            self.assertEqual(corners, ["┌", "┐", "└", "┘"], msg)

    def test_all_values_and_title_visible(self):
        for app, msg in self._menus(range(24, 43), (8, 10, 12)):
            text = "\n".join(menu_rows_as_text(app).values())
            self.assertIn("OBSCURA", text, msg)
            for value in app._option_values():
                self.assertIn(value, text, msg)

    def test_every_theme_value_visible_when_selected_or_not(self):
        app = make_app(24, 8, seed=1)
        app.menu_open = True
        for theme in range(len(rain.THEMES)):
            app.theme_idx = theme
            for row in (0, 1):
                app.menu_row = row
                text = "\n".join(menu_rows_as_text(app).values())
                self.assertIn(rain.THEMES[theme]["name"], text)

    def test_selected_row_survives_very_short_terminal(self):
        for row, (_key, label) in enumerate(rain.OPTIONS):
            app = make_app(80, 4, seed=1)
            app.menu_open = True
            app.menu_row = row
            text = "\n".join(menu_rows_as_text(app).values())
            self.assertIn(f"> {label}", text)
            self.assertIn("Q quit", text)

    def test_compact_draw_matches_model(self):
        for cols, rows in ((24, 8), (30, 9), (36, 10), (42, 12)):
            app = make_app(cols, rows, seed=7)
            app.menu_open = True
            vt = VirtualTerminal(cols, rows)
            for key in ("DOWN", "RIGHT", "UP", "RIGHT"):
                app.handle_key(key)
                app.update(0.05)
                vt.feed(app.draw())
                self.assertEqual(vt.cells, expected_screen(app), f"{cols}x{rows} {key}")

    def test_footer_quit_hint_not_clipped(self):
        """BUG (B1, still open): the short footers are only used when `compact`
        is set, which depends on the option values, not on the footer width.
        With a short wall name (e.g. Hex Dump at 34 cols) the 37-char footer is
        clipped to '... M/Esc  Q'."""
        for app, msg in self._menus(range(24, 43), (12,)):
            text = "\n".join(menu_rows_as_text(app).values())
            self.assertIn("Q quit", text, msg)


# ===========================================================================
# 13. Input: handle_key / cycle_option
# ===========================================================================
class TestHandleKey(unittest.TestCase):

    def test_quit_keys(self):
        for key in ("q", "Q", "\x03", "\x04"):
            app = make_app(40, 12, seed=1)
            app.menu_open = True
            self.assertIs(app.handle_key(key), False, repr(key))
            self.assertTrue(app.menu_open)
        app = make_app(40, 12, seed=1)
        self.assertIs(app.handle_key("q"), False)

    def test_m_toggles_menu_and_resets_row_and_preview(self):
        app = make_app(40, 12, seed=1)
        app.menu_row = 3
        app.preview = "OLD"
        self.assertIs(app.handle_key("m"), True)
        self.assertTrue(app.menu_open)
        self.assertEqual(app.menu_row, 0)
        self.assertEqual(len(app.preview), 96)
        # navigate then close with M
        app.handle_key("DOWN")
        app.menu_row = 2
        self.assertIs(app.handle_key("M"), True)
        self.assertFalse(app.menu_open)
        self.assertEqual(app.menu_row, 2)  # preserved while closed
        # reopening resets row to 0 and rolls a new preview
        app.handle_key("M")
        self.assertTrue(app.menu_open)
        self.assertEqual(app.menu_row, 0)

    def test_escape_closes_menu_then_quits(self):
        app = make_app(40, 12, seed=1)
        self.assertIs(app.handle_key("ESC"), False)  # closed -> quit
        app.handle_key("m")
        self.assertTrue(app.menu_open)
        self.assertIs(app.handle_key("ESC"), True)
        self.assertFalse(app.menu_open)
        self.assertIs(app.handle_key("ESC"), False)

    def test_keys_ignored_when_menu_closed(self):
        app = make_app(40, 12, seed=1)
        app.handle_key("m")
        app.handle_key("DOWN")
        app.handle_key("RIGHT")  # menu_row 1 -> charset hex
        app.handle_key("m")
        self.assertFalse(app.menu_open)
        snapshot = (app.theme_idx, app.charset_idx, app.speed_idx, app.density_idx,
                    app.menu_row, list(app.prev_st), list(app.prev_ch))
        for key in ("UP", "DOWN", "LEFT", "RIGHT", "\r", "\n", " ", "1", "2", "3", "4", "z", "\t"):
            self.assertIs(app.handle_key(key), True, repr(key))
            self.assertFalse(app.menu_open)
        self.assertEqual((app.theme_idx, app.charset_idx, app.speed_idx, app.density_idx,
                          app.menu_row), snapshot[:5])
        self.assertEqual(app.prev_st, snapshot[5])
        self.assertEqual(app.prev_ch, snapshot[6])

    def test_up_down_navigation_wraps(self):
        app = make_app(40, 12, seed=1)
        app.handle_key("m")
        self.assertEqual(app.menu_row, 0)
        app.handle_key("UP")
        self.assertEqual(app.menu_row, 3)
        app.handle_key("UP")
        self.assertEqual(app.menu_row, 2)
        app.handle_key("DOWN")
        self.assertEqual(app.menu_row, 3)
        app.handle_key("DOWN")
        self.assertEqual(app.menu_row, 0)
        app.handle_key("DOWN")
        self.assertEqual(app.menu_row, 1)

    def test_number_keys_jump_to_row(self):
        app = make_app(40, 12, seed=1)
        app.handle_key("m")
        for key, row in zip("1234", range(4)):
            app.handle_key(key)
            self.assertEqual(app.menu_row, row)
            self.assertTrue(app.menu_open)

    def test_right_left_cycle_theme_and_invalidate(self):
        app = make_app(40, 12, seed=1)
        app.draw()  # populate prev arrays
        self.assertNotEqual(app.prev_st, [-1] * 480)
        app.handle_key("m")
        app.handle_key("RIGHT")
        self.assertEqual(app.theme_idx, 1)
        self.assertEqual(app.prev_st, [-1] * 480)
        self.assertEqual(app.prev_ch, ["\x00"] * 480)
        for _ in range(len(rain.THEMES) - 1):
            app.handle_key("RIGHT")
        self.assertEqual(app.theme_idx, 0)
        app.handle_key("LEFT")  # 0 wraps to the last theme (Cobalt)
        self.assertEqual(app.theme_idx, len(rain.THEMES) - 1)
        cobalt_head = rain.THEMES[-1]["head"]
        self.assertEqual(app.sgr[0][-1],
                         f"\x1b[1;38;2;{cobalt_head[0]};{cobalt_head[1]};{cobalt_head[2]}m")
        app.handle_key("LEFT")  # one more step back -> Rainbow (index 7)
        self.assertEqual(rain.THEMES[app.theme_idx]["id"], "rainbow")
        self.assertEqual(app.sgr[0][-1], "\x1b[1;38;2;255;255;255m")
        self.assertNotEqual(app.sgr[0][0], app.sgr[1][0])

    def test_right_left_cycle_charset_updates_chars_and_preview(self):
        app = make_app(40, 12, seed=1)
        app.draw()
        app.handle_key("m")
        app.handle_key("DOWN")
        app.handle_key("RIGHT")
        self.assertEqual(app.charset_idx, 1)
        alpha_hex = rain.CHARSETS[1][2]
        self.assertTrue(set(app.preview) <= set(alpha_hex))
        self.assertTrue(all(0 <= c < len(alpha_hex) for c in app.ch))
        self.assertEqual(app.prev_st, [-1] * 480)
        app.handle_key("LEFT")
        self.assertEqual(app.charset_idx, 0)
        app.handle_key("LEFT")
        self.assertEqual(app.charset_idx, len(rain.CHARSETS) - 1)
        alpha_sym = rain.CHARSETS[-1][2]
        self.assertTrue(all(0 <= c < len(alpha_sym) for c in app.ch))
        self.assertTrue(set(app.preview) <= set(alpha_sym))

    def test_enter_newline_space_cycle_forward(self):
        app = make_app(40, 12, seed=1)
        app.handle_key("m")
        app.handle_key("\r")
        self.assertEqual(app.theme_idx, 1)
        app.handle_key(" ")
        self.assertEqual(app.theme_idx, 2)
        app.handle_key("\n")
        self.assertEqual(app.theme_idx, 3)
        # on other rows they cycle those options
        app.handle_key("DOWN")  # row 1 charset
        app.handle_key("\r")
        self.assertEqual(app.charset_idx, 1)
        app.handle_key("DOWN")  # row 2 speed
        app.handle_key(" ")
        self.assertEqual(app.speed_idx, 2)
        app.handle_key("DOWN")  # row 3 density
        app.handle_key("\n")
        self.assertEqual(app.density_idx, 3)

    def test_unknown_key_ignored_when_menu_open(self):
        app = make_app(40, 12, seed=1)
        app.handle_key("m")
        app.handle_key("DOWN")
        app.draw()
        state = (app.theme_idx, app.charset_idx, app.speed_idx, app.density_idx,
                 app.menu_row, list(app.prev_st))
        for key in ("z", "\t", "x", "0", "5", "A"):
            self.assertIs(app.handle_key(key), True)
        self.assertEqual((app.theme_idx, app.charset_idx, app.speed_idx, app.density_idx,
                          app.menu_row), state[:5])
        self.assertEqual(app.prev_st, state[5])


class TestCycleOption(unittest.TestCase):

    def test_cycle_wraps_all_directions(self):
        app = make_app(30, 10, seed=1)
        n = len(rain.THEMES)
        app.cycle_option(0, -1)
        self.assertEqual(app.theme_idx, n - 1)
        app.cycle_option(0, 1)
        self.assertEqual(app.theme_idx, 0)
        app.cycle_option(0, 3)
        self.assertEqual(app.theme_idx, 3)
        app.cycle_option(0, -5)
        self.assertEqual(app.theme_idx, (3 - 5) % n)

    def test_cycle_charset(self):
        app = make_app(20, 8, seed=2)
        app.cycle_option(1, 1)
        self.assertEqual(app.charset_idx, 1)
        app.cycle_option(1, -1)
        self.assertEqual(app.charset_idx, 0)
        app.cycle_option(1, -1)
        self.assertEqual(app.charset_idx, len(rain.CHARSETS) - 1)

    def test_cycle_speed(self):
        app = make_app(20, 8, seed=2)
        app.cycle_option(2, 1)
        self.assertEqual(rain.SPEEDS[app.speed_idx][0], "fast")
        app.cycle_option(2, 1)
        self.assertEqual(rain.SPEEDS[app.speed_idx][0], "overdrive")
        app.cycle_option(2, 1)
        self.assertEqual(rain.SPEEDS[app.speed_idx][0], "slow")
        app.cycle_option(2, -1)
        self.assertEqual(rain.SPEEDS[app.speed_idx][0], "overdrive")

    def test_cycle_density_rebuilds_grid_via_apply_density(self):
        app = make_app(20, 8, seed=2)
        app.cycle_option(3, 1)  # heavy(2) -> wall(3)
        self.assertEqual(app.density_idx, 3)
        lo, hi = rain.DENSITIES[3]["base"]
        self.assertTrue(all(lo <= b <= hi for b in app.base))
        self.assertTrue(all(e >= b for e, b in zip(app.energy, app.base)))
        self.assertTrue(all(len(col) == 2 for col in app.drops))
        app.cycle_option(3, 1)  # wall -> light(0)
        self.assertEqual(app.density_idx, 0)
        lo, hi = rain.DENSITIES[0]["base"]
        self.assertTrue(all(lo <= b <= hi for b in app.base))
        app.cycle_option(3, -1)  # light -> wall
        self.assertEqual(app.density_idx, 3)

    def test_cycle_delta_zero_is_noop(self):
        app = make_app(20, 8, seed=2)
        app.cycle_option(0, 0)
        app.cycle_option(1, 0)
        app.cycle_option(2, 0)
        app.cycle_option(3, 0)
        self.assertEqual((app.theme_idx, app.charset_idx, app.speed_idx, app.density_idx),
                         (0, 0, 1, 2))

    def test_invalid_row_raises(self):
        app = make_app(20, 8, seed=2)
        with self.assertRaises(IndexError):
            app.cycle_option(4, 1)
        with self.assertRaises(IndexError):
            app.cycle_option(99, 1)

    def test_theme_cycle_does_not_touch_charset_data(self):
        app = make_app(20, 8, seed=2)
        ch = list(app.ch)
        energy = list(app.energy)
        app.cycle_option(0, 1)
        self.assertEqual(app.ch, ch)
        self.assertEqual(app.energy, energy)


# ===========================================================================
# 14. read_keys (Windows and simulated POSIX paths)
# ===========================================================================
class FakeMsvcrt:
    def __init__(self, chars):
        self.q = list(chars)

    def kbhit(self):
        return bool(self.q)

    def getwch(self):
        return self.q.pop(0) if self.q else ""


class RealisticMsvcrt:
    """msvcrt as it behaves in a real console: one getwch() per half of a
    special key, but kbhit() does not report a second half that is pending."""

    def __init__(self):
        self.keys = []      # unread key presses: "m", or prefix + code
        self.second = ""    # second half of a special key already started

    def press(self, key):
        self.keys.append(key)

    def kbhit(self):
        return bool(self.keys)

    def getwch(self):
        if self.second:
            ch, self.second = self.second, ""
            return ch
        if not self.keys:
            raise AssertionError("getwch() would block")
        key = self.keys.pop(0)
        self.second = key[1:]
        return key[0]

    def ungetwch(self, ch):
        # the pushback buffer holds one character, shared with the second half
        if self.second:
            raise OSError("pushback buffer is full")
        self.second = ch


@unittest.skipUnless(rain.IS_WIN, "Windows-only msvcrt key reader test")
class TestReadKeysWindows(unittest.TestCase):

    def _read(self, chars):
        fake = FakeMsvcrt(chars)
        with mock.patch.object(rain, "msvcrt", fake, create=True):
            return rain.read_keys()

    def test_no_keys(self):
        self.assertEqual(self._read([]), [])

    def test_plain_characters(self):
        self.assertEqual(self._read(list("mQ1 \r\n")), ["m", "Q", "1", " ", "\r", "\n"])

    def test_arrow_keys(self):
        self.assertEqual(self._read(["\xe0", "H"]), ["UP"])
        self.assertEqual(self._read(["\xe0", "P"]), ["DOWN"])
        self.assertEqual(self._read(["\xe0", "K"]), ["LEFT"])
        self.assertEqual(self._read(["\xe0", "M"]), ["RIGHT"])

    def test_arrow_keys_with_nul_prefix(self):
        self.assertEqual(self._read(["\x00", "H"]), ["UP"])

    def test_unknown_special_keys_are_dropped(self):
        self.assertEqual(self._read(["\xe0", "O", "\x00", ";", "a"]), ["a"])
        self.assertEqual(self._read(["\xe0", "S"]), [])

    def test_escape_key(self):
        self.assertEqual(self._read(["\x1b"]), ["ESC"])
        self.assertEqual(self._read(["\x1b", "q"]), ["ESC", "q"])

    def test_dangling_prefix_is_ignored(self):
        self.assertEqual(self._read(["\xe0"]), [])
        self.assertEqual(self._read(["a", "\x00"]), ["a"])

    def test_mixed_queue(self):
        self.assertEqual(self._read(["m", "\xe0", "P", "1", "\x1b", "\xe0", "M", "q"]),
                         ["m", "DOWN", "1", "ESC", "RIGHT", "q"])

    def test_arrow_keys_when_kbhit_hides_second_half(self):
        """BUG: read_keys drops the prefix when kbhit() is false after it, so
        the code letter is read later as a plain key: RIGHT arrives as 'M' and
        toggles the menu instead of changing the value."""
        fake = RealisticMsvcrt()
        app = make_app()
        got = []
        with mock.patch.object(rain, "msvcrt", fake, create=True):
            for key in ("m", "\xe0M", "\xe0M", "\xe0K", "\xe0P", "\xe0H"):
                fake.press(key)
                keys = rain.read_keys()
                got.append(keys)
                for k in keys:
                    app.handle_key(k)
        self.assertEqual(got, [["m"], ["RIGHT"], ["RIGHT"], ["LEFT"], ["DOWN"], ["UP"]])
        self.assertTrue(app.menu_open)
        self.assertEqual(app.theme_idx, 1)

    def _read_realistic(self, *batches):
        """Press each batch of keys at once; return read_keys() per batch."""
        fake = RealisticMsvcrt()
        got = []
        with mock.patch.object(rain, "msvcrt", fake, create=True):
            for batch in batches:
                for key in batch:
                    fake.press(key)
                # whether a-grave itself is reported is tested in TestTypingAGrave
                got.append([key for key in rain.read_keys() if key != "\xe0"])
                self.assertEqual(fake.second, "", "character left in the buffer")
        return got

    def test_second_half_probe(self):
        fake = RealisticMsvcrt()
        with mock.patch.object(rain, "msvcrt", fake, create=True):
            fake.press("\xe0M")
            self.assertEqual(fake.getwch(), "\xe0")
            self.assertTrue(rain._win_second_half_pending())
            self.assertEqual(fake.getwch(), "M", "the probe must not eat the code")
            self.assertFalse(rain._win_second_half_pending())
            self.assertEqual(fake.second, "", "the probe must be taken back")

    def test_a_grave_does_not_block(self):
        # a typed a-grave is "\xe0" with no second half; the fake raises if
        # read_keys makes a getwch() call that would block a real console
        self.assertEqual(self._read_realistic(["\xe0"], []), [[], []])

    def test_arrow_right_after_a_grave(self):
        self.assertEqual(self._read_realistic(["\xe0"], ["\xe0M"]), [[], ["RIGHT"]])
        self.assertEqual(self._read_realistic(["\xe0", "\xe0M"]), [["RIGHT"]])
        self.assertEqual(
            self._read_realistic(["\xe0", "\xe0", "\xe0K", "\xe0", "m", "\x00P"]),
            [["LEFT", "m", "DOWN"]])

    def test_key_maps(self):
        self.assertEqual(rain._WIN_KEYS, {"H": "UP", "P": "DOWN", "K": "LEFT", "M": "RIGHT"})
        self.assertEqual(rain._POSIX_KEYS, {"A": "UP", "B": "DOWN", "C": "RIGHT", "D": "LEFT"})


class FakeSelect:
    def __init__(self, chunks):
        self.chunks = chunks

    def select(self, rlist, wlist, xlist, timeout):
        if self.chunks:
            return (rlist, [], [])
        return ([], [], [])


class FakeOsRead:
    def __init__(self, chunks):
        self.chunks = chunks  # shared with FakeSelect on purpose
        self.calls = []

    def read(self, fd, n):
        self.calls.append((fd, n))
        if not self.chunks:
            return b""
        return self.chunks.pop(0)


class FakeStdin:
    def fileno(self):
        return 3


class TestReadKeysPosix(unittest.TestCase):
    """Exercises the non-Windows branch of read_keys() with fakes."""

    def setUp(self):
        # partial sequences are buffered in a module global between calls
        patcher = mock.patch.object(rain, "_POSIX_PENDING", b"")
        patcher.start()
        self.addCleanup(patcher.stop)

    def _read(self, chunks):
        chunks = list(chunks)
        fake_select = FakeSelect(chunks)
        fake_os = FakeOsRead(chunks)
        with mock.patch.object(rain, "IS_WIN", False), \
             mock.patch.object(rain, "select", fake_select, create=True), \
             mock.patch.object(rain, "os", fake_os), \
             mock.patch.object(rain.sys, "stdin", FakeStdin()):
            return rain.read_keys()

    def test_no_data(self):
        self.assertEqual(self._read([]), [])

    def test_plain_and_esc_chars(self):
        self.assertEqual(self._read([b"mQ1 \r\n"]), ["m", "Q", "1", " ", "\r", "\n"])

    def test_csi_arrow_sequences(self):
        self.assertEqual(self._read([b"\x1b[A\x1b[B\x1b[C\x1b[D"]),
                         ["UP", "DOWN", "RIGHT", "LEFT"])

    def test_ss3_arrow_sequences(self):
        self.assertEqual(self._read([b"\x1bOA\x1bOB\x1bOC\x1bOD"]),
                         ["UP", "DOWN", "RIGHT", "LEFT"])

    def test_lone_escape(self):
        self.assertEqual(self._read([b"\x1b"]), ["ESC"])
        self.assertEqual(self._read([b"\x1bq"]), ["ESC", "q"])

    def test_unknown_escape_sequences_consumed_without_garbage(self):
        self.assertEqual(self._read([b"\x1bOPab"]), ["a", "b"])  # F1 then a b
        # ctrl-arrow CSI 1;5A: full parameterised CSI is consumed, no leak
        self.assertEqual(self._read([b"\x1b[1;5A"]), [])

    def test_multiple_reads(self):
        self.assertEqual(self._read([b"a", b"b", b"\x1b[C"]), ["a", "b", "RIGHT"])

    def test_empty_read_stops_loop(self):
        self.assertEqual(self._read([b"a", b""]), ["a"])

    def test_utf8_decoding_ignores_invalid_bytes(self):
        self.assertEqual(self._read(["é".encode("utf-8") + b"\xffm"]), ["é", "m"])

    def test_select_error_is_swallowed(self):
        class BoomSelect:
            def select(self, *a):
                raise OSError("bad fd")
        with mock.patch.object(rain, "IS_WIN", False), \
             mock.patch.object(rain, "select", BoomSelect(), create=True), \
             mock.patch.object(rain, "os", FakeOsRead([])), \
             mock.patch.object(rain.sys, "stdin", FakeStdin()):
            self.assertEqual(rain.read_keys(), [])

    def test_escape_sequence_split_across_reads(self):
        """BUG (POSIX): an escape sequence split across two os.read() chunks is
        not reassembled.  b'\\x1b[' + b'A' yields ESC, '[', 'A' instead of UP;
        with the menu closed the stray ESC quits the program."""
        self.assertEqual(self._read([b"\x1b[", b"A"]), ["UP"])

    def test_partial_sequence_buffered_across_calls(self):
        for first, second in ((b"\x1b[", b"A"), (b"\x1bO", b"A")):
            self.assertEqual(self._read([first]), [])
            self.assertEqual(self._read([second]), ["UP"])
            self.assertEqual(self._read([]), [])  # buffer is drained

    def test_partial_csi_params_buffered_across_calls(self):
        self.assertEqual(self._read([b"a\x1b[1;"]), ["a"])
        self.assertEqual(self._read([b"2Ab"]), ["b"])

    def test_sequence_split_after_esc_within_one_call(self):
        self.assertEqual(self._read([b"\x1b", b"[A"]), ["UP"])

    def test_lone_escape_is_not_held_back(self):
        self.assertEqual(self._read([b"\x1b"]), ["ESC"])
        self.assertEqual(self._read([b"q"]), ["q"])

    def test_parameterised_csi_does_not_leak(self):
        self.assertEqual(self._read([b"\x1b[1;2A\x1b[3~\x1b[15~m"]), ["m"])


# ===========================================================================
# 15. Terminal context manager
# ===========================================================================
class FakeUInt32:
    def __init__(self, value=0):
        self.value = value


class FakeKernel32:
    def __init__(self, get_ok=True, mode=0x0010):
        self.calls = []
        self.get_ok = get_ok
        self.mode = mode

    def GetStdHandle(self, which):
        self.calls.append(("GetStdHandle", which))
        return 77

    def GetConsoleMode(self, handle, ref):
        self.calls.append(("GetConsoleMode", handle))
        if not self.get_ok:
            return 0
        ref.value = self.mode
        return 1

    def SetConsoleMode(self, handle, mode):
        self.calls.append(("SetConsoleMode", handle, mode))
        return 1


def make_fake_ctypes(k32):
    mod = types.ModuleType("ctypes")
    mod.windll = types.SimpleNamespace(kernel32=k32)
    mod.c_uint32 = FakeUInt32
    mod.byref = lambda obj: obj
    return mod


class BrokenOut:
    def write(self, s):
        raise OSError("no console")

    def flush(self):
        raise OSError("no console")


@unittest.skipUnless(rain.IS_WIN, "Windows console branch")
class TestTerminalWindows(unittest.TestCase):

    def _enter(self, k32):
        out = io.StringIO()
        fake_ctypes = make_fake_ctypes(k32)
        t = rain.Terminal()
        with mock.patch.dict(sys.modules, {"ctypes": fake_ctypes}), \
             mock.patch.object(rain.sys, "stdout", out):
            self.assertIs(t.__enter__(), t)
        return t, out, fake_ctypes

    def test_enter_enables_vt_processing_and_writes_sequences(self):
        k32 = FakeKernel32()
        t, out, _ = self._enter(k32)
        self.assertEqual(out.getvalue(), "\x1b[?1049h\x1b[?25l\x1b[2J\x1b[H")
        self.assertIn(("GetStdHandle", -11), k32.calls)
        self.assertIn(("GetConsoleMode", 77), k32.calls)
        self.assertIn(("SetConsoleMode", 77, 0x0010 | 0x0004), k32.calls)
        self.assertEqual(t._win, (77, 0x0010))

    def test_exit_restores_mode_and_screen(self):
        k32 = FakeKernel32()
        t, out, fake_ctypes = self._enter(k32)
        out.truncate(0)
        out.seek(0)
        with mock.patch.dict(sys.modules, {"ctypes": fake_ctypes}), \
             mock.patch.object(rain.sys, "stdout", out):
            self.assertIs(t.__exit__(None, None, None), False)
        self.assertEqual(out.getvalue(), "\x1b[0m\x1b[?25h\x1b[?1049l")
        self.assertEqual(k32.calls[-1], ("SetConsoleMode", 77, 0x0010))

    def test_enter_without_console_does_not_call_set_mode(self):
        k32 = FakeKernel32(get_ok=False)
        t, out, fake_ctypes = self._enter(k32)
        self.assertIsNone(t._win)
        self.assertEqual(out.getvalue(), "\x1b[?1049h\x1b[?25l\x1b[2J\x1b[H")
        self.assertNotIn(("SetConsoleMode", 77, k32.mode | 0x0004), k32.calls)
        with mock.patch.object(rain.sys, "stdout", out):
            t.__exit__(None, None, None)
        self.assertFalse(any(c[0] == "SetConsoleMode" for c in k32.calls))

    def test_exit_without_enter_restores_only_screen(self):
        t = rain.Terminal()
        out = io.StringIO()
        with mock.patch.object(rain.sys, "stdout", out):
            self.assertIs(t.__exit__(None, None, None), False)
        self.assertEqual(out.getvalue(), "\x1b[0m\x1b[?25h\x1b[?1049l")

    def test_write_errors_are_swallowed(self):
        k32 = FakeKernel32()
        fake_ctypes = make_fake_ctypes(k32)
        t = rain.Terminal()
        with mock.patch.dict(sys.modules, {"ctypes": fake_ctypes}), \
             mock.patch.object(rain.sys, "stdout", BrokenOut()):
            t.__enter__()
            t.__exit__(None, None, None)  # must not raise

    def test_restore_errors_are_swallowed(self):
        t = rain.Terminal()
        k32 = mock.MagicMock()
        k32.SetConsoleMode.side_effect = OSError("cannot restore")
        t._win = (77, 0x0010)
        t.k32 = k32
        out = io.StringIO()
        with mock.patch.object(rain.sys, "stdout", out):
            self.assertIs(t.__exit__(None, None, None), False)
        k32.SetConsoleMode.assert_called_once_with(77, 0x0010)
        self.assertEqual(out.getvalue(), "\x1b[0m\x1b[?25h\x1b[?1049l")

    def test_exception_propagates_and_restores_console(self):
        k32 = FakeKernel32()
        out = io.StringIO()
        fake_ctypes = make_fake_ctypes(k32)
        with mock.patch.dict(sys.modules, {"ctypes": fake_ctypes}), \
             mock.patch.object(rain.sys, "stdout", out):
            with self.assertRaises(RuntimeError):
                with rain.Terminal():
                    raise RuntimeError("boom")
        self.assertEqual(k32.calls[-1], ("SetConsoleMode", 77, 0x0010))
        self.assertTrue(out.getvalue().endswith("\x1b[0m\x1b[?25h\x1b[?1049l"))

    def test_ctypes_exception_is_swallowed(self):
        """If ctypes is unavailable/broken the terminal should still work."""
        out = io.StringIO()
        t = rain.Terminal()
        with mock.patch.dict(sys.modules, {"ctypes": None}), \
             mock.patch.object(rain.sys, "stdout", out):
            self.assertIs(t.__enter__(), t)
            self.assertIsNone(t._win)
        self.assertEqual(out.getvalue(), "\x1b[?1049h\x1b[?25l\x1b[2J\x1b[H")


class FakeTermios:
    TCSADRAIN = 1

    def __init__(self, attrs=("attrs",)):
        self.attrs = attrs
        self.calls = []

    def tcgetattr(self, fd):
        self.calls.append(("tcgetattr", fd))
        return self.attrs

    def tcsetattr(self, fd, when, attrs):
        self.calls.append(("tcsetattr", fd, when, attrs))


class FakeTty:
    def __init__(self):
        self.calls = []

    def setraw(self, fd):
        self.calls.append(("setraw", fd))


class TestTerminalPosix(unittest.TestCase):
    """Exercises the non-Windows branch of Terminal with fakes."""

    def test_posix_enter_and_exit(self):
        termios = FakeTermios()
        tty = FakeTty()
        out = io.StringIO()
        with mock.patch.object(rain, "IS_WIN", False), \
             mock.patch.object(rain, "termios", termios, create=True), \
             mock.patch.object(rain, "tty", tty, create=True), \
             mock.patch.object(rain.sys, "stdin", FakeStdin()), \
             mock.patch.object(rain.sys, "stdout", out):
            t = rain.Terminal()
            self.assertIs(t.__enter__(), t)
            self.assertEqual(out.getvalue(), "\x1b[?1049h\x1b[?25l\x1b[2J\x1b[H")
            self.assertEqual(t._fd, 3)
            self.assertEqual(t._attrs, ("attrs",))
            self.assertEqual(termios.calls, [("tcgetattr", 3)])
            self.assertEqual(tty.calls, [("setraw", 3)])
            out.truncate(0)
            out.seek(0)
            self.assertIs(t.__exit__(None, None, None), False)
            self.assertEqual(out.getvalue(), "\x1b[0m\x1b[?25h\x1b[?1049l")
            self.assertEqual(termios.calls[-1], ("tcsetattr", 3, 1, ("attrs",)))

    def test_posix_restore_error_is_swallowed(self):
        class BadRestoreTermios(FakeTermios):
            def tcsetattr(self, fd, when, attrs):
                self.calls.append(("tcsetattr", fd, when, attrs))
                raise OSError("cannot restore")

        termios = BadRestoreTermios()
        tty = FakeTty()
        out = io.StringIO()
        with mock.patch.object(rain, "IS_WIN", False), \
             mock.patch.object(rain, "termios", termios, create=True), \
             mock.patch.object(rain, "tty", tty, create=True), \
             mock.patch.object(rain.sys, "stdin", FakeStdin()), \
             mock.patch.object(rain.sys, "stdout", out):
            with rain.Terminal():
                pass  # __exit__ must swallow the failing tcsetattr
        self.assertEqual(termios.calls[-1], ("tcsetattr", 3, 1, ("attrs",)))
        self.assertTrue(out.getvalue().endswith("\x1b[0m\x1b[?25h\x1b[?1049l"))

    def test_posix_enter_without_tty_should_not_crash(self):
        """BUG (POSIX): unlike the Windows branch, the POSIX __enter__ does not
        guard termios calls; running with stdin redirected (not a tty) raises an
        uncaught exception instead of degrading gracefully."""
        class NotATtyTermios(FakeTermios):
            def tcgetattr(self, fd):
                raise OSError("Inappropriate ioctl for device")
        out = io.StringIO()
        with mock.patch.object(rain, "IS_WIN", False), \
             mock.patch.object(rain, "termios", NotATtyTermios(), create=True), \
             mock.patch.object(rain, "tty", FakeTty(), create=True), \
             mock.patch.object(rain.sys, "stdin", FakeStdin()), \
             mock.patch.object(rain.sys, "stdout", out):
            t = rain.Terminal()
            t.__enter__()  # should not raise
            self.assertIsNone(t._attrs)

    def test_posix_non_tty_session_leaves_terminal_modes_alone(self):
        class NotATtyTermios(FakeTermios):
            def tcgetattr(self, fd):
                raise OSError("Inappropriate ioctl for device")
        termios, tty, out = NotATtyTermios(), FakeTty(), io.StringIO()
        with mock.patch.object(rain, "IS_WIN", False), \
             mock.patch.object(rain, "termios", termios, create=True), \
             mock.patch.object(rain, "tty", tty, create=True), \
             mock.patch.object(rain.sys, "stdin", FakeStdin()), \
             mock.patch.object(rain.sys, "stdout", out):
            with rain.Terminal() as t:
                self.assertIsNone(t._fd)
        self.assertEqual(tty.calls, [])
        self.assertEqual(termios.calls, [])
        self.assertEqual(out.getvalue(), "\x1b[?1049h\x1b[?25l\x1b[2J\x1b[H"
                                         "\x1b[0m\x1b[?25h\x1b[?1049l")


# ===========================================================================
# 16. CLI parsing: _pick
# ===========================================================================
class TestPick(unittest.TestCase):

    def test_exact_ids_all_tables(self):
        for i, th in enumerate(rain.THEMES):
            self.assertEqual(rain._pick(rain.THEMES, th["id"], "--theme"), i)
        for i, c in enumerate(rain.CHARSETS):
            self.assertEqual(rain._pick(rain.CHARSETS, c[0], "--wall"), i)
        for i, s in enumerate(rain.SPEEDS):
            self.assertEqual(rain._pick(rain.SPEEDS, s[0], "--speed"), i)
        for i, d in enumerate(rain.DENSITIES):
            self.assertEqual(rain._pick(rain.DENSITIES, d["id"], "--density"), i)

    def test_exact_display_names_all_tables(self):
        for i, th in enumerate(rain.THEMES):
            self.assertEqual(rain._pick(rain.THEMES, th["name"], "--theme"), i)
        for i, c in enumerate(rain.CHARSETS):
            self.assertEqual(rain._pick(rain.CHARSETS, c[1], "--wall"), i)
        for i, s in enumerate(rain.SPEEDS):
            self.assertEqual(rain._pick(rain.SPEEDS, s[1], "--speed"), i)
        for i, d in enumerate(rain.DENSITIES):
            self.assertEqual(rain._pick(rain.DENSITIES, d["name"], "--density"), i)

    def test_case_insensitive_and_whitespace_stripped(self):
        self.assertEqual(rain._pick(rain.THEMES, "  MATRIX green  ", "--theme"), 1)
        self.assertEqual(rain._pick(rain.CHARSETS, "\tHeX dUmP\n", "--wall"), 1)
        self.assertEqual(rain._pick(rain.SPEEDS, " OVERDRIVE ", "--speed"), 3)
        self.assertEqual(rain._pick(rain.DENSITIES, "Wall", "--density"), 3)

    def test_prefix_matching(self):
        cases = {
            ("themes", "mat"): 1, ("themes", "sol"): 6, ("themes", "ult"): 5,
            ("themes", "gre"): None, ("themes", "cy"): 3, ("themes", "cr"): 4,
            ("themes", "vi"): 5, ("themes", "fi"): 6, ("themes", "ra"): 7,
            ("themes", "co"): 8, ("themes", "am"): 2, ("themes", "gh"): 0,
            ("charsets", "hex"): 1, ("charsets", "kat"): 5, ("charsets", "sym"): 7,
            ("charsets", "ob"): 0, ("charsets", "base"): 3, ("charsets", "bin"): 2,
            ("charsets", "ascii c"): 6,
            ("speeds", "s"): 0, ("speeds", "n"): 1, ("speeds", "f"): 2, ("speeds", "o"): 3,
            ("densities", "l"): 0, ("densities", "n"): 1, ("densities", "h"): 2,
            ("densities", "w"): 3,
        }
        tables = {"themes": rain.THEMES, "charsets": rain.CHARSETS,
                  "speeds": rain.SPEEDS, "densities": rain.DENSITIES}
        for (tname, value), expected in cases.items():
            if expected is None:
                with self.assertRaises(SystemExit):
                    rain._pick(tables[tname], value, "--x")
            else:
                self.assertEqual(rain._pick(tables[tname], value, "--x"), expected,
                                 f"{tname}:{value!r}")

    def test_unknown_value_raises_system_exit_with_message(self):
        with self.assertRaises(SystemExit) as cm:
            rain._pick(rain.THEMES, "nope", "--theme")
        self.assertIn("unknown --theme", str(cm.exception))
        self.assertIn("nope", str(cm.exception))
        with self.assertRaises(SystemExit) as cm:
            rain._pick(rain.CHARSETS, "zzz", "--wall")
        self.assertIn("unknown --wall", str(cm.exception))

    def test_empty_value_is_rejected(self):
        """BUG: _pick('') matches every option via str.startswith('') and returns
        index 0 (first theme = Ghost) instead of reporting an unknown value."""
        with self.assertRaises(SystemExit):
            rain._pick(rain.THEMES, "", "--theme")

    def test_whitespace_only_value_is_rejected(self):
        """BUG: same root cause as empty value - '   '.strip() == '' selects the first option."""
        with self.assertRaises(SystemExit):
            rain._pick(rain.CHARSETS, "   ", "--wall")

    def test_ambiguous_prefix_is_rejected(self):
        """BUG: ambiguous prefixes silently resolve to the first table entry.
        '--theme c' -> Cyan Ice (Crimson also matches), '--wall b' -> Binary
        (Base64 also matches), '--wall a' -> Alphanumeric (ASCII also matches)."""
        with self.assertRaises(SystemExit):
            rain._pick(rain.CHARSETS, "b", "--wall")

    def test_ambiguous_prefix_message_lists_matches(self):
        for table, value, flag, names in (
                (rain.THEMES, "c", "--theme", ("cyan", "crimson", "cobalt")),
                (rain.CHARSETS, "b", "--wall", ("binary", "base64")),
                (rain.CHARSETS, "a", "--wall", ("alnum", "ascii"))):
            with self.assertRaises(SystemExit) as cm:
                rain._pick(table, value, flag)
            msg = str(cm.exception)
            self.assertIn(f"ambiguous {flag}", msg)
            for name in names:
                self.assertIn(name, msg)

    def test_empty_value_message_names_the_flag(self):
        for table, flag in ((rain.THEMES, "--theme"), (rain.CHARSETS, "--wall"),
                            (rain.SPEEDS, "--speed"), (rain.DENSITIES, "--density")):
            for value in ("", "  ", "\t"):
                with self.assertRaises(SystemExit) as cm:
                    rain._pick(table, value, flag)
                self.assertIn(f"unknown {flag}", str(cm.exception))


# ===========================================================================
# 17. main() / CLI integration
# ===========================================================================
class TestMainCli(unittest.TestCase):

    @contextlib.contextmanager
    def harness(self, size=(80, 24)):
        created = []
        term_calls = []
        out = io.StringIO()
        real_app = rain.App

        def factory(cols, rows, *args, **kwargs):
            app = real_app(cols, rows, seed=2024)
            app.run = mock.MagicMock(name="App.run")
            created.append(app)
            return app

        class FakeTerminal:
            def __enter__(self):
                term_calls.append("enter")
                return self

            def __exit__(self, *exc):
                term_calls.append("exit")
                return False

        with mock.patch.object(rain, "App", side_effect=factory), \
             mock.patch.object(rain, "Terminal", FakeTerminal), \
             mock.patch.object(rain.shutil, "get_terminal_size",
                               return_value=os.terminal_size(size)), \
             mock.patch.object(rain.sys, "stdout", out):
            yield created, term_calls, out

    def _main(self, args, size=(80, 24)):
        with self.harness(size) as (created, term_calls, out):
            rc = rain.main(list(args))
        return rc, created, term_calls, out.getvalue()

    def test_help_flags(self):
        for flag in ("-h", "--help", "/?"):
            rc, created, term_calls, out = self._main([flag])
            self.assertEqual(rc, 0)
            self.assertIn("OBSCURA RAIN", out)
            self.assertIn("--theme NAME", out)
            self.assertEqual(created, [])
            self.assertEqual(term_calls, [])

    def test_no_args_runs_app_and_enters_terminal(self):
        rc, created, term_calls, _out = self._main([])
        self.assertEqual(rc, 0)
        self.assertEqual(len(created), 1)
        app = created[0]
        self.assertEqual((app.cols, app.rows), (80, 24))
        self.assertEqual(app.run.call_count, 1)
        self.assertEqual(term_calls, ["enter", "exit"])

    def test_default_settings(self):
        _rc, created, _t, _o = self._main([])
        app = created[0]
        self.assertEqual((app.theme_idx, app.charset_idx, app.speed_idx, app.density_idx),
                         (0, 0, 1, 2))

    def test_terminal_size_is_passed_to_app(self):
        _rc, created, _t, _o = self._main([], size=(132, 40))
        self.assertEqual((created[0].cols, created[0].rows), (132, 40))

    def test_theme_option(self):
        for args, expected in (
            (["--theme", "matrix"], 1),
            (["--theme", "Matrix"], 1),
            (["--theme", "MATRIX"], 1),
            (["--theme=matrix"], 1),
            (["--theme", "Matrix Green"], 1),
            (["--theme", "sol"], 6),
            (["--theme", "ghost"], 0),
            (["--theme", "violet"], 5),
            (["--theme", "Rainbow"], 7),
            (["--theme", "cobalt"], 8),
        ):
            with self.subTest(args=args):
                rc, created, _t, _o = self._main(args)
                self.assertEqual(rc, 0)
                app = created[0]
                self.assertEqual(app.theme_idx, expected)
                # palette really rebuilt for the chosen theme
                th = rain.THEMES[expected]
                if th.get("rainbow"):
                    self.assertEqual(app.sgr[0][-1], "\x1b[1;38;2;255;255;255m")
                else:
                    head = th["head"]
                    self.assertEqual(app.sgr[0][rain.HEAD],
                                     f"\x1b[1;38;2;{head[0]};{head[1]};{head[2]}m")
                self.assertEqual(app.ui_sgr[rain.BOX_BORDER],
                                 f"\x1b[38;2;{th['accent'][0]};{th['accent'][1]};{th['accent'][2]};"
                                 f"48;2;{th['bg'][0]};{th['bg'][1]};{th['bg'][2]}m")
                self.assertEqual(app.prev_st, [-1] * (app.cols * app.rows))

    def test_wall_option(self):
        cases = (
            (["--wall", "hex"], 1),
            (["--wall", "Hex Dump"], 1),
            (["--letters", "binary"], 2),
            (["--wall=base64"], 3),
            (["--wall", "Symbols Only"], 7),
            (["--wall", "kat"], 5),
            (["--wall", "ASCII"], 6),
            (["--wall", "Obfuscation Wall"], 0),
            (["--wall", "alphanumeric"], 4),
        )
        for args, expected in cases:
            with self.subTest(args=args):
                rc, created, _t, _o = self._main(args)
                self.assertEqual(rc, 0)
                app = created[0]
                self.assertEqual(app.charset_idx, expected)
                alpha = rain.CHARSETS[expected][2]
                self.assertTrue(all(0 <= c < len(alpha) for c in app.ch))
                self.assertTrue(set(app.preview) <= set(alpha))
                self.assertEqual(app.prev_st, [-1] * (app.cols * app.rows))

    def test_binary_wall_chars(self):
        _rc, created, _t, _o = self._main(["--wall", "binary"])
        alpha = rain.CHARSETS[2][2]
        self.assertEqual({alpha[c] for c in created[0].ch}, {"0", "1"})

    def test_speed_option(self):
        for args, expected in (
            (["--speed", "slow"], 0), (["--speed", "Normal"], 1),
            (["--speed=fast"], 2), (["--speed", "o"], 3),
        ):
            with self.subTest(args=args):
                _rc, created, _t, _o = self._main(args)
                self.assertEqual(created[0].speed_idx, expected)

    def test_density_option(self):
        _rc, created, _t, _o = self._main(["--density", "wall"])
        app = created[0]
        self.assertEqual(app.density_idx, 3)
        lo, hi = rain.DENSITIES[3]["base"]
        self.assertTrue(all(lo <= b <= hi for b in app.base))
        self.assertTrue(all(e >= b for e, b in zip(app.energy, app.base)))
        self.assertTrue(all(len(col) == 2 for col in app.drops))

        _rc, created, _t, _o = self._main(["--density", "light"])
        app = created[0]
        self.assertEqual(app.density_idx, 0)
        lo, hi = rain.DENSITIES[0]["base"]
        self.assertTrue(all(lo <= b <= hi for b in app.base))
        self.assertLessEqual(max(app.base), 0.22)
        self.assertTrue(any(len(col) == 0 for col in app.drops))

    def test_combined_options_in_any_order(self):
        rc, created, term_calls, _o = self._main(
            ["--speed", "fast", "--wall", "binary", "--theme", "fire", "--density", "light"])
        self.assertEqual(rc, 0)
        app = created[0]
        self.assertEqual(app.theme_idx, 6)
        self.assertEqual(app.charset_idx, 2)
        self.assertEqual(app.speed_idx, 2)
        self.assertEqual(app.density_idx, 0)
        self.assertEqual(term_calls, ["enter", "exit"])
        self.assertEqual(app.run.call_count, 1)

    def test_unknown_option(self):
        with self.assertRaises(SystemExit) as cm:
            self._main(["--bogus"])
        self.assertIn("unknown option", str(cm.exception))
        self.assertIn("--bogus", str(cm.exception))
        with self.assertRaises(SystemExit):
            self._main(["positional"])

    def test_missing_value(self):
        for flag in ("--theme", "--wall", "--speed", "--density", "--letters"):
            with self.assertRaises(SystemExit) as cm:
                self._main([flag])
            self.assertIn("needs a value", str(cm.exception))

    def test_unknown_value(self):
        with self.assertRaises(SystemExit) as cm:
            self._main(["--theme", "bogus"])
        self.assertIn("unknown --theme", str(cm.exception))
        with self.assertRaises(SystemExit):
            self._main(["--speed", "warp"])
        with self.assertRaises(SystemExit):
            self._main(["--density", "thick"])

    def test_keyboard_interrupt_is_swallowed(self):
        out = io.StringIO()
        real_app = rain.App
        holder = []

        def factory(cols, rows, *args, **kwargs):
            app = real_app(cols, rows, seed=1)
            app.run = mock.MagicMock(side_effect=KeyboardInterrupt)
            holder.append(app)
            return app

        term_calls = []

        class FakeTerminal:
            def __enter__(self):
                term_calls.append("enter")
                return self

            def __exit__(self, *exc):
                term_calls.append("exit")
                return False

        with mock.patch.object(rain, "App", side_effect=factory), \
             mock.patch.object(rain, "Terminal", FakeTerminal), \
             mock.patch.object(rain.shutil, "get_terminal_size",
                               return_value=os.terminal_size((80, 24))), \
             mock.patch.object(rain.sys, "stdout", out):
            rc = rain.main([])
        self.assertEqual(rc, 0)
        self.assertEqual(term_calls, ["enter", "exit"])
        self.assertEqual(len(holder), 1)

    def test_exceptions_from_run_propagate_but_terminal_is_exited(self):
        out = io.StringIO()
        real_app = rain.App

        def factory(cols, rows, *args, **kwargs):
            app = real_app(cols, rows, seed=1)
            app.run = mock.MagicMock(side_effect=RuntimeError("boom"))
            return app

        term_calls = []

        class FakeTerminal:
            def __enter__(self):
                term_calls.append("enter")
                return self

            def __exit__(self, *exc):
                term_calls.append("exit")
                return False

        with mock.patch.object(rain, "App", side_effect=factory), \
             mock.patch.object(rain, "Terminal", FakeTerminal), \
             mock.patch.object(rain.shutil, "get_terminal_size",
                               return_value=os.terminal_size((80, 24))), \
             mock.patch.object(rain.sys, "stdout", out):
            with self.assertRaises(RuntimeError):
                rain.main([])
        self.assertEqual(term_calls, ["enter", "exit"])

    def test_terminal_size_failure_falls_back_to_120x34(self):
        created = []
        out = io.StringIO()
        real_app = rain.App

        def factory(cols, rows, *args, **kwargs):
            app = real_app(cols, rows, seed=1)
            app.run = mock.MagicMock()
            created.append(app)
            return app

        class FakeTerminal:
            def __enter__(self):
                return self

            def __exit__(self, *exc):
                return False

        with mock.patch.object(rain, "App", side_effect=factory), \
             mock.patch.object(rain, "Terminal", FakeTerminal), \
             mock.patch.object(rain.shutil, "get_terminal_size",
                               side_effect=OSError("no tty")), \
             mock.patch.object(rain.sys, "stdout", out):
            rc = rain.main([])
        self.assertEqual(rc, 0)
        self.assertEqual((created[0].cols, created[0].rows), (120, 34))
        self.assertEqual(created[0].run.call_count, 1)

    def test_empty_equals_value_is_rejected(self):
        """BUG: '--theme=' passes an empty value which silently selects Ghost (index 0)."""
        with self.assertRaises(SystemExit):
            self._main(["--theme="])

    def test_whitespace_value_is_rejected(self):
        """BUG: '--theme \"   \"' silently selects the first theme instead of erroring."""
        with self.assertRaises(SystemExit):
            self._main(["--theme", "   "])


# ===========================================================================
# 18. App.run() main loop (with a fake clock / terminal size / key reader)
# ===========================================================================
class TestRunLoop(unittest.TestCase):

    def _run(self, keys_per_frame, sizes=None, app=None, jumps=None, settle=False):
        """Drive App.run() for len(keys_per_frame) frames.

        keys_per_frame : list of key lists, one list per loop iteration
        sizes          : list of (cols, rows) returned by get_terminal_size per frame
        jumps          : list of seconds to advance the fake clock during read_keys
        settle         : if True, pre-draw once and disable update (empty frames)
        Returns (app, clock, out, dts, sizes_calls)
        """
        if app is None:
            app = make_app(20, 8, seed=3)
        clock = FakeClock()
        out = RecordingOut()
        dts = []
        sizes_calls = []
        frame = {"i": 0}

        orig_update = app.update

        def spy_update(dt):
            dts.append(dt)
            return orig_update(dt)

        if settle:
            app.draw()

            def spy_update(dt):
                dts.append(dt)
                return None

        app.update = spy_update

        size_list = list(sizes) if sizes is not None else [(app.cols, app.rows)] * len(keys_per_frame)

        def fake_read_keys():
            i = frame["i"]
            frame["i"] += 1
            if jumps is not None and i < len(jumps):
                clock.t += jumps[i]
            return keys_per_frame[i]

        def fake_get_terminal_size(fallback=(80, 24)):
            i = frame["i"]  # read_keys for this frame has not run yet
            size = size_list[min(max(i, 0), len(size_list) - 1)]
            sizes_calls.append(size)
            return os.terminal_size(size)

        with mock.patch.object(rain, "read_keys", fake_read_keys), \
             mock.patch.object(rain.shutil, "get_terminal_size", fake_get_terminal_size), \
             mock.patch.object(rain, "time", clock), \
             mock.patch.object(rain.sys, "stdout", out):
            app.run()
        return app, clock, out, dts, sizes_calls

    def test_quit_key_stops_before_update_and_draw(self):
        app, clock, out, dts, _s = self._run([["q"]])
        self.assertEqual(dts, [])
        self.assertEqual(out.getvalue(), "")
        self.assertEqual(out.flushes, 0)
        self.assertEqual(clock.sleeps, [])

    def test_frames_rendered_until_quit(self):
        app, clock, out, dts, _s = self._run([[], [], ["q"]])
        self.assertEqual(len(dts), 2)
        self.assertEqual(out.flushes, 2)
        self.assertTrue(len(out.getvalue()) > 0)
        self.assertIn("\x1b[", out.getvalue())
        self.assertEqual(len(clock.sleeps), 2)
        for s in clock.sleeps:
            self.assertAlmostEqual(s, 1.0 / rain.FPS, places=3)

    def test_keys_are_forwarded_to_handle_key(self):
        app, _clock, _out, dts, _s = self._run([["m"], ["DOWN"], ["q"]])
        self.assertTrue(app.menu_open)
        self.assertEqual(app.menu_row, 1)
        self.assertEqual(len(dts), 2)

    def test_quit_in_middle_of_key_batch_discards_rest(self):
        app, _clock, _out, dts, _s = self._run([["m", "q", "DOWN"]])
        self.assertTrue(app.menu_open)
        self.assertEqual(app.menu_row, 0)  # DOWN after q was not processed
        self.assertEqual(dts, [])

    def test_empty_draw_is_not_written_or_flushed(self):
        app, clock, out, dts, _s = self._run([[], [], ["q"]], settle=True)
        self.assertEqual(len(dts), 2)
        self.assertEqual(out.getvalue(), "")
        self.assertEqual(out.flushes, 0)

    def test_resize_triggers_reinit_and_screen_clear(self):
        app = make_app(20, 8, seed=3)
        keys = [[], [], [], ["q"]]
        sizes = [(20, 8), (20, 8), (30, 10), (30, 10)]
        app, _clock, out, dts, _s = self._run(keys, sizes=sizes, app=app)
        self.assertEqual((app.cols, app.rows), (30, 10))
        self.assertEqual(len(dts), 3)
        self.assertIn("\x1b[2J\x1b[H", out.getvalue())
        self.assertEqual(len(app.ch), 300)
        self.assertEqual(len(app.drops), 30)
        # no clear before the resize happens
        first_clear = out.getvalue().index("\x1b[2J\x1b[H")
        self.assertGreater(first_clear, 0)

    def test_size_exception_keeps_previous_size(self):
        app = make_app(20, 8, seed=3)
        clock = FakeClock()
        out = RecordingOut()
        reads = iter([[], ["q"]])

        def boom(*_a, **_k):
            raise OSError("no tty")

        with mock.patch.object(rain, "read_keys", lambda: next(reads)), \
             mock.patch.object(rain.shutil, "get_terminal_size", boom), \
             mock.patch.object(rain, "time", clock), \
             mock.patch.object(rain.sys, "stdout", out):
            app.run()
        self.assertEqual((app.cols, app.rows), (20, 8))
        self.assertEqual(out.flushes, 1)

    def test_dt_clamped_to_max_012(self):
        # frame0: read_keys advances the clock by +2.0; frame1 sees dt=2.0 -> clamped to 0.12
        app, clock, out, dts, _s = self._run(
            [[], [], ["q"]],
            jumps=[2.0, 0.0, 0.0],
        )
        self.assertEqual(len(dts), 2)
        self.assertAlmostEqual(dts[0], 0.0, places=6)
        self.assertAlmostEqual(dts[1], 0.12, places=6)

    def test_negative_dt_is_clamped_to_zero(self):
        # perf_counter jumps backwards between frames (defensive clamp in run())
        app = make_app(10, 4, seed=3)
        out = RecordingOut()
        dts = []
        orig_update = app.update

        def spy_update(dt):
            dts.append(dt)
            return orig_update(dt)

        app.update = spy_update
        fake_time = mock.MagicMock()
        fake_time.perf_counter.side_effect = [10.0, 10.0, 10.0, -5.0, -5.0, -5.0]
        reads = iter([[], [], ["q"]])
        with mock.patch.object(rain, "read_keys", lambda: next(reads)), \
             mock.patch.object(rain.shutil, "get_terminal_size",
                               return_value=os.terminal_size((10, 4))), \
             mock.patch.object(rain, "time", fake_time), \
             mock.patch.object(rain.sys, "stdout", out):
            app.run()
        self.assertEqual(dts, [0.0, 0.0])

    def test_huge_dt_never_reaches_update(self):
        app, clock, out, dts, _s = self._run(
            [[], ["q"]],
            jumps=[10.0],
        )
        self.assertEqual(len(dts), 1)
        self.assertLessEqual(dts[0], 0.12)

    def test_no_sleep_when_frame_took_longer_than_budget(self):
        # advancing the clock by 0.5 s during read_keys makes "spent" > budget
        app, clock, out, dts, _s = self._run(
            [[], ["q"]],
            jumps=[0.5, 0.0],
        )
        # frame 0: now=t0, read_keys jumps to t0+0.5; spent-now=0.5 > budget -> no sleep
        self.assertEqual(clock.sleeps, [])


# ===========================================================================
# Remembered settings, shuffle, pause, screensaver
# ===========================================================================
class TestSettingsFile(unittest.TestCase):

    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.folder = folder.name
        self.path = os.path.join(folder.name, "sub", "settings.json")

    def _write(self, data):
        os.makedirs(os.path.dirname(self.path), exist_ok=True)
        with open(self.path, "wb") as f:
            f.write(data)

    def _main(self, args, keys=()):
        """Run main() with the settings file; press keys instead of App.run()."""
        with TestMainCli.harness(self) as (created, _calls, _out):
            real_enter = rain.Terminal.__enter__

            def enter(term):
                for key in keys:
                    created[0].handle_key(key)
                return real_enter(term)

            with mock.patch.object(rain.Terminal, "__enter__", enter):
                self.assertEqual(rain.main(list(args), settings_file=self.path), 0)
        return created[0]

    def test_round_trip_creates_folder_and_leaves_no_temp_file(self):
        settings = {"theme": 1, "charset": 2, "speed": 3, "density": 0}
        self.assertTrue(rain.save_settings(self.path, settings))
        self.assertEqual(rain.load_settings(self.path), settings)
        self.assertEqual(os.listdir(os.path.dirname(self.path)), ["settings.json"])

    def test_save_keeps_settings_it_was_not_asked_to_change(self):
        rain.save_settings(self.path, {"theme": 1, "density": 3})
        rain.save_settings(self.path, {"theme": 2})
        self.assertEqual(rain.load_settings(self.path), {"theme": 2, "density": 3})

    def test_missing_or_broken_file_is_ignored(self):
        self.assertEqual(rain.load_settings(self.path), {})
        for data in (b"", b"[]", b"null", b"{", b"\xff\xfe\x80", b"\0" * 20):
            with self.subTest(data=data):
                self._write(data)
                self.assertEqual(rain.load_settings(self.path), {})
                self.assertTrue(rain.save_settings(self.path, {"speed": 0}))
                self.assertEqual(rain.load_settings(self.path), {"speed": 0})

    def test_unknown_values_are_skipped(self):
        self._write(b'{"theme": "nope", "speed": [1], "density": null, '
                    b'"charset": "hex", "other": 1}')
        self.assertEqual(rain.load_settings(self.path), {"charset": 1})

    def test_failed_replace_reports_failure_and_cleans_up(self):
        rain.save_settings(self.path, {"theme": 1})
        with mock.patch.object(rain.os, "replace", side_effect=PermissionError):
            self.assertFalse(rain.save_settings(self.path, {"theme": 2}))
        self.assertEqual(os.listdir(os.path.dirname(self.path)), ["settings.json"])
        self.assertEqual(rain.load_settings(self.path), {"theme": 1})

    def test_default_location(self):
        var = "APPDATA" if rain.IS_WIN else "XDG_CONFIG_HOME"
        with mock.patch.dict(os.environ, {var: self.folder}):
            self.assertEqual(rain.default_settings_file(),
                             os.path.join(self.folder, "obscura-rain", "settings.json"))

    def test_main_without_settings_file_remembers_nothing(self):
        with TestMainCli.harness(self) as (created, _calls, _out), \
                mock.patch.object(rain, "save_settings") as save:
            rain.main([])
            created[0].changed.add("theme")
            created[0].save_changes()
        self.assertIsNone(created[0].settings_file)
        save.assert_not_called()

    def test_main_loads_settings_and_command_line_wins(self):
        rain.save_settings(self.path, {"theme": 1, "charset": 2, "speed": 3, "density": 0})
        app = self._main(["--theme", "fire"])
        self.assertEqual(rain.THEMES[app.theme_idx]["id"], "fire")
        self.assertEqual((app.charset_idx, app.speed_idx, app.density_idx), (2, 3, 0))
        self.assertEqual(app.sgr[0][0], "\x1b[38;2;52;4;0m")  # palette follows the theme

    def test_command_line_options_are_not_remembered(self):
        self._main(["--theme", "fire", "--speed", "slow"])
        self.assertEqual(rain.load_settings(self.path), {})
        # a menu change is remembered, the other command-line option is not
        self._main(["--theme", "fire", "--speed", "slow"], keys=["m", "RIGHT"])
        self.assertEqual(rain.load_settings(self.path), {"theme": 7})

    def test_menu_and_shuffle_changes_are_loaded_by_the_next_start(self):
        first = self._main([], keys=["r", "m", "UP", "RIGHT"])
        second = self._main([])
        for key in rain.OPTION_TABLES:
            self.assertEqual(second.option_index(key), first.option_index(key), key)
        self.assertEqual(second.density_idx, 3)

    def test_saved_once_shortly_after_the_last_key(self):
        app = make_app(10, 5)
        app.settings_file = self.path
        saves = []
        frames = [["m"], ["RIGHT"], ["RIGHT"]] + [[]] * 30
        clock_at = []

        def record(path, changes):
            saves.append((path, dict(changes), len(clock_at)))
            return True

        real_draw = app.draw
        app.draw = lambda: clock_at.append(1) or real_draw()
        with mock.patch.object(rain, "save_settings", record):
            TestRunLoop._run(self, frames + [["q"]], app=app)
        self.assertEqual([s[:2] for s in saves], [(self.path, {"theme": 2})])
        # last change in frame 2; SAVE_DELAY later, give or take a frame
        self.assertAlmostEqual(saves[0][2], 2 + rain.SAVE_DELAY * rain.FPS, delta=1)
        self.assertEqual(app.changed, set())

    def test_unreadable_file_does_not_wipe_other_settings(self):
        """BUG (#8): save_settings treats a read error like an empty file, so
        the settings it was not asked to change are dropped."""
        rain.save_settings(self.path, {"theme": 1, "density": 3})

        def locked(file, mode="r", *args, **kwargs):
            if "r" in mode:
                raise PermissionError("file is in use")
            return open(file, mode, *args, **kwargs)

        with mock.patch.object(rain, "open", locked, create=True):
            rain.save_settings(self.path, {"speed": 0})
        self.assertEqual(rain.load_settings(self.path).get("density"), 3)

    def test_failed_save_is_retried_without_a_key_press(self):
        """BUG (#9): after a failed save, run() waits for another key press."""
        app = make_app(10, 5)
        app.settings_file = "unused"
        frames = [["m"], ["RIGHT"]] + [[]] * 150 + [["q"]]  # 5 s without keys
        with mock.patch.object(rain, "save_settings",
                               side_effect=[False] + [True] * 200) as save:
            TestRunLoop._run(self, frames, app=app)
        self.assertGreaterEqual(save.call_count, 2)
        self.assertEqual(app.changed, set())


class TestShuffle(unittest.TestCase):

    def test_always_picks_another_theme_and_wall(self):
        app = make_app(10, 5)
        themes, walls = set(), set()
        for i in range(200):
            before = (app.theme_idx, app.charset_idx)
            self.assertTrue(app.handle_key("rR"[i % 2]))
            self.assertNotEqual(app.theme_idx, before[0])
            self.assertNotEqual(app.charset_idx, before[1])
            themes.add(app.theme_idx)
            walls.add(app.charset_idx)
        self.assertEqual(len(themes), len(rain.THEMES))
        self.assertEqual(len(walls), len(rain.CHARSETS))
        self.assertEqual((app.speed_idx, app.density_idx), (1, 2))
        self.assertEqual(app.changed, {"theme", "charset"})

    def test_screen_is_correct_after_shuffle_with_and_without_menu(self):
        app = make_app(60, 20)
        vt = VirtualTerminal(60, 20)
        for key in ("r", "m", "r", "DOWN", "r", "m", "r"):
            menu_was_open = app.menu_open
            app.handle_key(key)
            if key == "r":
                self.assertEqual(app.menu_open, menu_was_open)
            app.update(0.05)
            vt.feed(app.draw())
            self.assertEqual(vt.cells, expected_screen(app), key)


class TestPause(unittest.TestCase):

    def test_paused_rain_stands_still_and_resumes_without_a_jump(self):
        frames = [[], ["p"]] + [[]] * 30 + [["P"], [], ["q"]]
        app, _clock, _out, dts, _s = TestRunLoop._run(self, frames)
        self.assertEqual(len(dts), 3)  # frames 0, 32 and 33
        self.assertLess(max(dts), 2.0 / rain.FPS)
        self.assertFalse(app.paused)

    def test_menu_works_while_paused(self):
        frames = [[], ["p"], ["m"], ["RIGHT"], ["DOWN"], ["r"], ["q"]]
        app, _clock, out, dts, _s = TestRunLoop._run(self, frames)
        self.assertEqual(len(dts), 1)
        self.assertTrue(app.paused)
        self.assertTrue(app.menu_open)
        self.assertEqual(app.menu_row, 1)
        vt = VirtualTerminal(app.cols, app.rows)
        vt.feed(out.getvalue())
        self.assertEqual(vt.cells, expected_screen(app))

    def test_quit_while_paused(self):
        app = make_app(10, 5)
        app.handle_key("p")
        self.assertFalse(app.handle_key("q"))


class TestScreensaver(unittest.TestCase):

    def test_option_is_off_by_default_and_combines_with_others(self):
        _rc, created, _t, _o = TestMainCli._main(self, [])
        self.assertFalse(created[0].screensaver)
        _rc, created, _t, _o = TestMainCli._main(
            self, ["--wall", "hex", "--screensaver", "--theme=amber"])
        self.assertTrue(created[0].screensaver)
        self.assertEqual(rain.CHARSETS[created[0].charset_idx][0], "hex")
        self.assertEqual(rain.THEMES[created[0].theme_idx]["id"], "amber")

    def test_option_takes_no_value(self):
        for arg in ("--screensaver=", "--screensaver=1"):
            with self.assertRaises(SystemExit) as cm:
                TestMainCli._main(self, [arg])
            self.assertIn("takes no value", str(cm.exception))

    def harness(self, size=(80, 24)):
        return TestMainCli.harness(self, size)

    def test_any_key_quits_and_changes_nothing(self):
        for key in ("m", "r", "p", " ", "x", "UP", "ESC", "q", "OTHER"):
            app = make_app(10, 5)
            app.screensaver = True
            self.assertFalse(app.handle_key(key), key)
            self.assertFalse(app.menu_open or app.paused or app.changed, key)

    def test_run_asks_for_every_key_only_in_screensaver_mode(self):
        for saver in (False, True):
            app = make_app(10, 5)
            app.screensaver = saver
            calls = []

            def fake_read_keys(any_key=False):
                calls.append(any_key)
                return [] if len(calls) < 3 else ["q"]

            with mock.patch.object(rain, "read_keys", fake_read_keys), \
                    mock.patch.object(rain, "time", FakeClock()), \
                    mock.patch.object(rain.shutil, "get_terminal_size",
                                      return_value=os.terminal_size((10, 5))), \
                    mock.patch.object(rain.sys, "stdout", RecordingOut()):
                app.run()
            self.assertEqual(calls, [saver] * 3)

    def _read_windows(self, key):
        fake = RealisticMsvcrt()
        if key:
            fake.press(key)
        with mock.patch.object(rain, "IS_WIN", True), \
                mock.patch.object(rain, "msvcrt", fake, create=True):
            return rain.read_keys(any_key=True)

    def test_keys_without_a_token_are_reported_on_windows(self):
        # F5, Delete; then a-grave, a normal key, an arrow and no key at all
        for key in ("\x00?", "\xe0S"):
            self.assertEqual(self._read_windows(key), ["OTHER"])
        self.assertIn(self._read_windows("\xe0"), (["OTHER"], ["\xe0"]))
        self.assertEqual(self._read_windows("x"), ["x"])
        self.assertEqual(self._read_windows("\xe0M"), ["RIGHT"])
        self.assertEqual(self._read_windows(None), [])

    def test_keys_without_a_token_are_reported_on_posix(self):
        for chunks, expected in (([b"\x1b[15~"], ["OTHER"]), ([b"\x1b[3~"], ["OTHER"]),
                                 ([b"x"], ["x"]), ([b"\x1b[C"], ["RIGHT"]), ([], [])):
            with mock.patch.object(rain, "_POSIX_PENDING", b""), \
                    mock.patch.object(rain, "IS_WIN", False), \
                    mock.patch.object(rain, "select", FakeSelect(chunks), create=True), \
                    mock.patch.object(rain, "os", FakeOsRead(chunks)), \
                    mock.patch.object(rain.sys, "stdin", FakeStdin()):
                self.assertEqual(rain.read_keys(any_key=True), expected)


# ===========================================================================
# Message, theme cycle, custom themes and walls, depth, clock
# ===========================================================================
def advance(app, seconds, step=0.1):
    for _ in range(round(seconds / step)):
        app.update(step)


def clock_at(text):
    """Patch the module's time so that the clock shows the given time."""
    return mock.patch.object(rain, "time", mock.Mock(strftime=lambda fmt: text))


def screen_rows(app):
    """Draw the whole screen and return it as a list of strings."""
    app.invalidate()
    vt = VirtualTerminal(app.cols, app.rows)
    vt.feed(app.draw())
    return ["".join(vt.cells[(r, c)][0] for c in range(app.cols))
            for r in range(app.rows)]


class TestMessage(unittest.TestCase):

    def _app(self, text, cols=40, rows=12):
        app = make_app(cols, rows)
        app.set_option("charset", 2)    # Binary: letters can only be the message
        app.message = text
        return app

    @staticmethod
    def _letters(app):
        return "".join(ch for row in screen_rows(app) for ch in row if ch not in "01")

    def test_appears_stays_dissolves_and_returns(self):
        app = self._app("HELLO")
        self.assertEqual(self._letters(app), "")
        advance(app, 3.5)
        self.assertIn(len(self._letters(app)), range(0, 5))    # appearing
        advance(app, 2.0)
        self.assertEqual(self._letters(app), "HELLO")
        advance(app, 4.0)
        self.assertEqual(self._letters(app), "HELLO")
        advance(app, 4.0)
        self.assertEqual(self._letters(app), "")
        advance(app, 9.0)
        self.assertEqual(self._letters(app), "HELLO")

    def test_short_message_is_spaced_and_centred(self):
        app = self._app("ABC", cols=21, rows=9)
        advance(app, 6.0)
        row = screen_rows(app)[4]
        self.assertEqual((row[8], row[10], row[12]), ("A", "B", "C"))

    def test_long_message_wraps_between_words(self):
        app = self._app("WAKE UP THE MATRIX HAS YOU", cols=16, rows=10)
        advance(app, 6.0)
        screen = "\n".join(screen_rows(app))
        for word in app.message.split():
            self.assertIn(word, screen)

    def test_survives_resizing_to_any_size(self):
        app = self._app("WAKE UP NEO")
        advance(app, 6.0)
        for size in ((1, 1), (3, 2), (5, 20), (200, 3), (60, 15)):
            app.resize(*size)
            self.assertEqual(len(screen_rows(app)), size[1])
        self.assertEqual(self._letters(app), "WAKEUPNEO")
        middle = "".join(ch for ch in screen_rows(app)[7] if ch not in "01")
        self.assertEqual(middle, "WAKEUPNEO")

    def test_stands_still_while_paused(self):
        app = self._app("HELLO", cols=20, rows=8)
        advance(app, 6.0)
        before = app.msg_time
        TestRunLoop._run(self, [["p"]] + [[]] * 20 + [["q"]], app=app)
        self.assertEqual(app.msg_time, before)
        self.assertEqual(self._letters(app), "HELLO")


class TestThemeCycle(unittest.TestCase):

    def _app(self, cols=10, rows=5):
        app = make_app(cols, rows)
        app.cycle = 5.0
        return app

    def test_off_by_default(self):
        app = make_app(5, 3)
        advance(app, 30.0)
        self.assertEqual(app.theme_idx, 0)

    def test_fades_from_the_old_to_the_new_theme(self):
        app = self._app()
        old = app.rgb[0][rain.HEAD - 1]
        advance(app, 4.5)
        self.assertEqual(app.theme_idx, 0)
        advance(app, 1.5)
        self.assertNotEqual(app.theme_idx, 0)
        new = app._theme_rgb()[0][rain.HEAD - 1]
        self.assertNotIn(app.rgb[0][rain.HEAD - 1], (old, new))
        advance(app, 1.5)
        self.assertEqual(app.rgb[0][rain.HEAD - 1], new)
        self.assertIsNone(app.fade_from)

    def test_waits_while_the_menu_is_open(self):
        app = self._app()
        app.handle_key("m")
        advance(app, 12.0)
        self.assertEqual(app.theme_idx, 0)

    def test_full_interval_passes_after_the_menu_closes(self):
        """BUG: the timer keeps running while the menu is open, so the theme
        can change as soon as the menu closes, even if it was just picked."""
        for seconds_open in (1.0, 6.0):
            for close_key in ("m", "ESC"):
                with self.subTest(seconds_open=seconds_open, close_key=close_key):
                    app = self._app()
                    advance(app, 3.0)
                    app.handle_key("m")
                    advance(app, seconds_open)
                    app.handle_key(close_key)
                    self.assertFalse(app.menu_open)
                    advance(app, 4.7)
                    self.assertEqual(app.theme_idx, 0)
                    advance(app, 0.6)
                    self.assertNotEqual(app.theme_idx, 0)

    def test_full_interval_passes_after_a_menu_visit_during_a_fade(self):
        app = self._app()
        advance(app, 5.3)
        self.assertIsNotNone(app.fade_from)
        theme = app.theme_idx
        app.handle_key("m")
        advance(app, 0.5)
        app.handle_key("m")
        self.assertIsNotNone(app.fade_from)     # closed before the fade ended
        advance(app, 4.7)
        self.assertEqual(app.theme_idx, theme)
        advance(app, 0.6)
        self.assertNotEqual(app.theme_idx, theme)

    def test_picking_a_theme_ends_a_fade(self):
        app = self._app()
        advance(app, 5.5)
        self.assertIsNotNone(app.fade_from)
        app.set_option("theme", 2)
        self.assertIsNone(app.fade_from)
        self.assertEqual(app.rgb, app._theme_rgb())

    def test_only_picked_themes_are_remembered(self):
        app = self._app()
        app.settings_file = "unused"
        with mock.patch.object(rain, "save_settings", return_value=True) as save:
            advance(app, 6.0)
            app.save_changes()
            save.assert_not_called()
            app.handle_key("m")
            app.handle_key("RIGHT")
            app.handle_key("m")
            picked = app.theme_idx
            advance(app, 7.5)
            self.assertNotEqual(app.theme_idx, picked)
            app.save_changes()
        save.assert_called_once_with("unused", {"theme": picked})

    def test_themes_change_at_the_requested_interval(self):
        """BUG (#14): the timer stands still during the 2 s fade, so the themes
        change every SECONDS + 2 seconds."""
        app = self._app()
        changes = []
        for step in range(1, 301):      # 30 s
            before = app.theme_idx
            app.update(0.1)
            if app.theme_idx != before:
                changes.append(step * 0.1)
        self.assertGreaterEqual(len(changes), 2)
        for first, second in zip(changes, changes[1:]):
            self.assertAlmostEqual(second - first, 5.0, delta=0.25)


class TestCustomFile(unittest.TestCase):

    GOOD = {"themes": [{"name": "Mint", "colors": ["#003322", "66FFCC"]}],
            "walls": [{"name": "Dots", "chars": ".:oO "}]}

    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.addCleanup(rain.load_custom, None)     # back to the built-in tables
        self.path = os.path.join(folder.name, "custom.json")
        self.settings = os.path.join(folder.name, "settings.json")

    harness = TestMainCli.harness

    def _write(self, data):
        with open(self.path, "wb") as f:
            f.write(data if isinstance(data, bytes) else json.dumps(data).encode())

    def _main(self, args=()):
        with self.harness() as (created, _calls, _out):
            self.assertEqual(rain.main(list(args), settings_file=self.settings), 0)
        return created[0]

    def _assert_only_built_in(self):
        self.assertEqual(len(rain.THEMES), rain.BUILTIN_THEMES)
        self.assertEqual(len(rain.CHARSETS), rain.BUILTIN_CHARSETS)

    def test_themes_and_walls_are_added(self):
        self._write(self.GOOD)
        rain.load_custom(self.path)
        rain.load_custom(self.path)     # replaces, does not add twice
        self.assertEqual(len(rain.THEMES), rain.BUILTIN_THEMES + 1)
        self.assertEqual(rain.CHARSETS[rain.BUILTIN_CHARSETS:], [("dots", "Dots", ".:oO ")])
        theme = rain.THEMES[-1]
        self.assertEqual(len(theme["grad"]), rain.LEVELS)
        self.assertEqual((theme["grad"][0], theme["grad"][-1]), ((0, 51, 34), (102, 255, 204)))
        rain.load_custom(None)
        self._assert_only_built_in()

    def test_optional_head_and_single_color(self):
        self._write({"themes": [{"name": "One", "colors": ["#102030"], "head": "#ABCDEF"}]})
        rain.load_custom(self.path)
        self.assertEqual(rain.THEMES[-1]["head"], (0xAB, 0xCD, 0xEF))
        self.assertEqual(rain.THEMES[-1]["grad"], [(16, 32, 48)] * rain.LEVELS)

    def test_missing_file_is_fine(self):
        rain.load_custom(self.path)
        self._assert_only_built_in()

    def test_unusable_files_are_rejected_and_add_nothing(self):
        theme, wall = self.GOOD["themes"][0], self.GOOD["walls"][0]
        for data in (b"", b"[]", b"{", b"\xff\xfe", {"themes": None}, {"walls": ["x"]},
                     {"themes": [theme, theme]},
                     {"themes": [{"name": "ghost", "colors": ["#000000"]}]},
                     {"themes": [{"name": "N", "colors": []}]},
                     {"themes": [{"name": "N", "colors": ["red"]}]},
                     {"themes": [{"name": "N", "colors": ["#000000"], "head": 5}]},
                     {"walls": [{"chars": "ab"}]},
                     {"walls": [{"name": "x" * (rain.MAX_NAME + 1), "chars": "ab"}]},
                     {"themes": [theme], "walls": [wall, {"name": "N", "chars": "   "}]},
                     {"walls": [{"name": "N", "chars": "a\tb"}]},
                     {"walls": [{"name": "N", "chars": "\u65e5"}]}):
            with self.subTest(data=data):
                self._write(data)
                with self.assertRaises(ValueError):
                    rain.load_custom(self.path)
                self._assert_only_built_in()

    def test_main_names_the_unusable_file(self):
        self._write(b"{")
        with self.assertRaises(SystemExit) as cm:
            self._main()
        self.assertIn(self.path, str(cm.exception))

    def test_custom_options_work_on_the_command_line_and_are_remembered(self):
        self._write(self.GOOD)
        app = self._main(["--theme", "mint", "--wall=Dots"])
        self.assertEqual((app.theme_idx, app.charset_idx),
                         (rain.BUILTIN_THEMES, rain.BUILTIN_CHARSETS))
        self.assertTrue(rain.save_settings(self.settings, {"theme": app.theme_idx}))
        self.assertEqual(self._main().theme_idx, rain.BUILTIN_THEMES)
        os.remove(self.path)            # the saved theme no longer exists
        self.assertEqual(self._main().theme_idx, 0)


class TestDepth(unittest.TestCase):

    @staticmethod
    def _drops(app):
        return [d for column in app.drops for d in column]

    def test_d_toggles_background_layers(self):
        app = make_app(200, 10)
        self.assertEqual({d.layer for d in self._drops(app)}, {1.0})
        self.assertTrue(app.handle_key("d"))
        layers = {d.layer for d in self._drops(app)}
        self.assertEqual(layers, {layer for layer, _share in rain.DEPTH_LAYERS})
        app.handle_key("D")
        self.assertEqual({d.layer for d in self._drops(app)}, {1.0})

    def test_normal_rain_keeps_its_full_strength(self):
        for density in (2, 3):      # Heavy and Wall: rain in every column
            app = make_app(200, 10)
            app.set_option("density", density)
            drops = rain.DENSITIES[density]["drops"]
            for _ in range(2):      # depth off, then on
                normal = [sum(d.layer == 1.0 for d in column) for column in app.drops]
                self.assertEqual(normal, [drops] * 200)
                app.handle_key("d")

    def test_far_drops_are_slower_also_after_coming_round_again(self):
        app = make_app(60, 5)
        app.handle_key("d")
        for _ in range(2):
            for d in self._drops(app):
                self.assertTrue(6.0 * d.layer <= d.speed <= 15.0 * d.layer)
            advance(app, 10.0)

    def test_far_drops_are_dimmer_and_have_no_bright_head(self):
        app = make_app(20, 10)
        app.handle_key("d")
        app.drops = [[d for d in column if d.layer < 1.0] for column in app.drops]
        brightest = 0.0
        for _ in range(60):
            app.update(0.05)
            self.assertFalse(any(app.head))
            brightest = max(brightest, max(app.energy))
        self.assertLessEqual(brightest, 0.7)
        self.assertGreater(brightest, 0.5)


class TestClock(unittest.TestCase):

    @staticmethod
    def _pixels(app):
        """Cells of the digits, as (row, column) relative to the top left one."""
        cells = [divmod(i, app.cols) for i, (_g, lowest, _h) in app.overlay.items()
                 if lowest == rain.HEAD]
        top, left = min(r for r, _c in cells), min(c for _r, c in cells)
        return {(r - top, c - left) for r, c in cells}

    def test_font_digits_are_complete_and_all_different(self):
        self.assertEqual(set(rain.CLOCK_FONT), set("0123456789:"))
        self.assertEqual(len(set(rain.CLOCK_FONT.values())), 11)
        for ch, glyph in rain.CLOCK_FONT.items():
            self.assertEqual([len(row) for row in glyph], [1 if ch == ":" else 3] * 5)

    def test_c_toggles_the_clock(self):
        app = make_app(80, 24)
        with clock_at("08:38"):
            self.assertTrue(app.handle_key("c"))
            self.assertTrue(app.clock)
            self.assertTrue(app.overlay)
            app.handle_key("C")
        self.assertFalse(app.clock)
        self.assertEqual(app.overlay, {})

    def test_digits_have_the_shape_of_the_font_and_follow_the_time(self):
        app = make_app(80, 24)
        for text in ("20:45", "13:07", "19:36", "18:00"):
            with clock_at(text):
                app.clock = True
                app.update(0.0)
            expected = set()
            for y in range(5):
                line = " ".join(rain.CLOCK_FONT[ch][y] for ch in text)
                expected |= {(y, 2 * x + k) for x, px in enumerate(line)
                             if px == "#" for k in (0, 1)}
            left = min(c for _r, c in expected)
            self.assertEqual(self._pixels(app), {(r, c - left) for r, c in expected}, text)

    def test_larger_on_large_and_plain_text_on_small_terminals(self):
        heights = []
        for size in ((80, 24), (200, 60)):
            app = make_app(*size)
            with clock_at("08:38"):
                app.handle_key("c")
            heights.append(1 + max(r for r, _c in self._pixels(app)))
        self.assertEqual(heights[0], 5)
        self.assertGreater(heights[1], 5)
        for size in ((15, 24), (40, 5)):
            app = make_app(*size)
            with clock_at("08:38"):
                app.handle_key("c")
            self.assertIn("08:38", "\n".join(screen_rows(app)))

    def test_digits_have_no_holes(self):
        """BUG (#13): digit pixels use any character of the wall, also its
        spaces, so parts of a digit are missing and it can look like another."""
        app = make_app(80, 24)
        with clock_at("08:38"):
            app.handle_key("c")
            vt = VirtualTerminal(80, 24)
            for _ in range(20):
                app.update(0.05)
                vt.feed(app.draw())
                pixels = [divmod(i, 80) for i, (_g, lowest, _h) in app.overlay.items()
                          if lowest == rain.HEAD]
                self.assertGreater(len(pixels), 0)
                blank = [rc for rc in pixels if vt.cells[rc][0] == " "]
                self.assertEqual(blank, [])


class TestNewOptions(unittest.TestCase):

    harness = TestMainCli.harness
    _main = TestMainCli._main

    def test_everything_is_off_by_default(self):
        app = self._main([])[1][0]
        self.assertEqual((app.message, app.cycle, app.clock, app.depth), ("", 0.0, False, False))

    def test_all_options_together(self):
        app = self._main(["--message", " WAKE  UP=1\n", "--cycle=7.5", "--clock",
                          "--depth", "--screensaver", "--theme", "fire"])[1][0]
        self.assertEqual((app.message, app.cycle, app.clock, app.depth, app.screensaver),
                         ("WAKE UP=1", 7.5, True, True, True))
        self.assertEqual(rain.THEMES[app.theme_idx]["id"], "fire")
        self.assertTrue(any(d.layer < 1.0 for column in app.drops for d in column))

    def test_bad_values_are_rejected(self):
        for args in (["--message", " "], ["--message="], ["--message", "\u65e5\u672c"],
                     ["--message"], ["--cycle", "4.9"], ["--cycle", "nan"],
                     ["--cycle", "inf"], ["--cycle", "soon"], ["--cycle"],
                     ["--clock=1"], ["--depth="]):
            with self.subTest(args=args), self.assertRaises(SystemExit):
                self._main(args)

    def test_incremental_drawing_matches_a_full_repaint(self):
        for seed in range(4):
            rng = random.Random(seed)
            app = make_app(50, 16, seed=seed)
            app.message, app.cycle = "WAKE UP NEO", 5.0
            vt = VirtualTerminal(50, 16)
            with clock_at("08:38"):
                for _ in range(90):
                    if rng.random() < 0.3:
                        app.handle_key(rng.choice(["c", "d", "r", "m", "RIGHT", "DOWN"]))
                    app.update(0.12)
                    vt.feed(app.draw())
                app.invalidate()
                full = VirtualTerminal(50, 16)
                full.feed(app.draw())
            self.assertEqual(vt.cells, full.cells, f"seed={seed}")


class TestLinuxConsoleKeys(unittest.TestCase):

    def test_function_keys_do_not_leak_letters(self):
        """BUG (#15): the Linux console sends ESC [ [ A..E for F1..F5; the
        letter is read as a key, so F3 toggles the clock and F4 the depth."""
        for letter in b"ABCDE":
            data = b"\x1b[[" + bytes([letter])
            self.assertEqual(rain._parse_posix_keys(data), ([], b""), data)


# ===========================================================================
# Menu pages, mouse, typing, direction, timer, glitches, live text
# ===========================================================================
def menu_app(page=0, cols=80, rows=24):
    app = make_app(cols, rows)
    app.handle_key("m")
    app.show_page(page)
    app.build_menu()
    return app


def option_cell(app, index, glyph=None):
    """(column, row) of an option in the open menu, or of a glyph in it."""
    cells = app.build_menu()
    top, left, _height, width = app.menu_rect
    row = top + 1 + app.line_tags.index(f"option:{index}")
    if glyph is None:
        return left + width - 2, row
    return next(c for c in range(left, left + width) if cells[(row, c)][0] == glyph), row


def type_text(app, text):
    for key in text:
        app.handle_key(key)


class TestMenuPages(unittest.TestCase):

    def test_tab_goes_round_all_pages(self):
        app = menu_app()
        titles = []
        for _ in range(5):
            titles.append(app.page)
            app.handle_key("\t")
        self.assertEqual(titles, [0, 1, 2, 3, 0])

    def test_every_option_is_shown_with_its_value(self):
        for page in (1, 2, 3):
            app = menu_app(page)
            text = "\n".join(menu_rows_as_text(app).values())
            for key, label in rain.MENU_PAGES[page][1]:
                self.assertIn(label, text)
                self.assertIn(app._effect_value(key), text)

    def test_keys_select_and_change_effects(self):
        app = menu_app(1)
        app.handle_key("RIGHT")
        self.assertEqual(app.direction, "up")
        app.handle_key("LEFT")
        app.handle_key("LEFT")
        self.assertEqual(app.direction, "right")
        app.handle_key("DOWN")
        app.handle_key("\r")
        self.assertTrue(app.depth)
        app.handle_key("6")
        app.handle_key("RIGHT")
        self.assertEqual(app.cycle, 10)
        app.handle_key("UP")
        self.assertEqual(app.page_row, 4)

    def test_pages_fit_any_terminal(self):
        for page in (1, 2, 3):
            for size in ((1, 1), (2, 2), (9, 4), (16, 6), (24, 8), (37, 12), (200, 50)):
                app = menu_app(page, *size)
                vt = VirtualTerminal(*size)
                vt.feed(app.draw())
                self.assertEqual(vt.cells, expected_screen(app), (page, size))


class TestMouse(unittest.TestCase):

    def test_click_on_a_tab_opens_the_page(self):
        for cols in (80, 30):           # all names, or "< name >"
            app = menu_app(cols=cols)
            column = next(c for c, page in app.tab_cells.items() if page == 1)
            app.handle_key(("CLICK", column, app.menu_rect[0]))
            self.assertEqual(app.page, 1)

    def test_click_on_an_option_changes_it_forwards_or_back(self):
        app = menu_app()
        app.handle_key(("CLICK",) + option_cell(app, 0))
        self.assertEqual(app.theme_idx, 1)
        app.handle_key(("CLICK",) + option_cell(app, 2, "<"))
        self.assertEqual((app.menu_row, app.speed_idx), (2, 0))
        self.assertEqual(app.changed, {"theme", "speed"})
        app.show_page(1)
        app.handle_key(("CLICK",) + option_cell(app, 4))
        self.assertTrue(app.clock)

    def test_clicks_elsewhere_do_nothing(self):
        app = menu_app()
        top, left, height, width = app.menu_rect
        for col, row in ((0, 0), (left - 1, top + 3), (left, top), (left + 5, top + height - 1),
                         (left + 5, top + 2), (500, 500), (-1, -1)):
            app.handle_key(("CLICK", col, row))
        self.assertEqual((app.page, app.changed, app.menu_open), (0, set(), True))
        app.handle_key("m")
        app.handle_key(("CLICK", left + 5, top + 3))
        self.assertEqual((app.changed, app.waves), (set(), []))

    def test_wheel_moves_the_selection(self):
        app = menu_app()
        app.handle_key(("WHEEL", 1))
        app.handle_key(("WHEEL", 1))
        app.handle_key(("WHEEL", -1))
        self.assertEqual(app.menu_row, 1)

    def test_posix_mouse_sequences(self):
        for data, expected in ((b"\x1b[<0;5;3M", [("CLICK", 4, 2)]), (b"\x1b[<0;5;3m", []),
                               (b"\x1b[<2;5;3M", []), (b"\x1b[<64;1;1M", [("WHEEL", -1)]),
                               (b"\x1b[<65;1;1Mx", [("WHEEL", 1), "x"])):
            self.assertEqual(rain._parse_posix_keys(data), (expected, b""))
            for cut in range(2, len(data)):     # arriving in two parts
                keys, tail = rain._parse_posix_keys(data[:cut])
                more, tail = rain._parse_posix_keys(tail + data[cut:])
                self.assertEqual((keys + more, tail), (expected, b""), (data, cut))

    def test_windows_events_before_a_key(self):
        def event(kind, x=0, y=0, buttons=0, flags=0):
            return types.SimpleNamespace(type=kind, x=x, y=y, buttons=buttons, flags=flags)

        queue = [event(1, x=0), event(2, 7, 4, 1), event(2, 7, 4, 0), event(2, 8, 4, 1, 1),
                 event(2, buttons=0xFF880000, flags=4), event(2, buttons=0x00780000, flags=4),
                 event(2, 7, 4, 1, 2), event(1, x=1), event(2, 1, 1, 1)]

        class FakeWinMouse(rain.WinMouse):
            def __init__(self):
                pass

            def _next(self, read):
                if queue:
                    self.record = queue.pop(0) if read else queue[0]
                    return True
                return False

        keys = []
        with mock.patch.object(rain, "msvcrt", mock.Mock(kbhit=lambda: True), create=True):
            self.assertTrue(FakeWinMouse().key_waiting(keys))
        self.assertEqual(keys, [("CLICK", 7, 4), ("WHEEL", 1), ("WHEEL", -1), ("CLICK", 7, 4)])
        self.assertEqual(len(queue), 2)     # the key press is left for msvcrt


class TestMenuTyping(unittest.TestCase):

    def test_messages_are_typed_and_separated(self):
        app = menu_app(2)
        app.handle_key("\r")
        type_text(app, "quit  me |  | Mx")
        app.handle_key("\x08")
        app.handle_key("UP")
        app.handle_key("\t")
        self.assertTrue(app.menu_open)
        app.handle_key("\r")
        self.assertEqual(app.messages, ["quit me", "M"])
        self.assertEqual(app.message, "quit me")
        self.assertIsNone(app.editing)

    def test_escape_cancels_and_empty_text_removes_the_message(self):
        app = menu_app(2)
        app.set_messages(["OLD"])
        app.handle_key("\r")
        self.assertEqual(app.editing, "OLD")
        type_text(app, "ER")
        app.handle_key("ESC")
        self.assertEqual((app.messages, app.menu_open), (["OLD"], True))
        app.handle_key("\r")
        type_text(app, "\x08" * 5 + "\r")
        self.assertEqual((app.messages, app.message), ([], ""))

    def test_text_length_is_limited_and_odd_characters_are_ignored(self):
        app = menu_app(2)
        app.handle_key("\r")
        type_text(app, "\u65e5\x01" + "x" * 300)
        self.assertEqual(app.editing, "x" * rain.MAX_TEXT)

    def test_unreadable_file_is_reported_and_changes_nothing(self):
        app = menu_app(2)
        app.handle_key("DOWN")
        app.handle_key("\r")
        type_text(app, "no/such/file\r")
        self.assertIsNone(app.live)
        self.assertEqual((app.source, app.effects_changed), ("", set()))
        self.assertIn("Can't read that file", "\n".join(menu_rows_as_text(app).values()))

    def test_clicking_another_option_keeps_the_text(self):
        app = menu_app(2)
        app.handle_key("\r")
        type_text(app, "HELLO")
        app.handle_key(("CLICK",) + option_cell(app, 1))
        self.assertEqual(app.messages, ["HELLO"])

    def test_clicking_a_tab_stays_to_report_an_unreadable_file(self):
        app = menu_app(2)
        app.handle_key("DOWN")
        app.handle_key("\r")
        type_text(app, "no/such/file")
        column = next(c for c, page in app.tab_cells.items() if page == 3)
        app.handle_key(("CLICK", column, app.menu_rect[0]))
        self.assertEqual((app.menu_open, app.page, app.source), (True, 2, ""))
        self.assertIn("Can't read that file", "\n".join(menu_rows_as_text(app).values()))
        app.handle_key(("CLICK", column, app.menu_rect[0]))
        self.assertEqual(app.page, 3)

    def test_ctrl_c_quits_while_typing(self):
        app = menu_app(2)
        app.handle_key("\r")
        self.assertFalse(app.handle_key("\x03"))

    def test_clicking_a_tab_keeps_the_typed_text(self):
        """BUG (#28): clicking another option keeps the text, a tab drops it."""
        app = menu_app(2)
        app.handle_key("\r")
        type_text(app, "HELLO")
        column = next(c for c, page in app.tab_cells.items() if page == 3)
        app.handle_key(("CLICK", column, app.menu_rect[0]))
        self.assertEqual(app.page, 3)
        self.assertEqual(app.messages, ["HELLO"])


class TestTypingMode(unittest.TestCase):

    def test_every_key_makes_a_ripple_until_escape(self):
        app = make_app(40, 12)
        app.handle_key("t")
        for key in ("q", "m", "p", "UP", "t"):
            self.assertTrue(app.handle_key(key))
        self.assertEqual(len(app.waves), 5)
        self.assertFalse(app.menu_open or app.paused)
        app.handle_key("\t")
        self.assertTrue(app.menu_open)
        app.handle_key("ESC")
        self.assertTrue(app.ripples)
        app.handle_key("ESC")
        self.assertFalse(app.ripples)
        self.assertFalse(app.handle_key("q"))

    def test_ripple_spreads_from_the_click_and_ends(self):
        app = make_app(41, 21)
        app.drops = [[] for _ in range(41)]
        app.ripples = True
        app.handle_key(("CLICK", 20, 10))
        radius = []
        for _ in range(3):
            app.update(0.1)
            lit = [divmod(i, 41) for i in range(41 * 21) if app.head[i]]
            radius.append(max(abs(r - 10) for r, _c in lit))
            self.assertEqual({r - 10 for r, _c in lit}, {10 - r for r, _c in lit})
        self.assertEqual(radius, sorted(set(radius)))
        advance(app, rain.RIPPLE_LIFE)
        self.assertEqual(app.waves, [])

    def test_number_of_ripples_is_limited(self):
        app = make_app(10, 5)
        app.ripples = True
        type_text(app, "x" * 100)
        self.assertEqual(len(app.waves), rain.MAX_RIPPLES)


class TestDirection(unittest.TestCase):

    def test_heads_move_the_chosen_way(self):
        steps = {"down": (1, 0), "up": (-1, 0), "right": (0, 1), "left": (0, -1)}
        for name, (down, right) in steps.items():
            app = make_app(20, 20)
            app.set_effect("direction", name)
            app.drops = [[] for _ in app.drops]
            app.drops[3] = [rain.Drop(4.5, 10.0)]
            seen = []
            while len(seen) < 3:
                app.update(0.05)
                seen += [divmod(i, 20) for i in range(400) if app.head[i]]
            for (r0, c0), (r1, c1) in zip(seen, seen[1:]):
                self.assertEqual((r1 - r0, c1 - c0), (down, right), name)

    def test_one_lane_per_row_sideways_also_after_resizing(self):
        app = make_app(50, 12)
        self.assertEqual(len(app.drops), 50)
        app.set_effect("direction", "left")
        self.assertEqual(len(app.drops), 12)
        app.resize(30, 17)
        self.assertEqual(len(app.drops), 17)
        app.handle_key("d")
        self.assertEqual(len(app.drops), 17)
        advance(app, 3.0)


class TestSeveralMessages(unittest.TestCase):

    def test_messages_take_turns(self):
        app = make_app(40, 10)
        app.set_messages(["ONE", "TWO"])
        shown = []
        for _ in range(3):
            advance(app, 8.0)
            shown.append(app.message)
            advance(app, 8.0)
        self.assertEqual(shown, ["ONE", "TWO", "ONE"])


class TestTimer(unittest.TestCase):

    def _app(self, **values):
        app = make_app(80, 24)
        for key, value in values.items():
            setattr(app, key, value)
        app.start_timer()
        return app

    def test_countdown(self):
        app = self._app(timer="countdown", minutes=61)
        self.assertEqual((app._timer_text(), app._timer_label()), ("1:01:00", "TIMER"))
        app.tick_timer(60.0)
        app.tick_timer(59.5)
        self.assertEqual(app._timer_text(), "59:01")
        self.assertFalse(app.bell)
        app.tick_timer(4000.0)
        self.assertEqual((app._timer_text(), app._timer_label()), ("00:00", "DONE"))
        self.assertTrue(app.bell)

    def test_pomodoro_rounds(self):
        app = self._app(timer="pomodoro", focus=25, rest=5)
        phases = []
        for _ in range(9):
            phases.append((app._timer_label(), app.timer_left / 60))
            app.tick_timer(app.timer_left)
        self.assertEqual(phases, [
            ("FOCUS 1/4", 25), ("BREAK", 5), ("FOCUS 2/4", 25), ("BREAK", 5),
            ("FOCUS 3/4", 25), ("BREAK", 5), ("FOCUS 4/4", 25), ("LONG BREAK", 15),
            ("FOCUS 1/4", 25)])

    def test_long_gap_runs_through_several_phases(self):
        app = self._app(timer="pomodoro", focus=25, rest=5)
        app.tick_timer(31 * 60.0)
        self.assertEqual((app._timer_label(), app.timer_left), ("FOCUS 2/4", 24 * 60.0))

    def test_pause_stops_it_and_changing_minutes_starts_again(self):
        app = self._app(timer="countdown", minutes=10)
        app.handle_key("p")
        app.tick_timer(60.0)
        self.assertEqual(app.timer_left, 600.0)
        app.handle_key("p")
        app.tick_timer(60.0)
        app.set_effect("focus", 30)         # not used by the countdown
        self.assertEqual(app.timer_left, 540.0)
        app.set_effect("minutes", 15)
        self.assertEqual(app.timer_left, 900.0)
        app.set_effect("timer", "off")
        self.assertEqual(app.overlay, {})

    def test_time_and_label_are_on_the_screen(self):
        app = make_app(20, 6)
        app.timer = "pomodoro"
        app.start_timer()
        screen = "\n".join(screen_rows(app))
        self.assertIn("25:00", screen)
        self.assertIn("FOCUS", screen)

    def test_run_uses_real_time_and_rings_once(self):
        app = make_app(20, 8)
        app.timer, app.minutes = "countdown", 0.05      # 3 s
        app.start_timer()
        _app, _clock, out, _dts, _s = TestRunLoop._run(
            self, [[]] * 6 + [["q"]], app=app, jumps=[1.0] * 6)
        self.assertEqual(out.getvalue().count("\a"), 1)
        self.assertEqual(app.timer_phase, "DONE")

    def test_arguments(self):
        for text, minutes in (("25", 25), ("25m", 25), ("1h30m", 90), ("1m30s", 1.5),
                              ("24h", 1440), (" 2H ", 120)):
            self.assertEqual(rain._timer_arg(text), minutes, text)
        for text in ("", "0", "m", "-5", "1.5m", "24h1s", "soon"):
            with self.assertRaises(SystemExit, msg=text):
                rain._timer_arg(text)
        self.assertEqual(rain._pomodoro_arg("50/10"), (50, 10))
        for text in ("25", "0/5", "25/0", "25/5/5", "9999/5", "a/b"):
            with self.assertRaises(SystemExit, msg=text):
                rain._pomodoro_arg(text)

    def test_seconds_without_minutes(self):
        """BUG (#23): "90s" is read as 9 minutes and 0 seconds."""
        for text, seconds in (("90s", 90), ("10s", 10), ("45s", 45), ("5s", 5),
                              ("1h30s", 3630), ("1m30s", 90), ("25", 1500)):
            self.assertAlmostEqual(rain._timer_arg(text) * 60, seconds, msg=text)


class TestGlitch(unittest.TestCase):

    def test_rows_shift_for_a_moment_and_come_back(self):
        app = make_app(30, 10)
        app.handle_key("g")
        before = screen_rows(app)
        app.glitch_rows = {4: 3}
        during = screen_rows(app)
        self.assertEqual(during[4], before[4][3:] + before[4][:3])
        self.assertEqual(during[:4] + during[5:], before[:4] + before[5:])
        app.handle_key("g")
        self.assertEqual(screen_rows(app), before)

    def test_happens_now_and_then(self):
        app = make_app(30, 10)
        app.set_effect("glitch", True)
        states = []
        for _ in range(400):
            app.update(0.05)
            states.append(bool(app.glitch_rows))
        self.assertIn(True, states)
        self.assertGreater(states.count(False), states.count(True))


class TestLiveText(unittest.TestCase):

    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.folder = folder.name
        self.path = os.path.join(folder.name, "app.log")

    def _write(self, data, mode="wb"):
        with open(self.path, mode) as f:
            f.write(data)

    def _lines(self, live):
        live.update(1.0)
        return list(live.lines)

    def test_follows_a_growing_truncated_and_deleted_file(self):
        self._write(b"one\n\n  two  words\n")
        live = rain.LiveText(self.path)
        self.assertEqual(list(live.lines), ["one", "two words"])
        self._write(b"three\n", "ab")
        self.assertEqual(self._lines(live), ["one", "two words", "three"])
        self.assertEqual(live.next_line(random.Random(1)), "three")     # new lines first
        self._write(b"x\n")
        self.assertEqual(self._lines(live), ["x"])
        os.remove(self.path)
        self.assertEqual(self._lines(live), ["x"])

    def test_binary_and_wide_characters_become_spaces(self):
        self._write("a\x00\x1bb\tc \u65e5d\n".encode() + b"\xff\n")
        for line in rain.LiveText(self.path).lines:
            self.assertIsNone(rain._bad_char(line))
        self.assertEqual(rain.LiveText(self.path).lines[0], "a b c d")

    def test_only_the_end_of_a_large_file_is_read(self):
        self._write(b"first\n" + b"line\n" * 20000 + b"last\n")
        live = rain.LiveText(self.path)
        self.assertEqual(live.lines[-1], "last")
        self.assertNotIn("first", live.lines)

    def test_missing_file_and_folder_are_errors(self):
        for path in (self.path, self.folder):
            with self.assertRaises(OSError):
                rain.LiveText(path)

    def test_finished_progress_bar_is_not_shown_twice(self):
        """BUG: an unfinished line with carriage returns counts as several
        lines, and they are not all replaced once the line is finished."""
        self._write(b"start\n10%\r20%\r30%")
        live = rain.LiveText(self.path)
        self.assertEqual(live.lines[-1], "30%")
        self._write(b"\r100%\ndone\n", "ab")
        lines = self._lines(live)
        self.assertEqual(lines[-2:], ["100%", "done"])
        self.assertEqual(len(lines), len(set(lines)), lines)

    def test_drops_spell_the_lines(self):
        self._write(b"HELLO\n")
        app = make_app(20, 12)
        app.set_effect("source", self.path)
        advance(app, 3.0)
        columns = ["".join(column) for column in zip(*screen_rows(app))]
        self.assertTrue(any("HELLO" in column for column in columns))

    def test_text_reads_from_top_to_bottom_when_the_rain_moves_up(self):
        self._write(b"HELLO\n")
        app = make_app(20, 12)
        app.set_effect("source", self.path)
        app.set_effect("direction", "up")
        advance(app, 3.0)
        columns = ["".join(column) for column in zip(*screen_rows(app))]
        self.assertTrue(any("HELLO" in column for column in columns))
        self.assertFalse(any("OLLEH" in column for column in columns))

    def test_empty_file_shows_the_wall_until_text_arrives(self):
        self._write(b"")
        app = make_app(20, 8)
        app.set_effect("source", self.path)
        self.assertEqual(app._alpha(), rain.CHARSETS[0][2])
        self._write(b"zz\n")
        advance(app, 1.2)
        self.assertLessEqual(set("".join(screen_rows(app))), {"z", " "})
        self._write(b"")
        advance(app, 1.2)
        self.assertEqual(app._alpha(), rain.CHARSETS[0][2])
        self.assertEqual(len(screen_rows(app)), 8)

    def test_edited_file_is_read_again(self):
        """BUG (#24): any file that got longer is treated as appended to."""
        for new in (b"zero\none\ntwo\n", b"something else, and longer\n"):
            self._write(b"one\ntwo\n")
            live = rain.LiveText(self.path)
            self._write(new)
            self.assertEqual(self._lines(live), new.decode().splitlines())
            os.remove(self.path)
            self._lines(live)
            self._write(b"deleted and written again, longer\n")
            self.assertEqual(self._lines(live), ["deleted and written again, longer"])

    def test_finished_line_replaces_the_unfinished_one(self):
        """BUG (#25): the first half of the line and the whole line are kept."""
        self._write(b"one\nhal")
        live = rain.LiveText(self.path)
        self.assertEqual(list(live.lines), ["one", "hal"])
        self._write(b"f line\n", "ab")
        self.assertEqual(self._lines(live), ["one", "half line"])

    def test_remembered_file_is_found_from_another_folder(self):
        """BUG (#26): a relative path is remembered as typed."""
        self._write(b"hello\n")
        settings = os.path.join(self.folder, "settings.json")
        app = make_app(20, 8)
        app.settings_file = settings
        start = os.getcwd()
        try:
            os.chdir(self.folder)
            app.set_effect("source", "app.log")
            app.save_changes()
        finally:
            os.chdir(start)
        source = rain.load_effects(rain.effects_file(settings))["source"]
        self.assertTrue(os.path.isfile(source), source)

    def test_text_is_readable_when_the_rain_moves_left(self):
        """BUG (#27): the first letter is drawn first, which mirrors the line."""
        self._write(b"HELLO\n")
        for direction in ("right", "left"):
            app = make_app(30, 8)
            app.set_effect("source", self.path)
            app.set_effect("direction", direction)
            advance(app, 3.0)
            rows = screen_rows(app)
            self.assertTrue(any("HELLO" in row for row in rows), direction)
            self.assertFalse(any("OLLEH" in row for row in rows), direction)


class TestEffectsFile(unittest.TestCase):

    harness = TestMainCli.harness

    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.settings = os.path.join(folder.name, "settings.json")
        self.path = rain.effects_file(self.settings)

    def _main(self, args=()):
        with self.harness() as (created, _calls, _out):
            self.assertEqual(rain.main(list(args), settings_file=self.settings), 0)
        return created[0]

    def _write(self, data):
        with open(self.path, "wb") as f:
            f.write(data)

    def test_changes_are_remembered_and_others_kept(self):
        app = make_app(20, 8)
        app.settings_file = self.settings
        app.handle_key("d")
        app.set_effect("message", ["A", "B"])
        app.save_changes()
        self.assertEqual(app.effects_changed, set())
        app.set_effect("direction", "up")
        app.set_effect("cycle", 30)
        app.save_changes()
        self.assertEqual(rain.load_effects(self.path), {
            "depth": True, "message": ["A", "B"], "direction": "up", "cycle": 30})
        again = self._main()
        self.assertEqual((again.depth, again.messages, again.direction, again.cycle),
                         (True, ["A", "B"], "up", 30))

    def test_command_line_applies_to_one_run_only(self):
        app = self._main(["--depth", "--glitch", "--direction", "left", "--message", "X",
                          "--timer", "5m", "--cycle", "9"])
        self.assertEqual((app.direction, app.messages, app.minutes), ("left", ["X"], 5))
        self.assertFalse(os.path.exists(self.path))

    def test_bad_values_and_files_are_skipped(self):
        for data in (b"", b"[]", b"{", b"\xff"):
            self._write(data)
            self.assertEqual(rain.load_effects(self.path), {})
        self._write(b'{"cycle": 3, "minutes": 0, "focus": true, "rest": NaN, "clock": 1,'
                    b' "direction": ["up"], "message": "x", "source": 5, "depth": true}')
        self.assertEqual(rain.load_effects(self.path), {"depth": True})

    def test_missing_live_text_file_is_forgiven_at_the_start(self):
        self._write(b'{"source": "no/such/file", "glitch": true}')
        app = self._main()
        self.assertIsNone(app.live)
        self.assertTrue(app.glitch)

    def test_read_error_while_saving_keeps_the_file(self):
        self._write(b'{"depth": true}')

        def locked(file, mode="r", *args, **kwargs):
            if "r" in mode:
                raise PermissionError("file is in use")
            return open(file, mode, *args, **kwargs)

        with mock.patch.object(rain, "open", locked, create=True):
            self.assertFalse(rain.save_effects(self.path, {"glitch": True}))
        self.assertEqual(rain.load_effects(self.path), {"depth": True})


class TestEffectOptions(unittest.TestCase):

    harness = TestMainCli.harness
    _main = TestMainCli._main

    def test_messages_from_the_command_line_and_a_file(self):
        with tempfile.TemporaryDirectory() as folder:
            path = os.path.join(folder, "m.txt")
            with open(path, "wb") as f:
                f.write(b"\xef\xbb\xbfTWO\r\n\r\n THREE  x \n")
            app = self._main(["--message", "ONE", "--messages", path])[1][0]
            self.assertEqual(app.messages, ["ONE", "TWO", "THREE x"])
            with open(path, "wb") as f:
                f.write(b"\n")
            with self.assertRaises(SystemExit):
                self._main(["--messages", path])

    def test_modes(self):
        app = self._main(["--pomodoro", "50/10", "--ripples", "--direction=up"])[1][0]
        self.assertEqual((app._timer_label(), app.timer_left), ("FOCUS 1/4", 3000.0))
        self.assertTrue(app.ripples)
        self.assertEqual(app.direction, "up")
        self.assertEqual(len(app.drops), 80)
        self.assertEqual(len(self._main(["--direction", "left"])[1][0].drops), 24)

    def test_bad_values_are_rejected(self):
        for args in (["--direction", "north"], ["--source", "no/such/file"],
                     ["--messages", "no/such/file"], ["--timer", "x"],
                     ["--pomodoro", "x"], ["--glitch=1"], ["--ripples="]):
            with self.subTest(args=args), self.assertRaises(SystemExit):
                self._main(args)


@unittest.skipUnless(rain.IS_WIN, "Windows-only msvcrt key reader test")
class TestTypingAGrave(unittest.TestCase):

    def test_a_grave_can_be_typed(self):
        """BUG (#29): a typed a-grave looks like the prefix of an arrow key and
        is dropped, so it is missing from a message."""
        fake = RealisticMsvcrt()
        with mock.patch.object(rain, "msvcrt", fake, create=True):
            for key in ("t", "\xe0", "\xe0M"):
                fake.press(key)
            self.assertEqual(rain.read_keys(), ["t", "\xe0", "RIGHT"])


# ===========================================================================
# Key bar on the bottom row
# ===========================================================================
def bar_app(keys=(), cols=90, rows=24):
    app = make_app(cols, rows)
    app.keybar = True
    for key in keys:
        app.handle_key(key)
    return app


def bar_text(app):
    app.invalidate()
    return screen_rows(app)[-1].strip()


def click_bar(app, label):
    """Click the first letter of a label on the bar."""
    app.invalidate()
    column = screen_rows(app)[-1].index(label)
    return app.handle_key(("CLICK", column, app.rows - 1))


class TestKeyBar(unittest.TestCase):

    harness = TestMainCli.harness

    def _main(self, args, settings=None):
        with self.harness() as (created, _calls, _out):
            self.assertEqual(rain.main(list(args), settings_file=settings), 0)
        return created[0]

    def test_shows_the_keys_that_work_now(self):
        menu = "Up/Down move  Left/Right change  Tab page  M close  K hide  Q quit"
        for keys, text in (
                ("", "M menu  R shuffle  P pause  C clock  D depth  G glitch  T type  K hide  Q quit"),
                ("p", "M menu  R shuffle  P resume  C clock  D depth  G glitch  T type  K hide  Q quit"),
                ("m", menu), ("t\t", menu), ("m\t\t\r", "Enter save  Esc cancel"),
                ("t", "Any key ripple  Tab menu  Esc leave")):
            self.assertEqual(bar_text(bar_app(keys)), text, repr(keys))

    def test_less_important_keys_go_first_when_it_is_narrow(self):
        for cols, text in ((60, "M menu  R shuffle  P pause  C clock  T type  K hide  Q quit"),
                           (40, "M menu  P pause  K hide  Q quit"), (20, "M menu  Q quit"),
                           (12, "M menu  Q q")):
            self.assertEqual(bar_text(bar_app(cols=cols)), text, cols)

    def test_keys_of_options_that_are_on_are_highlighted(self):
        app = bar_app("dp")
        cells = app.build_bar()
        names = {app.bar_keys[c]: cells[23, c][1] for c in sorted(app.bar_keys, reverse=True)}
        self.assertEqual({key for key, style in names.items() if style == rain.BOX_SELECTED},
                         {"d", "p"})

    def test_clicking_a_label_does_what_its_key_does(self):
        app = bar_app()
        for label in ("C clock", "D depth", "G glitch", "P pause", "T type"):
            self.assertTrue(click_bar(app, label))
        self.assertTrue(app.clock and app.depth and app.glitch and app.paused and app.ripples)
        click_bar(app, "Tab menu")
        click_bar(app, "Tab page")
        self.assertEqual((app.menu_open, app.page), (True, 1))
        click_bar(app, "Tab page")
        type_text(app, "\rHi")
        click_bar(app, "Enter save")
        self.assertEqual(app.messages, ["Hi"])
        type_text(app, "\rX")
        click_bar(app, "Esc cancel")
        self.assertEqual((app.messages, app.editing), (["Hi"], None))
        click_bar(app, "M close")
        click_bar(app, "Esc leave")
        self.assertFalse(app.menu_open or app.ripples)
        self.assertFalse(click_bar(app, "Q quit"))

    def test_clicking_beside_the_labels_does_nothing(self):
        app = bar_app()
        app.build_bar()
        for column in set(range(90)) - set(app.bar_keys):
            self.assertTrue(app.handle_key(("CLICK", column, 23)))
        self.assertEqual((app.menu_open, app.paused, app.changed, app.effects_changed),
                         (False, False, set(), set()))

    def test_hidden_bar_shows_rain_and_takes_no_clicks(self):
        for app in (bar_app("k"), bar_app(rows=4), bar_app()):
            app.screensaver = app.rows == 24 and app.keybar
            self.assertEqual(app.build_bar(), {})
            self.assertEqual(app.bar_keys, {})
            vt = VirtualTerminal(app.cols, app.rows)
            vt.feed(app.draw())
            self.assertEqual(vt.cells, expected_screen(app))
        app = bar_app()
        click_bar(app, "K hide")
        app.handle_key(("CLICK", 1, 23))       # where "M menu" was
        self.assertFalse(app.menu_open)

    def test_menu_goes_before_the_bar(self):
        for rows in range(5, 24):
            app = bar_app("m", rows=rows)
            app.build_menu()
            bottom = app.menu_rect[0] + app.menu_rect[2]
            self.assertEqual(bool(app.build_bar()), bottom < rows, rows)

    def test_screen_is_right_after_switching_and_resizing(self):
        app = bar_app(cols=50, rows=18)
        vt = VirtualTerminal(50, 18)
        vt.feed(app.draw())
        for key in ("k", "k", "m", "k", "k", "m", "t", "ESC", "g", "p", "p"):
            app.handle_key(key)
            app.update(0.05)
            vt.feed(app.draw())
            again = copy.copy(app)
            again.invalidate()
            full = VirtualTerminal(50, 18)
            full.feed(again.draw())
            self.assertEqual(vt.cells, full.cells, key)
        app.resize(20, 6)
        self.assertEqual(bar_text(app), "M menu  Q quit")

    def test_hiding_is_remembered_but_no_keys_is_not(self):
        with tempfile.TemporaryDirectory() as folder:
            settings = os.path.join(folder, "settings.json")
            app = self._main([], settings)
            self.assertTrue(app.keybar)
            self.assertFalse(self._main(["--no-keys"], settings).keybar)
            self.assertTrue(self._main([], settings).keybar)
            app.handle_key("K")
            app.save_changes()
            self.assertFalse(self._main([], settings).keybar)
        with self.assertRaises(SystemExit):
            self._main(["--no-keys=1"])

    def test_option_on_the_effects_page(self):
        app = bar_app("m\t7")
        self.assertIn("Key bar", "\n".join(menu_rows_as_text(app).values()))
        app.handle_key("\r")
        self.assertFalse(app.keybar)

    def test_bar_does_not_cover_the_message(self):
        """BUG: if the timer and the message need every row, the message is
        under the bar."""
        for keybar in (False, True):
            app = bar_app(cols=40, rows=5)
            app.keybar = keybar
            app.timer = "countdown"
            app.start_timer()
            app.set_messages(["HELLO"])
            advance(app, 8.0)
            # rain shows between the letters
            self.assertRegex("\n".join(screen_rows(app)), "H.E.L.L.O", f"key bar: {keybar}")


# ===========================================================================
# Short messages, arrow keys without the menu, undo shuffle, Esc twice
# ===========================================================================
def toast_app(keys=(), cols=90, rows=24):
    app = bar_app(cols=cols, rows=rows)
    app.toasts = True
    for key in keys:
        app.handle_key(key)
    return app


class TestToasts(unittest.TestCase):

    def test_main_turns_them_on(self):
        with TestMainCli.harness(self) as (created, _calls, _out):
            self.assertEqual(rain.main([]), 0)
        self.assertTrue(created[0].toasts)
        self.assertFalse(make_app().toasts)

    def test_keys_say_what_they_did(self):
        app = toast_app()
        for key, text in (("p", "Paused   P: resume"), ("P", "Resumed"),
                          ("c", "Clock on"), ("C", "Clock off"),
                          ("d", "Depth on"), ("D", "Depth off"),
                          ("g", "Glitches on"), ("G", "Glitches off"),
                          ("k", "Key bar hidden   K: show"), ("K", "Key bar on"),
                          ("t", "Typing mode on   Esc: leave"), ("ESC", "Typing mode off"),
                          ("u", "No shuffle to undo")):
            self.assertTrue(app.handle_key(key))
            self.assertEqual(app.toast, text, key)

    def test_shown_above_the_bar_or_on_the_bottom_row(self):
        app = toast_app("c")
        app.clock = False
        self.assertIn(" Clock on ", screen_rows(app)[-2])
        app.keybar = False
        app.invalidate()
        self.assertIn(" Clock on ", screen_rows(app)[-1])

    def test_disappears_in_time_also_while_paused(self):
        for key, seconds in (("g", rain.TOAST_TIME), ("p", rain.TOAST_LONG)):
            app = toast_app(key)
            app.tick_toast(seconds - 0.1)
            self.assertTrue(app.toast)
            app.tick_toast(0.2)
            self.assertEqual(app.toast, "")
        app = toast_app(cols=40, rows=10)
        frames = [["p"]] + [[]] * int(rain.TOAST_LONG * rain.FPS + 5) + [["q"]]
        TestRunLoop._run(self, frames, app=app)
        self.assertEqual((app.paused, app.toast), (True, ""))

    def test_still_screen_is_not_drawn_again(self):
        app = toast_app("p")
        self.assertTrue(app.draw())
        self.assertEqual(app.draw(), "")

    def test_never_covers_the_menu(self):
        for rows in range(3, 24):
            app = toast_app("gm", cols=60, rows=rows)
            menu = app.build_menu()
            self.assertFalse(set(app.build_toast(app.build_bar())) & set(menu), rows)

    def test_screen_is_right_at_every_size(self):
        for cols, rows in ((1, 1), (3, 2), (20, 5), (50, 18)):
            app = toast_app(cols=cols, rows=rows)
            vt = VirtualTerminal(cols, rows)
            for key in ("r", "k", "LEFT", "m", "g", "k", "m", "u", "p", "ESC", None):
                if key:
                    app.handle_key(key)
                else:
                    app.tick_toast(10.0)
                vt.feed(app.draw())
                again = copy.copy(app)
                again.invalidate()
                full = VirtualTerminal(cols, rows)
                full.feed(again.draw())
                self.assertEqual(vt.cells, full.cells, (cols, rows, key))


class TestQuickKeys(unittest.TestCase):

    def test_left_and_right_change_the_theme_and_wrap(self):
        app = toast_app()
        n = len(rain.THEMES)
        start = app.theme_idx
        app.handle_key("RIGHT")
        self.assertEqual(app.theme_idx, (start + 1) % n)
        self.assertEqual(app.toast, f"Theme: {rain.THEMES[app.theme_idx]['name']}")
        for _ in range(n + 1):
            app.handle_key("LEFT")
        self.assertEqual(app.theme_idx, start)
        self.assertEqual(app.changed, {"theme"})

    def test_up_is_faster_and_the_speed_stops_at_both_ends(self):
        app = toast_app()
        last = len(rain.SPEEDS) - 1
        before = app.speed_idx
        app.handle_key("UP")
        self.assertEqual(app.speed_idx, before + 1)
        for key, end, note in (("UP", last, "(fastest)"), ("DOWN", 0, "(slowest)")):
            for _ in range(last + 2):
                app.handle_key(key)
            self.assertEqual(app.speed_idx, end)
            self.assertIn(note, app.toast)
        self.assertEqual(app.changed, {"speed"})

    def test_menu_and_typing_mode_keep_their_own_arrow_keys(self):
        app = toast_app("m")
        app.handle_key("DOWN")
        self.assertEqual((app.menu_row, app.speed_idx), (1, 1))
        app = toast_app("t")
        theme = app.theme_idx
        app.handle_key("RIGHT")
        self.assertEqual(app.theme_idx, theme)


class TestUndoShuffle(unittest.TestCase):

    def test_steps_back_through_the_shuffles(self):
        app = toast_app()
        states = []
        for _ in range(4):
            states.append((app.theme_idx, app.charset_idx))
            app.handle_key("r")
        self.assertIn("U: undo", app.toast)
        for state in reversed(states):
            app.handle_key("u")
            self.assertEqual((app.theme_idx, app.charset_idx), state)
            self.assertIn("Back to", app.toast)
        app.handle_key("U")
        self.assertEqual((app.theme_idx, app.charset_idx), states[0])

    def test_only_the_last_shuffles_are_kept(self):
        app = toast_app("r" * (rain.MAX_UNDO + 5))
        self.assertEqual(len(app.undo), rain.MAX_UNDO)

    def test_undone_values_are_saved(self):
        with tempfile.TemporaryDirectory() as folder:
            app = toast_app()
            app.settings_file = os.path.join(folder, "settings.json")
            before = (app.theme_idx, app.charset_idx)
            app.handle_key("r")
            app.save_changes()
            app.handle_key("u")
            app.save_changes()
            saved = rain.load_settings(app.settings_file)
        self.assertEqual((saved["theme"], saved["charset"]), before)

    def test_bar_offers_it_only_when_there_is_something_to_undo(self):
        app = toast_app(cols=120)
        self.assertNotIn("U undo", bar_text(app))
        app.handle_key("r")
        click_bar(app, "U undo")
        self.assertFalse(app.undo)
        self.assertNotIn("U undo", bar_text(app))


class TestEscTwice(unittest.TestCase):

    def test_second_esc_quits(self):
        app = toast_app()
        self.assertTrue(app.handle_key("ESC"))
        self.assertEqual(app.toast, "Press Esc again to quit")
        self.assertFalse(app.handle_key("ESC"))

    def test_question_fits_narrow_terminals(self):
        for cols in range(17, 40):
            app = toast_app(["ESC"], cols=cols)
            self.assertIn(f" {app.toast} ", screen_rows(app)[-2], cols)

    def test_another_key_click_or_waiting_cancels(self):
        for key in ("x", "g", "LEFT", "m", ("CLICK", 3, 3), ("WHEEL", 1), None):
            app = toast_app(["ESC"])
            if key:
                self.assertTrue(app.handle_key(key))
                self.assertNotIn("quit", app.toast)
            else:
                app.tick_toast(rain.TOAST_LONG)
            if app.menu_open:
                app.handle_key("ESC")
            self.assertTrue(app.handle_key("ESC"), key)

    def test_leaving_the_menu_or_typing_mode_does_not_count(self):
        for key in ("m", "t"):
            app = toast_app([key, "ESC"])
            self.assertTrue(app.handle_key("ESC"), key)
            self.assertFalse(app.handle_key("ESC"), key)

    def test_other_ways_to_quit_need_no_second_press(self):
        for key in ("q", "Q", "\x03", "\x04"):
            self.assertFalse(toast_app().handle_key(key), repr(key))
        app = toast_app()
        app.screensaver = True
        self.assertFalse(app.handle_key("ESC"))


if __name__ == "__main__":
    unittest.main(verbosity=2)
