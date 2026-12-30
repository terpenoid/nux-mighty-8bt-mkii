"""Shared Linux desktop identity. Keep CLI and registration independent of Qt."""
from importlib.resources import files

APP_ID = "io.github.terpenoid.MightyController"
NAME = "Mighty Controller"
DESKTOP = "C"
PALETTES = ("amber-dark", "amber-light", "mono-dark", "mono-light")


def asset(palette, suffix="svg"):
    return files("nux").joinpath("icons", f"F1b-{palette}.{suffix}")


def artwork(palette):
    from PySide6.QtGui import QIcon

    icon = QIcon(str(asset(palette)))
    if icon.pixmap(32, 32).isNull():
        icon = QIcon(str(asset(palette, "png")))
    return icon


def window_icon(dark):
    from PySide6.QtCore import QSize
    from PySide6.QtGui import QIcon

    small = artwork("amber-dark" if dark else "amber-light")
    large = artwork(DESKTOP)
    # A 48 px buffer can represent either 24 logical pixels at 2x or 48 at 1x.
    # Start with a pixmap engine. Adding files to an SVG engine loses this distinction.
    icon = QIcon()
    for scale in (1, 2):
        for side in (16, 22, 24, 32, 48, 64, 128, 256):
            source = small if side <= 24 else large
            pixmap = source.pixmap(QSize(side, side), float(scale))
            icon.addPixmap(pixmap)
    return icon


def configure(app):
    app.setApplicationName(APP_ID)
    app.setApplicationDisplayName(NAME)
    app.setDesktopFileName(APP_ID)
    app.setWindowIcon(window_icon(app.palette().window().color().lightness() < 128))
