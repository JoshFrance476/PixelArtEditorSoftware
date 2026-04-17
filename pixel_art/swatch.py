import pygame
from utils.colour_utils import hsv2rgb


class PaletteSwatch:
    """Clickable colour swatch for the palette panel.

    Fits the component_list widget protocol used by the sidebar draw loop:
    has .width, .height, .left_padding, .top_padding, draw(), collide_with(), is_clicked().
    """

    CELL = 30
    PAD = 1
    _next_id = 0

    def __init__(self, h, s, v, action, left_padding=0, top_padding=0):
        self.h = h
        self.s = s
        self.v = v
        self.action = action
        self.swatch_id = PaletteSwatch._next_id
        PaletteSwatch._next_id += 1
        self.width = self.CELL
        self.height = self.CELL + top_padding
        self.left_padding = left_padding
        self.top_padding = top_padding
        self.rect = None
        self.focused = False

    def draw(self, screen, x, y):
        draw_x = x + self.PAD
        draw_y = y + self.top_padding + self.PAD
        draw_w = self.CELL - self.PAD * 2
        draw_h = self.CELL - self.PAD * 2
        self.rect = pygame.Rect(draw_x, draw_y, draw_w, draw_h)
        r, g, b = hsv2rgb(self.h, self.s, self.v)
        pygame.draw.rect(screen, (r, g, b), self.rect)
        border_color = (255, 220, 0) if self.focused else (60, 60, 60)
        border_width = 2 if self.focused else 1
        pygame.draw.rect(screen, border_color, self.rect, border_width)

    def collide_with(self, mouse_pos):
        return self.rect is not None and self.rect.collidepoint(mouse_pos)

    def is_clicked(self, event):
        self.action()
