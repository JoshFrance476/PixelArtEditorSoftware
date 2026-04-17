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
        self.panel.on_palette_colour_changed = self._replace_canvas_colour
        self.panel.on_canvas_colour_selected = self._on_canvas_colour_selected

        self._recalc_canvas_pos()

        self._canvas_slots = []   # [{'id': int, 'rgb': tuple, 'mask': np.ndarray}, ...]
        self._next_slot_id = 0
        self._active_slot_id = None

        self._painting = False
        self._erasing  = False
        self._dragged_slider = None
        self._last_cell = None

        # Marquee selection state
        # States: "idle" | "drawing" | "removing" | "selected" | "moving"
        # _sel_mask is None iff state is "idle" or "moving".
        # _sel_pixels/_sel_rel_mask are set only during "moving".
        self._marquee_state   = "idle"
        self._sel_r1 = self._sel_c1 = 0
        self._sel_r2 = self._sel_c2 = 0    # bounding box (inclusive)
        self._sel_mask     = None           # (rows, cols) bool — persistent selection mask
        self._sel_rel_mask = None           # (h, w) bool — mask within bounding box during move
        self._sel_pixels   = None           # (h, w, 3) uint8 lifted pixels during move
        self._sel_copy     = False          # True when Ctrl+drag (copy, not cut)
        self._sel_swatch_ids = None         # (h, w) int32 lifted swatch ids during move
        self._drag_start_cell = None
        self._drag_anchor_tl  = None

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
            elif event.key == pygame.K_ESCAPE:
                self._deselect()
            elif event.key in (pygame.K_DELETE, pygame.K_BACKSPACE):
                if self._sel_mask is not None or self._sel_pixels is not None:
                    self._delete_selection()
                else:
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
                # Switching away while mid-operation: finalize cleanly
                if prev_tool == "marquee" and self.panel.tool != "marquee":
                    self._finalize_marquee_state()
                self._dragged_slider = component if isinstance(component, Slider) else None
            elif self.renderer.is_on_canvas(*event.pos, self.canvas_x, self.canvas_y):
                if self.panel.tool == "pick":
                    self._pick_colour_at(event.pos)
                elif self.panel.tool == "marquee":
                    self._marquee_left_down(event.pos)
                else:
                    self._painting = True
                    self._last_cell = None
                    self._paint_at(event.pos, initial=True)
            # Off-canvas clicks do nothing to the selection
        elif event.button == 3:
            if self.panel.is_on_panel(event.pos):
                self.panel.handle_right_click(event.pos)
            elif self.renderer.is_on_canvas(*event.pos, self.canvas_x, self.canvas_y):
                if self.panel.tool == "marquee":
                    self._marquee_right_down(event.pos)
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
            if self.panel.tool == "marquee" and self._marquee_state == "removing":
                self._finish_removing()
            else:
                self._erasing = False
                self._last_cell = None

    def _on_mouse_motion(self, event):
        if self._dragged_slider:
            self._dragged_slider.is_dragged(event)
        elif self.panel.tool == "marquee" and self._marquee_state in ("drawing", "removing", "moving"):
            self._marquee_motion(event.pos)
        elif self._painting:
            self._paint_at(event.pos, initial=False)
        elif self._erasing:
            self._erase_at(event.pos)

    # ------------------------------------------------------------------
    # Painting — constrained to selection mask when one is active
    # ------------------------------------------------------------------

    def _paint_at(self, screen_pos, initial=False):
        row, col = self.renderer.screen_to_canvas(*screen_pos, self.canvas_x, self.canvas_y)
        if not self.canvas.is_valid(row, col):
            return

        tool = self.panel.tool

        if tool == "fill":
            if not initial:
                return
            color = np.array(self.panel.get_current_rgb(), dtype=np.uint8)
            swatch_id = self.panel.get_active_swatch_id()
            if self._sel_mask is not None:
                old_pixels = self.canvas.pixels.copy()
                old_ids = self.canvas.swatch_ids.copy()
                self.canvas.flood_fill(row, col, color, swatch_id)
                self.canvas.pixels[~self._sel_mask] = old_pixels[~self._sel_mask]
                self.canvas.swatch_ids[~self._sel_mask] = old_ids[~self._sel_mask]
            else:
                self.canvas.flood_fill(row, col, color, swatch_id)
            self.renderer.mark_dirty()
            return

        if (row, col) == self._last_cell:
            return
        self._last_cell = (row, col)

        radius = self.panel.get_brush_radius()
        if tool == "erase":
            color = np.array([255, 255, 255], dtype=np.uint8)
            swatch_id = -1
        else:
            color = np.array(self.panel.get_current_rgb(), dtype=np.uint8)
            swatch_id = self.panel.get_active_swatch_id()

        if self._sel_mask is not None:
            self._paint_brush_masked(row, col, color, radius, swatch_id)
        else:
            self.canvas.paint_brush(row, col, color, radius, swatch_id)
        self.renderer.mark_dirty()

    def _erase_at(self, screen_pos):
        row, col = self.renderer.screen_to_canvas(*screen_pos, self.canvas_x, self.canvas_y)
        if not self.canvas.is_valid(row, col) or (row, col) == self._last_cell:
            return
        self._last_cell = (row, col)
        white = np.array([255, 255, 255], dtype=np.uint8)
        radius = self.panel.get_brush_radius()
        if self._sel_mask is not None:
            self._paint_brush_masked(row, col, white, radius, -1)
        else:
            self.canvas.paint_brush(row, col, white, radius, -1)
        self.renderer.mark_dirty()

    def _paint_brush_masked(self, row, col, color, radius, swatch_id=-1):
        """Paint brush circle onto canvas, touching only selected pixels."""
        for dr in range(-radius, radius + 1):
            for dc in range(-radius, radius + 1):
                if dr * dr + dc * dc <= radius * radius:
                    r, c = row + dr, col + dc
                    if self.canvas.is_valid(r, c) and self._sel_mask[r, c]:
                        self.canvas.pixels[r, c] = color
                        self.canvas.swatch_ids[r, c] = swatch_id

    def _pick_colour_at(self, screen_pos):
        row, col = self.renderer.screen_to_canvas(*screen_pos, self.canvas_x, self.canvas_y)
        if not self.canvas.is_valid(row, col):
            return
        r, g, b = (int(v) for v in self.canvas.pixels[row, col])
        self.panel.pick_colour(r, g, b)
        self.panel.select_canvas_colour_by_rgb(r, g, b)
        self.panel._set_tool("brush")

    # ------------------------------------------------------------------
    # Marquee tool
    # ------------------------------------------------------------------

    def _paint_selection_at(self, row, col):
        radius = self.panel.get_brush_radius()
        for dr in range(-radius, radius + 1):
            for dc in range(-radius, radius + 1):
                if dr * dr + dc * dc <= radius * radius:
                    r, c = row + dr, col + dc
                    if self.canvas.is_valid(r, c):
                        self._sel_mask[r, c] = True

    def _remove_selection_at(self, row, col):
        if self._sel_mask is None:
            return
        radius = self.panel.get_brush_radius()
        for dr in range(-radius, radius + 1):
            for dc in range(-radius, radius + 1):
                if dr * dr + dc * dc <= radius * radius:
                    r, c = row + dr, col + dc
                    if self.canvas.is_valid(r, c):
                        self._sel_mask[r, c] = False

    def _update_bounding_box(self):
        if self._sel_mask is None or not self._sel_mask.any():
            return
        rows_idx = np.where(self._sel_mask.any(axis=1))[0]
        cols_idx = np.where(self._sel_mask.any(axis=0))[0]
        self._sel_r1 = int(rows_idx[0])
        self._sel_r2 = int(rows_idx[-1])
        self._sel_c1 = int(cols_idx[0])
        self._sel_c2 = int(cols_idx[-1])

    def _marquee_left_down(self, screen_pos):
        row, col = self.renderer.screen_to_canvas(*screen_pos, self.canvas_x, self.canvas_y)

        if self._marquee_state == "selected":
            if self._sel_contains(row, col):
                # Click inside: start moving
                mods = pygame.key.get_mods()
                if mods & pygame.KMOD_CTRL:
                    self._copy_selection()
                    self._sel_copy = True
                else:
                    self._lift_selection()
                    self._sel_copy = False
                self._marquee_state = "moving"
                self._drag_start_cell = (row, col)
                self._drag_anchor_tl  = (self._sel_r1, self._sel_c1)
            else:
                # Click outside: add to existing selection
                self._marquee_state = "drawing"
                self._paint_selection_at(row, col)
        elif self._marquee_state == "idle":
            self._sel_mask = np.zeros((self.canvas.rows, self.canvas.cols), dtype=bool)
            self._marquee_state = "drawing"
            self._paint_selection_at(row, col)
        # "drawing", "removing": mouse is already held, ignore re-down
        # "moving": ignore

    def _marquee_right_down(self, screen_pos):
        row, col = self.renderer.screen_to_canvas(*screen_pos, self.canvas_x, self.canvas_y)
        if self._sel_mask is None:
            return
        self._marquee_state = "removing"
        self._remove_selection_at(row, col)

    def _marquee_motion(self, screen_pos):
        row, col = self.renderer.screen_to_canvas(*screen_pos, self.canvas_x, self.canvas_y)

        if self._marquee_state == "drawing":
            self._paint_selection_at(row, col)
        elif self._marquee_state == "removing":
            self._remove_selection_at(row, col)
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
            if self._sel_mask is not None and self._sel_mask.any():
                self._update_bounding_box()
                self._marquee_state = "selected"
            else:
                self._sel_mask = None
                self._marquee_state = "idle"
        elif self._marquee_state == "moving":
            self._finish_move()

    def _finish_removing(self):
        if self._sel_mask is not None and self._sel_mask.any():
            self._update_bounding_box()
            self._marquee_state = "selected"
        else:
            self._sel_mask = None
            self._marquee_state = "idle"

    def _finish_move(self):
        """Stamp the floating selection, update _sel_mask to its new position."""
        self._stamp_float()
        # Rebuild selection mask at the (possibly clipped) destination
        self._sel_mask = np.zeros((self.canvas.rows, self.canvas.cols), dtype=bool)
        if self._sel_rel_mask is not None:
            r1c = max(0, self._sel_r1);  c1c = max(0, self._sel_c1)
            r2c = min(self.canvas.rows - 1, self._sel_r2)
            c2c = min(self.canvas.cols - 1, self._sel_c2)
            if r2c >= r1c and c2c >= c1c:
                sr = r1c - self._sel_r1;  sc = c1c - self._sel_c1
                h  = r2c - r1c + 1;       w  = c2c - c1c + 1
                self._sel_mask[r1c:r2c + 1, c1c:c2c + 1] = \
                    self._sel_rel_mask[sr:sr + h, sc:sc + w]
        self._sel_pixels     = None
        self._sel_rel_mask   = None
        self._sel_swatch_ids = None
        self._sel_copy       = False
        if self._sel_mask.any():
            self._update_bounding_box()
            self._marquee_state = "selected"
        else:
            self._sel_mask = None
            self._marquee_state = "idle"

    def _finalize_marquee_state(self):
        """Bring any in-progress marquee op to a clean resting state."""
        if self._marquee_state == "moving":
            self._finish_move()
        elif self._marquee_state in ("drawing", "removing"):
            if self._sel_mask is not None and self._sel_mask.any():
                self._update_bounding_box()
                self._marquee_state = "selected"
            else:
                self._sel_mask = None
                self._marquee_state = "idle"

    def _sel_contains(self, row, col):
        if self._marquee_state in ("drawing", "selected", "removing"):
            if self._sel_mask is None or not self.canvas.is_valid(row, col):
                return False
            return bool(self._sel_mask[row, col])
        elif self._marquee_state == "moving":
            if self._sel_rel_mask is None:
                return False
            local_r = row - self._sel_r1
            local_c = col - self._sel_c1
            h, w = self._sel_rel_mask.shape
            if 0 <= local_r < h and 0 <= local_c < w:
                return bool(self._sel_rel_mask[local_r, local_c])
        return False

    def _stamp_float(self):
        """Write floating pixels to canvas. Does not touch state."""
        if self._sel_pixels is None or self._sel_rel_mask is None:
            return
        r1 = max(0, self._sel_r1);  c1 = max(0, self._sel_c1)
        r2 = min(self.canvas.rows - 1, self._sel_r2)
        c2 = min(self.canvas.cols - 1, self._sel_c2)
        if r2 >= r1 and c2 >= c1:
            sr = r1 - self._sel_r1;  sc = c1 - self._sel_c1
            h  = r2 - r1 + 1;        w  = c2 - c1 + 1
            dst  = self.canvas.pixels[r1:r2 + 1, c1:c2 + 1]
            src  = self._sel_pixels[sr:sr + h, sc:sc + w]
            mask = self._sel_rel_mask[sr:sr + h, sc:sc + w]
            dst[mask] = src[mask]
            if self._sel_swatch_ids is not None:
                dst_ids = self.canvas.swatch_ids[r1:r2 + 1, c1:c2 + 1]
                src_ids = self._sel_swatch_ids[sr:sr + h, sc:sc + w]
                dst_ids[mask] = src_ids[mask]
        self.renderer.mark_dirty()

    def _lift_selection(self):
        """Copy selected pixels into floating buffer; blank them on canvas."""
        r1, c1, r2, c2 = self._sel_r1, self._sel_c1, self._sel_r2, self._sel_c2
        self._sel_rel_mask   = self._sel_mask[r1:r2 + 1, c1:c2 + 1].copy()
        self._sel_pixels     = self.canvas.pixels[r1:r2 + 1, c1:c2 + 1].copy()
        self._sel_swatch_ids = self.canvas.swatch_ids[r1:r2 + 1, c1:c2 + 1].copy()
        canvas_slice = self.canvas.pixels[r1:r2 + 1, c1:c2 + 1]
        canvas_slice[self._sel_rel_mask] = 255
        self.canvas.swatch_ids[r1:r2 + 1, c1:c2 + 1][self._sel_rel_mask] = -1
        self._sel_mask = None
        self.renderer.mark_dirty()

    def _copy_selection(self):
        """Copy selected pixels into floating buffer WITHOUT erasing source."""
        r1, c1, r2, c2 = self._sel_r1, self._sel_c1, self._sel_r2, self._sel_c2
        self._sel_rel_mask   = self._sel_mask[r1:r2 + 1, c1:c2 + 1].copy()
        self._sel_pixels     = self.canvas.pixels[r1:r2 + 1, c1:c2 + 1].copy()
        self._sel_swatch_ids = self.canvas.swatch_ids[r1:r2 + 1, c1:c2 + 1].copy()
        self._sel_mask = None

    def _deselect(self):
        """Stamp any float, clear selection entirely, return to idle."""
        if self._sel_pixels is not None:
            self._stamp_float()
        self._sel_pixels     = None
        self._sel_rel_mask   = None
        self._sel_swatch_ids = None
        self._sel_mask       = None
        self._sel_copy       = False
        self._marquee_state  = "idle"

    def _delete_selection(self):
        """Erase the selected pixels and clear the selection."""
        if self._sel_pixels is not None:
            # During move: float is dropped (in move-mode source already blanked)
            self._sel_pixels     = None
            self._sel_rel_mask   = None
            self._sel_swatch_ids = None
        elif self._sel_mask is not None:
            self.canvas.pixels[self._sel_mask] = 255
            self.renderer.mark_dirty()
        self._sel_mask  = None
        self._sel_copy  = False
        self._marquee_state = "idle"

    def _on_canvas_colour_selected(self, slot_id, r, g, b):
        self._active_slot_id = slot_id

    def _replace_canvas_colour(self, old_rgb, new_rgb):
        old = np.array(old_rgb, dtype=np.uint8)
        colour_match = np.all(self.canvas.pixels == old, axis=-1)
        active_slot = next((s for s in self._canvas_slots if s['id'] == self._active_slot_id), None)
        mask = (active_slot['mask'] & colour_match) if active_slot is not None else colour_match
        if mask.any():
            self.canvas.pixels[mask] = new_rgb
            if active_slot is not None:
                active_slot['rgb'] = new_rgb
            self.renderer.mark_dirty()

    def _clear_canvas(self):
        self.canvas.clear()
        self._canvas_slots = []
        self._active_slot_id = None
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
            print(f"Incompatible canvas: expected shape {self.canvas.pixels.shape} uint8, "
                  f"got {pixels.shape} {pixels.dtype}")
            return
        self.canvas.pixels[:] = pixels
        self.canvas.swatch_ids[:] = -1
        self._canvas_slots = []
        self._active_slot_id = None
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

    # ------------------------------------------------------------------
    # Rendering
    # ------------------------------------------------------------------

    def _update_canvas_palette(self):
        white = np.array([255, 255, 255], dtype=np.uint8)

        # Trim each slot's mask to only pixels still showing that slot's colour
        for slot in self._canvas_slots:
            colour_arr = np.array(slot['rgb'], dtype=np.uint8)
            slot['mask'] &= np.all(self.canvas.pixels == colour_arr, axis=-1)

        # Drop slots whose pixels have all been erased or painted over
        self._canvas_slots = [s for s in self._canvas_slots if s['mask'].any()]

        # Find non-white pixels not yet belonging to any slot
        covered = np.zeros((self.canvas.rows, self.canvas.cols), dtype=bool)
        for slot in self._canvas_slots:
            covered |= slot['mask']
        non_white = ~np.all(self.canvas.pixels == white, axis=-1)
        uncovered = non_white & ~covered

        # Assign uncovered pixels to existing same-colour slots or create new ones
        if uncovered.any():
            for colour in np.unique(self.canvas.pixels[uncovered].reshape(-1, 3), axis=0):
                colour_tuple = tuple(map(int, colour))
                colour_arr = colour.astype(np.uint8)
                new_pixels = uncovered & np.all(self.canvas.pixels == colour_arr, axis=-1)
                existing = next((s for s in self._canvas_slots if s['rgb'] == colour_tuple), None)
                if existing is not None:
                    existing['mask'] |= new_pixels
                else:
                    self._canvas_slots.append({
                        'id':   self._next_slot_id,
                        'rgb':  colour_tuple,
                        'mask': new_pixels,
                    })
                    self._next_slot_id += 1

        self.panel.update_canvas_colours([(s['id'], s['rgb']) for s in self._canvas_slots])

    def _render(self):
        self._update_canvas_palette()
        self.screen.fill(BG_COLOR)
        self.renderer.render(self.screen, self.canvas_x, self.canvas_y)
        self._draw_selection_overlay()
        self.panel.update_hover(pygame.mouse.get_pos())
        self._draw_canvas_colour_highlight()
        self._draw_brush_cursor()
        self.panel.draw(self.screen)
        self._draw_status_bar()
        self._update_cursor()

    def _draw_canvas_colour_highlight(self):
        slot_id = self.panel.get_hovered_canvas_slot_id()
        if slot_id is None:
            return
        slot = next((s for s in self._canvas_slots if s['id'] == slot_id), None)
        if slot is None or not slot['mask'].any():
            return
        zoom = self.renderer.zoom
        scaled = np.repeat(np.repeat(slot['mask'], zoom, axis=0), zoom, axis=1)
        w, h = self.renderer.display_width, self.renderer.display_height
        surf = pygame.Surface((w, h), pygame.SRCALPHA)
        surf.fill((255, 255, 255, 100))
        alpha = pygame.surfarray.pixels_alpha(surf)
        alpha[:] = np.where(scaled.T, 100, 0)
        del alpha
        self.screen.blit(surf, (self.canvas_x, self.canvas_y))

    def _update_cursor(self):
        if self._marquee_state == "moving":
            pygame.mouse.set_cursor(pygame.SYSTEM_CURSOR_SIZEALL)
            return
        if self.panel.tool == "marquee":
            if self._marquee_state == "selected":
                mx, my = pygame.mouse.get_pos()
                row, col = self.renderer.screen_to_canvas(mx, my, self.canvas_x, self.canvas_y)
                if self._sel_contains(row, col):
                    pygame.mouse.set_cursor(pygame.SYSTEM_CURSOR_SIZEALL)
                    return
            pygame.mouse.set_cursor(pygame.SYSTEM_CURSOR_CROSSHAIR)
        else:
            pygame.mouse.set_cursor(pygame.SYSTEM_CURSOR_ARROW)

    def _draw_selection_overlay(self):
        if self._sel_mask is None and self._sel_pixels is None:
            return
        self._draw_floating_selection()
        self._draw_marching_ants()

    def _draw_floating_selection(self):
        if self._sel_pixels is None or self._sel_rel_mask is None:
            return
        zoom = self.renderer.zoom
        h, w = self._sel_pixels.shape[:2]

        scaled_px   = np.repeat(np.repeat(self._sel_pixels,   zoom, axis=0), zoom, axis=1)
        scaled_mask = np.repeat(np.repeat(self._sel_rel_mask, zoom, axis=0), zoom, axis=1)

        surf = pygame.Surface((w * zoom, h * zoom), pygame.SRCALPHA)
        pygame.surfarray.blit_array(surf, scaled_px.swapaxes(0, 1))
        alpha = pygame.surfarray.pixels_alpha(surf)
        alpha[:] = np.where(scaled_mask.T, 255, 0)
        del alpha

        blit_x = self.canvas_x + self._sel_c1 * zoom
        blit_y = self.canvas_y + self._sel_r1 * zoom
        canvas_rect = pygame.Rect(self.canvas_x, self.canvas_y,
                                  self.renderer.display_width, self.renderer.display_height)
        sel_rect = pygame.Rect(blit_x, blit_y, w * zoom, h * zoom)
        clip = canvas_rect.clip(sel_rect)
        if clip.width > 0 and clip.height > 0:
            self.screen.blit(surf, clip, (clip.x - blit_x, clip.y - blit_y,
                                          clip.width, clip.height))

    def _draw_marching_ants(self):
        zoom  = self.renderer.zoom
        DASH  = 8
        offset = int(pygame.time.get_ticks() // 80) % (2 * DASH)
        dash_color = (100, 255, 100) if self._sel_copy else (255, 255, 255)

        if self._marquee_state == "moving" and self._sel_rel_mask is not None:
            mask = self._sel_rel_mask
            r_off, c_off = self._sel_r1, self._sel_c1
        elif self._sel_mask is not None:
            mask = self._sel_mask
            r_off, c_off = 0, 0
        else:
            return

        above    = np.zeros_like(mask); above[1:]      = mask[:-1]
        below    = np.zeros_like(mask); below[:-1]     = mask[1:]
        left_of  = np.zeros_like(mask); left_of[:, 1:] = mask[:, :-1]
        right_of = np.zeros_like(mask); right_of[:, :-1] = mask[:, 1:]

        top_edge    = mask & ~above
        bottom_edge = mask & ~below
        left_edge   = mask & ~left_of
        right_edge  = mask & ~right_of

        cx1 = self.canvas_x;  cy1 = self.canvas_y
        cx2 = cx1 + self.renderer.display_width
        cy2 = cy1 + self.renderer.display_height

        def h_seg(y, xa, xb):
            xa = max(cx1, xa); xb = min(cx2, xb)
            if xa >= xb or not (cy1 <= y <= cy2):
                return
            pygame.draw.line(self.screen, (0, 0, 0), (xa, y), (xb - 1, y), 2)
            x = xa
            while x < xb:
                phase = (x + offset) % (2 * DASH)
                rem = DASH - phase % DASH
                end = min(xb, x + rem)
                if phase < DASH:
                    pygame.draw.line(self.screen, dash_color, (x, y), (end - 1, y), 1)
                x += rem

        def v_seg(x, ya, yb):
            ya = max(cy1, ya); yb = min(cy2, yb)
            if ya >= yb or not (cx1 <= x <= cx2):
                return
            pygame.draw.line(self.screen, (0, 0, 0), (x, ya), (x, yb - 1), 2)
            y = ya
            while y < yb:
                phase = (y + offset) % (2 * DASH)
                rem = DASH - phase % DASH
                end = min(yb, y + rem)
                if phase < DASH:
                    pygame.draw.line(self.screen, dash_color, (x, y), (x, end - 1), 1)
                y += rem

        for r, c in zip(*np.where(top_edge)):
            x0 = self.canvas_x + (int(c) + c_off) * zoom
            y0 = self.canvas_y + (int(r) + r_off) * zoom
            h_seg(y0, x0, x0 + zoom)

        for r, c in zip(*np.where(bottom_edge)):
            x0 = self.canvas_x + (int(c) + c_off) * zoom
            y0 = self.canvas_y + (int(r) + r_off) * zoom
            h_seg(y0 + zoom, x0, x0 + zoom)

        for r, c in zip(*np.where(left_edge)):
            x0 = self.canvas_x + (int(c) + c_off) * zoom
            y0 = self.canvas_y + (int(r) + r_off) * zoom
            v_seg(x0, y0, y0 + zoom)

        for r, c in zip(*np.where(right_edge)):
            x0 = self.canvas_x + (int(c) + c_off) * zoom
            y0 = self.canvas_y + (int(r) + r_off) * zoom
            v_seg(x0 + zoom, y0, y0 + zoom)

    def _draw_brush_cursor(self):
        # Marquee tool: show selection-brush outline while painting/removing/idle
        if self.panel.tool == "marquee" and self._marquee_state in ("idle", "drawing", "removing", "selected"):
            mouse_pos = pygame.mouse.get_pos()
            if self.renderer.is_on_canvas(*mouse_pos, self.canvas_x, self.canvas_y):
                # In "selected" state only show brush outline when NOT hovering the selection
                if self._marquee_state == "selected":
                    row, col = self.renderer.screen_to_canvas(*mouse_pos, self.canvas_x, self.canvas_y)
                    if self._sel_contains(row, col):
                        return  # sizeall cursor is shown instead
                row, col = self.renderer.screen_to_canvas(*mouse_pos, self.canvas_x, self.canvas_y)
                zoom   = self.renderer.zoom
                radius = self.panel.get_brush_radius()
                color  = (220, 50, 50) if self._marquee_state == "removing" else (0, 200, 255)
                affected = {(row + dr, col + dc)
                            for dr in range(-radius, radius + 1)
                            for dc in range(-radius, radius + 1)
                            if dr * dr + dc * dc <= radius * radius}
                for (r, c) in affected:
                    x0 = self.canvas_x + c * zoom
                    y0 = self.canvas_y + r * zoom
                    for (nr, nc), (ex0, ey0, ex1, ey1) in [
                        ((r - 1, c), (x0,          y0,          x0 + zoom - 1, y0)),
                        ((r + 1, c), (x0,          y0 + zoom - 1, x0 + zoom - 1, y0 + zoom - 1)),
                        ((r, c - 1), (x0,          y0,          x0,          y0 + zoom - 1)),
                        ((r, c + 1), (x0 + zoom - 1, y0,        x0 + zoom - 1, y0 + zoom - 1)),
                    ]:
                        if (nr, nc) not in affected:
                            pygame.draw.line(self.screen, color, (ex0, ey0), (ex1, ey1), 1)
            return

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
            pygame.draw.line(self.screen, (0, 0, 0),        (cx - arm, cy),     (cx + arm, cy),     2)
            pygame.draw.line(self.screen, (0, 0, 0),        (cx, cy - arm),     (cx, cy + arm),     2)
            pygame.draw.line(self.screen, (255, 255, 255),  (cx - arm + 1, cy), (cx + arm - 1, cy), 1)
            pygame.draw.line(self.screen, (255, 255, 255),  (cx, cy - arm + 1), (cx, cy + arm - 1), 1)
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
        sel_active = self._sel_mask is not None or self._sel_pixels is not None
        if self.panel.tool == "marquee":
            if self._marquee_state == "idle":
                hint = "LClick=paint selection  RClick=erase selection  Esc=deselect"
            elif self._marquee_state == "drawing":
                hint = "painting selection...  RClick=erase  Esc=deselect"
            elif self._marquee_state == "removing":
                hint = "erasing selection...  LClick=add  Esc=deselect"
            elif self._marquee_state == "selected":
                hint = "LClick inside=move  Ctrl+drag=copy  LClick outside=add  RClick=erase  Del=delete  Esc=deselect"
            else:
                mode = "COPYING" if self._sel_copy else "MOVING"
                hint = f"{mode} — release to place"
            text = f"Zoom: {self.renderer.zoom}x  [Select] {hint}"
        else:
            constraint = "  [painting within selection]" if sel_active else ""
            text = (f"Zoom: {self.renderer.zoom}x  Tool: {self.panel.tool}{constraint}  "
                    f"Ctrl+S=PNG  Ctrl+Shift+S=.bin  Ctrl+O=load  E=pick  scroll=zoom  Esc=deselect")
        surf = self.fonts.small_font.render(text, True, (220, 220, 220))
        self.screen.blit(surf, (PANEL_WIDTH + 8, 6))
