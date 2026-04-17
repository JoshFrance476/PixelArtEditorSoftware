import numpy as np


NO_SWATCH = -1


class PixelCanvas:
    def __init__(self, rows=64, cols=64):
        self.rows = rows
        self.cols = cols
        self.pixels = np.full((rows, cols, 3), 255, dtype=np.uint8)  # white background
        self.swatch_ids = np.full((rows, cols), NO_SWATCH, dtype=np.int32)

    def paint_brush(self, row, col, color, radius, swatch_id=NO_SWATCH):
        r_min = max(0, row - radius)
        r_max = min(self.rows, row + radius + 1)
        c_min = max(0, col - radius)
        c_max = min(self.cols, col + radius + 1)
        for r in range(r_min, r_max):
            for c in range(c_min, c_max):
                if (r - row) ** 2 + (c - col) ** 2 <= radius * radius:
                    self.pixels[r, c] = color
                    self.swatch_ids[r, c] = swatch_id

    def flood_fill(self, row, col, color, swatch_id=NO_SWATCH):
        target = self.pixels[row, col].copy()
        if np.array_equal(target, color):
            return
        stack = [(row, col)]
        visited = set()
        while stack:
            r, c = stack.pop()
            if (r, c) in visited:
                continue
            if r < 0 or r >= self.rows or c < 0 or c >= self.cols:
                continue
            if not np.array_equal(self.pixels[r, c], target):
                continue
            visited.add((r, c))
            self.pixels[r, c] = color
            self.swatch_ids[r, c] = swatch_id
            stack.extend([(r + 1, c), (r - 1, c), (r, c + 1), (r, c - 1)])

    def clear(self):
        self.pixels[:] = 255
        self.swatch_ids[:] = NO_SWATCH

    def is_valid(self, row, col):
        return 0 <= row < self.rows and 0 <= col < self.cols
