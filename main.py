r"""
Pixel Art — standalone pixel art editor.

Run from the PixelArt project root:
    python main.py

Build a Windows .exe (icon.ico is used for the .exe and bundled for the window):
    pyinstaller --onefile --windowed --name PixelArt --icon icon.ico --add-data "icon.ico;." main.py

Controls:
    Left-click + drag   Paint (on the active layer)
    Right-click + drag  Erase
    Middle-click + drag Pan the canvas
    Home                Re-centre the canvas
    Scroll wheel        Zoom in / out (toward the cursor)
    + / -               Zoom in / out
    E / L / C / R       Pick / Line / Curve / Rect select tool
    Shift (line tool)   Snap line to 0/45/90 degrees
    G                   Toggle pixel grid
    P                   Set the selected layer's pivot (click a pixel; right-click removes)
    Shift+P             Show / hide the pivot
    Ctrl+Z              Undo the last change to the SELECTED layer only
    Ctrl+Y / Ctrl+Shift+Z  Redo on the selected layer
    Ctrl+Alt+Z / Ctrl+Alt+Y  Undo / redo layer changes (add, delete, move,
                        group, rename, hide, merge, resize, open)
    Ctrl+S              Save Project (.npz: keeps every layer, choose a name)
    Ctrl+E              Export PNG (whole image or one layer, optional
                        selection-only crop and transparent background)
    Ctrl+O              Open a project or PNG; the canvas takes the file's size
    Ctrl+R              Resize canvas (or the Resize button in the top bar)
    Delete / Backspace  Delete selection, or clear the active layer
    Esc                 Cancel line/curve, or deselect
    H / V               Mirror the selection left-right / top-bottom
    Ctrl+C / Ctrl+X     Copy / cut the selection (current layer)
    Ctrl+V              Paste: floats at the mouse; drag it with any tool, then
                        Enter or click outside to drop it (Delete cancels)

Brush Shape (left panel): click a shape to use it. "+ New Brush" draws a
custom shape (it starts from the selected art if there's a selection).
Right-click a custom brush to edit or delete it, or a preset to copy it.
Custom brushes are saved to brushes.json in %APPDATA%\Pixel Art.

Saves and exports go to Pictures\Pixel Art by default, outside the project, so
rebuilding the .exe with PyInstaller can't delete them.

Texture (left panel) varies the colour of brush strokes, lines and fills.

Sprites: each layer has its own pivot. Press P (or Set Pivot in the top bar)
and click a pixel to set the pivot of the selected layer(s); right-click while
placing removes it. Only the selected layer's pivot is drawn; Shift+P (or Show
Pivot) hides/shows it. Pivots are saved in the project and undone with
Ctrl+Alt+Z. Export PNG > "Crop to the art and save its pivot" writes a PNG
cropped to its painted pixels plus <name>.json = {"pivot": [x, y]}, the selected
layer's pivot measured from the PNG's top-left (it can be outside the image).
In a game, draw each PNG at (x - pivot_x, y - pivot_y): parts whose pivots are
on the same canvas pixel (a body, several hairstyles) line up as in the editor.
An empty layer exports as a 1x1 transparent PNG with pivot [0, 0].

Canvas Colors (left panel) lists the colours on the current layer. Click one
and the Hue/Sat/Val sliders recolour it. Ctrl+click to pick several (Shift+click
for a range): the sliders then shift every picked colour by the same amount -
hue turns them all round the colour wheel, Sat/Val raise or lower each one.
The sliders show the last colour clicked (the one with the white ring).

Layers are managed from the right-hand panel (drag its left edge to resize it;
the width is remembered). Double-click a layer to rename it.
Ctrl+click layers/folders to select several, Shift+click to select a range.
Selecting a folder selects every layer inside it.
Painting, fills, lines, erasing, clearing, moving/mirroring/deleting a
selection and recolouring then apply to every selected layer (Ctrl+Z undoes
such an edit on all of them). Delete/Dup/Up/Down/Group/Merge and dragging act
on everything selected; Merge combines the selected layers. Paste goes onto
the last layer clicked.
Drag layers and folders in the list to rearrange them (drop on the middle of a
folder to put it inside). Group puts the selected layer in a folder; Up/Down
also move layers into and out of folders; click a folder's arrow to open/close it, its eye to hide everything in
it. With a folder selected, painting etc. goes to all its layers and
Dup/Del/Up/Down/Merge/Rename act on the whole folder.
"""

import faulthandler
import os
import sys
import traceback

import pygame
import config
from app import PixelArtApp, RULER, STATUS_H, HINT_H
from panel import WIDTH as PANEL_WIDTH
from layer_panel import WIDTH as LAYER_PANEL_WIDTH

CANVAS_ROWS  = 64
CANVAS_COLS  = 64
INITIAL_ZOOM = 8

SCREEN_W = PANEL_WIDTH + RULER + CANVAS_COLS * INITIAL_ZOOM + 32 + LAYER_PANEL_WIDTH
SCREEN_H = max(600, STATUS_H + RULER + CANVAS_ROWS * INITIAL_ZOOM + HINT_H + 16)


# Installed system fonts, tried in order. Consolas ships with Windows;
# the others cover macOS/Linux. Falls back to pygame's built-in font.
FONT_NAMES = "consolas,couriernew,menlo,dejavusansmono,monospace"


class FontManager:
    def __init__(self):
        self.header     = pygame.font.SysFont(FONT_NAMES, config.FONT_SIZE + 3, bold=True)
        self.large_font = pygame.font.SysFont(FONT_NAMES, config.FONT_SIZE)
        self.small_font = pygame.font.SysFont(FONT_NAMES, config.FONT_SIZE - 3)


CRASH_LOG = os.path.abspath("pixel_art_crash.log")
SW_MAXIMIZE = 3
ICON_FILE = "icon.ico"


def resource_path(name):
    """Path to a file shipped with the app: next to main.py, or inside the
    PyInstaller bundle (which unpacks to sys._MEIPASS) when run as an .exe."""
    base = getattr(sys, "_MEIPASS", os.path.dirname(os.path.abspath(__file__)))
    return os.path.join(base, name)


def set_window_icon():
    """Use icon.ico for the window. On Windows, also give the app its own
    taskbar identity so it shows this icon instead of Python's."""
    if sys.platform == "win32":
        try:
            import ctypes
            ctypes.windll.shell32.SetCurrentProcessExplicitAppUserModelID("PixelArt.Editor")
        except Exception:
            pass
    try:
        pygame.display.set_icon(pygame.image.load(resource_path(ICON_FILE)))
    except (pygame.error, FileNotFoundError):
        pass   # missing icon: keep the default rather than fail to start


def open_window():
    """Open a resizable window, maximised to fill the screen (taskbar stays visible)."""
    screen = pygame.display.set_mode((SCREEN_W, SCREEN_H), pygame.RESIZABLE)
    if sys.platform == "win32":
        # Ask Windows itself to maximise the window, the same as clicking the
        # maximise button. SDL sees an ordinary resize, which the app handles.
        try:
            import ctypes
            hwnd = pygame.display.get_wm_info()["window"]
            ctypes.windll.user32.ShowWindow(hwnd, SW_MAXIMIZE)
        except Exception:
            pass   # stay at the default size rather than fail to start
    else:
        w, h = pygame.display.get_desktop_sizes()[0]
        screen = pygame.display.set_mode((w, h - 60), pygame.RESIZABLE)   # leave room for a dock/panel
    return screen


def main():
    pygame.init()
    set_window_icon()          # before the window opens, so it appears straight away
    screen = open_window()
    pygame.display.set_caption("Pixel Art")

    fonts = FontManager()
    app = PixelArtApp(screen, fonts, CANVAS_ROWS, CANVAS_COLS, zoom=INITIAL_ZOOM)

    clock = pygame.time.Clock()

    while True:
        events = pygame.event.get()
        app.tick(events)
        pygame.display.flip()
        clock.tick(500)


def run_with_crash_log():
    """Run the app, writing any crash to pixel_art_crash.log. This matters for
    the --windowed .exe, which has no console to show errors in. The log file
    is removed again if the app closes normally."""
    with open(CRASH_LOG, "w") as log:
        faulthandler.enable(log)   # also catches hard crashes inside pygame/SDL
        try:
            main()
        except SystemExit:
            pass
        except Exception:
            traceback.print_exc(file=log)
            traceback.print_exc()   # shows in the terminal when run with python
            log.flush()
            sys.exit(1)
        finally:
            faulthandler.disable()
    if os.path.getsize(CRASH_LOG) == 0:
        os.remove(CRASH_LOG)


if __name__ == "__main__":
    run_with_crash_log()
