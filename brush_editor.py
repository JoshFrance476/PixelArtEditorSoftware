"""tkinter dialog for drawing a custom brush shape on a grid."""

import numpy as np

from brushes import MAX_CUSTOM_SIZE
from canvas import resized_array


def edit_brush(mask, name, title="New Brush", can_delete=False):
    """Show the editor, starting from `mask` (2D bool array).

    Returns ("save", name, mask), ("delete", None, None), or None if cancelled.
    Left-click/drag turns cells on, right-click/drag turns them off. The cell
    with the red dot is the one that sits under the mouse when painting.
    """
    import tkinter as tk
    from tkinter import ttk

    grid = np.array(mask, dtype=bool)
    if max(grid.shape) > MAX_CUSTOM_SIZE:
        grid = resized_array(grid, min(grid.shape[0], MAX_CUSTOM_SIZE),
                             min(grid.shape[1], MAX_CUSTOM_SIZE), (0.5, 0.5), False)
    state = {"grid": grid}
    result = {}

    root = tk.Tk()
    root.title(title)
    root.resizable(False, False)
    root.attributes("-topmost", True)

    frame = ttk.Frame(root, padding=12)
    frame.grid()

    ttk.Label(frame, text="Name:").grid(row=0, column=0, sticky="w")
    name_var = tk.StringVar(value=name)
    ttk.Entry(frame, textvariable=name_var, width=22).grid(row=0, column=1, columnspan=4, sticky="w", pady=2)

    ttk.Label(frame, text="Size:").grid(row=1, column=0, sticky="w")
    w_var = tk.StringVar(value=str(grid.shape[1]))
    h_var = tk.StringVar(value=str(grid.shape[0]))
    size_row = ttk.Frame(frame)
    size_row.grid(row=1, column=1, columnspan=4, sticky="w", pady=2)
    ttk.Spinbox(size_row, from_=1, to=MAX_CUSTOM_SIZE, textvariable=w_var, width=4).pack(side="left")
    ttk.Label(size_row, text=" x ").pack(side="left")
    ttk.Spinbox(size_row, from_=1, to=MAX_CUSTOM_SIZE, textvariable=h_var, width=4).pack(side="left")
    ttk.Label(size_row, text=f"  (max {MAX_CUSTOM_SIZE})", foreground="#555555").pack(side="left")

    CANVAS_PX = 372
    board = tk.Canvas(frame, width=CANVAS_PX, height=CANVAS_PX, bg="#6e6e6e", highlightthickness=0)
    board.grid(row=2, column=0, columnspan=6, pady=8)

    def layout():
        h, w = state["grid"].shape
        cell = max(6, min(28, CANVAS_PX // max(w, h)))
        ox = (CANVAS_PX - w * cell) // 2
        oy = (CANVAS_PX - h * cell) // 2
        return cell, ox, oy

    def redraw():
        board.delete("all")
        g = state["grid"]
        h, w = g.shape
        cell, ox, oy = layout()
        for r in range(h):
            for c in range(w):
                x, y = ox + c * cell, oy + r * cell
                board.create_rectangle(x, y, x + cell, y + cell,
                                       fill="#1e1e1e" if g[r, c] else "#fafafa", outline="#bbbbbb")
        cr, cc = h // 2, w // 2
        x, y = ox + cc * cell + cell / 2, oy + cr * cell + cell / 2
        d = max(2, cell // 5)
        board.create_oval(x - d, y - d, x + d, y + d, fill="#e03c3c", outline="")
        count.config(text=f"{int(g.sum())} cells")

    def paint(event, value):
        g = state["grid"]
        cell, ox, oy = layout()
        c, r = (event.x - ox) // cell, (event.y - oy) // cell
        if 0 <= r < g.shape[0] and 0 <= c < g.shape[1] and g[r, c] != value:
            g[r, c] = value
            redraw()

    board.bind("<Button-1>", lambda e: paint(e, True))
    board.bind("<B1-Motion>", lambda e: paint(e, True))
    board.bind("<Button-3>", lambda e: paint(e, False))
    board.bind("<B3-Motion>", lambda e: paint(e, False))

    def apply_size(*_):
        try:
            w = max(1, min(MAX_CUSTOM_SIZE, int(w_var.get())))
            h = max(1, min(MAX_CUSTOM_SIZE, int(h_var.get())))
        except ValueError:
            return
        if (h, w) != state["grid"].shape:
            state["grid"] = resized_array(state["grid"], h, w, (0.5, 0.5), False)
            redraw()

    w_var.trace_add("write", apply_size)
    h_var.trace_add("write", apply_size)

    def set_all(fn):
        state["grid"] = fn(state["grid"])
        redraw()

    tools = ttk.Frame(frame)
    tools.grid(row=3, column=0, columnspan=6, sticky="w")
    ttk.Button(tools, text="Clear", command=lambda: set_all(np.zeros_like)).pack(side="left")
    ttk.Button(tools, text="Fill", command=lambda: set_all(np.ones_like)).pack(side="left", padx=4)
    ttk.Button(tools, text="Invert", command=lambda: set_all(np.logical_not)).pack(side="left")
    count = ttk.Label(tools, text="")
    count.pack(side="left", padx=10)

    ttk.Label(frame, text="Left-drag: draw   Right-drag: erase   Red dot: brush centre",
              foreground="#555555").grid(row=4, column=0, columnspan=6, sticky="w", pady=(6, 0))
    error = ttk.Label(frame, text="", foreground="red")
    error.grid(row=5, column=0, columnspan=6, sticky="w")

    def save(_event=None):
        g = state["grid"]
        if not g.any():
            error.config(text="Draw at least one cell")
            return
        n = name_var.get().strip()
        if not n:
            error.config(text="Give the brush a name")
            return
        result["value"] = ("save", n, g.copy())
        root.destroy()

    def delete():
        result["value"] = ("delete", None, None)
        root.destroy()

    actions = ttk.Frame(frame)
    actions.grid(row=6, column=0, columnspan=6, sticky="ew", pady=(10, 0))
    if can_delete:
        ttk.Button(actions, text="Delete Brush", command=delete).pack(side="left")
    ttk.Button(actions, text="Cancel", command=root.destroy).pack(side="right", padx=(4, 0))
    ttk.Button(actions, text="Save", command=save).pack(side="right")

    root.bind("<Return>", save)
    root.bind("<Escape>", lambda _e: root.destroy())
    redraw()
    root.mainloop()
    return result.get("value")
