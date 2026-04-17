"""
Pixel Art — standalone pixel art editor.

Run from the PixelArt project root:
    python main.py

Controls:
    Left-click + drag   Paint
    Right-click + drag  Erase
    Scroll wheel        Zoom in / out
    + / -               Zoom in / out
    Ctrl+S              Save PNG to pixel_art_output/
    Delete / Backspace  Clear canvas
"""

import pygame
import config
from pixel_art.app import PixelArtApp

CANVAS_ROWS  = 64
CANVAS_COLS  = 64
INITIAL_ZOOM = 8

SCREEN_W = 250 + CANVAS_COLS * INITIAL_ZOOM + 32
SCREEN_H = max(600, CANVAS_ROWS * INITIAL_ZOOM + 32)


class FontManager:
    def __init__(self):
        font_path = "assets/fonts/VCR_OSD_MONO_1.001.ttf"
        self.header     = pygame.font.Font(font_path, config.FONT_SIZE + 3)
        self.large_font = pygame.font.Font(font_path, config.FONT_SIZE)
        self.small_font = pygame.font.Font(font_path, config.FONT_SIZE - 3)


def main():
    pygame.init()
    screen = pygame.display.set_mode((SCREEN_W, SCREEN_H), pygame.RESIZABLE)
    pygame.display.set_caption("Pixel Art")

    fonts = FontManager()
    app = PixelArtApp(screen, fonts, CANVAS_ROWS, CANVAS_COLS, zoom=INITIAL_ZOOM)

    clock = pygame.time.Clock()

    while True:
        events = pygame.event.get()
        app.tick(events)
        pygame.display.flip()
        clock.tick(500)


if __name__ == "__main__":
    main()
