"""Undo/redo.

Two kinds of history:

* Per-layer history (LayerHistories): each layer keeps its own undo/redo
  stacks of snapshots of its pixels, so Ctrl+Z only undoes changes to the
  selected layer(s). An edit made to several selected layers at once records
  one step on each, tagged with the same action number, and Ctrl+Z undoes
  that action on all of them together. Snapshots also remember the selection,
  so undoing a move puts the selection back too. Array snapshots are
  read-only and shared between steps when a layer hasn't changed.

* Layer-changes history (DocHistory): adding, deleting, moving, grouping,
  renaming and hiding layers, merging and resizing. These don't belong to one
  layer, so they have their own undo (Ctrl+Alt+Z). Steps that also change
  pixels (merge, resize) carry a copy of the affected layers' pixels and
  per-layer histories so undoing them puts everything back.

Usage pattern for pixel edits:
    history.begin()   # mouse-down: remember the active layer's "before" state
    ...               # any number of edits (a brush stroke, a slider drag)
    history.end()     # mouse-up: record one step if anything changed

    with history.action():   # one-shot edits (clear, delete, paste drop)
        ...
"""

from contextlib import contextmanager

import numpy as np


def frozen_copy(arr):
    out = arr.copy()
    out.flags.writeable = False
    return out


# ----------------------------------------------------------------------
# Per-layer history
# ----------------------------------------------------------------------

class LayerSnap:
    """Read-only copy of one layer's pixels (plus the selection at the time)."""

    __slots__ = ("pixels", "alpha", "swatch_ids", "slots", "sel_mask", "action")

    def __init__(self, pixels, alpha, swatch_ids, slots, sel_mask, action=0):
        self.pixels = pixels            # (rows, cols, 3) uint8, read-only
        self.alpha = alpha              # (rows, cols) bool, read-only
        self.swatch_ids = swatch_ids    # (rows, cols) int32, read-only
        self.slots = slots              # [(slot_id, rgb), ...]
        self.sel_mask = sel_mask        # (rows, cols) bool, or None
        self.action = action            # edits made together share a number

    def same_pixels(self, other):
        """True if the painted pixels are identical (swatch ids and selection ignored)."""
        if self.pixels is other.pixels and self.alpha is other.alpha:
            return True
        if self.alpha.shape != other.alpha.shape or not np.array_equal(self.alpha, other.alpha):
            return False
        return np.array_equal(self.pixels[self.alpha], other.pixels[other.alpha])

    def arrays(self):
        yield self.pixels
        yield self.alpha
        yield self.swatch_ids
        if self.sel_mask is not None:
            yield self.sel_mask


class LayerHistories:
    def __init__(self, target_layers, capture, restore, all_layers, limit=100, max_bytes=None):
        """
        target_layers: () -> the layers edits and Ctrl+Z apply to (the selected ones)
        capture: (layer) -> LayerSnap of its current state
        restore: (layer, LayerSnap) -> None
        all_layers: () -> layers whose histories count towards max_bytes
        """
        self._targets = target_layers
        self._capture = capture
        self._restore = restore
        self._all_layers = all_layers
        self.limit = limit
        self.max_bytes = max_bytes
        self._pending = None          # [(layer, before-snapshot), ...] of the edit in progress
        self._next_action = 1

    def begin(self):
        """Start an edit on the target layers. Closes any edit left open."""
        self.end()
        self._pending = [(layer, self._capture(layer)) for layer in self._targets()]

    def end(self):
        """Finish the edit; record a step on each layer whose pixels changed,
        all sharing one action number."""
        if self._pending is None:
            return
        pending, self._pending = self._pending, None
        action = self._next_action
        recorded = False
        for layer, before in pending:
            if before.same_pixels(self._capture(layer)):
                continue
            before.action = action
            layer.undo.append(before)
            del layer.undo[:-self.limit]
            layer.redo.clear()
            recorded = True
        if recorded:
            self._next_action += 1
            self._trim()

    @contextmanager
    def action(self):
        """Wrap a one-shot edit. Joins the edit in progress if there is one."""
        if self._pending is not None:
            yield
            return
        self.begin()
        try:
            yield
        finally:
            self.end()

    def undo(self):
        """Undo the most recent action among the target layers, on every target
        layer it touched."""
        self.end()
        layers = [l for l in self._targets() if l.undo]
        if not layers:
            return False
        action = max(l.undo[-1].action for l in layers)
        for layer in layers:
            if layer.undo[-1].action == action:
                current = self._capture(layer)
                current.action = action
                layer.redo.append(current)
                self._restore(layer, layer.undo.pop())
        return True

    def redo(self):
        """Redo the earliest undone action among the target layers."""
        self.end()
        layers = [l for l in self._targets() if l.redo]
        if not layers:
            return False
        action = min(l.redo[-1].action for l in layers)
        for layer in layers:
            if layer.redo[-1].action == action:
                current = self._capture(layer)
                current.action = action
                layer.undo.append(current)
                self._restore(layer, layer.redo.pop())
        return True

    def memory_used(self):
        """Bytes held by all layers' histories (shared arrays count once)."""
        seen, total = set(), 0
        for layer in self._all_layers():
            for snap in layer.undo + layer.redo:
                for arr in snap.arrays():
                    if id(arr) not in seen:
                        seen.add(id(arr))
                        total += arr.nbytes
        return total

    def _trim(self):
        """Over budget: drop the oldest step of whichever layer has the longest history."""
        if self.max_bytes is None:
            return
        while self.memory_used() > self.max_bytes:
            layers = [l for l in self._all_layers() if len(l.undo) > 1]
            if not layers:
                return
            max(layers, key=lambda l: len(l.undo)).undo.pop(0)


# ----------------------------------------------------------------------
# Layer-changes history
# ----------------------------------------------------------------------

def tree_snapshot(group):
    """Nested tuples recording a group tree by object identity plus names/visibility."""
    items = []
    for child in group.children:
        if hasattr(child, "children"):
            items.append(("G", child, child.name, child.visible, child.collapsed, tree_snapshot(child)))
        else:
            items.append(("L", child, child.name, child.visible))
    return tuple(items)


def _same_tree(a, b):
    if len(a) != len(b):
        return False
    for x, y in zip(a, b):
        if x[0] != y[0] or x[1] is not y[1] or x[2:4] != y[2:4]:
            return False
        if x[0] == "G" and not _same_tree(x[5], y[5]):
            return False
    return True


class DocSnap:
    __slots__ = ("tree", "active", "selected_group", "size", "stash", "pivot")

    def __init__(self, tree, active, selected_group, size, stash, pivot=None):
        # pivot: every layer's sprite pivot
        self.tree = tree                    # see tree_snapshot
        self.active = active                # Layer
        self.selected_group = selected_group
        self.size = size                    # (rows, cols)
        self.stash = stash                  # {layer: (LayerSnap, undo list, redo list)} or {}
        self.pivot = pivot or {}            # {layer: (row, col) or None}

    def same(self, other):
        if (self.size != other.size or self.pivot != other.pivot
                or not _same_tree(self.tree, other.tree)):
            return False
        for layer, (snap, _, _) in self.stash.items():
            theirs = other.stash.get(layer)
            if theirs is None or not snap.same_pixels(theirs[0]):
                return False
        return True


class DocHistory:
    def __init__(self, capture, restore, limit=100):
        """
        capture: (stash_layers or None) -> DocSnap
        restore: (DocSnap) -> None
        """
        self._capture = capture
        self._restore = restore
        self.limit = limit
        self.undo_stack = []
        self.redo_stack = []
        self._depth = 0

    @contextmanager
    def action(self, stash=None):
        """Record one layer change. `stash` = layers whose pixels the change
        modifies (merge, resize), so undo can put their pixels back."""
        if self._depth:               # nested: part of the outer change
            yield
            return
        self._depth += 1
        stash = list(stash or [])
        before = self._capture(stash)
        try:
            yield
        finally:
            self._depth -= 1
        if not before.same(self._capture(stash)):
            self.undo_stack.append(before)
            del self.undo_stack[:-self.limit]
            self.redo_stack.clear()

    def undo(self):
        if not self.undo_stack:
            return False
        entry = self.undo_stack.pop()
        self.redo_stack.append(self._capture(list(entry.stash)))
        self._restore(entry)
        return True

    def redo(self):
        if not self.redo_stack:
            return False
        entry = self.redo_stack.pop()
        self.undo_stack.append(self._capture(list(entry.stash)))
        self._restore(entry)
        return True
