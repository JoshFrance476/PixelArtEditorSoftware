import colorsys
import numpy as np


def hsv2rgb(h, s, v):
    h = h / 360
    return tuple(round(i * 255) for i in colorsys.hsv_to_rgb(h, s, v))


def rgb2hsv(r, g, b):
    h, s, v = colorsys.rgb_to_hsv(r / 255.0, g / 255.0, b / 255.0)
    return int(round(h * 360)), int(round(s * 100)), int(round(v * 100))


def hsv_to_rgb_array(hsv_map):
    h = hsv_map[..., 0] / 60.0
    s = hsv_map[..., 1]
    v = hsv_map[..., 2]

    c = v * s
    x = c * (1 - np.abs(h % 2 - 1))
    m = v - c
    z = np.zeros_like(c)

    rgb = np.zeros(hsv_map.shape, dtype=np.float32)

    conds = [
        (0 <= h) & (h < 1), (1 <= h) & (h < 2), (2 <= h) & (h < 3),
        (3 <= h) & (h < 4), (4 <= h) & (h < 5), (5 <= h) & (h < 6),
    ]

    rgb[conds[0]] = np.stack([c, x, z], axis=-1)[conds[0]]
    rgb[conds[1]] = np.stack([x, c, z], axis=-1)[conds[1]]
    rgb[conds[2]] = np.stack([z, c, x], axis=-1)[conds[2]]
    rgb[conds[3]] = np.stack([z, x, c], axis=-1)[conds[3]]
    rgb[conds[4]] = np.stack([x, z, c], axis=-1)[conds[4]]
    rgb[conds[5]] = np.stack([c, z, x], axis=-1)[conds[5]]

    rgb += m[..., None]
    rgb = (rgb * 255).astype(np.uint8)
    return rgb


# Textured fill: each pixel gets one of these shade steps (0 = the chosen colour).
# The weights make the chosen colour the most common, with lighter/darker
# shades around it. Using a few fixed shades (instead of fully random colours)
# keeps the Canvas Colors panel to a handful of swatches.
TEXTURE_STEPS   = (-2, -1, 0, 1, 2)
TEXTURE_WEIGHTS = (1, 2, 3, 2, 1)
TEXTURE_V_STEP  = 0.12   # brightness change per step at level 1
TEXTURE_S_STEP  = 0.15   # fractional saturation change per step at level 1 (less when lighter)
TEXTURE_H_STEP  = 5      # hue shift in degrees per step at level 1


def texture_shades(r, g, b, level):
    """The shades a textured fill picks from, as (r, g, b) tuples matching
    TEXTURE_STEPS. level 0 gives the same colour five times; level 1 spans
    roughly +/-0.24 brightness with a small hue and saturation shift."""
    h, s, v = colorsys.rgb_to_hsv(r / 255.0, g / 255.0, b / 255.0)
    shades = []
    for step in TEXTURE_STEPS:
        t = step * level
        nh = (h * 360 + t * TEXTURE_H_STEP) % 360
        ns = min(1.0, max(0.0, s * (1 - t * TEXTURE_S_STEP)))   # greys stay grey
        nv = min(1.0, max(0.0, v + t * TEXTURE_V_STEP))
        shades.append(hsv2rgb(nh, ns, nv))
    return shades


# Each shade index repeated by its weight, so a uniform pick from this table
# gives the weighted distribution above.
_TEXTURE_LOOKUP = np.repeat(np.arange(len(TEXTURE_STEPS)), TEXTURE_WEIGHTS)


def texture_indices(rows, cols, seed):
    """Shade index (into TEXTURE_STEPS) for each (row, col) cell.

    It's a hash of the cell position and seed, so within one stroke (same
    seed) going back over a cell gives it the same shade instead of
    re-rolling it, and it only costs work for the cells being painted.
    """
    with np.errstate(over="ignore"):
        x = (np.asarray(rows, dtype=np.uint64) * np.uint64(0x9E3779B97F4A7C15)
             ^ np.asarray(cols, dtype=np.uint64) * np.uint64(0xC2B2AE3D27D4EB4F)
             ^ np.uint64(seed))
        # splitmix64 finaliser: mixes the bits so neighbouring cells look random
        x ^= x >> np.uint64(30)
        x *= np.uint64(0xBF58476D1CE4E5B9)
        x ^= x >> np.uint64(27)
        x *= np.uint64(0x94D049BB133111EB)
        x ^= x >> np.uint64(31)
    return _TEXTURE_LOOKUP[(x % np.uint64(len(_TEXTURE_LOOKUP))).astype(np.intp)]
