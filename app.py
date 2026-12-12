import json
import os

import numpy as np
import pygame

import shapes
from canvas import PixelCanvas, Layer, Group, disk_footprint, footprint_offsets
from renderer import CanvasRenderer
from panel import PalettePanel, WIDTH as PANEL_WIDTH
from layer_panel import LayerPanel, MAX_LAYERS
import paths
from history import LayerHistories, LayerSnap, DocHistory, DocSnap, tree_snapshot, frozen_copy
from colour_utils import texture_shades, texture_indices
from slider import Slider
from button import Button
from resize_dialog import ask_canvas_size
from brushes import Brush, BrushLibrary, MAX_CUSTOM_SIZE
from brush_editor import edit_brush
import file_dialogs

# Screen pixels per canvas pixel. Below 1x, several canvas pixels share a screen pixel.
ZOOM_LEVELS = ((1 / 32, 1 / 16, 1 / 8, 1 / 4, 1 / 2, 1, 1.25, 1.5, 1.75)   # finer steps from 1x to 2x
               + tuple(range(2, 25)))
ZOOM_MIN, ZOOM_MAX = ZOOM_LEVELS[0], ZOOM_LEVELS[-1]
BG_COLOR = (110, 110, 110)
HISTORY_LIMIT = 100
HISTORY_MAX_BYTES = 768 * 1024 * 1024   # undo memory budget (only bites on huge canvases)

# Layout of the area between the two side panels
STATUS_H = 24          # info bar along the top
HINT_H   = 22          # shortcut hints along the bottom
RULER    = 28          # ruler thickness (fits 3-digit labels)

MIN_VIEW_W = 200       # px of canvas area kept when widening the layer panel
PAN_MARGIN = 48        # px of canvas that always stays in view when panning

GRID_MIN_ZOOM = 4     # pixel grid hidden when zoomed out further than this
GRID_MAJOR    = 8      # every Nth grid line is darker
RULER_BG    = (60, 60, 60)
RULER_TEXT  = (210, 210, 210)
RULER_TICK  = (150, 150, 150)
RULER_HOVER = (0, 150, 220)
RULER_SEL   = (95, 95, 95)
BAR_BG      = (55, 55, 55)

SELECT_TOOLS = ("marquee", "rect")   # brush selection and rectangle selection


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
        self.layer_panel = LayerPanel(fonts, screen)
        self.layer_panel.reserved = PANEL_WIDTH + RULER + MIN_VIEW_W   # keep some canvas visible
        self.layer_panel.set_width(self._load_settings().get("layer_panel_width", self.layer_panel.width))

        self.panel.clear_btn.action    = self._clear_layer
        self.panel.save_btn.action     = self._export_png_dialog
        self.panel.save_bin_btn.action = self._save_project_dialog
        self.panel.load_bin_btn.action = self._open_dialog

        # Where files go and what they're called (updated by save/open)
        self._file_dir = None       # set lazily to Pictures/Pixel Art (see paths.py)
        self._file_stem = "drawing"
        self.panel.on_canvas_colours_changed = self._recolour_canvas_colours
        self.panel.on_canvas_colour_selected = self._on_canvas_colour_selected
        self.panel.on_new_brush = self._new_brush
        self.panel.on_edit_brush = self._edit_brush
        self.brush_library = BrushLibrary()
        self.panel.set_brushes(self.brush_library.all)

        lp = self.layer_panel
        lp.on_new            = self._new_layer
        lp.on_duplicate      = self._duplicate_item
        lp.on_delete         = lambda: self._layer_op(self.canvas.delete_layer)
        lp.on_move_up        = lambda: self._layer_op(lambda: self.canvas.move_layer(+1))
        lp.on_move_down      = lambda: self._layer_op(lambda: self.canvas.move_layer(-1))
        lp.on_merge_down     = self._merge
        lp.on_group          = lambda: self._layer_op(self.canvas.group_selected)
        lp.on_ungroup        = lambda: self._layer_op(self.canvas.ungroup)
        lp.on_select         = self._select_item
        lp.on_toggle_visible = self._toggle_visible
        lp.on_toggle_collapse = self._toggle_collapse
        lp.on_rename         = self._rename_item
        lp.on_undo_layers    = self._undo_layers
        lp.on_redo_layers    = self._redo_layers
        lp.on_move_item      = self._drop_items

        # Panning (middle mouse drag). The pan is the canvas's offset, in
        # screen pixels, from its centred position in the view area.
        self._pan_x = self._pan_y = 0
        self._panning = False
        self._pan_anchor = None     # (mouse_pos, pan_at_press) while dragging
        self._recalc_canvas_pos()

        self._next_slot_id = 0
        self._active_slot_id = None

        self._painting = False
        self._erasing  = False
        self._dragged_slider = None
        self._last_cell = None

        # Marquee selection state
        # States: "idle" | "drawing" | "removing" | "selected" | "boxing" | "moving" | "floating"
        # _sel_mask is None iff state is "idle", "moving" or "floating".
        # _sel_pixels/_sel_rel_mask/_sel_alpha are set only during "moving"/"floating".
        self._marquee_state   = "idle"
        self._sel_r1 = self._sel_c1 = 0
        self._sel_r2 = self._sel_c2 = 0    # bounding box (inclusive)
        self._sel_mask     = None           # (rows, cols) bool — persistent selection mask
        self._sel_rel_mask = None           # (h, w) bool — mask within bounding box during move
        self._sel_pixels   = None           # (h, w, 3) uint8 lifted pixels during move
        self._sel_alpha    = None           # (h, w) bool lifted alpha during move
        self._sel_copy     = False          # True when Ctrl+drag (copy, not cut)
        self._sel_swatch_ids = None         # (h, w) int32 lifted swatch ids during move
        self._float          = None         # [(layer or None, pixels, alpha, ids)] per carried layer
        self._drag_start_cell = None
        self._drag_anchor_tl  = None
        # Copy/paste. A paste floats ("floating" state: _sel_pixels set, mouse up)
        # until it's dropped, so dragging it around doesn't damage the layer.
        self._clipboard = None
        # Rectangle selection ("boxing" state): drag corners and how to combine
        self._box_start = self._box_end = None
        self._box_mode  = "replace"         # "replace" | "add" | "subtract"
        self._box_moved = False

        # Line / curve tool state
        # Phases: None | "dragging" (placing the ends) |
        #         "bend" (curve only: waiting for the bending drag) | "bending"
        self._line_phase = None
        self._line_start = None
        self._line_end   = None
        self._line_mid   = None     # point the curve passes through (None = straight)

        # Coordinate display
        self._show_grid = True
        # Toggle button at the right end of the top bar (G does the same)
        self.grid_btn = Button(56, STATUS_H - 4, self._toggle_grid, "Grid", fonts.small_font, left_padding=0)
        self.grid_btn.focused = True
        self.resize_btn = Button(72, STATUS_H - 4, self._open_resize_dialog, "Resize", fonts.small_font, left_padding=0)
        # Only shown while something is selected
        def bar_button(label, action):
            return Button(fonts.small_font.size(label)[0] + 16, STATUS_H - 4, action, label,
                          fonts.small_font, left_padding=0)
        self.deselect_btn = bar_button("Deselect", self._deselect)                       # Esc
        self.mirror_h_btn = bar_button("Mirror H", lambda: self.mirror_selection("h"))   # H
        self.mirror_v_btn = bar_button("Mirror V", lambda: self.mirror_selection("v"))   # V
        # Pivot: click it (or press P), then click a pixel. Right-click removes it.
        self.pivot_btn = bar_button("Set Pivot", self._toggle_pivot_mode)                # P
        self.show_pivot_btn = bar_button("Show Pivot", self._toggle_show_pivot)         # Shift+P
        self._placing_pivot = False
        self._show_pivot = True
        self.show_pivot_btn.focused = True

        self._rng = np.random.default_rng()   # seeds for textured strokes and fills
        self._stroke_seed = 0
        # Ctrl+Z: the selected layer's own history. Ctrl+Alt+Z: layer changes.
        self._history = LayerHistories(lambda: self.canvas.target_layers(), self._capture_layer,
                                       self._restore_layer, lambda: self.canvas.layers,
                                       limit=HISTORY_LIMIT, max_bytes=HISTORY_MAX_BYTES)
        self._doc = DocHistory(self._capture_doc, self._restore_doc, limit=HISTORY_LIMIT)
        self._flash_text, self._flash_until = None, 0   # short message in the hint bar
        self._palette_key = None    # skips re-scanning colours when nothing changed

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
            mouse = pygame.mouse.get_pos()
            if self.panel.is_on_panel(mouse):
                self.panel.scroll(event.y)        # scroll the left sidebar
            elif self.layer_panel.is_on_panel(mouse):
                self.layer_panel.scroll(event.y)  # scroll the layer list
            else:
                # Zoom toward the cursor when it's over the canvas area
                self._adjust_zoom(event.y, anchor=mouse if self._in_view(mouse) else None)
        elif event.type == pygame.KEYDOWN:
            self._on_key(event)
        elif event.type == pygame.VIDEORESIZE:
            self.panel.screen_height = event.h
            self._recalc_canvas_pos()

    def _on_key(self, event):
        ctrl  = event.mod & pygame.KMOD_CTRL
        shift = event.mod & pygame.KMOD_SHIFT
        alt   = event.mod & pygame.KMOD_ALT
        k = event.key
        if k == pygame.K_z and ctrl and alt and shift:
            self._redo_layers()
        elif k == pygame.K_z and ctrl and alt:
            self._undo_layers()
        elif k == pygame.K_y and ctrl and alt:
            self._redo_layers()
        elif k == pygame.K_z and ctrl and shift:
            self._redo()
        elif k == pygame.K_z and ctrl:
            self._undo()
        elif k == pygame.K_y and ctrl:
            self._redo()
        elif k == pygame.K_s and ctrl:
            self._save_project_dialog()
        elif k == pygame.K_e and ctrl:
            self._export_png_dialog()
        elif k == pygame.K_c and ctrl:
            self.copy_selection()
        elif k == pygame.K_x and ctrl:
            self.cut_selection()
        elif k == pygame.K_v and ctrl:
            self.paste()
        elif k in (pygame.K_RETURN, pygame.K_KP_ENTER) and self._marquee_state == "floating":
            self._commit_float()
        elif k == pygame.K_o and ctrl:
            self._open_dialog()
        elif k == pygame.K_r and ctrl:
            self._open_resize_dialog()
        elif k == pygame.K_e and not ctrl:
            self._set_tool("pick")
        elif k == pygame.K_l and not ctrl:
            self._set_tool("line")
        elif k == pygame.K_c and not ctrl:
            self._set_tool("curve")
        elif k == pygame.K_r and not ctrl:
            self._set_tool("rect")
        elif k == pygame.K_h and not ctrl:
            self.mirror_selection("h")
        elif k == pygame.K_v and not ctrl:
            self.mirror_selection("v")
        elif k == pygame.K_g and not ctrl:
            self._toggle_grid()
        elif k in (pygame.K_EQUALS, pygame.K_PLUS):
            self._adjust_zoom(1)
        elif k == pygame.K_MINUS:
            self._adjust_zoom(-1)
        elif k == pygame.K_HOME:
            self._pan_x = self._pan_y = 0     # re-centre the canvas
            self._recalc_canvas_pos()
        elif k == pygame.K_p and not ctrl and shift:
            self._toggle_show_pivot()
        elif k == pygame.K_p and not ctrl:
            self._toggle_pivot_mode()
        elif k == pygame.K_ESCAPE and self._placing_pivot:
            self._set_pivot_mode(False)
        elif k == pygame.K_ESCAPE and self.layer_panel.drag_pending:
            self.layer_panel.cancel_drag()
        elif k == pygame.K_ESCAPE:
            if self._line_phase is not None:
                self._cancel_line()
            else:
                self._deselect()
        elif k in (pygame.K_DELETE, pygame.K_BACKSPACE):
            if self._sel_mask is not None or self._sel_pixels is not None:
                self._delete_selection()
            else:
                self._clear_layer()

    def _on_mouse_down(self, event):
        if event.button == 1 and self.layer_panel.on_resize_edge(event.pos):
            self.layer_panel.start_resize(event.pos)     # drag the layer panel's edge
            return
        if event.button == 2:
            # Middle button pans from anywhere; doesn't touch the drawing
            self._panning = True
            self._pan_anchor = (event.pos, (self._pan_x, self._pan_y))
            return
        # A floating paste can be dragged with any tool; clicking anywhere else drops it
        if (event.button == 1 and self._marquee_state == "floating" and self._in_view(event.pos)
                and self._sel_contains(*self._cell_at(event.pos))):
            self._history.end()
            self._history.begin()          # the drop at mouse-up is recorded with this press
            self._marquee_state = "moving"
            self._drag_start_cell = self._cell_at(event.pos)
            self._drag_anchor_tl = (self._sel_r1, self._sel_c1)
            return
        if event.button in (1, 3) and self._marquee_state == "floating" and self._in_view(event.pos):
            # Clicked the canvas outside the paste: drop it and deselect, so this
            # click then paints/selects as normal instead of being confined to it
            with self._history.action():
                self._finish_move()
                self._sel_mask = None
                self._marquee_state = "idle"
        # Everything between a press and its release is one undo step
        # (a brush stroke, a fill, a line, a marquee drag, a slider drag...).
        if event.button in (1, 3):
            self._begin_action()
        pos = event.pos
        # Panned canvas can slide under the rulers/bars, so only the view area counts
        on_canvas = (self._in_view(pos)
                     and self.renderer.is_on_canvas(*pos, self.canvas_x, self.canvas_y))
        # Selection tools also work from the grey margin around the canvas: a box
        # snaps to the nearest edge, so corners are easy to grab
        selecting_outside = self.panel.tool in SELECT_TOOLS and self._in_view(pos)

        if event.button == 1:
            if self.panel.start_scroll_drag(pos):
                return
            bar_btn = next((b for b in self._bar_buttons()
                            if b.rect is not None and b.collide_with(pos)), None)
            if bar_btn is not None:
                bar_btn.action()
                return
            if self.layer_panel.is_on_panel(pos):
                self._commit_pending_curve()
                self.layer_panel.handle_click(pos)
                return
            component = self.panel.get_clicked_component(pos)
            if component is not None:
                prev_tool = self.panel.tool
                component.is_clicked(event)
                if self.panel.tool != prev_tool:
                    self._on_tool_changed(prev_tool)
                self._dragged_slider = component if isinstance(component, Slider) else None
            elif self._placing_pivot:
                if on_canvas:
                    self.set_pivot(*self._cell_at(pos))
                self._set_pivot_mode(False)
            elif self._line_phase == "bend" and not self.panel.is_on_panel(pos):
                self._line_left_down(pos)   # bending drag may start off-canvas
            elif on_canvas or selecting_outside:
                tool = self.panel.tool
                if tool == "pick":
                    self._pick_colour_at(pos)
                elif tool == "marquee":
                    self._marquee_left_down(pos)
                elif tool == "rect":
                    self._rect_left_down(pos)
                elif tool in ("line", "curve"):
                    self._line_left_down(pos)
                else:
                    self._painting = True
                    self._last_cell = None
                    self._stroke_seed = self._new_seed()    # fresh texture pattern per stroke
                    self._paint_at(pos, initial=True)
            # Off-canvas clicks only matter to the selection tools
        elif event.button == 3:
            if self.layer_panel.is_on_panel(pos):
                return
            if self.panel.is_on_panel(pos):
                self.panel.handle_right_click(pos)
            elif self._placing_pivot:
                self.set_pivot(None)
                self._set_pivot_mode(False)
            elif self._line_phase == "bend":
                self._cancel_line()
            elif on_canvas or selecting_outside:
                if self.panel.tool == "marquee":
                    self._marquee_right_down(pos)
                elif self.panel.tool == "rect":
                    self._rect_right_down(pos)
                else:
                    self._erasing = True
                    self._last_cell = None
                    self._erase_at(pos)

    def _on_mouse_up(self, event):
        if event.button == 2:
            self._panning = False
            self._pan_anchor = None
            return
        if event.button == 1 and self.layer_panel.stop_resize():
            self._save_settings(layer_panel_width=self.layer_panel.width)
            return
        if event.button == 1 and self.layer_panel.drag_pending:
            self.layer_panel.end_drag(event.pos)      # drops a dragged layer/group (if it was dragged)
        if event.button == 1:
            self.panel.stop_scroll_drag()
            if self._dragged_slider:
                self._dragged_slider.stop_drag()
                self._dragged_slider = None
            elif self._marquee_state == "moving":
                self._finish_move()
            elif self.panel.tool in SELECT_TOOLS:
                self._marquee_up()
            elif self._line_phase in ("dragging", "bending"):
                self._line_release()
            self._painting = False
            self._last_cell = None
        elif event.button == 3:
            if self.panel.tool in SELECT_TOOLS and self._marquee_state == "removing":
                self._finish_removing()
            elif self._marquee_state == "boxing":
                self._finish_box()
            else:
                self._erasing = False
                self._last_cell = None
        if event.button in (1, 3):
            self._history.end()

    def _on_mouse_motion(self, event):
        if self.layer_panel.resizing:
            self.layer_panel.resize_to(event.pos)
            self._recalc_canvas_pos()
            return
        if self.layer_panel.drag_pending:
            self.layer_panel.drag_motion(event.pos)
            return
        if self._panning:
            (ax, ay), (px, py) = self._pan_anchor
            self._pan_x = px + event.pos[0] - ax
            self._pan_y = py + event.pos[1] - ay
            self._recalc_canvas_pos()
            return
        if self.panel.dragging_scrollbar:
            self.panel.drag_scroll(event.pos)
            return
        if self._dragged_slider:
            self._dragged_slider.is_dragged(event)
        elif self._marquee_state == "moving" or (
                self.panel.tool in SELECT_TOOLS and self._marquee_state in ("drawing", "removing", "boxing")):
            self._marquee_motion(event.pos)
        elif self._line_phase in ("dragging", "bending"):
            self._line_motion(event.pos)
        elif self._painting:
            self._paint_at(event.pos, initial=False)
        elif self._erasing:
            self._erase_at(event.pos)

    def _set_tool(self, tool):
        prev = self.panel.tool
        if tool == prev:
            return
        with self._history.action():
            self._on_tool_changed(prev)
            self.panel._set_tool(tool)

    def _on_tool_changed(self, prev_tool):
        self._set_pivot_mode(False)
        # Switching away while mid-operation: finalize cleanly
        if prev_tool in SELECT_TOOLS:
            self._finalize_marquee_state()
        if prev_tool in ("line", "curve"):
            self._commit_pending_curve()   # an unbent curve is kept as a straight line

    def _cell_at(self, screen_pos):
        return self.renderer.screen_to_canvas(*screen_pos, self.canvas_x, self.canvas_y)

    def _view_area(self):
        """Screen rect between the panels, rulers and bars where the canvas shows."""
        sw, sh = self.screen.get_size()
        x0, y0 = PANEL_WIDTH + self._left_ruler_width(), STATUS_H + RULER
        return pygame.Rect(x0, y0, sw - self.layer_panel.width - x0, sh - HINT_H - y0)

    def _left_ruler_width(self):
        """Wide enough for the biggest row number (canvases can be any size)."""
        rows = self.canvas.rows
        if getattr(self, "_ruler_w_key", None) != rows:
            label_w = self.fonts.small_font.size(str(max(0, rows - 1)))[0]
            self._ruler_w = max(RULER, label_w + 6)
            self._ruler_w_key = rows
        return self._ruler_w

    def _in_view(self, pos):
        return self._view_area().collidepoint(pos)

    def _hovered_cell(self):
        mx, my = pygame.mouse.get_pos()
        if not self._in_view((mx, my)):
            return None
        row, col = self._cell_at((mx, my))
        return (row, col) if self.canvas.is_valid(row, col) else None

    # ------------------------------------------------------------------
    # Painting — on the active layer, constrained to the selection mask
    # ------------------------------------------------------------------

    def _constrain(self, mask):
        if self._sel_mask is not None:
            mask &= self._sel_mask
        return mask

    def _stroke_mask(self, row, col):
        """Brush mask from the previous cell to this one, so fast strokes don't leave gaps."""
        points = shapes.line_points(*self._last_cell, row, col) if self._last_cell else [(row, col)]
        return self._constrain(self.canvas.footprint_mask(points, self.panel.get_brush_footprint()))

    def _paint_at(self, screen_pos, initial=False):
        row, col = self._cell_at(screen_pos)
        if not self.canvas.is_valid(row, col):
            return

        tool = self.panel.tool

        if tool == "fill":
            if not initial:
                return
            seed = self._new_seed()
            for layer in self.canvas.target_layers():       # each layer fills its own area
                region = self._constrain(self.canvas.fill_region(row, col, layer))
                self.canvas.stamp(region, self._paint_colours(region, seed),
                                  self.panel.get_active_swatch_id(), layer)
            self.renderer.mark_dirty()
            return

        if (row, col) == self._last_cell:
            return
        mask = self._stroke_mask(row, col)
        self._last_cell = (row, col)

        if tool == "erase":
            self._erase_targets(mask)
        else:
            self._stamp_targets(mask, self._paint_colours(mask, self._stroke_seed))
        self.renderer.mark_dirty()

    def _stamp_targets(self, mask, colours):
        """Paint on every selected layer."""
        sid = self.panel.get_active_swatch_id()
        for layer in self.canvas.target_layers():
            self.canvas.stamp(mask, colours, sid, layer)

    def _erase_targets(self, mask):
        for layer in self.canvas.target_layers():
            self.canvas.erase(mask, layer)

    def _new_seed(self):
        return int(self._rng.integers(2 ** 62))

    def _paint_colours(self, mask, seed):
        """Colour(s) to stamp into `mask`: the current colour, or with Texture
        above 0, one of its shades per pixel. Shades come from a hash of the
        cell and seed, so repainting a cell within one stroke keeps its shade."""
        rgb = self.panel.get_current_rgb()
        level = self.panel.get_texture()
        if level <= 0:
            return np.array(rgb, dtype=np.uint8)
        shades = np.array(texture_shades(*rgb, level), dtype=np.uint8)
        rr, cc = np.nonzero(mask)            # same order as layer.pixels[mask]
        return shades[texture_indices(rr, cc, seed)]

    def _erase_at(self, screen_pos):
        row, col = self._cell_at(screen_pos)
        if not self.canvas.is_valid(row, col) or (row, col) == self._last_cell:
            return
        mask = self._stroke_mask(row, col)
        self._last_cell = (row, col)
        self._erase_targets(mask)
        self.renderer.mark_dirty()

    def _pick_colour_at(self, screen_pos):
        row, col = self._cell_at(screen_pos)
        if not self.canvas.is_valid(row, col):
            return
        # Pick what you see, not just the active layer
        r, g, b = (int(v) for v in self.canvas.composite()[row, col])
        self.panel.pick_colour(r, g, b)
        self.panel.select_canvas_colour_by_rgb(r, g, b)
        self.panel._set_tool("brush")

    # ------------------------------------------------------------------
    # Line / curve tools
    #   Line:  drag from start to end, release to draw. Shift snaps to 45°.
    #   Curve: drag the ends like a line, then drag again to bend it;
    #          the curve passes through the mouse. Release to draw.
    # ------------------------------------------------------------------

    def _line_left_down(self, screen_pos):
        cell = self._cell_at(screen_pos)
        if self._line_phase == "bend":
            self._line_phase = "bending"
            self._line_mid = cell
        elif self._line_phase is None:
            self._line_phase = "dragging"
            self._line_start = self._line_end = cell
            self._line_mid = None

    def _line_motion(self, screen_pos):
        cell = self._cell_at(screen_pos)
        if self._line_phase == "dragging":
            if pygame.key.get_mods() & pygame.KMOD_SHIFT:
                cell = shapes.snap_angle(self._line_start, cell)
            self._line_end = cell
        elif self._line_phase == "bending":
            self._line_mid = cell

    def _line_release(self):
        if self._line_phase == "dragging":
            if self.panel.tool == "curve" and self._line_end != self._line_start:
                self._line_phase = "bend"
            else:
                self._commit_line()
        elif self._line_phase == "bending":
            self._commit_line()

    def _line_mask(self):
        if self._line_mid is None:
            points = shapes.line_points(*self._line_start, *self._line_end)
        else:
            points = shapes.quad_curve_points(self._line_start, self._line_mid, self._line_end)
        return self._constrain(self.canvas.footprint_mask(points, self.panel.get_brush_footprint()))

    def _commit_line(self):
        mask = self._line_mask()
        self._stamp_targets(mask, self._paint_colours(mask, self._new_seed()))
        self.renderer.mark_dirty()
        self._cancel_line()

    def _commit_pending_curve(self):
        if self._line_phase == "bend":
            self._commit_line()

    def _cancel_line(self):
        self._line_phase = None
        self._line_start = self._line_end = self._line_mid = None

    # ------------------------------------------------------------------
    # Marquee tool
    # ------------------------------------------------------------------

    def _paint_selection_at(self, row, col):
        self._sel_mask |= self.canvas.brush_mask([(row, col)], self.panel.get_brush_radius())

    def _remove_selection_at(self, row, col):
        if self._sel_mask is None:
            return
        self._sel_mask &= ~self.canvas.brush_mask([(row, col)], self.panel.get_brush_radius())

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
        row, col = self._cell_at(screen_pos)

        if self._marquee_state == "selected":
            if self._sel_contains(row, col):
                self._start_move(row, col)   # click inside: start moving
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

    def _start_move(self, row, col):
        """Click inside the selection: lift it (or copy it with Ctrl) to drag."""
        if pygame.key.get_mods() & pygame.KMOD_CTRL:
            self._copy_selection()
            self._sel_copy = True
        else:
            self._lift_selection()
            self._sel_copy = False
        self._marquee_state = "moving"
        self._drag_start_cell = (row, col)
        self._drag_anchor_tl  = (self._sel_r1, self._sel_c1)

    def _clamp_cell(self, row, col):
        return (max(0, min(self.canvas.rows - 1, row)), max(0, min(self.canvas.cols - 1, col)))

    def _rect_left_down(self, screen_pos):
        """Rectangle tool: drag inside the selection to move it; otherwise drag
        out a box (new selection, or added to it with Shift)."""
        row, col = self._cell_at(screen_pos)
        if self._marquee_state == "selected" and self._sel_contains(row, col):
            self._start_move(row, col)
            return
        if self._marquee_state not in ("idle", "selected"):
            return
        shift = pygame.key.get_mods() & pygame.KMOD_SHIFT
        self._begin_box("add" if shift and self._sel_mask is not None else "replace", row, col)

    def _rect_right_down(self, screen_pos):
        """Rectangle tool: right-drag a box to cut it out of the selection."""
        if self._marquee_state == "selected":
            self._begin_box("subtract", *self._cell_at(screen_pos))

    def _begin_box(self, mode, row, col):
        self._box_mode = mode
        self._box_start = self._box_end = self._clamp_cell(row, col)
        self._box_moved = False
        self._marquee_state = "boxing"

    def _box_bounds(self):
        (r0, c0), (r1, c1) = self._box_start, self._box_end
        return min(r0, r1), min(c0, c1), max(r0, r1), max(c0, c1)

    def _finish_box(self):
        """Apply the dragged box to the selection."""
        r1, c1, r2, c2 = self._box_bounds()
        box = np.zeros((self.canvas.rows, self.canvas.cols), dtype=bool)
        box[r1:r2 + 1, c1:c2 + 1] = True
        if self._box_mode == "replace":
            # A plain click (no drag) outside the selection deselects
            self._sel_mask = box if self._box_moved else None
        elif self._box_mode == "add":
            self._sel_mask = self._sel_mask | box
        else:
            self._sel_mask = self._sel_mask & ~box
        self._box_start = self._box_end = None
        if self._sel_mask is not None and self._sel_mask.any():
            self._update_bounding_box()
            self._marquee_state = "selected"
        else:
            self._sel_mask = None
            self._marquee_state = "idle"

    def _marquee_right_down(self, screen_pos):
        row, col = self._cell_at(screen_pos)
        if self._sel_mask is None:
            return
        self._marquee_state = "removing"
        self._remove_selection_at(row, col)

    def _marquee_motion(self, screen_pos):
        row, col = self._cell_at(screen_pos)

        if self._marquee_state == "drawing":
            self._paint_selection_at(row, col)
        elif self._marquee_state == "removing":
            self._remove_selection_at(row, col)
        elif self._marquee_state == "boxing":
            cell = self._clamp_cell(row, col)
            if cell != self._box_start:
                self._box_moved = True
            self._box_end = cell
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
        elif self._marquee_state == "boxing":
            self._finish_box()

    def _finish_removing(self):
        if self._sel_mask is not None and self._sel_mask.any():
            self._update_bounding_box()
            self._marquee_state = "selected"
        else:
            self._sel_mask = None
            self._marquee_state = "idle"

    def _clear_float(self):
        self._float          = None     # [(layer or None, pixels, alpha, ids)] being carried
        self._sel_pixels     = None
        self._sel_rel_mask   = None
        self._sel_alpha      = None
        self._sel_swatch_ids = None
        self._sel_copy       = False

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
        self._clear_float()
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
        elif self._marquee_state == "boxing":
            self._finish_box()
        elif self._marquee_state in ("drawing", "removing"):
            if self._sel_mask is not None and self._sel_mask.any():
                self._update_bounding_box()
                self._marquee_state = "selected"
            else:
                self._sel_mask = None
                self._marquee_state = "idle"

    def _sel_contains(self, row, col):
        if self._marquee_state in ("drawing", "selected", "removing", "boxing"):
            if self._sel_mask is None or not self.canvas.is_valid(row, col):
                return False
            return bool(self._sel_mask[row, col])
        elif self._marquee_state in ("moving", "floating"):
            if self._sel_rel_mask is None:
                return False
            local_r = row - self._sel_r1
            local_c = col - self._sel_c1
            h, w = self._sel_rel_mask.shape
            if 0 <= local_r < h and 0 <= local_c < w:
                return bool(self._sel_rel_mask[local_r, local_c])
        return False

    def _set_float(self, entries):
        """Carry pixels from one or more layers. entries: [(layer, pixels, alpha, ids)];
        layer None = a paste, dropped onto the active layer. _sel_pixels/_sel_alpha
        hold the stacked look of all of them, for drawing and copying."""
        self._float = entries
        h, w = entries[0][2].shape
        px = np.full((h, w, 3), 255, dtype=np.uint8)
        al = np.zeros((h, w), dtype=bool)
        ids = np.full((h, w), -1, dtype=np.int32)
        for _layer, p, a, i in entries:
            px[a], ids[a] = p[a], i[a]
            al |= a
        self._sel_pixels, self._sel_alpha, self._sel_swatch_ids = px, al, ids

    def _stamp_float(self):
        """Write floating pixels back onto their layers. Transparent cells in the
        float don't cover what's underneath. Does not touch state."""
        if self._sel_pixels is None or self._sel_rel_mask is None:
            return
        entries = self._float or [(None, self._sel_pixels, self._sel_alpha, self._sel_swatch_ids)]
        r1 = max(0, self._sel_r1);  c1 = max(0, self._sel_c1)
        r2 = min(self.canvas.rows - 1, self._sel_r2)
        c2 = min(self.canvas.cols - 1, self._sel_c2)
        if r2 >= r1 and c2 >= c1:
            sr = r1 - self._sel_r1;  sc = c1 - self._sel_c1
            h  = r2 - r1 + 1;        w  = c2 - c1 + 1
            src_sl = (slice(sr, sr + h), slice(sc, sc + w))
            dst_sl = (slice(r1, r2 + 1), slice(c1, c2 + 1))
            for layer, pixels, alpha, ids in entries:
                layer = layer or self.canvas.active_layer
                if layer not in self.canvas.layers:
                    continue
                mask = self._sel_rel_mask[src_sl] & alpha[src_sl]
                layer.pixels[dst_sl][mask]     = pixels[src_sl][mask]
                layer.swatch_ids[dst_sl][mask] = ids[src_sl][mask]
                layer.alpha[dst_sl][mask]      = True
        self.renderer.mark_dirty()

    def _grab_selection(self):
        r1, c1, r2, c2 = self._sel_r1, self._sel_c1, self._sel_r2, self._sel_c2
        sl = (slice(r1, r2 + 1), slice(c1, c2 + 1))
        self._sel_rel_mask = self._sel_mask[sl].copy()
        self._set_float([(layer, layer.pixels[sl].copy(), layer.alpha[sl].copy(),
                          layer.swatch_ids[sl].copy()) for layer in self.canvas.target_layers()])

    def _lift_selection(self):
        """Copy selected pixels (from every selected layer) into the floating
        buffer and clear them on those layers."""
        self._grab_selection()
        self._erase_targets(self._sel_mask)
        self._sel_mask = None
        self.renderer.mark_dirty()

    def _copy_selection(self):
        """Copy selected pixels into floating buffer WITHOUT erasing source."""
        self._grab_selection()
        self._sel_mask = None

    # ------------------------------------------------------------------
    # Copy / cut / paste
    # ------------------------------------------------------------------

    def _hovering_float(self):
        if self._marquee_state != "floating":
            return False
        mouse = pygame.mouse.get_pos()
        return self._in_view(mouse) and self._sel_contains(*self._cell_at(mouse))

    def copy_selection(self):
        """Ctrl+C: copy the selected pixels of the current layer (or a floating paste)."""
        if self._sel_pixels is not None:
            pixels, rel, alpha, ids = self._sel_pixels, self._sel_rel_mask, self._sel_alpha, self._sel_swatch_ids
        elif self._sel_mask is not None:
            if self._marquee_state in ("drawing", "removing", "boxing"):
                self._finalize_marquee_state()
                if self._sel_mask is None:
                    return False
            # What you see across the selected layers, inside the selection
            sl = (slice(self._sel_r1, self._sel_r2 + 1), slice(self._sel_c1, self._sel_c2 + 1))
            rgb, al = self.canvas.flatten(self.canvas.target_layers())
            pixels, rel, alpha = rgb[sl], self._sel_mask[sl], al[sl]
            ids = self.canvas.swatch_ids[sl]
        else:
            return False
        self._clipboard = {
            "pixels": pixels.copy(), "mask": rel.copy(), "alpha": (alpha & rel).copy(),
            "ids": ids.copy(), "origin": (self._sel_r1, self._sel_c1),
        }
        return True

    def cut_selection(self):
        """Ctrl+X: copy, then erase the selected pixels."""
        if self.copy_selection():
            self._delete_selection()

    def paste(self):
        """Ctrl+V: float the copied pixels over the canvas, centred on the mouse
        (or where they were copied from). Nothing changes until it's dropped."""
        if self._clipboard is None:
            return
        self._settle()                     # drops any earlier paste
        self._commit_pending_curve()
        if self._sel_mask is not None:
            self._deselect()               # its own undo step, so undo brings it back
        clip = self._clipboard
        h, w = clip["mask"].shape
        hovered = self._hovered_cell()
        if hovered is not None:
            r1, c1 = hovered[0] - h // 2, hovered[1] - w // 2
        else:
            r1, c1 = clip["origin"]
            r1 = max(0, min(r1, self.canvas.rows - 1))     # keep it on the canvas
            c1 = max(0, min(c1, self.canvas.cols - 1))
        self._sel_rel_mask = clip["mask"].copy()
        self._set_float([(None, clip["pixels"].copy(), clip["alpha"].copy(), clip["ids"].copy())])
        self._sel_copy = False
        self._sel_r1, self._sel_c1 = r1, c1
        self._sel_r2, self._sel_c2 = r1 + h - 1, c1 + w - 1
        self._marquee_state = "floating"

    def _commit_float(self):
        """Drop a floating paste onto the current layer, leaving it selected."""
        if self._marquee_state != "floating":
            return
        with self._history.action():
            self._finish_move()

    def mirror_selection(self, direction):
        """Flip the selected pixels on the current layer in place.
        direction "h" mirrors left-right, "v" mirrors top-bottom. While a
        selection is being dragged, the floating pixels are flipped instead."""
        axis = 1 if direction == "h" else 0
        if self._sel_pixels is not None:
            # Mid-drag: flip what's being carried; it's placed on release
            self._sel_rel_mask = np.flip(self._sel_rel_mask, axis).copy()
            entries = self._float or [(None, self._sel_pixels, self._sel_alpha, self._sel_swatch_ids)]
            self._set_float([(layer, np.flip(p, axis).copy(), np.flip(a, axis).copy(), np.flip(i, axis).copy())
                             for layer, p, a, i in entries])
            return
        if self._marquee_state in ("drawing", "removing", "boxing"):
            self._finalize_marquee_state()
        if self._sel_mask is None:
            return
        with self._history.action():
            sl = (slice(self._sel_r1, self._sel_r2 + 1), slice(self._sel_c1, self._sel_c2 + 1))
            rel = self._sel_mask[sl].copy()
            new_rel = np.flip(rel, axis)
            for layer in self.canvas.target_layers():
                px    = np.flip(layer.pixels[sl], axis).copy()
                alpha = np.flip(layer.alpha[sl], axis).copy()
                ids   = np.flip(layer.swatch_ids[sl], axis).copy()
                # Same rules as moving: lift the selected pixels, then put down
                # the flipped ones (transparent cells don't cover anything)
                self.canvas.erase(self._sel_mask, layer)
                put = new_rel & alpha
                layer.pixels[sl][put]     = px[put]
                layer.alpha[sl][put]      = True
                layer.swatch_ids[sl][put] = ids[put]
            self._sel_mask[sl] = new_rel
            self._update_bounding_box()
            self.renderer.mark_dirty()

    def _deselect(self):
        """Stamp any float, clear selection entirely, return to idle."""
        with self._history.action():
            if self._sel_pixels is not None:
                self._stamp_float()
            self._clear_float()
            self._sel_mask      = None
            self._marquee_state = "idle"

    def _delete_selection(self):
        """Erase the selected pixels on the active layer and clear the selection."""
        with self._history.action():
            if self._sel_pixels is not None:
                # During move: float is dropped (in move-mode source already blanked)
                pass
            elif self._sel_mask is not None:
                self._erase_targets(self._sel_mask)
                self.renderer.mark_dirty()
            self._clear_float()
            self._sel_mask = None
            self._marquee_state = "idle"

    # ------------------------------------------------------------------
    # Layers
    # ------------------------------------------------------------------

    def _layer_op(self, fn, needs_room=False, stash=None):
        """Run a layer change (add/delete/move/group...) as one Ctrl+Alt+Z step."""
        if needs_room and len(self.canvas.layers) >= MAX_LAYERS:
            self._flash(f"Layer limit reached ({MAX_LAYERS})")
            return False
        self._settle()
        self._commit_pending_curve()
        with self._doc.action(stash=stash):
            changed = fn()
        if changed:
            self._active_slot_id = None
            self.renderer.mark_dirty()
        return changed

    def _new_layer(self):
        self._layer_op(self.canvas.add_layer, needs_room=True)

    def _duplicate_item(self):
        extra = sum(len(i.layers()) if isinstance(i, Group) else 1
                    for i in self.canvas.top_level_selected())
        if len(self.canvas.layers) + extra > MAX_LAYERS:
            self._flash(f"Layer limit reached ({MAX_LAYERS})")
            return
        self._layer_op(self.canvas.duplicate_layer)

    def _merge(self):
        """Merge changes pixels on the layer it lands on, so that layer's pixels
        and history travel with the Ctrl+Alt+Z step and its own history restarts."""
        canvas = self.canvas
        multi = canvas.merge_targets()
        if len(multi) > 1:
            target = [multi[0]]                           # everything lands on the bottom one
        elif canvas.selected_group is not None:
            target = []                                   # a brand new layer
        else:
            parent = canvas.parent_of(canvas.active_layer)
            i = parent.children.index(canvas.active_layer)
            if i == 0 or not isinstance(parent.children[i - 1], Layer):
                self._flash("Merge needs a layer directly below in the same group")
                return
            target = [parent.children[i - 1]]
        if self._layer_op(canvas.merge_down, stash=target) and target:
            target[0].undo, target[0].redo = [], []
            self._flash("Merged - undo with Ctrl+Alt+Z (layer changes)")

    def _select_item(self, item, mode=None):
        """Click a row. Plain click selects just that item; Ctrl+click adds/removes
        it; Shift+click selects the range from the last clicked row. The last
        layer clicked is the one shown in Canvas Colors and pasted onto. Not an
        undo step."""
        self._settle()
        self._commit_pending_curve()
        if mode is None:
            mods = pygame.key.get_mods()
            mode = "range" if mods & pygame.KMOD_SHIFT else "toggle" if mods & pygame.KMOD_CTRL else "only"
        before = self.canvas.active_layer
        if mode == "toggle":
            self.canvas.toggle_selected(item)
        elif mode == "range":
            self.canvas.select_range(item, self.canvas.display_rows())
        else:
            self.canvas.select_only(item)
        if self.canvas.active_layer is not before:
            self._active_slot_id = None

    def _drop_items(self, item, parent, index):
        """A row was dragged and dropped. Dragging one of several selected rows
        moves all of them together."""
        items = self.canvas.top_level_selected()
        if item not in self.canvas.selected_items():
            items = [item]
        self._layer_op(lambda: self.canvas.move_items(items, parent, index))

    def _select_layer(self, index):
        self._select_item(self.canvas.layers[index])

    def _rename_item(self, item=None):
        """Rename the selected layer/group (double-click its row, or Rename)."""
        item = self.canvas.selected_item() if item is None else item
        self._settle()
        kind = "Group" if isinstance(item, Group) else "Layer"
        name = file_dialogs.ask_text(f"Rename {kind}", f"{kind} name:", item.name)
        if name and name != item.name:
            with self._doc.action():
                item.name = name

    def _rename_layer(self, index=None):
        self._rename_item(None if index is None else self.canvas.layers[index])

    def _toggle_visible(self, item):
        with self._doc.action():
            item.visible = not item.visible
        self.renderer.mark_dirty()

    def _toggle_layer_visible(self, index):
        self._toggle_visible(self.canvas.layers[index])

    def _toggle_collapse(self, group):
        group.collapsed = not group.collapsed       # view only, not an undo step
        if group.collapsed and self.canvas.selected_group is not group and group.contains(self.canvas.selected_item()):
            self.canvas.selected_group = group      # don't leave the selection hidden

    @staticmethod
    def _load_settings():
        try:
            with open(paths.settings_path(), encoding="utf-8") as f:
                data = json.load(f)
            return data if isinstance(data, dict) else {}
        except (OSError, ValueError):
            return {}

    def _save_settings(self, **changes):
        data = self._load_settings()
        data.update(changes)
        try:
            with open(paths.settings_path(), "w", encoding="utf-8") as f:
                json.dump(data, f, indent=2)
        except OSError:
            pass

    def _flash(self, text, seconds=3.0):
        self._flash_text, self._flash_until = text, pygame.time.get_ticks() + int(seconds * 1000)

    # ------------------------------------------------------------------
    # Undo / redo
    # ------------------------------------------------------------------

    @staticmethod
    def _frozen_arrays(layer):
        """Read-only copies of a layer's arrays, reusing the last ones if unchanged."""
        prev = getattr(layer, "_frozen", None)
        if (prev is not None and prev[0].shape == layer.pixels.shape
                and np.array_equal(prev[0], layer.pixels) and np.array_equal(prev[1], layer.alpha)
                and np.array_equal(prev[2], layer.swatch_ids)):
            return prev
        layer._frozen = (frozen_copy(layer.pixels), frozen_copy(layer.alpha), frozen_copy(layer.swatch_ids))
        return layer._frozen

    def _capture_layer(self, layer):
        sel = None if self._sel_mask is None else self._sel_mask.copy()
        return LayerSnap(*self._frozen_arrays(layer), [(s['id'], s['rgb']) for s in layer.slots], sel)

    @staticmethod
    def _apply_layer_snap(layer, snap):
        layer.pixels = np.array(snap.pixels)
        layer.alpha = np.array(snap.alpha)
        layer.swatch_ids = np.array(snap.swatch_ids)
        layer._frozen = (snap.pixels, snap.alpha, snap.swatch_ids)
        # Rebuild colour slots with their old ids so the Canvas Colors panel
        # stays stable instead of reshuffling after an undo
        layer.slots = []
        taken = np.zeros_like(layer.alpha)
        for sid, rgb in snap.slots:
            mask = layer.alpha & ~taken & np.all(layer.pixels == np.array(rgb, dtype=np.uint8), axis=-1)
            if mask.any():
                layer.slots.append({'id': sid, 'rgb': rgb, 'mask': mask})
                taken |= mask

    def _restore_layer(self, layer, snap):
        """Per-layer undo/redo: put back that layer's pixels and the selection of the time."""
        self._apply_layer_snap(layer, snap)
        self._clear_float()
        if snap.sel_mask is not None and snap.sel_mask.shape == layer.alpha.shape and snap.sel_mask.any():
            self._sel_mask = snap.sel_mask.copy()
            self._update_bounding_box()
            self._marquee_state = "selected"
        else:
            self._sel_mask = None
            self._marquee_state = "idle"
        self._after_restore()

    def _capture_doc(self, stash_layers):
        stash = {layer: (self._capture_layer(layer), list(layer.undo), list(layer.redo))
                 for layer in stash_layers}
        return DocSnap(tree_snapshot(self.canvas.root), self.canvas.active_layer,
                       self.canvas.selected_group, (self.canvas.rows, self.canvas.cols), stash,
                       {layer: layer.pivot for layer in self.canvas.layers})

    def _restore_doc(self, snap):
        """Ctrl+Alt+Z: put the layer tree (and any stashed pixels) back."""
        current_active = self.canvas.active_layer
        current_group = self.canvas.selected_group
        layers_before = self.canvas.layers

        def rebuild(group, items):
            group.children = []
            for item in items:
                obj = item[1]
                obj.name, obj.visible = item[2], item[3]
                if item[0] == "G":
                    obj.collapsed = item[4]
                    rebuild(obj, item[5])
                group.children.append(obj)
        rebuild(self.canvas.root, snap.tree)
        for layer, pivot in snap.pivot.items():
            layer.pivot = pivot
        for layer, (layer_snap, undo, redo) in snap.stash.items():
            self._apply_layer_snap(layer, layer_snap)
            layer.undo, layer.redo = list(undo), list(redo)

        layers = self.canvas.layers
        # Same layers, just rearranged/renamed: stay where you are. Layers added
        # or removed (undoing a delete or merge): select what was selected then.
        same_set = {id(l) for l in layers} == {id(l) for l in layers_before}
        self.canvas.active_layer = (current_active if same_set and current_active in layers
                                    else snap.active if snap.active in layers else layers[-1])
        groups = self.canvas.groups()
        self.canvas.selected_group = (current_group if current_group in groups
                                      else snap.selected_group if snap.selected_group in groups else None)
        old_size = (self.canvas.rows, self.canvas.cols)
        self.canvas.rows, self.canvas.cols = layers[0].alpha.shape
        if (self.canvas.rows, self.canvas.cols) != old_size:     # undoing/redoing a resize
            self._clear_float()
            self._sel_mask = None
            self._marquee_state = "idle"
            self._recalc_canvas_pos()
        self._after_restore()

    def _after_restore(self):
        if self._active_slot_id not in {s['id'] for s in self.canvas.active_layer.slots}:
            self._active_slot_id = None
        self.renderer.mark_dirty()
        self._update_canvas_palette()
        # If a canvas colour is being edited and undo changed it, move the
        # sliders back so the next slider tweak starts from the right colour.
        self.panel.sync_sliders_to_active_canvas_colour()

    def _settle(self):
        """Bring any in-progress mouse operation to rest and commit it to history."""
        if self._marquee_state in ("drawing", "removing", "moving", "boxing"):
            self._finalize_marquee_state()
        if self._marquee_state == "floating":
            self._commit_float()           # doing anything else drops a pending paste
        if self._line_phase in ("dragging", "bending"):
            self._line_release()
        if self._dragged_slider:
            self._dragged_slider.stop_drag()
            self._dragged_slider = None
        self._painting = False
        self._erasing = False
        self._last_cell = None
        self._history.end()

    def _begin_action(self):
        # Settling first guards against a mouse-up that never arrived
        # (e.g. released outside the window) leaving an operation half-done.
        self._settle()
        self._history.begin()

    def _undo(self):
        """Ctrl+Z: undo the last change to the selected layer only."""
        self._settle()
        if self._line_phase is not None:
            # A curve waiting to be bent hasn't been drawn yet: undo just drops it
            self._cancel_line()
            return
        if not self._history.undo():
            self._flash(f'Nothing to undo on {self._targets_label()}'
                        + ("  (layer changes: Ctrl+Alt+Z)" if self._doc.undo_stack else ""))

    def _redo(self):
        self._settle()
        self._cancel_line()
        if not self._history.redo():
            self._flash(f'Nothing to redo on {self._targets_label()}')

    def _targets_label(self):
        t = self.canvas.target_layers()
        return f'"{t[0].name}"' if len(t) == 1 else f"the {len(t)} selected layers"

    def _undo_layers(self):
        """Ctrl+Alt+Z: undo the last layer change (add/delete/move/group/rename/hide/merge/resize)."""
        self._settle()
        self._cancel_line()
        if not self._doc.undo():
            self._flash("No layer changes to undo")

    def _redo_layers(self):
        self._settle()
        self._cancel_line()
        if not self._doc.redo():
            self._flash("No layer changes to redo")

    # ------------------------------------------------------------------
    # Canvas colours (per layer)
    # ------------------------------------------------------------------

    def _on_canvas_colour_selected(self, slot_id, r, g, b):
        self._active_slot_id = slot_id

    def _replace_canvas_colour(self, old_rgb, new_rgb):
        """Recolour the focused canvas colour (see _recolour_canvas_colours)."""
        self._recolour_canvas_colours([(self._active_slot_id, old_rgb, new_rgb)])

    def _recolour_canvas_colours(self, changes):
        """Recolour canvas colours: changes = [(slot_id, old_rgb, new_rgb), ...].
        On the active layer only each swatch's own pixels change; on other
        selected layers, every pixel of the old colour does. All the pixels to
        change are found before any are written, so shifting several colours at
        once can't catch one colour that's just become another's old value."""
        def pack(rgb):
            return (int(rgb[0]) << 16) | (int(rgb[1]) << 8) | int(rgb[2])

        changed = False
        active = self.canvas.active_layer
        for layer in self.canvas.target_layers():
            px = layer.pixels.astype(np.uint32)
            packed = (px[..., 0] << 16) | (px[..., 1] << 8) | px[..., 2]
            writes = []
            done = set()          # other layers: each old colour is moved once
            for slot_id, old_rgb, new_rgb in changes:
                slot = None
                if layer is active:
                    slot = next((s for s in layer.slots if s['id'] == slot_id), None)
                elif pack(old_rgb) in done:
                    continue
                done.add(pack(old_rgb))
                mask = layer.alpha & (packed == pack(old_rgb))
                if slot is not None:
                    mask &= slot['mask']
                if mask.any():
                    writes.append((mask, new_rgb, slot))
            for mask, new_rgb, slot in writes:
                layer.pixels[mask] = new_rgb
                if slot is not None:
                    slot['rgb'] = new_rgb
                changed = True
        if changed:
            self.renderer.mark_dirty()

    def _update_canvas_palette(self):
        layer = self.canvas.active_layer
        # Every edit bumps renderer.version, so if neither that nor the layer
        # changed there's nothing new to scan (saves a lot on big canvases).
        key = (self.renderer.version, layer.uid)
        if key == self._palette_key:
            return
        self._palette_key = key

        # Each colour packed into one int (0xRRGGBB): comparing and finding
        # unique colours on ints is far faster than on RGB triples
        px = layer.pixels.astype(np.uint32)
        packed = (px[..., 0] << 16) | (px[..., 1] << 8) | px[..., 2]

        def pack(rgb):
            return (int(rgb[0]) << 16) | (int(rgb[1]) << 8) | int(rgb[2])

        # Trim each slot's mask to only pixels still showing that slot's colour
        for slot in layer.slots:
            slot['mask'] &= layer.alpha & (packed == pack(slot['rgb']))

        # Drop slots whose pixels have all been erased or painted over
        layer.slots = [s for s in layer.slots if s['mask'].any()]

        # Find painted pixels not yet belonging to any slot
        covered = np.zeros((self.canvas.rows, self.canvas.cols), dtype=bool)
        for slot in layer.slots:
            covered |= slot['mask']
        uncovered = layer.alpha & ~covered

        # Assign uncovered pixels to existing same-colour slots or create new ones
        if uncovered.any():
            for value in np.unique(packed[uncovered]):
                value = int(value)
                colour_tuple = ((value >> 16) & 255, (value >> 8) & 255, value & 255)
                new_pixels = uncovered & (packed == value)
                existing = next((s for s in layer.slots if s['rgb'] == colour_tuple), None)
                if existing is not None:
                    existing['mask'] |= new_pixels
                else:
                    layer.slots.append({
                        'id':   self._next_slot_id,
                        'rgb':  colour_tuple,
                        'mask': new_pixels,
                    })
                    self._next_slot_id += 1

        self.panel.update_canvas_colours([(s['id'], s['rgb']) for s in layer.slots])

    # ------------------------------------------------------------------
    # File ops
    # ------------------------------------------------------------------

    def _clear_layer(self):
        """Clear every selected layer."""
        with self._history.action():
            for layer in self.canvas.target_layers():
                self.canvas.clear(layer)
                layer.slots = []
            self._active_slot_id = None
            self.renderer.mark_dirty()

    # ------------------------------------------------------------------
    # Saving: projects (.npz, keeps layers) and PNG exports (flattened image)
    # ------------------------------------------------------------------

    def _dir(self):
        if self._file_dir is None or not os.path.isdir(self._file_dir):
            self._file_dir = file_dialogs.default_dir()
        return self._file_dir

    def _remember_file(self, path):
        self._file_dir = os.path.dirname(os.path.abspath(path))
        self._file_stem = os.path.splitext(os.path.basename(path))[0]
        try:
            pygame.display.set_caption(f"Pixel Art - {os.path.basename(path)}")
        except pygame.error:
            pass

    def _export_name(self, scope, selection_only):
        parts = [self._file_stem]
        if scope == "layer":
            parts.append(file_dialogs.safe_filename(self.canvas.active_layer.name))
        if selection_only:
            parts.append("selection")
        return "_".join(parts) + ".png"

    def _export_png_dialog(self):
        self._settle()
        has_sel = self._sel_mask is not None
        targets = self.canvas.target_layers()
        label = targets[0].name if len(targets) == 1 else f"{len(targets)} selected layers"
        options = file_dialogs.ask_export_options(label, has_sel,
                                                  self._dir(), self._export_name,
                                                  has_pivot=self.canvas.active_layer.pivot is not None)
        if options:
            self.export_png(options["path"], options["scope"], options["selection_only"],
                            options["transparent"], sprite=options.get("sprite", False))

    def export_png(self, path, scope="image", selection_only=False, transparent=False, sprite=False):
        """Write a PNG.
        scope: "image" = all visible layers flattened, "layer" = the current layer only.
        selection_only: keep only the selected pixels and crop to the selection.
        transparent: empty pixels are transparent instead of white.
        sprite: crop to the painted pixels (transparent background) and write
            <name>.json next to it holding {"pivot": [x, y]}: the selected layer's
            pivot measured from the cropped image's top-left. Draw the PNG at
            (x - pivot_x, y - pivot_y); sprites whose pivots sit on the same canvas
            pixel line up as they did here. Needs the selected layer to have a
            pivot. Nothing painted gives a 1x1 transparent PNG at the pivot
            (pivot [0, 0]), so an empty variant (e.g. "no hair") still has its pair."""
        self._settle()
        if scope == "layer":
            layers = self.canvas.target_layers()          # the selected layer(s)
        else:
            layers = self.canvas.visible_layers()
        rgb, alpha = self.canvas.flatten(layers)
        if selection_only and self._sel_mask is not None:
            alpha &= self._sel_mask
            rgb[~self._sel_mask] = 255
            if not sprite:                    # a sprite crops tighter below
                r1, r2, c1, c2 = self._sel_r1, self._sel_r2 + 1, self._sel_c1, self._sel_c2 + 1
                rgb, alpha = rgb[r1:r2, c1:c2], alpha[r1:r2, c1:c2]
        pivot = None
        if sprite:
            canvas_pivot = self.canvas.active_layer.pivot
            if canvas_pivot is None:
                raise ValueError("set a pivot on the selected layer before exporting a sprite")
            rows, cols = np.flatnonzero(alpha.any(axis=1)), np.flatnonzero(alpha.any(axis=0))
            if rows.size:
                r1, r2, c1, c2 = rows[0], rows[-1] + 1, cols[0], cols[-1] + 1
            else:                                 # empty: one clear pixel at the pivot
                r1, c1 = canvas_pivot
                r2, c2 = r1 + 1, c1 + 1
            rgb, alpha = rgb[r1:r2, c1:c2], alpha[r1:r2, c1:c2]
            pivot = [int(canvas_pivot[1] - c1), int(canvas_pivot[0] - r1)]   # [x, y]
            transparent = True
        h, w = alpha.shape
        surf = pygame.Surface((w, h), pygame.SRCALPHA)
        pygame.surfarray.blit_array(surf, rgb.swapaxes(0, 1))
        a = pygame.surfarray.pixels_alpha(surf)
        a[:] = 255 if not transparent else np.where(alpha.T, 255, 0)
        del a
        if not path.lower().endswith(".png"):
            path += ".png"
        pygame.image.save(surf, path)
        if pivot is not None:
            with open(os.path.splitext(path)[0] + ".json", "w") as f:
                json.dump({"pivot": pivot}, f)
            print(f"Exported sprite: {path} ({w}x{h}, pivot {pivot[0]},{pivot[1]})")
        else:
            print(f"Exported: {path} ({w}x{h})")
        return path

    def _save_project_dialog(self):
        self._settle()
        path = file_dialogs.ask_save_project_path(self._dir(), self._file_stem + ".npz")
        if path:
            self.save_project(path)

    def save_project(self, path):
        """Save all layers (names, visibility, transparency) so they can be edited later."""
        if not path.lower().endswith(".npz"):
            path += ".npz"
        layers = self.canvas.layers
        np.savez_compressed(
            path,
            pixels=np.stack([l.pixels for l in layers]),
            alpha=np.stack([l.alpha for l in layers]),
            names=np.array([l.name for l in layers]),
            visible=np.array([l.visible for l in layers]),
            active=np.array(self.canvas.active_index),
            tree=np.array(json.dumps(self._tree_to_json(
                self.canvas.root, {id(l): i for i, l in enumerate(layers)}))),
            pivots=np.array([l.pivot if l.pivot is not None else (-1, -1) for l in layers]).reshape(-1, 2),
        )
        self._remember_file(path)
        print(f"Saved project: {path}")
        return path

    def _open_dialog(self):
        self._settle()
        path = file_dialogs.ask_open_path(self._dir())
        if not path:
            return
        error = self.load_file(path)
        if error:
            # The --windowed .exe has no console, so show problems in a pop-up
            from tkinter import messagebox
            root = file_dialogs._root()
            messagebox.showerror("Couldn't open file", error, parent=root)
            root.destroy()

    def load_file(self, path):
        """Load a file; the canvas takes on its size. Returns an error message, or None.

        .png       -> one layer. Transparent pixels stay transparent; a PNG with
                      no transparency (like the app's own exports) treats pure
                      white as empty, since white is the paper colour.
        .npz       -> all layers, names and visibility (from Save File).
        .npy       -> old single-layer format (white = empty).
        """
        try:
            if os.path.splitext(path)[1].lower() == ".npz" or self._is_npy(path):
                pixels, alpha, names, visible, active, tree = self._read_canvas_file(path)
                pivots = self._read_pivots(path, len(pixels))
            else:
                pixels, alpha = self._read_image(path)
                names, visible, active, tree = [os.path.splitext(os.path.basename(path))[0]], [True], 0, None
                pivots = [None]
        except Exception as e:
            print(f"Failed to load {path}: {e}")
            return f"{os.path.basename(path)} isn't an image or canvas file this app can read.\n\n{e}"

        n = len(pixels)
        if (pixels.dtype != np.uint8 or pixels.ndim != 4 or pixels.shape[3] != 3
                or alpha.shape != pixels.shape[:3] or len(names) != n or len(visible) != n or n == 0):
            print(f"Incompatible canvas file: got {pixels.shape} {pixels.dtype}")
            return f"{os.path.basename(path)} has an unexpected format {pixels.shape}."
        rows, cols = pixels.shape[1:3]
        if rows < 1 or cols < 1:
            return f"{os.path.basename(path)} is empty."

        layers = []
        for i in range(n):
            layer = Layer(rows, cols, names[i])
            layer.alpha[:] = alpha[i]
            layer.pixels[layer.alpha] = pixels[i][layer.alpha]
            layer.visible = visible[i]
            p = pivots[i] if i < len(pivots) else None
            layer.pivot = p if p is not None and 0 <= p[0] < rows and 0 <= p[1] < cols else None
            layers.append(layer)
        root = self._tree_from_json(tree, layers) if tree else None
        self._settle()
        self._cancel_line()
        self._deselect()
        with self._doc.action():            # Ctrl+Alt+Z goes back to the previous document
            self.canvas.set_layers(layers, active, root)
        self._set_pivot_mode(False)
        self._active_slot_id = None
        self.renderer.mark_dirty()
        self._pan_x = self._pan_y = 0
        self._recalc_canvas_pos()
        self._remember_file(path)
        print(f"Loaded: {path} ({cols}x{rows}, {n} layer{'s' if n != 1 else ''})")
        return None

    @staticmethod
    def _is_npy(path):
        with open(path, "rb") as f:
            return f.read(6) == b"\x93NUMPY"

    @staticmethod
    def _read_pivots(path, n):
        """Each layer's pivot saved in a project, as (row, col) or None."""
        def as_pivot(v):
            r, c = (int(x) for x in v)
            return (r, c) if r >= 0 and c >= 0 else None
        try:
            with np.load(path) as data:
                if "pivots" in data.files:
                    return [as_pivot(v) for v in data["pivots"]]
                if "pivot" in data.files:            # saved when there was one pivot per canvas
                    return [as_pivot(data["pivot"])] * n
        except (AttributeError, ValueError, TypeError):
            pass                                     # an old .npy file: no pivots
        return [None] * n

    @staticmethod
    def _read_canvas_file(path):
        data = np.load(path)
        if hasattr(data, "files"):
            with data:
                tree = json.loads(str(data["tree"])) if "tree" in data.files else None
                return (data["pixels"], data["alpha"].astype(bool),
                        [str(n) for n in data["names"]],
                        [bool(v) for v in data["visible"]], int(data["active"]), tree)
        return data[None], ~np.all(data == 255, axis=-1)[None], ["Layer 1"], [True], 0, None

    @staticmethod
    def _tree_to_json(group, layer_index):
        """Group tree -> JSON-able dict; layers are stored by their index in the arrays."""
        def walk(g):
            out = {"name": g.name, "visible": g.visible, "collapsed": g.collapsed, "children": []}
            for child in g.children:
                out["children"].append(walk(child) if isinstance(child, Group)
                                       else {"layer": layer_index[id(child)]})
            return out
        return walk(group)

    @staticmethod
    def _tree_from_json(data, layers):
        """Rebuild groups; any layer the tree doesn't mention goes at the top."""
        used = set()

        def walk(d):
            g = Group(d.get("name", "Group"))
            g.visible = bool(d.get("visible", True))
            g.collapsed = bool(d.get("collapsed", False))
            for child in d.get("children", []):
                if "layer" in child:
                    i = int(child["layer"])
                    if 0 <= i < len(layers) and i not in used:
                        used.add(i)
                        g.children.append(layers[i])
                else:
                    g.children.append(walk(child))
            return g
        try:
            root = walk(data)
        except (TypeError, ValueError, AttributeError):
            return None
        root.children.extend(l for i, l in enumerate(layers) if i not in used)
        return root if root.layers() else None

    @staticmethod
    def _read_image(path):
        """PNG (or any image pygame can open) -> (pixels, alpha) with a layer axis."""
        surf = pygame.image.load(path)
        w, h = surf.get_size()
        to_bytes = getattr(pygame.image, "tobytes", None) or pygame.image.tostring
        rgba = np.frombuffer(to_bytes(surf, "RGBA"), dtype=np.uint8).reshape(h, w, 4)
        rgb = rgba[..., :3].copy()
        if (rgba[..., 3] == 255).all():
            alpha = ~np.all(rgb == 255, axis=-1)      # no transparency: white = paper
        else:
            alpha = rgba[..., 3] >= 128               # pixel art: treat as on/off
        return rgb[None], alpha[None]

    # ------------------------------------------------------------------
    # Custom brushes
    # ------------------------------------------------------------------

    def _selection_brush_shape(self):
        """Shape for a new brush taken from the canvas: the painted pixels inside
        the selection (or the selection itself if nothing's painted there)."""
        if self._sel_mask is None:
            return None
        shape = self._sel_mask & self.canvas.alpha
        if not shape.any():
            shape = self._sel_mask
        rows = np.flatnonzero(shape.any(axis=1))
        cols = np.flatnonzero(shape.any(axis=0))
        return shape[rows[0]:rows[-1] + 1, cols[0]:cols[-1] + 1]

    def _new_brush(self, start=None):
        """Open the brush editor for a new brush. It starts from the selection's
        shape if there is one, otherwise from the current brush."""
        self._settle()
        if start is None:
            start = self._selection_brush_shape()
        if start is None:
            start = self.panel.get_brush_footprint()
        result = edit_brush(start, self.brush_library.unique_name(), title="New Brush")
        if result and result[0] == "save":
            brush = Brush(result[1], mask=result[2])
            self.brush_library.add(brush)
            self.panel.set_brushes(self.brush_library.all, selected=brush)

    def _edit_brush(self, brush):
        """Right-click on a brush: edit/delete a custom one, or start a new
        brush from a preset's current shape."""
        if not brush.custom:
            self._new_brush(start=brush.footprint(self.panel.get_brush_radius()))
            return
        self._settle()
        result = edit_brush(brush.mask, brush.name, title="Edit Brush", can_delete=True)
        if result is None:
            return
        if result[0] == "delete":
            self.brush_library.remove(brush)
            self.panel.set_brushes(self.brush_library.all)
        else:
            new = Brush(result[1], mask=result[2])
            self.brush_library.replace(brush, new)
            was_selected = self.panel.get_brush() is brush
            self.panel.set_brushes(self.brush_library.all, selected=new if was_selected else None)

    # ------------------------------------------------------------------
    # Canvas resize
    # ------------------------------------------------------------------

    def _open_resize_dialog(self):
        self._settle()
        result = ask_canvas_size(self.canvas.cols, self.canvas.rows)
        if result is not None:
            width, height, anchor = result
            self.resize_canvas(width, height, anchor)

    def resize_canvas(self, width, height, anchor=(0.5, 0.5)):
        """Crop or extend every layer to width x height (no scaling).
        anchor=(vertical, horizontal) in {0, 0.5, 1} says where the art stays."""
        width = max(1, int(width))
        height = max(1, int(height))
        if (height, width) == (self.canvas.rows, self.canvas.cols):
            return
        self._settle()
        self._commit_pending_curve()
        self._deselect()                # the selection mask is canvas-sized
        layers = self.canvas.layers
        # Every layer's pixels change size, so this is a layer change (Ctrl+Alt+Z)
        # that carries all their pixels and histories; their own histories restart.
        with self._doc.action(stash=layers):
            self.canvas.resize(height, width, anchor)
        for layer in layers:
            layer.undo, layer.redo = [], []
        self.renderer.mark_dirty()
        self._flash("Canvas resized - undo with Ctrl+Alt+Z (layer changes)")
        self._pan_x = self._pan_y = 0
        self._recalc_canvas_pos()

    def _adjust_zoom(self, delta, anchor=None):
        """Zoom in/out, keeping the canvas point under `anchor` (a screen
        position) still. Defaults to the centre of the view area."""
        old = self.renderer.zoom
        i = min(range(len(ZOOM_LEVELS)), key=lambda k: abs(ZOOM_LEVELS[k] - old))
        new = ZOOM_LEVELS[max(0, min(len(ZOOM_LEVELS) - 1, i + delta))]
        if new == old:
            return
        if anchor is None:
            anchor = self._view_area().center
        ax, ay = anchor
        # Canvas position (in cells, fractional) under the anchor before zooming.
        # Uses the unrounded position so zooming far out and back in doesn't drift.
        px, py = getattr(self, "_canvas_pos_f", (self.canvas_x, self.canvas_y))
        fx = (ax - px) / old
        fy = (ay - py) / old
        self.renderer.zoom = new
        self.renderer.mark_dirty()
        cx, cy = self._centred_pos()
        self._pan_x = (ax - fx * new) - cx
        self._pan_y = (ay - fy * new) - cy
        self._recalc_canvas_pos()

    def _centred_pos(self):
        area = self._view_area()
        return (area.x + (area.width - self.renderer.display_width) // 2,
                area.y + (area.height - self.renderer.display_height) // 2)

    def _recalc_canvas_pos(self):
        area = self._view_area()
        dw, dh = self.renderer.display_width, self.renderer.display_height
        cx, cy = self._centred_pos()
        # Keep at least PAN_MARGIN px of the canvas in view so it can't get lost
        mx, my = min(PAN_MARGIN, dw), min(PAN_MARGIN, dh)
        x = max(area.left - dw + mx, min(area.right - mx, cx + self._pan_x))
        y = max(area.top - dh + my, min(area.bottom - my, cy + self._pan_y))
        self._pan_x, self._pan_y = x - cx, y - cy
        self._canvas_pos_f = (x, y)                       # exact (pan can be fractional)
        self.canvas_x, self.canvas_y = int(round(x)), int(round(y))

    # ------------------------------------------------------------------
    # Rendering
    # ------------------------------------------------------------------

    def _render(self):
        self._update_canvas_palette()
        self.screen.fill(BG_COLOR)
        self.renderer.render(self.screen, self.canvas_x, self.canvas_y, self._view_area())
        self._draw_grid()
        self._draw_selection_overlay()
        self._draw_line_preview()
        self.panel.update_hover(pygame.mouse.get_pos())
        self._draw_canvas_colour_highlight()
        self._draw_pivot()
        self._draw_brush_cursor()
        self._draw_rulers()
        self._draw_status_bar()
        self.panel.draw(self.screen)
        self.layer_panel.draw(self.screen, self.canvas, self.renderer.version)
        self._update_cursor()

    def _visible_cells(self):
        return self.renderer.visible_cells(self.canvas_x, self.canvas_y, self._view_area())

    def _blit_mask(self, mask, rgb, alpha):
        """Draw a canvas-sized bool mask as a translucent colour overlay
        (only the part that's on screen)."""
        vis = self._visible_cells()
        if vis is None:
            return
        r0, r1, c0, c1 = self._block_align(vis)
        sub = self._reduce_mask(mask[r0:r1, c0:c1])
        if not sub.any():
            return
        h, w = sub.shape
        small = pygame.Surface((w, h), pygame.SRCALPHA)
        small.fill((*rgb, 0))
        a = pygame.surfarray.pixels_alpha(small)
        a[:] = np.where(sub.T, alpha, 0)
        del a
        self._blit_cells(small, r0, c0, r1 - r0, c1 - c0)

    # Helpers for drawing cell-resolution overlays at any zoom (including < 1x)

    def _block(self):
        """Canvas pixels per screen pixel when zoomed out below 1x (else 1)."""
        z = self.renderer.zoom
        return max(1, int(round(1 / z))) if z < 1 else 1

    def _block_align(self, vis):
        """Snap a visible cell range to whole zoomed-out blocks, so overlays don't shimmer."""
        r0, r1, c0, c1 = vis
        k = self._block()
        return (r0 // k * k, min(self.canvas.rows, -(-r1 // k) * k),
                c0 // k * k, min(self.canvas.cols, -(-c1 // k) * k))

    def _reduce_mask(self, mask):
        """Zoomed out: a screen pixel is on if any canvas pixel under it is (thin lines stay visible)."""
        k = self._block()
        if k == 1:
            return mask
        h, w = mask.shape
        padded = np.zeros((-(-h // k) * k, -(-w // k) * k), dtype=bool)
        padded[:h, :w] = mask
        return padded.reshape(padded.shape[0] // k, k, padded.shape[1] // k, k).any(axis=(1, 3))

    def _blit_cells(self, small, r0, c0, rows, cols):
        """Draw a surface that covers rows x cols canvas cells starting at (r0, c0)."""
        zoom = self.renderer.zoom
        size = (max(1, round(cols * zoom)), max(1, round(rows * zoom)))
        surf = small if small.get_size() == size else pygame.transform.scale(small, size)
        self.screen.blit(surf, (round(self.canvas_x + c0 * zoom), round(self.canvas_y + r0 * zoom)))

    def _draw_canvas_colour_highlight(self):
        slot_id = self.panel.get_hovered_canvas_slot_id()
        if slot_id is None:
            return
        slot = next((s for s in self.canvas.active_layer.slots if s['id'] == slot_id), None)
        if slot is None or not slot['mask'].any():
            return
        self._blit_mask(slot['mask'], (255, 255, 255), 100)

    def _draw_grid(self):
        zoom = self.renderer.zoom
        if not self._show_grid or zoom < GRID_MIN_ZOOM:
            return
        vis = self._visible_cells()
        if vis is None:
            return
        r0, r1, c0, c1 = vis
        w, h = (c1 - c0) * zoom, (r1 - r0) * zoom
        surf = pygame.Surface((w, h), pygame.SRCALPHA)
        for c in range(max(c0, 1), c1):
            colour = (0, 0, 0, 70) if c % GRID_MAJOR == 0 else (0, 0, 0, 25)
            x = (c - c0) * zoom
            pygame.draw.line(surf, colour, (x, 0), (x, h - 1))
        for r in range(max(r0, 1), r1):
            colour = (0, 0, 0, 70) if r % GRID_MAJOR == 0 else (0, 0, 0, 25)
            y = (r - r0) * zoom
            pygame.draw.line(surf, colour, (0, y), (w - 1, y))
        self.screen.blit(surf, (self.canvas_x + c0 * zoom, self.canvas_y + r0 * zoom))

    def _draw_line_preview(self):
        if self._line_phase is None:
            return
        self._blit_mask(self._line_mask(), self.panel.get_current_rgb(), 190)
        handles = [self._line_start, self._line_end]
        if self._line_phase in ("bend", "bending"):
            if self._line_mid is not None:
                handles.append(self._line_mid)
            else:
                (r0, c0), (r1, c1) = self._line_start, self._line_end
                handles.append(((r0 + r1) // 2, (c0 + c1) // 2))
        zoom = self.renderer.zoom
        for r, c in handles:
            cx = self.canvas_x + c * zoom + zoom / 2
            cy = self.canvas_y + r * zoom + zoom / 2
            rect = pygame.Rect(0, 0, 8, 8)
            rect.center = (cx, cy)
            pygame.draw.rect(self.screen, (255, 255, 255), rect)
            pygame.draw.rect(self.screen, (0, 0, 0), rect, 1)

    def _ruler_step(self, zoom):
        """Smallest power-of-two cell step that leaves room for the widest label."""
        min_gap = self.fonts.small_font.size(str(max(self.canvas.rows, self.canvas.cols)))[0] + 10
        step = 1
        while step * zoom < min_gap:
            step *= 2
        return step

    def _draw_rulers(self):
        # Rulers are pinned to the edges of the view area and scroll with the pan
        zoom = self.renderer.zoom
        font = self.fonts.small_font
        area = self._view_area()
        x0, y0 = self.canvas_x, self.canvas_y
        lw = self._left_ruler_width()
        top  = pygame.Rect(area.x, area.y - RULER, area.width, RULER)
        left = pygame.Rect(area.x - lw, area.y, lw, area.height)
        pygame.draw.rect(self.screen, RULER_BG, (area.x - lw, area.y - RULER, lw, RULER))  # corner
        pygame.draw.rect(self.screen, RULER_BG, top)
        pygame.draw.rect(self.screen, RULER_BG, left)
        prev_clip = self.screen.get_clip()

        # Selection extent, then hovered cell, as bands on each ruler
        self.screen.set_clip(top.union(left))
        if self._marquee_state == "boxing":
            br1, bc1, br2, bc2 = self._box_bounds()
            pygame.draw.rect(self.screen, RULER_SEL, (x0 + bc1 * zoom, top.y, max(1, (bc2 - bc1 + 1) * zoom), RULER))
            pygame.draw.rect(self.screen, RULER_SEL, (left.x, y0 + br1 * zoom, lw, max(1, (br2 - br1 + 1) * zoom)))
        elif self._sel_mask is not None or self._sel_pixels is not None:
            pygame.draw.rect(self.screen, RULER_SEL,
                             (x0 + self._sel_c1 * zoom, top.y, max(1, (self._sel_c2 - self._sel_c1 + 1) * zoom), RULER))
            pygame.draw.rect(self.screen, RULER_SEL,
                             (left.x, y0 + self._sel_r1 * zoom, lw, max(1, (self._sel_r2 - self._sel_r1 + 1) * zoom)))
        hovered = self._hovered_cell()
        if hovered is not None:
            r, c = hovered
            pygame.draw.rect(self.screen, RULER_HOVER, (x0 + c * zoom, top.y, max(2, zoom), RULER))
            pygame.draw.rect(self.screen, RULER_HOVER, (left.x, y0 + r * zoom, lw, max(2, zoom)))

        step = self._ruler_step(zoom)
        # Only the ticks that are on screen (canvases can be thousands of cells)
        c_first = max(0, int((top.left - x0) // zoom))
        c_last = min(self.canvas.cols, int((top.right - x0) // zoom) + 1)
        r_first = max(0, int((left.top - y0) // zoom))
        r_last = min(self.canvas.rows, int((left.bottom - y0) // zoom) + 1)
        # Only label/tick cells that are a multiple of the step (keeps it cheap far out)
        c_first -= c_first % step
        r_first -= r_first % step
        minor = 1 if zoom >= 4 else step

        self.screen.set_clip(top)
        for c in range(c_first, c_last + 1, minor):
            x = x0 + c * zoom
            if c % step == 0:
                pygame.draw.line(self.screen, RULER_TICK, (x, top.y), (x, top.bottom - 1))
                if c < self.canvas.cols:
                    self.screen.blit(font.render(str(c), True, RULER_TEXT), (x + 3, top.y + 3))
            elif zoom >= 4:
                pygame.draw.line(self.screen, RULER_TICK, (x, top.bottom - 5), (x, top.bottom - 1))

        self.screen.set_clip(left)
        for r in range(r_first, r_last + 1, minor):
            y = y0 + r * zoom
            if r % step == 0:
                pygame.draw.line(self.screen, RULER_TICK, (left.x, y), (left.right - 1, y))
                if r < self.canvas.rows:
                    self.screen.blit(font.render(str(r), True, RULER_TEXT), (left.x + 2, y + 3))
            elif zoom >= 4:
                pygame.draw.line(self.screen, RULER_TICK, (left.right - 5, y), (left.right - 1, y))
        self.screen.set_clip(prev_clip)

    def _update_cursor(self):
        if self.layer_panel.resizing or self.layer_panel.on_resize_edge(pygame.mouse.get_pos()):
            pygame.mouse.set_cursor(pygame.SYSTEM_CURSOR_SIZEWE)
            return
        if (self._panning or self._marquee_state == "moving" or self._hovering_float()
                or self.layer_panel.dragging):
            pygame.mouse.set_cursor(pygame.SYSTEM_CURSOR_SIZEALL)
            return
        if self.panel.tool in SELECT_TOOLS:
            if self._marquee_state == "selected":
                mx, my = pygame.mouse.get_pos()
                row, col = self._cell_at((mx, my))
                if self._sel_contains(row, col):
                    pygame.mouse.set_cursor(pygame.SYSTEM_CURSOR_SIZEALL)
                    return
            pygame.mouse.set_cursor(pygame.SYSTEM_CURSOR_CROSSHAIR)
        elif self.panel.tool in ("line", "curve"):
            pygame.mouse.set_cursor(pygame.SYSTEM_CURSOR_CROSSHAIR)
        else:
            pygame.mouse.set_cursor(pygame.SYSTEM_CURSOR_ARROW)

    def _draw_selection_overlay(self):
        if self._sel_mask is not None or self._sel_pixels is not None:
            self._draw_floating_selection()
            self._draw_marching_ants()
        if self._marquee_state == "boxing":
            self._draw_box_preview()

    def _draw_box_preview(self):
        """Dashed outline of the rectangle being dragged (red when cutting out)."""
        r1, c1, r2, c2 = self._box_bounds()
        zoom = self.renderer.zoom
        rect = pygame.Rect(self.canvas_x + c1 * zoom, self.canvas_y + r1 * zoom,
                           (c2 - c1 + 1) * zoom, (r2 - r1 + 1) * zoom)
        dash = (230, 60, 60) if self._box_mode == "subtract" else (255, 255, 255)
        if self._box_mode != "subtract":
            tint = pygame.Surface(rect.size, pygame.SRCALPHA)
            tint.fill((0, 160, 255, 40))
            self.screen.blit(tint, rect.topleft)
        pygame.draw.rect(self.screen, (0, 0, 0), rect, 2)
        offset = int(pygame.time.get_ticks() // 80) % 16
        corners = [rect.topleft, (rect.right - 1, rect.top), (rect.right - 1, rect.bottom - 1),
                   (rect.left, rect.bottom - 1), rect.topleft]
        for (xa, ya), (xb, yb) in zip(corners, corners[1:]):
            length = max(abs(xb - xa), abs(yb - ya))
            for d in range(-offset, length, 16):
                d0, d1 = max(0, d), min(length, d + 8)
                if d1 <= d0:
                    continue
                sx, sy = (xb > xa) - (xb < xa), (yb > ya) - (yb < ya)
                pygame.draw.line(self.screen, dash, (xa + sx * d0, ya + sy * d0),
                                 (xa + sx * d1, ya + sy * d1), 1)

    def _draw_floating_selection(self):
        if self._sel_pixels is None or self._sel_rel_mask is None:
            return
        vis = self._visible_cells()
        if vis is None:
            return
        zoom = self.renderer.zoom
        h, w = self._sel_pixels.shape[:2]
        # Part of the float that overlaps the visible cells (canvas coordinates)
        vr0, vr1, vc0, vc1 = vis
        r0, r1 = max(self._sel_r1, vr0), min(self._sel_r1 + h, vr1)
        c0, c1 = max(self._sel_c1, vc0), min(self._sel_c1 + w, vc1)
        if r1 <= r0 or c1 <= c0:
            return
        local = (slice(r0 - self._sel_r1, r1 - self._sel_r1), slice(c0 - self._sel_c1, c1 - self._sel_c1))
        px = self._sel_pixels[local]
        shown = self._sel_rel_mask[local] & self._sel_alpha[local]
        k = self._block()
        if k > 1:                                # zoomed out: one sample per screen pixel
            px, shown = px[::k, ::k], self._reduce_mask(shown)[:px[::k, ::k].shape[0], :px[::k, ::k].shape[1]]
        h, w = shown.shape
        small = pygame.Surface((w, h), pygame.SRCALPHA)
        pygame.surfarray.blit_array(small, px.swapaxes(0, 1))
        alpha = pygame.surfarray.pixels_alpha(small)
        alpha[:] = np.where(shown.T, 255, 0)
        del alpha
        self._blit_cells(small, r0, c0, r1 - r0, c1 - c0)

    def _draw_marching_ants(self):
        zoom  = self.renderer.zoom
        DASH  = 8
        offset = int(pygame.time.get_ticks() // 80) % (2 * DASH)
        dash_color = (100, 255, 100) if self._sel_copy else (255, 255, 255)

        if self._marquee_state in ("moving", "floating") and self._sel_rel_mask is not None:
            mask = self._sel_rel_mask
            r_off, c_off = self._sel_r1, self._sel_c1
        elif self._sel_mask is not None:
            mask = self._sel_mask
            r_off, c_off = 0, 0
        else:
            return
        if zoom < 2:
            self._draw_outline_pixels(mask, r_off, c_off, dash_color, offset)
            return

        above    = np.zeros_like(mask); above[1:]      = mask[:-1]
        below    = np.zeros_like(mask); below[:-1]     = mask[1:]
        left_of  = np.zeros_like(mask); left_of[:, 1:] = mask[:, :-1]
        right_of = np.zeros_like(mask); right_of[:, :-1] = mask[:, 1:]

        top_edge    = mask & ~above
        bottom_edge = mask & ~below
        left_edge   = mask & ~left_of
        right_edge  = mask & ~right_of

        # Only draw edges on screen: big selections can have thousands
        vis = self._visible_cells()
        if vis is None:
            return
        vr0, vr1, vc0, vc1 = vis

        def on_screen(edge):
            rr, cc = np.nonzero(edge)
            keep = ((rr + r_off >= vr0) & (rr + r_off < vr1)
                    & (cc + c_off >= vc0) & (cc + c_off < vc1))
            return zip(rr[keep], cc[keep])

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

        for r, c in on_screen(top_edge):
            x0 = self.canvas_x + (int(c) + c_off) * zoom
            y0 = self.canvas_y + (int(r) + r_off) * zoom
            h_seg(y0, x0, x0 + zoom)

        for r, c in on_screen(bottom_edge):
            x0 = self.canvas_x + (int(c) + c_off) * zoom
            y0 = self.canvas_y + (int(r) + r_off) * zoom
            h_seg(y0 + zoom, x0, x0 + zoom)

        for r, c in on_screen(left_edge):
            x0 = self.canvas_x + (int(c) + c_off) * zoom
            y0 = self.canvas_y + (int(r) + r_off) * zoom
            v_seg(x0, y0, y0 + zoom)

        for r, c in on_screen(right_edge):
            x0 = self.canvas_x + (int(c) + c_off) * zoom
            y0 = self.canvas_y + (int(r) + r_off) * zoom
            v_seg(x0 + zoom, y0, y0 + zoom)

    def _draw_outline_pixels(self, mask, r_off, c_off, colour, offset):
        """Selection outline when zoomed out: worked out per screen pixel instead of
        per canvas pixel (which would be thousands of tiny lines)."""
        rows, cols = self.canvas.rows, self.canvas.cols
        full = np.zeros((rows, cols), dtype=bool)
        r1, c1 = max(0, r_off), max(0, c_off)
        r2, c2 = min(rows, r_off + mask.shape[0]), min(cols, c_off + mask.shape[1])
        if r2 <= r1 or c2 <= c1:
            return
        full[r1:r2, c1:c2] = mask[r1 - r_off:r2 - r_off, c1 - c_off:c2 - c_off]
        vis = self._visible_cells()
        if vis is None:
            return
        vr0, vr1, vc0, vc1 = self._block_align(vis)
        cells = full[vr0:vr1, vc0:vc1]
        if not cells.any():
            return
        k = self._block()
        small = self._reduce_mask(cells)
        if k == 1:            # 1x: one screen pixel per cell already
            small = cells
        padded = np.pad(small, 1)
        inner = padded[1:-1, 1:-1]
        edge = inner & ~(padded[:-2, 1:-1] & padded[2:, 1:-1] & padded[1:-1, :-2] & padded[1:-1, 2:])
        h, w = edge.shape
        yy, xx = np.mgrid[0:h, 0:w]
        light = ((xx + yy + offset // 2) // 3) % 2 == 0          # animated dashes
        surf = pygame.Surface((w, h), pygame.SRCALPHA)
        rgb = np.zeros((h, w, 3), dtype=np.uint8)
        rgb[light] = colour
        pygame.surfarray.blit_array(surf, rgb.swapaxes(0, 1))
        a = pygame.surfarray.pixels_alpha(surf)
        a[:] = np.where(edge.T, 255, 0)
        del a
        scale = 1 if k > 1 else self.renderer.zoom
        size = (max(1, round(w * scale)), max(1, round(h * scale)))
        if size != (w, h):
            surf = pygame.transform.scale(surf, size)
        self.screen.blit(surf, (round(self.canvas_x + vc0 * self.renderer.zoom),
                                round(self.canvas_y + vr0 * self.renderer.zoom)))

    def _draw_brush_outline(self, row, col, color, footprint=None):
        """Outline the cells a brush would cover. Defaults to the round
        selection brush; painting tools pass the chosen brush shape."""
        zoom = self.renderer.zoom
        if footprint is None:
            footprint = disk_footprint(self.panel.get_brush_radius())
        if zoom < 2:
            # Too small to outline cell by cell: a box around the brush instead
            h, w = footprint.shape
            x0 = self.canvas_x + (col - w // 2) * zoom
            y0 = self.canvas_y + (row - h // 2) * zoom
            pygame.draw.rect(self.screen, color, (x0 - 1, y0 - 1, max(3, w * zoom + 2), max(3, h * zoom + 2)), 1)
            return
        drs, dcs = footprint_offsets(footprint)
        affected = {(row + int(dr), col + int(dc)) for dr, dc in zip(drs, dcs)}
        for (r, c) in affected:
            x0 = self.canvas_x + c * zoom
            y0 = self.canvas_y + r * zoom
            for (nr, nc), (ex0, ey0, ex1, ey1) in [
                ((r - 1, c), (x0,            y0,            x0 + zoom - 1, y0)),
                ((r + 1, c), (x0,            y0 + zoom - 1, x0 + zoom - 1, y0 + zoom - 1)),
                ((r, c - 1), (x0,            y0,            x0,            y0 + zoom - 1)),
                ((r, c + 1), (x0 + zoom - 1, y0,            x0 + zoom - 1, y0 + zoom - 1)),
            ]:
                if (nr, nc) not in affected:
                    pygame.draw.line(self.screen, color, (ex0, ey0), (ex1, ey1), 1)

    def _draw_brush_cursor(self):
        if self._placing_pivot:
            return
        mouse_pos = pygame.mouse.get_pos()
        if not self.renderer.is_on_canvas(*mouse_pos, self.canvas_x, self.canvas_y):
            return
        row, col = self._cell_at(mouse_pos)
        tool = self.panel.tool
        if self._marquee_state in ("moving", "floating") and self._sel_contains(row, col):
            return   # move cursor shown instead

        # Marquee tool: show selection-brush outline while painting/removing/idle
        if tool == "marquee":
            if self._marquee_state not in ("idle", "drawing", "removing", "selected"):
                return
            # In "selected" state only show brush outline when NOT hovering the selection
            if self._marquee_state == "selected" and self._sel_contains(row, col):
                return  # sizeall cursor is shown instead
            color = (220, 50, 50) if self._marquee_state == "removing" else (0, 200, 255)
            self._draw_brush_outline(row, col, color)
            return

        if tool == "rect":
            if self._marquee_state in ("idle", "selected") and not self._sel_contains(row, col):
                zoom = self.renderer.zoom
                pygame.draw.rect(self.screen, (0, 200, 255),
                                 (self.canvas_x + col * zoom, self.canvas_y + row * zoom, max(3, zoom), max(3, zoom)), 1)
            return

        if tool == "pick":
            zoom = self.renderer.zoom
            cx = self.canvas_x + col * zoom + zoom / 2
            cy = self.canvas_y + row * zoom + zoom / 2
            arm = max(8, zoom)
            pygame.draw.line(self.screen, (0, 0, 0),        (cx - arm, cy),     (cx + arm, cy),     2)
            pygame.draw.line(self.screen, (0, 0, 0),        (cx, cy - arm),     (cx, cy + arm),     2)
            pygame.draw.line(self.screen, (255, 255, 255),  (cx - arm + 1, cy), (cx + arm - 1, cy), 1)
            pygame.draw.line(self.screen, (255, 255, 255),  (cx, cy - arm + 1), (cx, cy + arm - 1), 1)
            return

        if tool in ("brush", "erase") or (tool in ("line", "curve") and self._line_phase is None):
            self._draw_brush_outline(row, col, (0, 0, 0), self.panel.get_brush_footprint())

    def _zoom_label(self):
        z = self.renderer.zoom
        return f"1/{round(1 / z)}x" if z < 1 else f"{z:g}x"

    def _status_text(self):
        layer = self.canvas.active_layer
        parts = [f"{self.canvas.cols}x{self.canvas.rows}", self._zoom_label(),
                 f"[{layer.name}" + ("" if self.canvas.is_visible(layer) else " hidden")
                 + (f" +{len(self.canvas.target_layers()) - 1}" if len(self.canvas.target_layers()) > 1 else "") + "]"]
        if layer.pivot is not None:
            parts.append(f"pivot {layer.pivot[1]},{layer.pivot[0]}")
        hovered = self._hovered_cell()
        if hovered is not None:
            parts.append(f"x:{hovered[1]} y:{hovered[0]}")
        if self._line_phase is not None:
            (r0, c0), (r1, c1) = self._line_start, self._line_end
            parts.append(f"{c0},{r0}->{c1},{r1}")
        elif self._marquee_state == "boxing":
            r1, c1, r2, c2 = self._box_bounds()
            parts.append(f"box {c2 - c1 + 1}x{r2 - r1 + 1} @{c1},{r1}")
        elif self._sel_mask is not None or self._sel_pixels is not None:
            w = self._sel_c2 - self._sel_c1 + 1
            h = self._sel_r2 - self._sel_r1 + 1
            parts.append(f"sel {w}x{h} @{self._sel_c1},{self._sel_r1}")
        return "  ".join(parts)

    def _hint_text(self):
        if self.layer_panel.dragging:
            return "Drop to move it  (middle of a folder = put it inside)  Esc=cancel"
        if self._flash_text and pygame.time.get_ticks() < self._flash_until:
            return self._flash_text
        if self._placing_pivot:
            n = len(self.canvas.target_layers())
            which = f"the {n} selected layers'" if n > 1 else "this layer's"
            return f"PIVOT - click a pixel to put {which} pivot there  RClick=remove it  Esc=cancel"
        if self.panel.get_hovered_canvas_slot_id() is not None:
            n = len(self.panel.selected_canvas_slot_ids())
            picked = f"{n} colours picked - H/S/V sliders shift them all  " if n > 1 else ""
            return picked + "Click=edit colour  Ctrl+click=pick several  Shift+click=range  RClick=add to palette"
        tool = self.panel.tool
        if self._marquee_state == "floating":
            return "PASTED - drag to place  Enter/click outside=drop  Del=cancel  H/V=mirror"
        if tool == "marquee":
            return {
                "idle":     "LClick=paint selection  RClick=erase selection  Esc=deselect",
                "drawing":  "painting selection...  RClick=erase  Esc=deselect",
                "removing": "erasing selection...  LClick=add  Esc=deselect",
                "selected": "drag inside=move  Ctrl+drag=copy  outside=add  RClick=erase  H/V=mirror  Del=delete",
            }.get(self._marquee_state, ("COPYING" if self._sel_copy else "MOVING") + " - release to place  H/V=mirror")
        if tool == "rect":
            if self._marquee_state == "boxing":
                return {"replace": "release to select", "add": "release to add to selection",
                        "subtract": "release to remove from selection"}[self._box_mode]
            if self._marquee_state == "moving":
                return ("COPYING" if self._sel_copy else "MOVING") + " - release to place  H/V=mirror"
            if self._marquee_state == "selected":
                return "drag inside=move  Ctrl+drag=copy  drag outside=new  Shift=add  RDrag=cut  H/V=mirror"
            return "Drag a box to select (can start outside the canvas)  Shift+drag=add  RDrag=cut out"
        if tool == "line":
            return "Drag=draw line  Shift=snap to 45  Ctrl+Z/Y=undo/redo"
        if tool == "curve":
            if self._line_phase in ("bend", "bending"):
                return "Drag=bend curve  Esc/RClick=cancel  other tool=keep straight"
            return "Drag=set ends, then drag again to bend"
        if tool == "fill":
            level = self.panel.get_texture()
            texture = f"texture {level:g}" if level > 0 else "solid colour (raise Texture to vary)"
            return ("[in selection]  " if self._sel_mask is not None else "") + f"Click=fill  {texture}"
        constraint = "[in selection]  " if self._sel_mask is not None else ""
        if tool in ("brush", "erase"):
            brush = self.panel.get_brush()
            size = "fixed size" if brush.custom else f"size {self.panel.brush_size_slider.value}"
            texture = f"  texture {self.panel.get_texture():g}" if tool == "brush" and self.panel.get_texture() > 0 else ""
            return constraint + f"{brush.name} ({size}){texture}  RClick a brush shape=edit/copy it"
        return constraint + "Ctrl+Z=undo layer  Ctrl+Alt+Z=undo layer change  MMB=pan Home=recentre  E=pick L=line C=curve"

    def _bar_buttons(self):
        """Top-bar buttons currently shown, left to right."""
        buttons = [self.pivot_btn, self.show_pivot_btn, self.resize_btn, self.grid_btn]
        if self._sel_mask is not None or self._sel_pixels is not None:
            buttons = [self.deselect_btn, self.mirror_h_btn, self.mirror_v_btn] + buttons
        return buttons

    # ------------------------------------------------------------------
    # Sprite pivot
    # ------------------------------------------------------------------

    def _toggle_pivot_mode(self):
        self._set_pivot_mode(not self._placing_pivot)

    def _set_pivot_mode(self, on):
        if on:
            self._settle()
            self._commit_pending_curve()
        self._placing_pivot = on
        self.pivot_btn.focused = on

    def set_pivot(self, row, col=None):
        """Put the pivot of every selected layer on pixel (row, col), or remove
        it with set_pivot(None). Undo with Ctrl+Alt+Z, like other layer changes."""
        pivot = None if row is None else (int(row), int(col))
        if pivot is not None and not self.canvas.is_valid(*pivot):
            return
        layers = self.canvas.target_layers()
        if all(layer.pivot == pivot for layer in layers):
            return
        with self._doc.action():
            for layer in layers:
                layer.pivot = pivot
        many = f" on {len(layers)} layers" if len(layers) > 1 else ""
        self._flash(f"Pivot set at x:{pivot[1]} y:{pivot[0]}{many}" if pivot else f"Pivot removed{many}")

    def _toggle_show_pivot(self):
        self._show_pivot = not self._show_pivot
        self.show_pivot_btn.focused = self._show_pivot

    def _draw_pivot(self):
        """Crosshair on the selected layer's pivot (unless hidden), and a preview
        under the mouse while placing it."""
        marks = []
        pivot = self.canvas.active_layer.pivot
        if pivot is not None and self._show_pivot:
            marks.append((pivot, (255, 0, 200)))
        if self._placing_pivot:
            hovered = self._hovered_cell()
            if hovered is not None:
                marks.append((hovered, (0, 200, 255)))
        if not marks:
            return
        zoom = self.renderer.zoom
        prev_clip = self.screen.get_clip()
        self.screen.set_clip(self._view_area())
        for (row, col), colour in marks:
            x0, y0 = self.canvas_x + col * zoom, self.canvas_y + row * zoom
            size = max(1, round(zoom))
            cx, cy = round(x0 + zoom / 2), round(y0 + zoom / 2)
            arm = max(8, round(zoom * 2.5))
            gap = max(2, size // 2 + 2)
            for (ax, ay), (bx, by) in (((cx - arm, cy), (cx - gap, cy)), ((cx + gap, cy), (cx + arm, cy)),
                                       ((cx, cy - arm), (cx, cy - gap)), ((cx, cy + gap), (cx, cy + arm))):
                pygame.draw.line(self.screen, (0, 0, 0), (ax, ay), (bx, by), 3)
                pygame.draw.line(self.screen, colour, (ax, ay), (bx, by), 1)
            cell = pygame.Rect(round(x0), round(y0), size, size)
            if size >= 3:
                pygame.draw.rect(self.screen, (0, 0, 0), cell.inflate(2, 2), 1)
                pygame.draw.rect(self.screen, colour, cell, 1)
            else:
                pygame.draw.rect(self.screen, colour, cell)
        self.screen.set_clip(prev_clip)

    def _toggle_grid(self):
        self._show_grid = not self._show_grid
        self.grid_btn.focused = self._show_grid

    def _draw_status_bar(self):
        sw, sh = self.screen.get_size()
        left, right = PANEL_WIDTH, sw - self.layer_panel.width
        font = self.fonts.small_font
        prev_clip = self.screen.get_clip()
        top = pygame.Rect(left, 0, right - left, STATUS_H)
        bottom = pygame.Rect(left, sh - HINT_H, right - left, HINT_H)
        pygame.draw.rect(self.screen, BAR_BG, top)
        pygame.draw.rect(self.screen, BAR_BG, bottom)

        bar_buttons = self._bar_buttons()
        btn_x = right - 4 - sum(b.width + 4 for b in bar_buttons) + 4
        for rect, text in (
            (pygame.Rect(left, 0, btn_x - 4 - left, STATUS_H), self._status_text()),  # stop short of the buttons
            (bottom, self._hint_text()),
        ):
            self.screen.set_clip(rect)
            surf = font.render(text, True, (220, 220, 220))
            self.screen.blit(surf, (rect.x + 8, rect.centery - surf.get_height() // 2))
        self.screen.set_clip(prev_clip)
        x = btn_x
        for b in bar_buttons:
            b.draw(self.screen, x, 2)
            x += b.width + 4
