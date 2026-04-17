import pygame
import numpy as np


CHECKER_LIGHT = (210, 210, 210)
CHECKER_DARK = (170, 170, 170)


class CanvasRenderer:
    def __init__(self, canvas, zoom=8):
        self.canvas = canvas
        self.zoom = zoom
        self._surface = None
        self._dirty = True

    @property
    def display_width(self):
        return self.canvas.cols * self.zoom

    @property
    def display_height(self):
        return self.canvas.rows * self.zoom

    def mark_dirty(self):
        self._dirty = True

    def render(self, screen, x, y):
        checker_size = self.zoom
        for row in range(self.canvas.rows):
            for col in range(self.canvas.cols):
                is_light = (row + col) % 2 == 0
                color = CHECKER_LIGHT if is_light else CHECKER_DARK
                pygame.draw.rect(
                    screen, color,
                    (x + col * checker_size, y + row * checker_size, checker_size, checker_size)
                )

        if self._dirty:
            self._rebuild_surface()

        screen.blit(self._surface, (x, y))
        pygame.draw.rect(screen, (40, 40, 40),
                         (x - 1, y - 1, self.display_width + 2, self.display_height + 2), 1)

    def _rebuild_surface(self):
        rgb = self.canvas.pixels
        surf = pygame.surfarray.make_surface(rgb.swapaxes(0, 1))
        self._surface = pygame.transform.scale(surf, (self.display_width, self.display_height))
        self._dirty = False

    def screen_to_canvas(self, screen_x, screen_y, canvas_x, canvas_y):
        rel_x = screen_x - canvas_x
        rel_y = screen_y - canvas_y
        col = int(rel_x // self.zoom)
        row = int(rel_y // self.zoom)
        return row, col

    def is_on_canvas(self, screen_x, screen_y, canvas_x, canvas_y):
        row, col = self.screen_to_canvas(screen_x, screen_y, canvas_x, canvas_y)
        return self.canvas.is_valid(row, col)
