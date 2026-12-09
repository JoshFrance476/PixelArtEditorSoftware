import time

import numpy as np
import pygame

from button import Button

WIDTH = 190             # default and narrowest width
MAX_WIDTH = 600
EDGE_GRAB = 4           # px either side of the left edge that grab it for resizing
MAX_LAYERS = 32
ROW_H = 34
THUMB = 28
INDENT = 12
DOUBLE_CLICK_S = 0.4
DRAG_START_PX = 5       # move this far before a click becomes a drag
AUTOSCROLL_EDGE = 18
DROP_COLOUR = (30, 110, 230)
SCROLL_STEP = ROW_H

_TEXT = (30, 30, 30)


class LayerPanel:
    """Right sidebar: layer/group list (top first) and layer buttons.

    The app sets the on_* callbacks. Rows: click to select, double-click to
    rename, the eye box toggles visibility, and a group's arrow opens/closes it.
    """

    def __init__(self, fonts, screen):
        self.fonts = fonts
        self.screen = screen

        self.on_new = self.on_duplicate = self.on_delete = None
        self.on_move_up = self.on_move_down = self.on_merge_down = None
        self.on_group = self.on_ungroup = None
        self.on_select = None             # (item)
        self.on_toggle_visible = None     # (item)
        self.on_toggle_collapse = None    # (group)
        self.on_rename = None             # (item or None for the selected one)
        self.on_undo_layers = self.on_redo_layers = None
        self.on_move_item = None          # (item, parent, index) — a row was dragged and dropped
        self._last_row_click = (None, 0.0)
        self._drag = None                 # {"item", "start", "pos", "active"} while the mouse is down on a row
        self._canvas = None
        # Width can be changed by dragging the left edge
        self.width = WIDTH
        self.reserved = 0                 # px the rest of the window needs (set by the app)
        self._resize_grab = None          # mouse x offset from the edge while resizing

        f = fonts.small_font

        def btn(label, cb_name, width=56):
            return Button(width, 22, lambda: self._fire(cb_name), label, f)
        self.button_rows = [
            [btn("New", "on_new"), btn("Dup", "on_duplicate"), btn("Del", "on_delete")],
            [btn("Up", "on_move_up"), btn("Down", "on_move_down"), btn("Merge", "on_merge_down")],
            [btn("Group", "on_group", 50), btn("Ungroup", "on_ungroup", 64), btn("Rename", "on_rename", 56)],
        ]
        self.undo_row = [btn("Undo", "on_undo_layers", 85), btn("Redo", "on_redo_layers", 85)]
        self._base_widths = {id(b): b.width for row in self.button_rows + [self.undo_row] for b in row}

        self._row_hits = []         # [(row_rect, eye_rect, arrow_rect or None, item)]
        self._thumbs = {}           # layer uid -> Surface
        self._thumb_version = None
        self.scroll_y = 0
        self._list_rect = None

    def _fire(self, name):
        cb = getattr(self, name)
        if cb:
            cb(None) if name == "on_rename" else cb()

    @property
    def x(self):
        return self.screen.get_width() - self.width

    # ------------------------------------------------------------------
    # Resizing by dragging the left edge
    # ------------------------------------------------------------------

    def max_width(self):
        return max(WIDTH, min(MAX_WIDTH, self.screen.get_width() - self.reserved))

    def set_width(self, width):
        self.width = int(max(WIDTH, min(self.max_width(), width)))

    def on_resize_edge(self, pos):
        return abs(pos[0] - self.x) <= EDGE_GRAB and 0 <= pos[1] < self.screen.get_height()

    @property
    def resizing(self):
        return self._resize_grab is not None

    def start_resize(self, pos):
        self._resize_grab = pos[0] - self.x

    def resize_to(self, pos):
        if self._resize_grab is not None:
            self.set_width(self.screen.get_width() - (pos[0] - self._resize_grab))

    def stop_resize(self):
        was = self._resize_grab is not None
        self._resize_grab = None
        return was

    def is_on_panel(self, pos):
        return pos[0] >= self.x

    def scroll(self, notches):
        self.scroll_y = max(0, self.scroll_y - notches * SCROLL_STEP)   # clamped when drawn

    def handle_click(self, pos):
        for b in [b for row in self.button_rows for b in row] + self.undo_row:
            if b.rect is not None and b.collide_with(pos):
                b.action()
                return
        if self._list_rect is None or not self._list_rect.collidepoint(pos):
            return
        for row_rect, eye_rect, arrow_rect, item in self._row_hits:
            if eye_rect.collidepoint(pos):
                if self.on_toggle_visible:
                    self.on_toggle_visible(item)
                return
            if arrow_rect is not None and arrow_rect.collidepoint(pos):
                if self.on_toggle_collapse:
                    self.on_toggle_collapse(item)
                return
            if row_rect.collidepoint(pos):
                modified = pygame.key.get_mods() & (pygame.KMOD_CTRL | pygame.KMOD_SHIFT)
                # Pressing an already-selected row keeps a multi-selection until
                # release, so it can be dragged as a group; a plain click (no drag)
                # then selects just that row.
                deferred = (not modified and self._canvas is not None
                            and len(self._canvas.selected_items()) > 1
                            and item in self._canvas.selected_items())
                if self.on_select and not deferred:
                    self.on_select(item)
                last_item, last_t = self._last_row_click
                now = time.monotonic()
                if last_item is item and now - last_t < DOUBLE_CLICK_S and not modified:
                    self._last_row_click = (None, 0.0)
                    if self.on_rename:
                        self.on_rename(item)
                else:
                    self._last_row_click = (item, now)
                    # Might become a drag if the mouse moves while held
                    self._drag = {"item": item, "start": pos, "pos": pos, "active": False,
                                  "deferred": deferred}
                return

    # ------------------------------------------------------------------
    # Drag and drop
    # ------------------------------------------------------------------

    @property
    def drag_pending(self):
        return self._drag is not None

    @property
    def dragging(self):
        return self._drag is not None and self._drag["active"]

    def drag_motion(self, pos):
        d = self._drag
        if d is None:
            return
        d["pos"] = pos
        if not d["active"] and (abs(pos[0] - d["start"][0]) + abs(pos[1] - d["start"][1])) >= DRAG_START_PX:
            d["active"] = True
            self._last_row_click = (None, 0.0)       # a drag isn't half of a double-click
        if d["active"] and self._list_rect is not None:
            if pos[1] < self._list_rect.top + AUTOSCROLL_EDGE:
                self.scroll(1)
            elif pos[1] > self._list_rect.bottom - AUTOSCROLL_EDGE:
                self.scroll(-1)

    def end_drag(self, pos):
        """Mouse released: drop the dragged item if there's a valid spot."""
        d = self._drag
        target = self._drop_target(pos) if d is not None and d["active"] else None
        self._drag = None
        if d is not None and not d["active"] and d.get("deferred") and self.on_select:
            self.on_select(d["item"])            # it was a plain click after all
        if d is None or not d["active"]:
            return False
        if target is None or self.on_move_item is None:
            return False
        parent, index = target[0], target[1]
        self.on_move_item(d["item"], parent, index)
        return True

    def cancel_drag(self):
        self._drag = None

    def _drop_target(self, pos):
        """(parent, index, indicator) for dropping at pos, or None.
        indicator is ("line", x, y) or ("into", row_rect)."""
        canvas, d = self._canvas, self._drag
        if canvas is None or d is None or self._list_rect is None or not self._row_hits:
            return None
        item = d["item"]
        x, y = pos
        target = None
        for row_rect, _eye, _arrow, row_item in self._row_hits:
            top = row_rect.top
            if not (top <= y < top + ROW_H):
                continue
            frac = (y - top) / ROW_H
            parent = canvas.parent_of(row_item)
            idx = parent.children.index(row_item)
            if hasattr(row_item, "children"):
                if frac < 0.25:
                    target = (parent, idx + 1, ("line", row_rect.x, top))
                elif frac > 0.75 and row_item.collapsed:
                    target = (parent, idx, ("line", row_rect.x, top + ROW_H - 1))
                elif frac > 0.75:      # bottom edge of an open group: first thing inside it
                    target = (row_item, len(row_item.children), ("line", row_rect.x + INDENT, top + ROW_H - 1))
                else:
                    target = (row_item, len(row_item.children), ("into", row_rect))
            elif frac < 0.5:
                target = (parent, idx + 1, ("line", row_rect.x, top))
            else:
                target = (parent, idx, ("line", row_rect.x, top + ROW_H - 1))
            break
        if target is None:
            first, last = self._row_hits[0][0], self._row_hits[-1][0]
            if y >= last.top + ROW_H:            # below everything: bottom of the stack
                target = (canvas.root, 0, ("line", self.x + 6, last.top + ROW_H - 1))
            elif y < first.top:                  # above everything: top of the stack
                target = (canvas.root, len(canvas.root.children), ("line", self.x + 6, first.top))
            else:
                return None
        parent = target[0]
        if parent is item or (hasattr(item, "children") and item.contains(parent)):
            return None                           # can't put a group inside itself
        return target

    # ------------------------------------------------------------------

    def _thumbnail(self, layer):
        surf = self._thumbs.get(layer.uid)
        if surf is not None:
            return surf
        # Sample down to roughly thumbnail size first, so big layers stay cheap
        step = max(1, -(-max(layer.alpha.shape) // THUMB))
        pixels, alpha = layer.pixels[::step, ::step], layer.alpha[::step, ::step]
        rows, cols = alpha.shape
        layer_surf = pygame.Surface((cols, rows), pygame.SRCALPHA)
        pygame.surfarray.blit_array(layer_surf, pixels.swapaxes(0, 1))
        a = pygame.surfarray.pixels_alpha(layer_surf)
        a[:] = np.where(alpha.T, 255, 0)
        del a
        scale = THUMB / max(rows, cols)
        tw, th = max(1, round(cols * scale)), max(1, round(rows * scale))
        layer_surf = pygame.transform.scale(layer_surf, (tw, th))

        surf = pygame.Surface((THUMB, THUMB))
        cell = THUMB // 4
        for i in range(4):
            for j in range(4):
                shade = (235, 235, 235) if (i + j) % 2 == 0 else (200, 200, 200)
                pygame.draw.rect(surf, shade, (i * cell, j * cell, cell, cell))
        surf.blit(layer_surf, ((THUMB - tw) // 2, (THUMB - th) // 2))
        self._thumbs[layer.uid] = surf
        return surf

    def _fit_text(self, text, max_w):
        font = self.fonts.small_font
        if font.size(text)[0] <= max_w:
            return text
        while text and font.size(text + "..")[0] > max_w:
            text = text[:-1]
        return text + ".."

    @staticmethod
    def _draw_eye(screen, rect, visible, shown):
        pygame.draw.rect(screen, (250, 250, 250), rect)
        pygame.draw.rect(screen, (60, 60, 60), rect, 1)
        if visible:
            colour = (40, 40, 40) if shown else (150, 150, 150)   # grey: hidden by a group
            pygame.draw.ellipse(screen, colour, rect.inflate(-4, -8))
            pygame.draw.circle(screen, (250, 250, 250), rect.center, 2)

    @staticmethod
    def _draw_folder(screen, x, cy, open_):
        body = pygame.Rect(x, cy - 7, 22, 15)
        pygame.draw.rect(screen, (230, 190, 90), (x, cy - 10, 9, 4))
        pygame.draw.rect(screen, (240, 205, 110) if open_ else (225, 180, 80), body)
        pygame.draw.rect(screen, (120, 90, 30), body, 1)

    def draw(self, screen, canvas, version):
        self._canvas = canvas
        if version != self._thumb_version:
            self._thumbs.clear()
            self._thumb_version = version

        self.set_width(self.width)          # re-clamp if the window got smaller
        W = self.width
        x0 = self.x
        h = screen.get_height()
        pygame.draw.rect(screen, (220, 220, 220), (x0, 0, W, h))
        # Buttons stretch to fill a wider panel
        for row in self.button_rows + [self.undo_row]:
            extra = (W - WIDTH) // len(row)
            for b in row:
                b.width = self._base_widths[id(b)] + extra

        y = 10
        screen.blit(self.fonts.header.render("Layers", True, _TEXT), (x0 + 8, y))
        y += 28
        for row in self.button_rows:
            bx = x0
            for b in row:
                b.draw(screen, bx, y)
                bx += b.left_padding + b.width
            y += 26
        label = self.fonts.small_font.render("Layer changes:", True, (90, 90, 90))
        screen.blit(label, (x0 + 10, y + 2))
        y += label.get_height() + 4
        bx = x0
        for b in self.undo_row:
            b.draw(screen, bx, y)
            bx += b.left_padding + b.width
        y += 26 + 4
        pygame.draw.line(screen, (0, 0, 0), (x0 + 10, y), (x0 + W - 10, y), 2)
        y += 8

        # Scrollable list of rows
        rows = canvas.display_rows()
        list_rect = pygame.Rect(x0 + 3, y, W - 6, max(0, h - y - 3))
        self._list_rect = list_rect
        content_h = len(rows) * ROW_H
        self.scroll_y = max(0, min(self.scroll_y, max(0, content_h - list_rect.height)))
        prev_clip = screen.get_clip()
        screen.set_clip(list_rect)

        mouse = pygame.mouse.get_pos()
        self._row_hits = []
        selected = canvas.selected_items()
        primary = canvas.selected_item()
        ry = y - self.scroll_y
        for item, depth in rows:
            if ry + ROW_H < y or ry > h:
                ry += ROW_H
                continue
            is_group = hasattr(item, "children")
            indent = depth * INDENT
            row_rect = pygame.Rect(x0 + 6 + indent, ry, W - 12 - indent, ROW_H - 2)
            if item is primary:
                bg = (135, 135, 215)
            elif item in selected or canvas.is_targeted(item):
                bg = (165, 165, 228)       # also selected, or inside a selected group
            elif not is_group and item is canvas.active_layer:
                bg = (200, 200, 235)       # paint target while a group is selected
            elif row_rect.collidepoint(mouse):
                bg = (195, 195, 195)
            else:
                bg = (240, 228, 200) if is_group else (235, 235, 235)
            pygame.draw.rect(screen, bg, row_rect)
            pygame.draw.rect(screen, (80, 80, 80), row_rect, 1)

            eye = pygame.Rect(row_rect.x + 5, row_rect.centery - 9, 18, 18)
            self._draw_eye(screen, eye, item.visible, canvas.is_visible(item))

            arrow = None
            if is_group:
                arrow = pygame.Rect(eye.right + 3, row_rect.centery - 8, 14, 16)
                cx, cy = arrow.center
                if item.collapsed:
                    pts = [(cx - 3, cy - 5), (cx - 3, cy + 5), (cx + 4, cy)]
                else:
                    pts = [(cx - 5, cy - 3), (cx + 5, cy - 3), (cx, cy + 4)]
                pygame.draw.polygon(screen, (60, 60, 60), pts)
                icon_x = arrow.right + 3
                self._draw_folder(screen, icon_x, row_rect.centery, not item.collapsed)
                name_x = icon_x + 28
            else:
                thumb_x = eye.right + 6
                screen.blit(self._thumbnail(item), (thumb_x, row_rect.centery - THUMB // 2))
                pygame.draw.rect(screen, (60, 60, 60),
                                 (thumb_x, row_rect.centery - THUMB // 2, THUMB, THUMB), 1)
                name_x = thumb_x + THUMB + 6

            name = self._fit_text(item.name, row_rect.right - name_x - 4)
            colour = _TEXT if canvas.is_visible(item) else (120, 120, 120)
            text = self.fonts.small_font.render(name, True, colour)
            screen.blit(text, (name_x, row_rect.centery - text.get_height() // 2))

            if self.dragging and self._drag["item"] is item:
                shade = pygame.Surface(row_rect.size, pygame.SRCALPHA)
                shade.fill((255, 255, 255, 140))      # the row being dragged fades
                screen.blit(shade, row_rect.topleft)
            self._row_hits.append((row_rect, eye, arrow, item))
            ry += ROW_H
        if self.dragging:
            target = self._drop_target(self._drag["pos"])
            if target is not None:
                kind = target[2][0]
                if kind == "into":
                    pygame.draw.rect(screen, DROP_COLOUR, target[2][1], 3)
                else:
                    _, lx, ly = target[2]
                    pygame.draw.line(screen, DROP_COLOUR, (lx, ly), (x0 + W - 8, ly), 3)
                    pygame.draw.circle(screen, DROP_COLOUR, (lx, ly), 4)
        screen.set_clip(prev_clip)
        if self.dragging:
            # Label following the mouse
            name = self._fit_text(self._drag["item"].name, 140)
            label = self.fonts.small_font.render(name, True, (255, 255, 255))
            mx, my = self._drag["pos"]
            box = pygame.Rect(mx + 12, my - 10, label.get_width() + 10, label.get_height() + 6)
            box.right = min(box.right, x0 + W - 4)
            pygame.draw.rect(screen, DROP_COLOUR, box, border_radius=4)
            screen.blit(label, (box.x + 5, box.y + 3))
        if content_h > list_rect.height:   # small scroll indicator
            track_h = list_rect.height
            thumb_h = max(20, track_h * list_rect.height // content_h)
            top = list_rect.y + (track_h - thumb_h) * self.scroll_y // max(1, content_h - list_rect.height)
            pygame.draw.rect(screen, (140, 140, 140), (x0 + W - 7, top, 3, thumb_h))
        pygame.draw.rect(screen, (80, 80, 80), (x0, 0, W, h), 3)
        # Grip on the left edge: drag it to change the panel's width
        grip = (40, 110, 230) if self.resizing else (120, 120, 120)
        for dy in (-8, 0, 8):
            pygame.draw.line(screen, grip, (x0 + 1, h // 2 + dy - 2), (x0 + 1, h // 2 + dy + 2), 2)
