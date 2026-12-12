"""Small tkinter dialogs: export options, save/open file pickers, and a text prompt."""

import os

import paths

PROJECT_TYPES = [("Pixel Art project", "*.npz")]
OPEN_TYPES = [
    ("Images and projects", "*.png *.npz *.npy"),
    ("PNG images", "*.png"),
    ("Pixel Art projects", "*.npz *.npy"),
    ("All files", "*.*"),
]


def _root(title=None):
    import tkinter as tk
    root = tk.Tk()
    root.attributes("-topmost", True)
    if title is None:
        root.withdraw()
    else:
        root.title(title)
        root.resizable(False, False)
    return root


def ask_open_path(initial_dir):
    from tkinter import filedialog
    root = _root()
    path = filedialog.askopenfilename(parent=root, title="Open", initialdir=initial_dir, filetypes=OPEN_TYPES)
    root.destroy()
    return path or None


def ask_save_project_path(initial_dir, initial_name):
    """Choose where to save the project (.npz keeps every layer)."""
    from tkinter import filedialog
    root = _root()
    path = filedialog.asksaveasfilename(parent=root, title="Save Project", initialdir=initial_dir,
                                        initialfile=initial_name, defaultextension=".npz",
                                        filetypes=PROJECT_TYPES)
    root.destroy()
    return path or None


def ask_export_options(layer_name, has_selection, initial_dir, name_for, has_pivot=False):
    """Export PNG dialog. name_for(scope, selection_only) suggests a file name.

    Returns {"scope": "image"|"layer", "selection_only": bool,
             "transparent": bool, "sprite": bool, "path": str}, or None if cancelled.
    """
    import tkinter as tk
    from tkinter import ttk, filedialog

    root = _root("Export PNG")
    result = {}
    scope = tk.StringVar(value="image")
    sel_only = tk.BooleanVar(value=False)
    transparent = tk.BooleanVar(value=False)
    sprite = tk.BooleanVar(value=False)

    frame = ttk.Frame(root, padding=12)
    frame.grid()
    ttk.Label(frame, text="What to export:").grid(row=0, column=0, sticky="w")
    ttk.Radiobutton(frame, text="Whole image (visible layers)", variable=scope,
                    value="image").grid(row=1, column=0, sticky="w", padx=(12, 0))
    ttk.Radiobutton(frame, text=f'Current layer only ("{layer_name}")', variable=scope,
                    value="layer").grid(row=2, column=0, sticky="w", padx=(12, 0))
    sel_box = ttk.Checkbutton(frame, text="Only the selected area (crops to the selection)",
                              variable=sel_only)
    sel_box.grid(row=3, column=0, sticky="w", pady=(6, 0))
    if not has_selection:
        sel_box.state(["disabled"])
        ttk.Label(frame, text="   (nothing is selected)", foreground="#777777").grid(row=4, column=0, sticky="w")

    ttk.Label(frame, text="Background:").grid(row=5, column=0, sticky="w", pady=(10, 0))
    transparent_box = ttk.Checkbutton(frame, text="Transparent (otherwise white)", variable=transparent)
    transparent_box.grid(row=6, column=0, sticky="w", padx=(12, 0))

    # Sprite: crop to the painted pixels and save the pivot next to the PNG
    ttk.Label(frame, text="Sprite:").grid(row=7, column=0, sticky="w", pady=(10, 0))
    sprite_box = ttk.Checkbutton(frame, text="Crop to the art and save its pivot (.json)", variable=sprite)
    sprite_box.grid(row=8, column=0, sticky="w", padx=(12, 0))
    if not has_pivot:
        sprite_box.state(["disabled"])
        ttk.Label(frame, text="   (set a pivot first: Pivot button or P)",
                  foreground="#777777").grid(row=9, column=0, sticky="w")

    def on_sprite(*_):
        # Sprites are always transparent
        if sprite.get():
            transparent.set(True)
            transparent_box.state(["disabled"])
        else:
            transparent_box.state(["!disabled"])
    sprite.trace_add("write", on_sprite)

    def save_as():
        path = filedialog.asksaveasfilename(
            parent=root, title="Export PNG", initialdir=initial_dir,
            initialfile=name_for(scope.get(), sel_only.get() and has_selection),
            defaultextension=".png", filetypes=[("PNG image", "*.png")])
        if path:
            result["value"] = {"scope": scope.get(), "selection_only": bool(sel_only.get() and has_selection),
                               "transparent": bool(transparent.get()),
                               "sprite": bool(sprite.get() and has_pivot), "path": path}
            root.destroy()

    actions = ttk.Frame(frame)
    actions.grid(row=10, column=0, sticky="e", pady=(12, 0))
    ttk.Button(actions, text="Cancel", command=root.destroy).pack(side="right", padx=(4, 0))
    ttk.Button(actions, text="Save As...", command=save_as).pack(side="right")
    root.bind("<Return>", lambda _e: save_as())
    root.bind("<Escape>", lambda _e: root.destroy())
    root.mainloop()
    return result.get("value")


def ask_text(title, prompt, initial=""):
    """One-line text prompt. Returns the trimmed text, or None if cancelled/empty."""
    import tkinter as tk
    from tkinter import ttk

    root = _root(title)
    result = {}
    var = tk.StringVar(value=initial)
    frame = ttk.Frame(root, padding=12)
    frame.grid()
    ttk.Label(frame, text=prompt).grid(row=0, column=0, sticky="w")
    entry = ttk.Entry(frame, textvariable=var, width=30)
    entry.grid(row=1, column=0, pady=(4, 10))

    def ok(_e=None):
        text = var.get().strip()
        if text:
            result["value"] = text
        root.destroy()

    actions = ttk.Frame(frame)
    actions.grid(row=2, column=0, sticky="e")
    ttk.Button(actions, text="Cancel", command=root.destroy).pack(side="right", padx=(4, 0))
    ttk.Button(actions, text="OK", command=ok).pack(side="right")
    root.bind("<Return>", ok)
    root.bind("<Escape>", lambda _e: root.destroy())
    entry.focus_set()
    entry.selection_range(0, "end")
    root.mainloop()
    return result.get("value")


def safe_filename(text):
    """Turn a layer name etc. into something safe to use in a file name."""
    keep = "".join(ch if ch.isalnum() or ch in " -_" else "_" for ch in text).strip()
    return keep.replace(" ", "_") or "layer"


def default_dir():
    """Pictures/Pixel Art: outside the project, so rebuilding the .exe can't touch it."""
    return paths.save_dir()
