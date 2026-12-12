import math

import pygame


class CanvasRenderer:
    """Draws the flattened canvas at the current zoom.

    Only the cells inside the view are scaled up each time, so drawing cost
    depends on the window size, not on the canvas size or zoom level.
    """

    def __init__(self, canvas, zoom=8):
        self.canvas = canvas
        self.zoom = zoom
        self._small = None        # composite at 1 screen pixel per cell
        self._scaled = None       # visible part, scaled to the zoom
        self._scaled_key = None
        self._dirty = True
        self.version = 0          # bumps on every change; lets other views cache (layer thumbnails)

    @property
    def display_width(self):
        return int(round(self.canvas.cols * self.zoom))

    @property
    def display_height(self):
        return int(round(self.canvas.rows * self.zoom))

    def mark_dirty(self):
        self._dirty = True
        self.version += 1

    def visible_cells(self, x, y, view_rect):
        """(r0, r1, c0, c1) half-open cell range inside view_rect, or None."""
        z = self.zoom
        c0 = max(0, int(math.floor((view_rect.left - x) / z)))
        c1 = min(self.canvas.cols, int(math.ceil((view_rect.right - x) / z)))
        r0 = max(0, int(math.floor((view_rect.top - y) / z)))
        r1 = min(self.canvas.rows, int(math.ceil((view_rect.bottom - y) / z)))
        if c1 <= c0 or r1 <= r0:
            return None
        return r0, r1, c0, c1

    def render(self, screen, x, y, view_rect):
        if self._dirty or self._small is None or self._small.get_size() != (self.canvas.cols, self.canvas.rows):
            self._small = pygame.surfarray.make_surface(self.canvas.composite().swapaxes(0, 1))
            self._scaled_key = None
            self._dirty = False

        vis = self.visible_cells(x, y, view_rect)
        if vis is not None:
            r0, r1, c0, c1 = vis
            key = (self.version, self.zoom, vis)
            if key != self._scaled_key:
                sub = self._small.subsurface((c0, r0, c1 - c0, r1 - r0))
                size = (max(1, round((c1 - c0) * self.zoom)), max(1, round((r1 - r0) * self.zoom)))
                # Zoomed out (several pixels per screen pixel): blend them so the
                # picture reads as a whole; zoomed in: keep hard pixel edges
                scale = pygame.transform.smoothscale if self.zoom < 1 else pygame.transform.scale
                self._scaled = scale(sub, size)
                self._scaled_key = key
            screen.blit(self._scaled, (round(x + c0 * self.zoom), round(y + r0 * self.zoom)))

        pygame.draw.rect(screen, (40, 40, 40),
                         (x - 1, y - 1, self.display_width + 2, self.display_height + 2), 1)

    def screen_to_canvas(self, screen_x, screen_y, canvas_x, canvas_y):
        rel_x = screen_x - canvas_x
        rel_y = screen_y - canvas_y
        col = int(rel_x // self.zoom)
        row = int(rel_y // self.zoom)
        return row, col

    def is_on_canvas(self, screen_x, screen_y, canvas_x, canvas_y):
        row, col = self.screen_to_canvas(screen_x, screen_y, canvas_x, canvas_y)
        return self.canvas.is_valid(row, col)
