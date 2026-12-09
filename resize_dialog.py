"""Small tkinter dialog for choosing a new canvas size and anchor."""

PRESETS = (16, 32, 64, 128, 256, 512)
SPIN_MAX = 100000    # spinbox arrows stop here; there's no real limit

# Anchor grid: (row, col) of the 3x3 picker -> (vertical, horizontal) anchor
_ARROWS = (("↖", "↑", "↗"),
           ("←", "●", "→"),
           ("↙", "↓", "↘"))


def ask_canvas_size(cols, rows):
    """Show the dialog. Returns (width, height, (anchor_v, anchor_h)) or None if cancelled.
    Very large sizes work, but painting, fills and undo get slower."""
    import tkinter as tk
    from tkinter import ttk

    root = tk.Tk()
    root.title("Resize Canvas")
    root.resizable(False, False)
    root.attributes("-topmost", True)

    result = {}
    w_var = tk.StringVar(value=str(cols))
    h_var = tk.StringVar(value=str(rows))
    anchor = {"value": (1, 1)}

    frame = ttk.Frame(root, padding=12)
    frame.grid()

    ttk.Label(frame, text=f"Current size: {cols} x {rows}").grid(row=0, column=0, columnspan=3, sticky="w", pady=(0, 8))

    ttk.Label(frame, text="Width:").grid(row=1, column=0, sticky="w")
    w_box = ttk.Spinbox(frame, from_=1, to=SPIN_MAX, textvariable=w_var, width=6)
    w_box.grid(row=1, column=1, sticky="w", pady=2)
    ttk.Label(frame, text="Height:").grid(row=2, column=0, sticky="w")
    ttk.Spinbox(frame, from_=1, to=SPIN_MAX, textvariable=h_var, width=6).grid(row=2, column=1, sticky="w", pady=2)

    presets = ttk.Frame(frame)
    presets.grid(row=3, column=0, columnspan=3, sticky="w", pady=(6, 8))
    ttk.Label(presets, text="Square:").pack(side="left")
    for size in PRESETS:
        ttk.Button(presets, text=str(size), width=4,
                   command=lambda n=size: (w_var.set(str(n)), h_var.set(str(n)))).pack(side="left", padx=1)

    ttk.Label(frame, text="Anchor:\n(art stays\nhere)").grid(row=4, column=0, sticky="nw")
    picker = ttk.Frame(frame)
    picker.grid(row=4, column=1, columnspan=2, sticky="w")
    buttons = {}

    def choose(r, c):
        anchor["value"] = (r, c)
        for (br, bc), b in buttons.items():
            b.config(relief="sunken" if (br, bc) == (r, c) else "raised",
                     bg="#9696dc" if (br, bc) == (r, c) else "#e0e0e0")

    for r in range(3):
        for c in range(3):
            b = tk.Button(picker, text=_ARROWS[r][c], width=3, command=lambda r=r, c=c: choose(r, c))
            b.grid(row=r, column=c, padx=1, pady=1)
            buttons[(r, c)] = b
    choose(1, 1)

    error = ttk.Label(frame, text="", foreground="red")
    error.grid(row=5, column=0, columnspan=3, sticky="w", pady=(6, 0))

    def ok(_event=None):
        try:
            w, h = int(w_var.get()), int(h_var.get())
        except ValueError:
            error.config(text="Width and height must be whole numbers")
            return
        if w < 1 or h < 1:
            error.config(text="Width and height must be at least 1")
            return
        r, c = anchor["value"]
        result["value"] = (w, h, (r / 2, c / 2))
        root.destroy()

    actions = ttk.Frame(frame)
    actions.grid(row=6, column=0, columnspan=3, sticky="e", pady=(10, 0))
    ttk.Button(actions, text="Cancel", command=root.destroy).pack(side="right", padx=(4, 0))
    ttk.Button(actions, text="Resize", command=ok).pack(side="right")

    root.bind("<Return>", ok)
    root.bind("<Escape>", lambda _e: root.destroy())
    w_box.focus_set()
    w_box.selection_range(0, "end")
    root.mainloop()
    return result.get("value")
