import colorsys

import pygame
from label import Label
from button import Button
from slider import Slider
from colour_preview import ColourPreview
from line_divider import LineDivider
from swatch import PaletteSwatch
from brush_swatch import BrushSwatch
from brushes import PRESETS
from colour_utils import hsv2rgb, rgb2hsv

WIDTH = 250
SCROLL_STEP = 40        # px per mouse-wheel notch
SCROLLBAR_X = 241       # sits in the gap right of the 8-wide swatch rows
SCROLLBAR_W = 6
SWATCHES_PER_ROW = 8

# (h 0-360, s 0-1, v 0-1)
PALETTE = [
    # Neutrals
    (0, 0.0, 0.0),   (0, 0.0, 0.2),   (0, 0.0, 0.4),   (0, 0.0, 0.55),
    (0, 0.0, 0.7),   (0, 0.0, 0.85),  (0, 0.0, 1.0),   (30, 0.35, 0.75),
    # Reds & oranges
    (0, 1.0, 0.6),   (0, 1.0, 1.0),   (10, 1.0, 1.0),  (20, 1.0, 1.0),
    (30, 1.0, 1.0),  (40, 1.0, 1.0),  (55, 1.0, 1.0),  (30, 0.65, 0.4),
    # Greens
    (80, 0.9, 0.7),  (100, 1.0, 0.5), (120, 0.9, 0.7), (120, 0.7, 1.0),
    (145, 0.8, 0.7), (160, 0.8, 0.8), (170, 0.7, 0.9), (180, 0.9, 0.8),
    # Blues & purples
    (195, 0.7, 1.0), (210, 0.8, 1.0), (225, 0.9, 0.9), (240, 1.0, 0.8),
    (255, 0.9, 0.8), (270, 0.8, 0.7), (300, 0.9, 0.8), (330, 0.7, 1.0),
]


class PalettePanel:
    """Left sidebar for the pixel art app."""

    def __init__(self, fonts, screen_height):
        self.fonts = fonts
        self.screen_height = screen_height
        self.component_list = []
        self.tool = "brush"
        self._active_swatch = None          # focused default-palette swatch
        self._active_canvas_colour = None   # (r,g,b) of focused canvas-colours swatch
        self._active_canvas_swatch = None   # reference to that swatch widget
        self._active_canvas_slot_id = None   # slot id of focused canvas-colours swatch
        self._hovered_canvas_slot_id = None  # slot id under mouse cursor
        # Several canvas colours can be selected (Ctrl/Shift+click). The focused
        # one above is the "primary": the sliders show it. Moving a slider then
        # shifts every selected colour by the same amount.
        self._selected_canvas_ids = []       # slot ids, in the order selected
        self._canvas_anchor = None           # slot id Shift+click ranges start from
        self._canvas_rgb = {}                # slot id -> current (r, g, b), selected ones
        self._canvas_bases = {}              # slot id -> (h 0-360, s 0-1, v 0-1) when the shift began
        self._slider_base = (0, 0, 0)        # slider values when the shift began
        self.on_palette_colour_changed = None   # (old_rgb, new_rgb) - one colour (older hook)
        self.on_canvas_colours_changed = None   # [(slot_id, old_rgb, new_rgb), ...]
        self.on_canvas_colour_selected = None
        self._canvas_slot_data = []
        self.canvas_colour_rows = []
        # Brush shapes: presets plus custom ones (the app supplies those via set_brushes)
        self.brushes = list(PRESETS)
        self.selected_brush = PRESETS[0]
        self.brush_rows = []
        self.on_new_brush = None     # () -> None, "+ New Brush" clicked
        self.on_edit_brush = None    # (brush) -> None, a brush right-clicked
        # Scrolling, for when the panel is taller than the window
        self.scroll_y = 0
        self._content_h = 0
        self._scroll_drag = None     # mouse-y offset into the thumb while dragging it
        self._build()

    def _build(self):
        self.hue_slider = Slider(self.fonts.small_font, 0, 360, WIDTH - 120, default_value=0, top_padding=2)
        self.sat_slider = Slider(self.fonts.small_font, 0, 100, WIDTH - 120, default_value=100, top_padding=2)
        self.val_slider = Slider(self.fonts.small_font, 0, 100, WIDTH - 120, default_value=0, top_padding=2)
        self.hue_slider.on_change = self._on_slider_change
        self.sat_slider.on_change = self._on_slider_change
        self.val_slider.on_change = self._on_slider_change

        self.colour_preview = ColourPreview(50, 50, self.hue_slider, self.sat_slider, self.val_slider)

        f = self.fonts.small_font
        # (tool, label, width) — two rows so the sidebar stays the same height
        tool_rows = [
            [("brush", "Brush", 60), ("fill", "Fill", 50), ("erase", "Erase", 60), ("pick", "Pick", 55)],
            [("marquee", "Select", 66), ("rect", "Rect", 52), ("line", "Line", 50), ("curve", "Curve", 58)],
        ]
        self.tool_buttons = {}
        self.tool_button_rows = []
        for row in tool_rows:
            buttons = []
            for tool, label, width in row:
                btn = Button(width, 22, lambda t=tool: self._set_tool(t), label, f)
                self.tool_buttons[tool] = btn
                buttons.append(btn)
            self.tool_button_rows.append(buttons)
        self.tool_buttons["brush"].focused = True

        self.brush_size_slider = Slider(self.fonts.small_font, 1, 15, WIDTH - 120, default_value=1, top_padding=2)
        self.new_brush_btn = Button(230, 22, lambda: self.on_new_brush and self.on_new_brush(),
                                    "+ New Brush", self.fonts.small_font, left_padding=5)
        self._build_brush_rows()
        # Texture (brush, lines and fill). Stored as 0-100 (sliders are whole
        # numbers), shown and used as 0-1
        self.texture_slider = Slider(self.fonts.small_font, 0, 100, WIDTH - 120, default_value=0, top_padding=2,
                                     formatter=lambda v: f"{v / 100:g}")

        self.palette_rows = []
        for row_start in range(0, len(PALETTE), SWATCHES_PER_ROW):
            row = []
            for h, s, v in PALETTE[row_start:row_start + SWATCHES_PER_ROW]:
                swatch = PaletteSwatch(h, s, v, action=None)
                swatch.action = lambda sw=swatch: self._pick_swatch(sw)
                row.append(swatch)
            self.palette_rows.append(row)

        self.add_colour_btn = Button(230, 22, self._save_color_to_palette, "+ Add Color to Palette", self.fonts.small_font, left_padding=5)
        # Project = editable .npz with all layers; Export = flattened PNG image
        self.clear_btn      = Button(115, 25, lambda: None, "Clear",        self.fonts.small_font)
        self.save_btn       = Button(115, 25, lambda: None, "Export PNG",   self.fonts.small_font, left_padding=3)
        self.save_bin_btn   = Button(115, 25, lambda: None, "Save Project", self.fonts.small_font)
        self.load_bin_btn   = Button(115, 25, lambda: None, "Open",         self.fonts.small_font, left_padding=3)

        self._rebuild_component_list()

    def _rebuild_component_list(self):
        self.component_list = [
            Label("Pixel Art", self.fonts.header),
            LineDivider(WIDTH, top_padding=4, bottom_padding=4),
            self.colour_preview,
            Label("Hue:",        self.fonts.small_font, top_padding=2),
            self.hue_slider,
            Label("Sat:",        self.fonts.small_font, top_padding=2),
            self.sat_slider,
            Label("Val:",        self.fonts.small_font, top_padding=2),
            self.val_slider,
            LineDivider(WIDTH, top_padding=5, bottom_padding=5),
            Label("Tool:", self.fonts.small_font),
            *self.tool_button_rows,
            Label("Brush Size:", self.fonts.small_font, top_padding=4),
            self.brush_size_slider,
            Label("Brush Shape:", self.fonts.small_font, top_padding=4),
            *self.brush_rows,
            self.new_brush_btn,
            Label("Texture:", self.fonts.small_font, top_padding=4),
            self.texture_slider,
            LineDivider(WIDTH, top_padding=5, bottom_padding=5),
            Label("Canvas Colors:", self.fonts.small_font),
        ]
        if self.canvas_colour_rows:
            self.component_list.extend(self.canvas_colour_rows)
        else:
            self.component_list.append(Label("(none yet)", self.fonts.small_font))
        self.component_list.append(LineDivider(WIDTH, top_padding=5, bottom_padding=5))
        self.component_list.append(Label("Palette:", self.fonts.small_font))
        self.component_list.append(self.add_colour_btn)
        self.component_list.extend(self.palette_rows)
        self.component_list.append(LineDivider(WIDTH, top_padding=6, bottom_padding=6))
        self.component_list.append([self.clear_btn, self.save_btn])
        self.component_list.append([self.save_bin_btn, self.load_bin_btn])

    def _set_tool(self, tool):
        self.tool = tool
        for name, btn in self.tool_buttons.items():
            btn.focused = (name == tool)

    def _pick_swatch(self, swatch):
        # Clear canvas-colours mode
        self._clear_canvas_selection()
        # Activate this default-palette swatch
        if self._active_swatch and self._active_swatch is not swatch:
            self._active_swatch.focused = False
        self._active_swatch = swatch
        swatch.focused = True
        self.hue_slider.value = int(round(swatch.h))
        self.sat_slider.value = int(round(swatch.s * 100))
        self.val_slider.value = int(round(swatch.v * 100))

    def _on_slider_change(self, _):
        # Only canvas-colours swatches drive live canvas updates
        if self._active_canvas_colour is None:
            return
        if len(self._selected_canvas_ids) > 1:
            self._shift_selected_colours()
            return
        old_rgb = self._active_canvas_colour
        h = self.hue_slider.value
        s = self.sat_slider.value / 100.0
        v = self.val_slider.value / 100.0
        new_rgb = hsv2rgb(h, s, v)
        if new_rgb == old_rgb:
            return
        self._active_canvas_colour = new_rgb
        self._canvas_rgb[self._active_canvas_slot_id] = new_rgb
        self._emit_changes([(self._active_canvas_slot_id, old_rgb, new_rgb)])

    def _shift_selected_colours(self):
        """Move every selected canvas colour by how far the sliders have moved
        since the selection was made: hue turns round the colour wheel, saturation
        and value go up/down (stopping at 0 and 1). Each colour is worked out from
        where it started, so dragging a slider back undoes a clamp exactly."""
        bh, bs, bv = self._slider_base
        dh = self.hue_slider.value - bh
        ds = (self.sat_slider.value - bs) / 100.0
        dv = (self.val_slider.value - bv) / 100.0
        changes = []
        for sid in self._selected_canvas_ids:
            h, s, v = self._canvas_bases[sid]
            new_rgb = hsv2rgb((h + dh) % 360, min(1.0, max(0.0, s + ds)), min(1.0, max(0.0, v + dv)))
            old_rgb = self._canvas_rgb[sid]
            if new_rgb != old_rgb:
                changes.append((sid, old_rgb, new_rgb))
                self._canvas_rgb[sid] = new_rgb
        if not changes:
            return
        self._active_canvas_colour = self._canvas_rgb[self._active_canvas_slot_id]
        self._emit_changes(changes)

    def _emit_changes(self, changes):
        if self.on_canvas_colours_changed:
            self.on_canvas_colours_changed(changes)
        elif self.on_palette_colour_changed:
            for _, old_rgb, new_rgb in changes:
                self.on_palette_colour_changed(old_rgb, new_rgb)

    def _reset_colour_shift(self):
        """Start a new shift from the selected colours as they are now."""
        self._canvas_bases = {}
        for sid in self._selected_canvas_ids:
            h, s, v = colorsys.rgb_to_hsv(*(c / 255.0 for c in self._canvas_rgb[sid]))
            self._canvas_bases[sid] = (h * 360, s, v)
        self._slider_base = (self.hue_slider.value, self.sat_slider.value, self.val_slider.value)

    def get_active_swatch_id(self):
        return self._active_swatch.swatch_id if self._active_swatch is not None else -1

    # ------------------------------------------------------------------
    # Brush shapes
    # ------------------------------------------------------------------

    def _build_brush_rows(self):
        self.brush_rows = []
        for start in range(0, len(self.brushes), SWATCHES_PER_ROW):
            row = []
            for brush in self.brushes[start:start + SWATCHES_PER_ROW]:
                sw = BrushSwatch(brush, action=lambda b=brush: self.select_brush(b))
                sw.focused = brush is self.selected_brush
                row.append(sw)
            self.brush_rows.append(row)

    def set_brushes(self, brushes, selected=None):
        """Replace the brush list (presets + custom), keeping or changing the selection."""
        self.brushes = list(brushes)
        if selected is not None:
            self.selected_brush = selected
        if self.selected_brush not in self.brushes:
            self.selected_brush = self.brushes[0]
        self._build_brush_rows()
        self._rebuild_component_list()

    def select_brush(self, brush):
        self.selected_brush = brush
        for row in self.brush_rows:
            for sw in row:
                sw.focused = sw.brush is brush

    def get_brush(self):
        return self.selected_brush

    def get_brush_footprint(self):
        """Cells the current brush covers (presets scale with Brush Size)."""
        return self.selected_brush.footprint(self.get_brush_radius())

    def handle_right_click(self, pos):
        for row in self.brush_rows:
            for sw in row:
                if sw.collide_with(pos):
                    if self.on_edit_brush:
                        self.on_edit_brush(sw.brush)
                    return True
        for row in self.canvas_colour_rows:
            for swatch in row:
                if swatch.collide_with(pos):
                    self._duplicate_swatch(swatch)
                    return True
        for row in self.palette_rows:
            for swatch in row:
                if swatch.collide_with(pos):
                    self._duplicate_swatch(swatch)
                    return True
        return False

    def _duplicate_swatch(self, swatch):
        new_swatch = PaletteSwatch(swatch.h, swatch.s, swatch.v, action=None)
        new_swatch.action = lambda sw=new_swatch: self._pick_swatch(sw)
        if self.palette_rows and len(self.palette_rows[-1]) < SWATCHES_PER_ROW:
            self.palette_rows[-1].append(new_swatch)
        else:
            self.palette_rows.append([new_swatch])
        self._rebuild_component_list()

    def _save_color_to_palette(self):
        h = self.hue_slider.value
        s = self.sat_slider.value / 100.0
        v = self.val_slider.value / 100.0
        swatch = PaletteSwatch(h, s, v, action=None)
        swatch.action = lambda sw=swatch: self._pick_swatch(sw)
        if self.palette_rows and len(self.palette_rows[-1]) < SWATCHES_PER_ROW:
            self.palette_rows[-1].append(swatch)
        else:
            self.palette_rows.append([swatch])
        self._rebuild_component_list()

    def update_canvas_colours(self, slot_data):
        """Refresh the canvas colours section from a list of (slot_id, (r, g, b)) pairs."""
        if slot_data == self._canvas_slot_data:
            return
        self._canvas_slot_data = list(slot_data)
        self._active_canvas_swatch = None  # old widget objects gone; restore ref below
        self.canvas_colour_rows = []
        for i in range(0, len(slot_data), SWATCHES_PER_ROW):
            row = []
            for slot_id, (r, g, b) in slot_data[i:i + SWATCHES_PER_ROW]:
                h, s, v = rgb2hsv(r, g, b)
                swatch = PaletteSwatch(h, s / 100.0, v / 100.0, action=None)
                swatch.slot_id = slot_id
                swatch.action = lambda sid=slot_id: self._click_canvas_colour(sid)
                row.append(swatch)
            self.canvas_colour_rows.append(row)

        # Keep the selection, minus colours that no longer exist (painted over,
        # or undone), so slider moves don't recolour pixels with no slot behind them
        current = dict(slot_data)
        kept = [sid for sid in self._selected_canvas_ids if sid in current]
        lost = len(kept) != len(self._selected_canvas_ids)
        self._selected_canvas_ids = kept
        self._canvas_rgb = {sid: current[sid] for sid in kept}
        if self._active_canvas_slot_id not in current:
            self._active_canvas_slot_id = kept[-1] if kept else None
            if self._active_canvas_slot_id is not None:
                self.pick_colour(*current[self._active_canvas_slot_id])
        if self._canvas_anchor not in current:
            self._canvas_anchor = self._active_canvas_slot_id
        self._active_canvas_colour = current.get(self._active_canvas_slot_id)
        if lost:
            self._reset_colour_shift()
        self._refresh_canvas_focus()
        self._rebuild_component_list()

    def _canvas_swatches(self):
        return [sw for row in self.canvas_colour_rows for sw in row]

    def _refresh_canvas_focus(self):
        selected = set(self._selected_canvas_ids)
        several = len(selected) > 1
        self._active_canvas_swatch = None
        for sw in self._canvas_swatches():
            sw.selected = several and sw.slot_id in selected
            sw.focused = sw.slot_id == self._active_canvas_slot_id
            if sw.focused:
                self._active_canvas_swatch = sw

    def _clear_canvas_selection(self):
        self._selected_canvas_ids = []
        self._canvas_rgb = {}
        self._canvas_bases = {}
        self._active_canvas_colour = None
        self._active_canvas_slot_id = None
        self._canvas_anchor = None
        self._refresh_canvas_focus()

    def selected_canvas_slot_ids(self):
        return list(self._selected_canvas_ids)

    def sync_sliders_to_active_canvas_colour(self):
        """Move the HSV sliders to the focused canvas colour, if there is one."""
        if self._active_canvas_colour is not None:
            self.pick_colour(*self._active_canvas_colour)
            self._reset_colour_shift()

    def select_canvas_colour_by_rgb(self, r, g, b):
        """Select the first canvas colour swatch matching (r, g, b), if any."""
        for slot_id, rgb in self._canvas_slot_data:
            if rgb == (r, g, b):
                self.select_canvas_colours([slot_id], mode="only")
                return

    def _click_canvas_colour(self, slot_id):
        mods = pygame.key.get_mods()
        mode = ("range" if mods & pygame.KMOD_SHIFT
                else "toggle" if mods & pygame.KMOD_CTRL else "only")
        self.select_canvas_colours([slot_id], mode)

    def select_canvas_colours(self, slot_ids, mode="only"):
        """Select canvas colours. mode: "only" = just these; "toggle" = add/remove
        (Ctrl+click); "range" = everything from the last clicked one to here
        (Shift+click)."""
        order = [sid for sid, _ in self._canvas_slot_data]
        slot_ids = [sid for sid in slot_ids if sid in order]
        if not slot_ids:
            return
        clicked = slot_ids[-1]
        selected = list(self._selected_canvas_ids)
        primary = clicked
        if mode == "toggle":
            if clicked in selected:
                selected.remove(clicked)
                primary = (self._active_canvas_slot_id
                           if self._active_canvas_slot_id in selected
                           else selected[-1] if selected else None)
            else:
                selected.append(clicked)
            self._canvas_anchor = clicked
        elif mode == "range" and self._canvas_anchor in order:
            a, b = sorted((order.index(self._canvas_anchor), order.index(clicked)))
            selected = order[a:b + 1]
        else:
            selected = slot_ids
            self._canvas_anchor = clicked

        # Clear default-palette mode
        if self._active_swatch is not None:
            self._active_swatch.focused = False
            self._active_swatch = None
        current = dict(self._canvas_slot_data)
        self._selected_canvas_ids = selected
        self._canvas_rgb = {sid: current[sid] for sid in selected}
        self._active_canvas_slot_id = primary
        self._active_canvas_colour = current.get(primary)
        self._refresh_canvas_focus()
        if primary is not None:
            self.pick_colour(*current[primary])
        self._reset_colour_shift()
        if primary is not None and self.on_canvas_colour_selected:
            self.on_canvas_colour_selected(primary, *current[primary])

    def update_hover(self, mouse_pos):
        """Update hovered canvas colour slot id using last-drawn swatch rects."""
        hovered = None
        for swatch in self._canvas_swatches():
            if swatch.collide_with(mouse_pos):
                hovered = swatch.slot_id
                break
        self._hovered_canvas_slot_id = hovered

    def get_hovered_canvas_slot_id(self):
        return self._hovered_canvas_slot_id

    def pick_colour(self, r, g, b):
        h, s, v = rgb2hsv(r, g, b)
        self.hue_slider.value = h
        self.sat_slider.value = s
        self.val_slider.value = v

    def get_current_rgb(self):
        h = self.hue_slider.value
        s = self.sat_slider.value / 100.0
        v = self.val_slider.value / 100.0
        return hsv2rgb(h, s, v)

    def get_texture(self):
        """Colour variation for brush, lines and fill: 0 = block colour, 1 = very varied."""
        return self.texture_slider.value / 100

    get_fill_texture = get_texture

    def get_brush_radius(self):
        return self.brush_size_slider.value - 1

    def get_clicked_component(self, event_pos):
        for component in self.component_list:
            if isinstance(component, list):
                for sub in component:
                    if hasattr(sub, "collide_with") and sub.collide_with(event_pos):
                        return sub
            elif hasattr(component, "collide_with") and component.collide_with(event_pos):
                return component
        return None

    def is_on_panel(self, pos):
        return 0 <= pos[0] < WIDTH

    # ------------------------------------------------------------------
    # Scrolling
    # ------------------------------------------------------------------

    def _measure_content(self):
        h = 10
        for component in self.component_list:
            h += component[0].height if isinstance(component, list) else component.height
        return h + 10

    @property
    def max_scroll(self):
        return max(0, self._content_h - self.screen_height)

    def _clamp_scroll(self):
        self.scroll_y = max(0, min(self.max_scroll, self.scroll_y))

    def scroll(self, notches):
        """Mouse wheel over the panel: positive = up."""
        self.scroll_y -= notches * SCROLL_STEP
        self._clamp_scroll()

    def _thumb_rect(self):
        """Scrollbar handle, or None when everything fits."""
        if self.max_scroll <= 0:
            return None
        track = self.screen_height - 8
        thumb_h = max(30, round(track * self.screen_height / self._content_h))
        thumb_y = 4 + round((track - thumb_h) * self.scroll_y / self.max_scroll)
        return pygame.Rect(SCROLLBAR_X, thumb_y, SCROLLBAR_W, thumb_h)

    def start_scroll_drag(self, pos):
        """Mouse down: grab the scrollbar if pos is on it. Clicking the track
        jumps the handle there. Returns True if the scrollbar took the click."""
        thumb = self._thumb_rect()
        if thumb is None or not (SCROLLBAR_X - 2 <= pos[0] < SCROLLBAR_X + SCROLLBAR_W + 2):
            return False
        if not thumb.collidepoint(thumb.x, pos[1]):
            self._scroll_to_thumb_y(pos[1] - thumb.height // 2, thumb.height)
            thumb = self._thumb_rect()
        self._scroll_drag = pos[1] - thumb.y
        return True

    @property
    def dragging_scrollbar(self):
        return self._scroll_drag is not None

    def drag_scroll(self, pos):
        thumb = self._thumb_rect()
        if self._scroll_drag is not None and thumb is not None:
            self._scroll_to_thumb_y(pos[1] - self._scroll_drag, thumb.height)

    def stop_scroll_drag(self):
        self._scroll_drag = None

    def _scroll_to_thumb_y(self, thumb_y, thumb_h):
        track = self.screen_height - 8
        span = max(1, track - thumb_h)
        self.scroll_y = round((thumb_y - 4) / span * self.max_scroll)
        self._clamp_scroll()

    def draw(self, screen):
        pygame.draw.rect(screen, (220, 220, 220), (0, 0, WIDTH, self.screen_height))

        # Content can change height (canvas colours come and go) and the window
        # can be resized, so re-measure and keep the scroll in range every frame
        self._content_h = self._measure_content()
        self._clamp_scroll()

        prev_clip = screen.get_clip()
        screen.set_clip(pygame.Rect(0, 0, WIDTH, self.screen_height))
        y_offset = 10 - self.scroll_y
        for component in self.component_list:
            if isinstance(component, list):
                x_offset = 0
                for sub in component:
                    sub.draw(screen, sub.left_padding + x_offset, y_offset)
                    x_offset += sub.width
                y_offset += component[0].height
            else:
                component.draw(screen, component.left_padding, y_offset)
                y_offset += component.height
        screen.set_clip(prev_clip)

        pygame.draw.rect(screen, (80, 80, 80), (0, 0, WIDTH, self.screen_height), 3)
        thumb = self._thumb_rect()
        if thumb is not None:
            pygame.draw.rect(screen, (195, 195, 195), (SCROLLBAR_X, 4, SCROLLBAR_W, self.screen_height - 8))
            colour = (90, 90, 90) if self._scroll_drag is not None else (130, 130, 130)
            pygame.draw.rect(screen, colour, thumb, border_radius=3)
