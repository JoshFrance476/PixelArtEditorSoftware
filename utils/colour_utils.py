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
