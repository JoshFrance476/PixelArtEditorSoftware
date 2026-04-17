import pygame
from ui.widgets.label import Label
from ui.widgets.button import Button
from ui.widgets.slider import Slider
from ui.widgets.colour_preview import ColourPreview
from ui.widgets.line_divider import LineDivider
from pixel_art.swatch import PaletteSwatch
from utils.colour_utils import hsv2rgb, rgb2hsv

WIDTH = 250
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
        self.on_palette_colour_changed = None
        self.on_canvas_colour_selected = None
        self._canvas_slot_data = []
        self.canvas_colour_rows = []
        self._build()

    def _build(self):
        self.hue_slider = Slider(self.fonts.small_font, 0, 360, WIDTH - 120, default_value=0, top_padding=2)
        self.sat_slider = Slider(self.fonts.small_font, 0, 100, WIDTH - 120, default_value=100, top_padding=2)
        self.val_slider = Slider(self.fonts.small_font, 0, 100, WIDTH - 120, default_value=0, top_padding=2)
        self.hue_slider.on_change = self._on_slider_change
        self.sat_slider.on_change = self._on_slider_change
        self.val_slider.on_change = self._on_slider_change

        self.colour_preview = ColourPreview(50, 50, self.hue_slider, self.sat_slider, self.val_slider)

        self.brush_btn = Button(80, 22, lambda: self._set_tool("brush"),   "Brush",  self.fonts.small_font)
        self.fill_btn  = Button(55, 22, lambda: self._set_tool("fill"),    "Fill",   self.fonts.small_font, left_padding=3)
        self.erase_btn = Button(80, 22, lambda: self._set_tool("erase"),   "Erase",  self.fonts.small_font, left_padding=3)
        self.pick_btn  = Button(108, 22, lambda: self._set_tool("pick"),   "Pick",   self.fonts.small_font)
        self.sel_btn   = Button(110, 22, lambda: self._set_tool("marquee"),"Select", self.fonts.small_font, left_padding=3)
        self.brush_btn.focused = True

        self.brush_size_slider = Slider(self.fonts.small_font, 1, 15, WIDTH - 120, default_value=1, top_padding=2)

        self.palette_rows = []
        for row_start in range(0, len(PALETTE), SWATCHES_PER_ROW):
            row = []
            for h, s, v in PALETTE[row_start:row_start + SWATCHES_PER_ROW]:
                swatch = PaletteSwatch(h, s, v, action=None)
                swatch.action = lambda sw=swatch: self._pick_swatch(sw)
                row.append(swatch)
            self.palette_rows.append(row)

        self.add_colour_btn = Button(230, 22, self._save_color_to_palette, "+ Add Color to Palette", self.fonts.small_font, left_padding=5)
        self.clear_btn      = Button(105, 25, lambda: None, "Clear",    self.fonts.small_font)
        self.save_btn       = Button(110, 25, lambda: None, "Save PNG", self.fonts.small_font, left_padding=3)
        self.save_bin_btn   = Button(105, 25, lambda: None, "Save .bin", self.fonts.small_font)
        self.load_bin_btn   = Button(110, 25, lambda: None, "Load .bin", self.fonts.small_font, left_padding=3)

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
            [self.brush_btn, self.fill_btn, self.erase_btn],
            [self.pick_btn, self.sel_btn],
            Label("Brush Size:", self.fonts.small_font, top_padding=4),
            self.brush_size_slider,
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
        self.brush_btn.focused = (tool == "brush")
        self.fill_btn.focused  = (tool == "fill")
        self.erase_btn.focused = (tool == "erase")
        self.pick_btn.focused  = (tool == "pick")
        self.sel_btn.focused   = (tool == "marquee")

    def _pick_swatch(self, swatch):
        # Clear canvas-colours mode
        if self._active_canvas_swatch is not None:
            self._active_canvas_swatch.focused = False
            self._active_canvas_swatch = None
        self._active_canvas_colour = None
        self._active_canvas_slot_id = None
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
        old_rgb = self._active_canvas_colour
        h = self.hue_slider.value
        s = self.sat_slider.value / 100.0
        v = self.val_slider.value / 100.0
        new_rgb = hsv2rgb(h, s, v)
        if new_rgb == old_rgb:
            return
        self._active_canvas_colour = new_rgb
        if self.on_palette_colour_changed:
            self.on_palette_colour_changed(old_rgb, new_rgb)

    def get_active_swatch_id(self):
        return self._active_swatch.swatch_id if self._active_swatch is not None else -1

    def handle_right_click(self, pos):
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
                swatch.action = lambda sid=slot_id, cr=r, cg=g, cb=b, sw=swatch: self._pick_canvas_colour(sid, cr, cg, cb, sw)
                if self._active_canvas_slot_id == slot_id:
                    self._active_canvas_colour = (r, g, b)
                    swatch.focused = True
                    self._active_canvas_swatch = swatch
                row.append(swatch)
            self.canvas_colour_rows.append(row)
        self._rebuild_component_list()

    def select_canvas_colour_by_rgb(self, r, g, b):
        """Select the first canvas colour swatch matching (r, g, b), if any."""
        flat_swatches = [sw for row in self.canvas_colour_rows for sw in row]
        for (_, rgb), swatch in zip(self._canvas_slot_data, flat_swatches):
            if rgb == (r, g, b):
                swatch.action()
                return

    def _pick_canvas_colour(self, slot_id, r, g, b, swatch):
        # Clear default-palette mode
        if self._active_swatch is not None:
            self._active_swatch.focused = False
            self._active_swatch = None
        # Clear previous canvas-colours swatch
        if self._active_canvas_swatch is not None:
            self._active_canvas_swatch.focused = False
        self._active_canvas_colour = (r, g, b)
        self._active_canvas_slot_id = slot_id
        self._active_canvas_swatch = swatch
        swatch.focused = True
        self.pick_colour(r, g, b)
        if self.on_canvas_colour_selected:
            self.on_canvas_colour_selected(slot_id, r, g, b)

    def update_hover(self, mouse_pos):
        """Update hovered canvas colour slot id using last-drawn swatch rects."""
        hovered = None
        flat_swatches = [sw for row in self.canvas_colour_rows for sw in row]
        for (slot_id, _), swatch in zip(self._canvas_slot_data, flat_swatches):
            if swatch.collide_with(mouse_pos):
                hovered = slot_id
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

    def draw(self, screen):
        pygame.draw.rect(screen, (220, 220, 220), (0, 0, WIDTH, self.screen_height))
        pygame.draw.rect(screen, (80, 80, 80),    (0, 0, WIDTH, self.screen_height), 3)

        y_offset = 10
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
