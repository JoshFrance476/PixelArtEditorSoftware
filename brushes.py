"""Brush shapes: built-in presets that scale with Brush Size, plus custom
fixed-size shapes the user draws, saved to brushes.json.

A brush's footprint is a 2D bool array; its centre cell (h // 2, w // 2) is
the cell under the mouse.
"""

import json
import os

import numpy as np

BRUSH_FILE = "brushes.json"
MAX_CUSTOM_SIZE = 31


def _grid(radius):
    r = np.arange(-radius, radius + 1)
    return np.meshgrid(r, r, indexing="ij")   # dr, dc


# name -> rule on (dr, dc, radius); all are (2r+1) x (2r+1)
_PRESET_RULES = {
    "Round":      lambda dr, dc, r: dr * dr + dc * dc <= r * r,
    "Square":     lambda dr, dc, r: np.ones_like(dr, dtype=bool),
    "Diamond":    lambda dr, dc, r: np.abs(dr) + np.abs(dc) <= r,
    "Plus":       lambda dr, dc, r: (dr == 0) | (dc == 0),
    "Slash":      lambda dr, dc, r: dr == -dc,
    "Backslash":  lambda dr, dc, r: dr == dc,
    "Horizontal": lambda dr, dc, r: dr == 0,
    "Vertical":   lambda dr, dc, r: dc == 0,
}


class Brush:
    def __init__(self, name, mask=None, rule=None):
        self.name = name
        self.rule = rule                                   # presets
        self.mask = None if mask is None else np.array(mask, dtype=bool)   # custom
        if self.mask is not None and not self.mask.any():
            raise ValueError("a brush needs at least one cell")

    @property
    def custom(self):
        return self.mask is not None

    def footprint(self, radius):
        """Bool array of cells this brush covers. Presets scale with the
        radius; custom brushes are always their drawn size."""
        if self.custom:
            return self.mask
        dr, dc = _grid(radius)
        return self.rule(dr, dc, radius)

    def icon_footprint(self):
        """Shape to draw on the brush's button."""
        return self.mask if self.custom else self.footprint(3)


PRESETS = [Brush(name, rule=rule) for name, rule in _PRESET_RULES.items()]


def mask_to_rows(mask):
    return ["".join("#" if v else "." for v in row) for row in mask]


def rows_to_mask(rows):
    width = max(len(r) for r in rows)
    return np.array([[ch == "#" for ch in r.ljust(width, ".")] for r in rows], dtype=bool)


class BrushLibrary:
    """Presets followed by the user's custom brushes."""

    def __init__(self, path=BRUSH_FILE):
        self.path = os.path.abspath(path)
        self.custom = []
        self.load()

    @property
    def all(self):
        return PRESETS + self.custom

    def load(self):
        self.custom = []
        if not os.path.exists(self.path):
            return
        try:
            with open(self.path, encoding="utf-8") as f:
                data = json.load(f)
            for item in data.get("brushes", []):
                try:
                    self.custom.append(Brush(str(item["name"]), mask=rows_to_mask(item["rows"])))
                except (KeyError, ValueError, TypeError):
                    continue        # skip a damaged entry, keep the rest
        except (OSError, ValueError) as e:
            print(f"Couldn't read {self.path}: {e}")

    def save(self):
        data = {"brushes": [{"name": b.name, "rows": mask_to_rows(b.mask)} for b in self.custom]}
        try:
            with open(self.path, "w", encoding="utf-8") as f:
                json.dump(data, f, indent=2)
        except OSError as e:
            print(f"Couldn't save {self.path}: {e}")

    def unique_name(self, base="Brush"):
        names = {b.name for b in self.all}
        n = len(self.custom) + 1
        while f"{base} {n}" in names:
            n += 1
        return f"{base} {n}"

    def add(self, brush):
        self.custom.append(brush)
        self.save()

    def replace(self, old, new):
        self.custom[self.custom.index(old)] = new
        self.save()

    def remove(self, brush):
        self.custom.remove(brush)
        self.save()
