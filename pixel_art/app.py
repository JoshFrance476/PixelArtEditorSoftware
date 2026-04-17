import os
import time

import numpy as np
import pygame

from pixel_art.canvas import PixelCanvas
from pixel_art.renderer import CanvasRenderer
from pixel_art.panel import PalettePanel, WIDTH as PANEL_WIDTH
from ui.widgets.slider import Slider

ZOOM_MIN = 2
ZOOM_MAX = 24
BG_COLOR = (110, 110, 110)


class PixelArtApp:
    """Top-level coordinator for the pixel art program.

    Call tick(events) each frame. pygame.display.flip() is left to the caller.
    """

    def __init__(self, screen, fonts, canvas_rows=64, canvas_cols=64, zoom=8):
        self.screen = screen
        self.fonts = fonts

        self.canvas = PixelCanvas(canvas_rows, canvas_cols)
        self.renderer = CanvasRenderer(self.canvas, zoom=zoom)
        self.panel = PalettePanel(fonts, screen.get_height())

        self.panel.clear_btn.action    = self._clear_canvas
        self.panel.save_btn.action     = self._save_canvas
        self.panel.save_bin_btn.action = self._save_canvas_binary
        self.panel.load_bin_btn.action = self._load_canvas_binary

        self._recalc_canvas_pos()

        self._painting = False
        self._erasing  = False
        self._dragged_slider = None
        self._last_cell = None

        # Marquee selection state
        self._marquee_state = "idle"   # "idle" | "drawing" | "selected" | "moving"
        self._sel_r1 = self._sel_c1 = 0
        self._sel_r2 = self._sel_c2 = 0   # inclusive canvas coords
        self._sel_pixels = None            # (h, w, 3) uint8 lifted pixels, or None
        self._drag_start_cell  = None      # (row, col) where drag began
        self._drag_anchor_tl   = None      # (r1, c1) of selection at move drag start

    def tick(self, events):
        for event in events:
            if event.type == pygame.QUIT:
                pygame.quit()
                raise SystemExit
            self._handle_event(event)
        self._render()

    def _handle_event(self, event):
        if event.type == pygame.MOUSEBUTTONDOWN:
            self._on_mouse_down(event)
        elif event.type == pygame.MOUSEBUTTONUP:
            self._on_mouse_up(event)
        elif event.type == pygame.MOUSEMOTION:
            self._on_mouse_motion(event)
        elif event.type == pygame.MOUSEWHEEL:
            self._adjust_zoom(event.y)
        elif event.type == pygame.KEYDOWN:
            if event.key == pygame.K_s and (event.mod & pygame.KMOD_CTRL) and (event.mod & pygame.KMOD_SHIFT):
                self._save_canvas_binary()
            elif event.key == pygame.K_s and (event.mod & pygame.KMOD_CTRL):
                self._save_canvas()
            elif event.key == pygame.K_o and (event.mod & pygame.KMOD_CTRL):
                self._load_canvas_binary()
            elif event.key == pygame.K_e:
                self.panel._set_tool("pick")
            elif event.key in (pygame.K_EQUALS, pygame.K_PLUS):
                self._adjust_zoom(1)
            elif event.key == pygame.K_MINUS:
                self._adjust_zoom(-1)
            elif event.key in (pygame.K_DELETE, pygame.K_BACKSPACE):
                self._clear_canvas()
        elif event.type == pygame.VIDEORESIZE:
            self.panel.screen_height = event.h
            self._recalc_canvas_pos()

    def _on_mouse_down(self, event):
        if event.button == 1:
            component = self.panel.get_clicked_component(event.pos)
            if component is not None:
                prev_tool = self.panel.tool
                component.is_clicked(event)
                if prev_tool == "marquee" and self.panel.tool != "marquee":
                    self._commit_selection()
                self._dragged_slider = component if isinstance(component, Slider) else None
            elif self.renderer.is_on_canvas(*event.pos, self.canvas_x, self.canvas_y):
                if self.panel.tool == "pick":
                    self._pick_colour_at(event.pos)
                elif self.panel.tool == "marquee":
                    self._marquee_down(event.pos)
                else:
                    self._painting = True
                    self._last_cell = None
                    self._paint_at(event.pos, initial=True)
            elif self.panel.tool == "marquee" and self._marquee_state in ("selected", "moving"):
                # Clicked off canvas while selection exists — commit and deselect
                self._commit_selection()
        elif event.button == 3:
            if self.renderer.is_on_canvas(*event.pos, self.canvas_x, self.canvas_y):
                if self.panel.tool == "marquee":
                    self._commit_selection()
                else:
                    self._erasing = True
                    self._last_cell = None
                    self._erase_at(event.pos)

    def _on_mouse_up(self, event):
        if event.button == 1:
            if self._dragged_slider:
                self._dragged_slider.stop_drag()
                self._dragged_slider = None
            elif self.panel.tool == "marquee":
                self._marquee_up()
            self._painting = False
            self._last_cell = None
        elif event.button == 3:
            self._erasing = False
            self._last_cell = None

    def _on_mouse_motion(self, event):
        if self._dragged_slider:
            self._dragged_slider.is_dragged(event)
        elif self.panel.tool == "marquee" and self._marquee_state in ("drawing", "moving"):
            self._marquee_motion(event.pos)
        elif self._painting:
            self._paint_at(event.pos, initial=False)
        elif self._erasing:
            self._erase_at(event.pos)

    def _paint_at(self, screen_pos, initial=False):
        row, col = self.renderer.screen_to_canvas(*screen_pos, self.canvas_x, self.canvas_y)
        if not self.canvas.is_valid(row, col):
            return

        tool = self.panel.tool

        if tool == "fill":
            if not initial:
                return
            color = np.array(self.panel.get_current_rgb(), dtype=np.uint8)
            self.canvas.flood_fill(row, col, color)
            self.renderer.mark_dirty()
            return

        if (row, col) == self._last_cell:
            return
        self._last_cell = (row, col)

        radius = self.panel.get_brush_radius()
        if tool == "erase":
            self.canvas.paint_brush(row, col, np.array([255, 255, 255], dtype=np.uint8), radius)
        else:
            color = np.array(self.panel.get_current_rgb(), dtype=np.uint8)
            self.canvas.paint_brush(row, col, color, radius)
        self.renderer.mark_dirty()

    def _erase_at(self, screen_pos):
        row, col = self.renderer.screen_to_canvas(*screen_pos, self.canvas_x, self.canvas_y)
        if not self.canvas.is_valid(row, col) or (row, col) == self._last_cell:
            return
        self._last_cell = (row, col)
        self.canvas.paint_brush(row, col, np.array([255, 255, 255], dtype=np.uint8), self.panel.get_brush_radius())
        self.renderer.mark_dirty()

    def _pick_colour_at(self, screen_pos):
        row, col = self.renderer.screen_to_canvas(*screen_pos, self.canvas_x, self.canvas_y)
        if not self.canvas.is_valid(row, col):
            return
        r, g, b = (int(v) for v in self.canvas.pixels[row, col])
        self.panel.pick_colour(r, g, b)
        self.panel._set_tool("brush")

    # ------------------------------------------------------------------
    # Marquee tool
    # ------------------------------------------------------------------

    def _marquee_down(self, screen_pos):
        row, col = self.renderer.screen_to_canvas(*screen_pos, self.canvas_x, self.canvas_y)

        if self._marquee_state in ("selected", "moving"):
            if self._sel_contains(row, col):
                if self._marquee_state == "selected":
                    self._lift_selection()
                    self._marquee_state = "moving"
                    self._drag_start_cell = (row, col)
                    self._drag_anchor_tl  = (self._sel_r1, self._sel_c1)
                # already moving — ignore extra clicks
            else:
                self._commit_selection()
                # start a fresh selection
                self._marquee_state = "drawing"
                self._sel_r1 = self._sel_r2 = row
                self._sel_c1 = self._sel_c2 = col
                self._drag_start_cell = (row, col)
        else:
            self._marquee_state = "drawing"
            self._sel_r1 = self._sel_r2 = row
            self._sel_c1 = self._sel_c2 = col
            self._drag_start_cell = (row, col)

    def _marquee_motion(self, screen_pos):
        row, col = self.renderer.screen_to_canvas(*screen_pos, self.canvas_x, self.canvas_y)

        if self._marquee_state == "drawing":
            row = max(0, min(self.canvas.rows - 1, row))
            col = max(0, min(self.canvas.cols - 1, col))
            sr, sc = self._drag_start_cell
            self._sel_r1 = min(sr, row)
            self._sel_c1 = min(sc, col)
            self._sel_r2 = max(sr, row)
            self._sel_c2 = max(sc, col)

        elif self._marquee_state == "moving":
            dr = row - self._drag_start_cell[0]
            dc = col - self._drag_start_cell[1]
            ar1, ac1 = self._drag_anchor_tl
            sel_h, sel_w = self._sel_pixels.shape[:2]
            self._sel_r1 = ar1 + dr
            self._sel_c1 = ac1 + dc
            self._sel_r2 = self._sel_r1 + sel_h - 1
            self._sel_c2 = self._sel_c1 + sel_w - 1

    def _marquee_up(self):
        if self._marquee_state == "drawing":
            # A single-pixel drag still counts as a valid 1×1 selection
            self._marquee_state = "selected"
        elif self._marquee_state == "moving":
            self._marquee_state = "selected"

    def _sel_contains(self, row, col):
        return (self._sel_r1 <= row <= self._sel_r2 and
                self._sel_c1 <= col <= self._sel_c2)

    def _lift_selection(self):
        """Copy pixels out of canvas into floating buffer; blank the source area."""
        self._sel_pixels = self.canvas.pixels[
            self._sel_r1:self._sel_r2 + 1,
            self._sel_c1:self._sel_c2 + 1,
        ].copy()
        self.canvas.pixels[
            self._sel_r1:self._sel_r2 + 1,
            self._sel_c1:self._sel_c2 + 1,
        ] = 255
        self.renderer.mark_dirty()

    def _commit_selection(self):
        """Stamp floating pixels back onto canvas and reset to idle."""
        if self._sel_pixels is not None:
            sel_h, sel_w = self._sel_pixels.shape[:2]
            for i in range(sel_h):
                for j in range(sel_w):
                    cr = self._sel_r1 + i
                    cc = self._sel_c1 + j
                    if self.canvas.is_valid(cr, cc):
                        self.canvas.pixels[cr, cc] = self._sel_pixels[i, j]
            self._sel_pixels = None
            self.renderer.mark_dirty()
        self._marquee_state = "idle"

    def _delete_selection(self):
        """Erase the selected region. Discards floating pixels if mid-move."""
        if self._sel_pixels is not None:
            self._sel_pixels = None          # already erased from canvas on lift
        else:
            r1 = max(0, self._sel_r1);  c1 = max(0, self._sel_c1)
            r2 = min(self.canvas.rows - 1, self._sel_r2)
            c2 = min(self.canvas.cols - 1, self._sel_c2)
            self.canvas.pixels[r1:r2 + 1, c1:c2 + 1] = 255
            self.renderer.mark_dirty()
        self._marquee_state = "idle"

    def _clear_canvas(self):
        self.canvas.clear()
        self.renderer.mark_dirty()

    def _save_canvas(self):
        output_dir = "pixel_art_output"
        os.makedirs(output_dir, exist_ok=True)
        filename = f"drawing_{int(time.time())}.png"
        path = os.path.join(output_dir, filename)
        surf = pygame.surfarray.make_surface(self.canvas.pixels.swapaxes(0, 1))
        pygame.image.save(surf, path)
        print(f"Saved: {path}")

    def _save_canvas_binary(self):
        output_dir = "pixel_art_output"
        os.makedirs(output_dir, exist_ok=True)
        filename = f"drawing_{int(time.time())}.npy"
        path = os.path.join(output_dir, filename)
        np.save(path, self.canvas.pixels)
        print(f"Saved binary: {path}")

    def _load_canvas_binary(self):
        import tkinter as tk
        from tkinter import filedialog
        root = tk.Tk()
        root.withdraw()
        path = filedialog.askopenfilename(
            title="Load Canvas",
            initialdir="pixel_art_output",
            filetypes=[("Canvas files", "*.npy"), ("All files", "*.*")],
        )
        root.destroy()
        if not path:
            return
        try:
            pixels = np.load(path)
        except Exception as e:
            print(f"Failed to load {path}: {e}")
            return
        if pixels.shape != self.canvas.pixels.shape or pixels.dtype != np.uint8:
            print(f"Incompatible canvas: expected shape {self.canvas.pixels.shape} uint8, got {pixels.shape} {pixels.dtype}")
            return
        self.canvas.pixels[:] = pixels
        self.renderer.mark_dirty()
        print(f"Loaded: {path}")

    def _adjust_zoom(self, delta):
        new_zoom = max(ZOOM_MIN, min(ZOOM_MAX, self.renderer.zoom + delta))
        if new_zoom != self.renderer.zoom:
            self.renderer.zoom = new_zoom
            self.renderer.mark_dirty()
            self._recalc_canvas_pos()

    def _recalc_canvas_pos(self):
        sw, sh = self.screen.get_size()
        canvas_area_w = sw - PANEL_WIDTH
        self.canvas_x = PANEL_WIDTH + max(0, (canvas_area_w - self.renderer.display_width) // 2)
        self.canvas_y = max(0, (sh - self.renderer.display_height) // 2)

    def _render(self):
        self.screen.fill(BG_COLOR)
        self.renderer.render(self.screen, self.canvas_x, self.canvas_y)
        self._draw_selection_overlay()
        self._draw_brush_cursor()
        self.panel.draw(self.screen)
        self._draw_status_bar()

    def _draw_selection_overlay(self):
        if self._marquee_state == "idle":
            return
        self._draw_floating_selection()
        self._draw_marching_ants()

    def _draw_floating_selection(self):
        if self._sel_pixels is None:
            return
        zoom = self.renderer.zoom
        sel_h, sel_w = self._sel_pixels.shape[:2]
        surf = pygame.surfarray.make_surface(self._sel_pixels.swapaxes(0, 1))
        scaled = pygame.transform.scale(surf, (sel_w * zoom, sel_h * zoom))
        blit_x = self.canvas_x + self._sel_c1 * zoom
        blit_y = self.canvas_y + self._sel_r1 * zoom
        canvas_rect = pygame.Rect(self.canvas_x, self.canvas_y,
                                   self.renderer.display_width, self.renderer.display_height)
        sel_rect = pygame.Rect(blit_x, blit_y, sel_w * zoom, sel_h * zoom)
        clip = canvas_rect.clip(sel_rect)
        if clip.width > 0 and clip.height > 0:
            self.screen.blit(scaled, clip, (clip.x - blit_x, clip.y - blit_y,
                                             clip.width, clip.height))

    def _draw_marching_ants(self):
        zoom = self.renderer.zoom
        # Screen coords of selection boundary
        x1 = self.canvas_x + self._sel_c1 * zoom
        y1 = self.canvas_y + self._sel_r1 * zoom
        x2 = self.canvas_x + (self._sel_c2 + 1) * zoom
        y2 = self.canvas_y + (self._sel_r2 + 1) * zoom
        # Clamp to canvas display so loops don't run off to infinity when moving off-canvas
        cx1 = self.canvas_x
        cy1 = self.canvas_y
        cx2 = self.canvas_x + self.renderer.display_width
        cy2 = self.canvas_y + self.renderer.display_height
        x1 = max(cx1, x1);  y1 = max(cy1, y1)
        x2 = min(cx2, x2);  y2 = min(cy2, y2)
        if x2 <= x1 or y2 <= y1:
            return

        # Solid black outline drawn first so dashes appear on top
        pygame.draw.rect(self.screen, (0, 0, 0), (x1, y1, x2 - x1, y2 - y1), 2)

        DASH = 8
        offset = (pygame.time.get_ticks() // 80) % (2 * DASH)

        def draw_h_dashes(y, xa, xb):
            x = xa
            while x < xb:
                phase = (x - xa + offset) % (2 * DASH)
                remaining = DASH - phase % DASH
                end = min(xb, x + remaining)
                if phase < DASH:
                    pygame.draw.line(self.screen, (255, 255, 255), (x, y), (end - 1, y), 1)
                x += remaining

        def draw_v_dashes(x, ya, yb):
            y = ya
            while y < yb:
                phase = (y - ya + offset) % (2 * DASH)
                remaining = DASH - phase % DASH
                end = min(yb, y + remaining)
                if phase < DASH:
                    pygame.draw.line(self.screen, (255, 255, 255), (x, y), (x, end - 1), 1)
                y += remaining

        draw_h_dashes(y1,     x1, x2 - 1)
        draw_h_dashes(y2 - 1, x1, x2 - 1)
        draw_v_dashes(x1,     y1, y2 - 1)
        draw_v_dashes(x2 - 1, y1, y2 - 1)

    def _draw_brush_cursor(self):
        if self.panel.tool not in ("brush", "erase", "pick"):
            return
        mouse_pos = pygame.mouse.get_pos()
        if not self.renderer.is_on_canvas(*mouse_pos, self.canvas_x, self.canvas_y):
            return

        if self.panel.tool == "pick":
            row, col = self.renderer.screen_to_canvas(*mouse_pos, self.canvas_x, self.canvas_y)
            zoom = self.renderer.zoom
            cx = self.canvas_x + col * zoom + zoom // 2
            cy = self.canvas_y + row * zoom + zoom // 2
            arm = max(8, zoom)
            pygame.draw.line(self.screen, (0, 0, 0),   (cx - arm, cy), (cx + arm, cy), 2)
            pygame.draw.line(self.screen, (0, 0, 0),   (cx, cy - arm), (cx, cy + arm), 2)
            pygame.draw.line(self.screen, (255, 255, 255), (cx - arm + 1, cy), (cx + arm - 1, cy), 1)
            pygame.draw.line(self.screen, (255, 255, 255), (cx, cy - arm + 1), (cx, cy + arm - 1), 1)
            return


        row, col = self.renderer.screen_to_canvas(*mouse_pos, self.canvas_x, self.canvas_y)
        zoom = self.renderer.zoom
        brush_radius = self.panel.get_brush_radius()

        affected = set()
        for dr in range(-brush_radius, brush_radius + 1):
            for dc in range(-brush_radius, brush_radius + 1):
                if dr * dr + dc * dc <= brush_radius * brush_radius:
                    affected.add((row + dr, col + dc))

        edges = []
        for (r, c) in affected:
            x0 = self.canvas_x + c * zoom
            y0 = self.canvas_y + r * zoom
            if (r - 1, c) not in affected:
                edges.append(((x0, y0), (x0 + zoom - 1, y0)))
            if (r + 1, c) not in affected:
                edges.append(((x0, y0 + zoom - 1), (x0 + zoom - 1, y0 + zoom - 1)))
            if (r, c - 1) not in affected:
                edges.append(((x0, y0), (x0, y0 + zoom - 1)))
            if (r, c + 1) not in affected:
                edges.append(((x0 + zoom - 1, y0), (x0 + zoom - 1, y0 + zoom - 1)))

        for p1, p2 in edges:
            pygame.draw.line(self.screen, (0, 0, 0), p1, p2, 1)

    def _draw_status_bar(self):
        text = f"Zoom: {self.renderer.zoom}x  Tool: {self.panel.tool}  Ctrl+S = PNG  Ctrl+Shift+S = .bin  Ctrl+O = load  E = pick  scroll = zoom"
        surf = self.fonts.small_font.render(text, True, (220, 220, 220))
        self.screen.blit(surf, (PANEL_WIDTH + 8, 6))
