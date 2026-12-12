import math

import numpy as np


NO_SWATCH = -1
PAPER = (255, 255, 255)   # colour shown where no visible layer has paint


def disk_footprint(radius):
    """Bool (2r+1)x(2r+1) array of a round brush."""
    r = np.arange(-radius, radius + 1)
    dr, dc = np.meshgrid(r, r, indexing="ij")
    return dr * dr + dc * dc <= radius * radius


def footprint_offsets(footprint):
    """(dr, dc) offsets of a footprint's cells relative to its centre (h//2, w//2)."""
    rr, cc = np.nonzero(footprint)
    return rr - footprint.shape[0] // 2, cc - footprint.shape[1] // 2


def resized_array(arr, new_rows, new_cols, anchor, fill):
    """Crop and/or pad a (rows, cols, ...) array to a new size without scaling.

    anchor is (vertical, horizontal), each 0, 0.5 or 1: e.g. (0, 0) keeps the
    top-left in place, (0.5, 0.5) keeps the centre, (1, 1) the bottom-right.
    """
    rows, cols = arr.shape[:2]
    out = np.empty((new_rows, new_cols) + arr.shape[2:], dtype=arr.dtype)
    out[...] = fill
    off_r = math.floor((new_rows - rows) * anchor[0])
    off_c = math.floor((new_cols - cols) * anchor[1])
    dr, sr = max(0, off_r), max(0, -off_r)
    dc, sc = max(0, off_c), max(0, -off_c)
    h = min(rows - sr, new_rows - dr)
    w = min(cols - sc, new_cols - dc)
    if h > 0 and w > 0:
        out[dr:dr + h, dc:dc + w] = arr[sr:sr + h, sc:sc + w]
    return out


def _run_starts(seg):
    """Indices where runs of True begin in a 1D bool array."""
    d = np.diff(seg.astype(np.int8), prepend=np.int8(0))
    return np.flatnonzero(d == 1)


def _scanline_fill(same, row, col):
    """4-connected region of True cells in `same` containing (row, col).
    Fills whole horizontal spans at once, so it stays quick on big canvases."""
    rows, cols = same.shape
    region = np.zeros_like(same)
    if not same[row, col]:
        return region
    stack = [(row, col)]
    while stack:
        r, c = stack.pop()
        if region[r, c] or not same[r, c]:
            continue
        line = same[r]
        stops = np.flatnonzero(~line[:c])
        left = stops[-1] + 1 if stops.size else 0
        stops = np.flatnonzero(~line[c:])
        right = c + stops[0] if stops.size else cols     # exclusive
        region[r, left:right] = True
        for nr in (r - 1, r + 1):
            if 0 <= nr < rows:
                seg = same[nr, left:right] & ~region[nr, left:right]
                for start in _run_starts(seg):
                    stack.append((nr, left + int(start)))
    return region


class Layer:
    """One paintable layer. Transparent cells have alpha False (and white RGB)."""

    _next_uid = 0

    def __init__(self, rows, cols, name):
        self.uid = Layer._take_uid()
        self.name = name
        self.visible = True
        self.pixels = np.full((rows, cols, 3), 255, dtype=np.uint8)
        self.alpha = np.zeros((rows, cols), dtype=bool)
        self.swatch_ids = np.full((rows, cols), NO_SWATCH, dtype=np.int32)
        self.slots = []   # canvas-colour slots for this layer (managed by the app)
        # Sprite pivot: (row, col) of one pixel, or None. An exported sprite
        # carries it so a game can line it up with other parts (see export_png).
        self.pivot = None
        self.undo = []    # this layer's own history (snapshots; managed by history.py)
        self.redo = []

    @classmethod
    def _take_uid(cls):
        uid = cls._next_uid
        cls._next_uid += 1
        return uid

    @classmethod
    def from_arrays(cls, uid, name, visible, pixels, alpha, swatch_ids):
        """Rebuild a layer (e.g. from an undo snapshot). Arrays are copied."""
        layer = cls.__new__(cls)
        layer.uid = uid
        layer.name = name
        layer.visible = visible
        layer.pixels = np.array(pixels, dtype=np.uint8)
        layer.alpha = np.array(alpha, dtype=bool)
        layer.swatch_ids = np.array(swatch_ids, dtype=np.int32)
        layer.slots = []
        layer.pivot = None
        layer.undo, layer.redo = [], []
        return layer

    def resize(self, new_rows, new_cols, anchor):
        old_rows, old_cols = self.alpha.shape
        self.pixels = resized_array(self.pixels, new_rows, new_cols, anchor, 255)
        self.alpha = resized_array(self.alpha, new_rows, new_cols, anchor, False)
        self.swatch_ids = resized_array(self.swatch_ids, new_rows, new_cols, anchor, NO_SWATCH)
        for slot in self.slots:
            slot['mask'] = resized_array(slot['mask'], new_rows, new_cols, anchor, False)
        self.slots = [s for s in self.slots if s['mask'].any()]
        if self.pivot is not None:          # the pivot moves with the art (or goes if cropped off)
            r = self.pivot[0] + math.floor((new_rows - old_rows) * anchor[0])
            c = self.pivot[1] + math.floor((new_cols - old_cols) * anchor[1])
            self.pivot = (r, c) if 0 <= r < new_rows and 0 <= c < new_cols else None

    def duplicate(self, name):
        dup = Layer.from_arrays(Layer._take_uid(), name, self.visible,
                                self.pixels, self.alpha, self.swatch_ids)
        dup.pivot = self.pivot
        return dup


class Group:
    """A folder of layers and other groups. children[0] is the bottom item.
    Hiding a group hides everything inside it."""

    _next_uid = 0

    def __init__(self, name, children=None):
        self.uid = Group._next_uid
        Group._next_uid += 1
        self.name = name
        self.visible = True
        self.collapsed = False
        self.children = list(children or [])

    def layers(self):
        """All layers inside, bottom first."""
        out = []
        for child in self.children:
            out.extend(child.layers() if isinstance(child, Group) else [child])
        return out

    def contains(self, item):
        return any(child is item or (isinstance(child, Group) and child.contains(item))
                   for child in self.children)


class PixelCanvas:
    """A tree of layers and groups under self.root. .layers is the flattened
    list of layers, bottom first.

    .pixels / .alpha / .swatch_ids refer to the *active* layer, so code that
    edits "the canvas" edits whichever layer is selected. A group can also be
    selected (selected_group) so layer-panel buttons act on the whole group;
    painting still goes to active_layer.
    """

    def __init__(self, rows=64, cols=64):
        self.rows = rows
        self.cols = cols
        self._layer_counter = 1
        self._group_counter = 0
        layer = Layer(rows, cols, "Layer 1")
        self.root = Group("root", [layer])
        self.active_layer = layer
        self.selected_group = None
        self.selection = [layer]   # selected rows; the primary one is selected_item()

    # ------------------------------------------------------------------
    # Tree helpers
    # ------------------------------------------------------------------

    @property
    def layers(self):
        return self.root.layers()

    @property
    def active_index(self):
        return next(i for i, l in enumerate(self.layers) if l is self.active_layer)

    @active_index.setter
    def active_index(self, index):
        self.active_layer = self.layers[index]
        self.selected_group = None

    def selected_item(self):
        """The primary selection: the last group or layer clicked."""
        return self.selected_group or self.active_layer

    # ------------------------------------------------------------------
    # Multi-selection
    # ------------------------------------------------------------------

    def selected_items(self):
        """Everything selected in the layer panel (at least the primary item).
        Code that sets active_layer/selected_group directly (e.g. after adding a
        layer) to something outside the selection resets it to just that."""
        primary = self.selected_item()
        items = [i for i in self.selection if i is primary or self.root.contains(i)]
        if primary not in items:
            items = [primary]
        self.selection = items
        return items

    def all_items_top_first(self):
        """Every layer and group in display order (ignores collapsed groups)."""
        out = []

        def walk(group):
            for child in reversed(group.children):
                out.append(child)
                if isinstance(child, Group):
                    walk(child)
        walk(self.root)
        return out

    def top_level_selected(self):
        """Selected items that aren't inside another selected group, top first."""
        sel = self.selected_items()
        groups = [i for i in sel if isinstance(i, Group)]
        keep = [i for i in sel if not any(g is not i and g.contains(i) for g in groups)]
        order = {id(it): n for n, it in enumerate(self.all_items_top_first())}
        return sorted(keep, key=lambda it: order[id(it)])

    def target_layers(self):
        """Layers that pixel edits apply to (bottom first): the selected layers plus
        every layer inside a selected group, so selecting a group is shorthand for
        selecting all its layers. Falls back to the active layer (e.g. an empty group)."""
        ids = set()
        for item in self.selected_items():
            ids.update(id(l) for l in (item.layers() if isinstance(item, Group) else [item]))
        layers = [l for l in self.layers if id(l) in ids]
        return layers or [self.active_layer]

    def is_targeted(self, item):
        """True if item is selected or inside a selected group (for highlighting)."""
        for sel in self.selected_items():
            if sel is item or (isinstance(sel, Group) and sel.contains(item)):
                return True
        return False

    def _focus_group(self, group):
        """Selecting a group: its top layer becomes the active one (Canvas Colors, paste)."""
        layers = group.layers()
        if layers and self.active_layer not in layers:
            self.active_layer = layers[-1]

    def select_only(self, item):
        if isinstance(item, Group):
            self.selected_group = item
            self._focus_group(item)
        else:
            self.active_layer, self.selected_group = item, None
        self.selection = [item]

    def toggle_selected(self, item):
        """Ctrl+click: add/remove an item. The last one added becomes primary."""
        items = self.selected_items()
        if item in items:
            if len(items) == 1:
                return
            items.remove(item)
            if item is self.selected_item():       # pick a new primary
                new = items[-1]
                if isinstance(new, Group):
                    self.selected_group = new
                else:
                    self.active_layer, self.selected_group = new, None
            self.selection = items
            return
        items.append(item)
        if isinstance(item, Group):
            self.selected_group = item
            self._focus_group(item)
        else:
            self.active_layer, self.selected_group = item, None
        self.selection = items

    def select_range(self, item, visible_rows):
        """Shift+click: select every row between the primary item and `item`."""
        rows = [it for it, _ in visible_rows]
        anchor = self.selected_item()
        if anchor not in rows or item not in rows:
            self.select_only(item)
            return
        a, b = sorted((rows.index(anchor), rows.index(item)))
        span = rows[a:b + 1]
        if isinstance(item, Group):
            self.selected_group = item
            self._focus_group(item)
        else:
            self.active_layer, self.selected_group = item, None
        self.selection = span

    def parent_of(self, item, group=None):
        group = group or self.root
        for child in group.children:
            if child is item:
                return group
            if isinstance(child, Group):
                found = self.parent_of(item, child)
                if found is not None:
                    return found
        return None

    def depth_of(self, item):
        depth, parent = 0, self.parent_of(item)
        while parent is not None and parent is not self.root:
            depth += 1
            parent = self.parent_of(parent)
        return depth

    def is_visible(self, item):
        """Visible itself and inside visible groups all the way up."""
        while item is not None and item is not self.root:
            if not item.visible:
                return False
            item = self.parent_of(item)
        return True

    def visible_layers(self):
        out = []

        def walk(group):
            for child in group.children:
                if not child.visible:
                    continue
                if isinstance(child, Group):
                    walk(child)
                else:
                    out.append(child)
        walk(self.root)
        return out

    def groups(self, group=None):
        group = group or self.root
        out = []
        for child in group.children:
            if isinstance(child, Group):
                out.append(child)
                out.extend(self.groups(child))
        return out

    def display_rows(self):
        """Rows for the layer panel, top first: (item, depth). Collapsed groups hide their contents."""
        rows = []

        def walk(group, depth):
            for child in reversed(group.children):
                rows.append((child, depth))
                if isinstance(child, Group) and not child.collapsed:
                    walk(child, depth + 1)
        walk(self.root, 0)
        return rows

    # ------------------------------------------------------------------
    # Active layer shortcuts
    # ------------------------------------------------------------------

    @property
    def pixels(self):
        return self.active_layer.pixels

    @property
    def alpha(self):
        return self.active_layer.alpha

    @property
    def swatch_ids(self):
        return self.active_layer.swatch_ids

    # ------------------------------------------------------------------
    # Painting (always on the active layer)
    # ------------------------------------------------------------------

    def brush_mask(self, points, radius):
        """Bool mask of every cell covered by a round brush stamped at each (row, col)."""
        return self.footprint_mask(points, disk_footprint(radius))

    def footprint_mask(self, points, footprint):
        """Bool mask of every cell covered by a brush footprint stamped at each (row, col)."""
        mask = np.zeros((self.rows, self.cols), dtype=bool)
        pts = np.asarray(points, dtype=int).reshape(-1, 2)
        if len(pts) == 0:
            return mask
        dr, dc = footprint_offsets(footprint)
        rr = (pts[:, 0:1] + dr[None, :]).ravel()
        cc = (pts[:, 1:2] + dc[None, :]).ravel()
        ok = (rr >= 0) & (rr < self.rows) & (cc >= 0) & (cc < self.cols)
        mask[rr[ok], cc[ok]] = True
        return mask

    def stamp(self, mask, color, swatch_id=NO_SWATCH, layer=None):
        layer = layer or self.active_layer
        layer.pixels[mask] = color
        layer.alpha[mask] = True
        layer.swatch_ids[mask] = swatch_id

    def erase(self, mask, layer=None):
        layer = layer or self.active_layer
        layer.pixels[mask] = 255
        layer.alpha[mask] = False
        layer.swatch_ids[mask] = NO_SWATCH

    def paint_brush(self, row, col, color, radius, swatch_id=NO_SWATCH):
        self.stamp(self.brush_mask([(row, col)], radius), color, swatch_id)

    def erase_brush(self, row, col, radius):
        self.erase(self.brush_mask([(row, col)], radius))

    def fill_region(self, row, col, layer=None):
        """Cells connected to (row, col) on the layer (default: active) with the same
        colour, or all connected transparent cells if (row, col) is transparent."""
        layer = layer or self.active_layer
        if layer.alpha[row, col]:
            same = layer.alpha & np.all(layer.pixels == layer.pixels[row, col], axis=-1)
        else:
            same = ~layer.alpha
        return _scanline_fill(same, row, col)

    def flood_fill(self, row, col, color, swatch_id=NO_SWATCH):
        self.stamp(self.fill_region(row, col), color, swatch_id)

    def clear(self, layer=None):
        """Clear a layer (default: the active one)."""
        self.erase(np.ones((self.rows, self.cols), dtype=bool), layer)

    def is_valid(self, row, col):
        return 0 <= row < self.rows and 0 <= col < self.cols

    # ------------------------------------------------------------------
    # Compositing
    # ------------------------------------------------------------------

    def flatten(self, layers):
        """Stack the given layers (bottom first). Returns (rgb, alpha); empty
        cells are white in rgb and False in alpha."""
        rgb = np.full((self.rows, self.cols, 3), 255, dtype=np.uint8)
        alpha = np.zeros((self.rows, self.cols), dtype=bool)
        for layer in layers:
            rgb[layer.alpha] = layer.pixels[layer.alpha]
            alpha |= layer.alpha
        return rgb, alpha

    def composite(self, background=PAPER):
        """Flatten visible layers (bottom to top) onto the background colour."""
        out = np.empty((self.rows, self.cols, 3), dtype=np.uint8)
        out[:] = background
        for layer in self.visible_layers():
            out[layer.alpha] = layer.pixels[layer.alpha]
        return out

    # ------------------------------------------------------------------
    # Layer management — each returns True if it changed anything
    # ------------------------------------------------------------------

    def _next_name(self):
        self._layer_counter += 1
        return f"Layer {self._layer_counter}"

    def _next_group_name(self):
        self._group_counter += 1
        return f"Group {self._group_counter}"

    def _insert_above(self, item, new):
        parent = self.parent_of(item)
        parent.children.insert(parent.children.index(item) + 1, new)

    def add_layer(self):
        """New empty layer above the selection (or at the top of a selected group)."""
        layer = Layer(self.rows, self.cols, self._next_name())
        if self.selected_group is not None and not self.selected_group.collapsed:
            self.selected_group.children.append(layer)
        else:
            # Don't bury the new layer inside a closed group where it can't be seen
            anchor = self.selected_item()
            parent = self.parent_of(anchor)
            while parent is not None and parent is not self.root:
                if parent.collapsed:
                    anchor = parent
                parent = self.parent_of(parent)
            self._insert_above(anchor, layer)
        self.active_layer, self.selected_group = layer, None
        return True

    def _copy_item(self, item):
        if isinstance(item, Group):
            g = Group(f"{item.name} copy", [self._copy_child(c) for c in item.children])
            g.visible, g.collapsed = item.visible, item.collapsed
            return g
        return item.duplicate(f"{item.name} copy")

    def _copy_child(self, item):
        copy = self._copy_item(item)
        copy.name = item.name            # only the top-level copy gets " copy"
        return copy

    def duplicate_layer(self):
        """Duplicate every selected layer/group (each copy goes above its original)."""
        copies = []
        for item in self.top_level_selected():
            copy = self._copy_item(item)
            self._insert_above(item, copy)
            copies.append(copy)
        last = copies[0]                          # topmost copy becomes primary
        if isinstance(last, Group):
            self.selected_group = last
            layers = last.layers()
            self.active_layer = layers[-1] if layers else self.active_layer
        else:
            self.active_layer, self.selected_group = last, None
        self.selection = copies
        return True

    def delete_layer(self):
        """Delete everything selected (there must always be one layer left)."""
        items = self.top_level_selected()
        removing = []
        for item in items:
            removing.extend(item.layers() if isinstance(item, Group) else [item])
        if len(removing) >= len(self.layers):
            return False
        order = self.layers
        idx = order.index(self.active_layer)
        for item in items:
            self.parent_of(item).children.remove(item)
        if self.active_layer in removing:
            # The nearest remaining layer, preferring the one below
            remaining = [l for l in order if l not in removing]
            below = [l for l in order[:idx] if l not in removing]
            self.active_layer = below[-1] if below else remaining[0]
        self.selected_group = None
        self.selection = [self.active_layer]
        return True

    def _move_one(self, item, delta):
        parent = self.parent_of(item)
        kids = parent.children
        i = kids.index(item)
        j = i + delta
        if 0 <= j < len(kids):
            neighbour = kids[j]
            kids.remove(item)
            if isinstance(neighbour, Group) and not neighbour.collapsed:
                if delta > 0:
                    neighbour.children.insert(0, item)     # enter at the bottom
                else:
                    neighbour.children.append(item)        # enter at the top
            else:
                kids.insert(j, item)
            return True
        if parent is self.root:
            return False
        # Step out of the group, to just above / below it
        grand = self.parent_of(parent)
        kids.remove(item)
        g = grand.children.index(parent)
        grand.children.insert(g + 1 if delta > 0 else g, item)
        return True

    def move_layer(self, delta):
        """Move the selected items up (+1) or down (-1) one step. Moving into an
        open group puts an item inside; moving past the end of a group takes it
        out. A selected item blocked by another selected item stays put, so the
        selection keeps its order."""
        items = self.top_level_selected()            # top first
        if delta < 0:
            items = items[::-1]
        moved = False
        for item in items:
            parent = self.parent_of(item)
            j = parent.children.index(item) + delta
            if 0 <= j < len(parent.children) and parent.children[j] in items:
                continue
            moved = self._move_one(item, delta) or moved
        return moved

    def move_item(self, item, parent, index):
        """Move a layer/group to position `index` in parent.children (bottom-first,
        counted before the item is taken out). Refuses to put a group inside itself."""
        return self.move_items([item], parent, index)

    def move_items(self, items, parent, index):
        """Move several items (kept in their stacking order) to `index` in parent.children."""
        order = {id(it): n for n, it in enumerate(self.all_items_top_first())}
        items = sorted(items, key=lambda it: -order[id(it)])          # bottom first
        for item in items:
            if item is parent or (isinstance(item, Group) and item.contains(parent)):
                return False
        before = [(id(c), self.parent_of(c) is parent) for c in parent.children]
        for item in items:
            p = self.parent_of(item)
            if p is parent and p.children.index(item) < index:
                index -= 1
        for item in items:
            self.parent_of(item).children.remove(item)
        index = max(0, min(index, len(parent.children)))
        parent.children[index:index] = items
        return [(id(c), True) for c in parent.children] != before or any(
            self.parent_of(it) is not parent for it in items)

    def merge_down(self):
        """Several layers selected: merge them all into the bottom-most one.
        One layer: flatten onto the layer directly below it (in the same group).
        A group: flatten the group's visible layers into one layer."""
        targets = self.merge_targets()
        if len(targets) > 1:
            dest = targets[0]
            if dest.pivot is None:
                dest.pivot = next((l.pivot for l in targets if l.pivot is not None), None)
            for layer in targets[1:]:
                m = layer.alpha
                dest.pixels[m] = layer.pixels[m]
                dest.swatch_ids[m] = layer.swatch_ids[m]
                dest.alpha |= m
            for item in self.top_level_selected():
                if item is dest or (isinstance(item, Group) and item.contains(dest)):
                    continue
                self.parent_of(item).children.remove(item)
            for layer in targets[1:]:
                p = self.parent_of(layer)
                if p is not None:
                    p.children.remove(layer)
            self.select_only(dest)
            return True
        if self.selected_group is not None:
            group = self.selected_group
            merged = Layer(self.rows, self.cols, group.name)
            visible = [l for l in self.visible_layers() if group.contains(l)]
            for layer in visible:
                merged.pixels[layer.alpha] = layer.pixels[layer.alpha]
                merged.swatch_ids[layer.alpha] = layer.swatch_ids[layer.alpha]
                merged.alpha |= layer.alpha
            merged.visible = group.visible
            merged.pivot = next((l.pivot for l in visible if l.pivot is not None), None)
            parent = self.parent_of(group)
            parent.children[parent.children.index(group)] = merged
            self.select_only(merged)
            return True
        top = self.active_layer
        parent = self.parent_of(top)
        i = parent.children.index(top)
        if i == 0 or not isinstance(parent.children[i - 1], Layer):
            return False
        below = parent.children[i - 1]
        m = top.alpha
        below.pixels[m] = top.pixels[m]
        below.swatch_ids[m] = top.swatch_ids[m]
        below.alpha |= m
        parent.children.remove(top)
        self.select_only(below)
        return True

    def merge_targets(self):
        """Layers a multi-selection merge combines (bottom first): selected layers
        plus the layers of selected groups. Fewer than 2 means a normal merge."""
        items = self.top_level_selected()
        if len(items) < 2:
            return []
        ids = set()
        for item in items:
            ids.update(id(l) for l in (item.layers() if isinstance(item, Group) else [item]))
        return [l for l in self.layers if id(l) in ids]

    def group_selected(self):
        """Put everything selected into one new group, where the topmost item was."""
        items = self.top_level_selected()          # top first
        anchor = items[0]
        group = Group(self._next_group_name())
        self._insert_above(anchor, group)
        for item in items:
            self.parent_of(item).children.remove(item)
        group.children = items[::-1]              # bottom first
        self.selected_group = group
        self.selection = [group]
        return True

    def ungroup(self):
        """Remove every selected group, keeping their contents in place."""
        groups = [i for i in self.top_level_selected() if isinstance(i, Group)]
        if not groups:
            return False
        freed = []
        for group in groups:
            parent = self.parent_of(group)
            i = parent.children.index(group)
            parent.children[i:i + 1] = group.children
            freed.extend(group.children)
        self.selected_group = None
        if self.active_layer not in self.layers:
            self.active_layer = self.layers[-1]
        self.selection = freed if self.active_layer in freed else [self.active_layer]
        return True

    def resize(self, new_rows, new_cols, anchor=(0.5, 0.5)):
        """Change the canvas size, cropping or extending every layer around `anchor`."""
        for layer in self.layers:
            layer.resize(new_rows, new_cols, anchor)
        self.rows, self.cols = new_rows, new_cols

    def set_layers(self, layers, active_index, root=None):
        """Replace the whole document (used by load). Adopts the layers' size.
        Give `root` to keep a group structure; otherwise the layers sit at the top level."""
        layers = list(layers)
        self.root = root if root is not None else Group("root", layers)
        self.active_layer = layers[max(0, min(active_index, len(layers) - 1))]
        self.selected_group = None
        self.selection = [self.active_layer]
        self.rows, self.cols = layers[0].alpha.shape
        self._layer_counter = max(self._layer_counter, len(layers))
