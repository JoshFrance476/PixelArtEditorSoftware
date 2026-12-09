import numpy as np
import pygame


class BrushSwatch:
    """Clickable button showing a brush's shape. Same widget protocol as
    PaletteSwatch: .width, .height, .left_padding, draw(), collide_with(), is_clicked()."""

    CELL = 30
    INNER = 22      # icon area inside the button

    def __init__(self, brush, action, left_padding=0):
        self.brush = brush
        self.action = action
        self.width = self.CELL
        self.height = self.CELL
        self.left_padding = left_padding
        self.top_padding = 0
        self.rect = None
        self.focused = False
        self._icon = self._make_icon(brush.icon_footprint())

    def _make_icon(self, footprint):
        h, w = footprint.shape
        surf = pygame.Surface((w, h))
        surf.fill((250, 250, 250))
        rgb = np.where(footprint.T[..., None], 30, 250).astype(np.uint8).repeat(3, axis=2)
        pygame.surfarray.blit_array(surf, rgb)
        scale = min(self.INNER / w, self.INNER / h)
        if scale >= 1:
            scale = int(scale)          # whole-pixel scaling keeps the icon crisp
        size = (max(1, round(w * scale)), max(1, round(h * scale)))
        return pygame.transform.scale(surf, size)

    def draw(self, screen, x, y):
        self.rect = pygame.Rect(x + 1, y + 1, self.CELL - 2, self.CELL - 2)
        pygame.draw.rect(screen, (250, 250, 250), self.rect)
        icon_rect = self._icon.get_rect(center=self.rect.center)
        screen.blit(self._icon, icon_rect)
        if self.focused:
            pygame.draw.rect(screen, (255, 220, 0), self.rect, 2)
        else:
            border = (40, 90, 200) if self.brush.custom else (60, 60, 60)
            pygame.draw.rect(screen, border, self.rect, 1)

    def collide_with(self, mouse_pos):
        return self.rect is not None and self.rect.collidepoint(mouse_pos)

    def is_clicked(self, event):
        self.action()
