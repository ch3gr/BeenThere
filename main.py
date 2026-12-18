"""Launch BeenThere with an optional path to an existing local database."""
import argparse
from pathlib import Path
import sys

from PySide6.QtCore import QSettings, Qt
from PySide6.QtWidgets import QApplication

from beenthere import APP_NAME
from desktop.window import Window


def display_name(screen):
    """Qt may expose only the monitor model on Windows."""
    if sys.platform != "win32":
        return screen.name()
    import ctypes
    from ctypes import wintypes

    class MonitorInfo(ctypes.Structure):
        _fields_ = [("size", wintypes.DWORD), ("monitor", wintypes.RECT),
                    ("work", wintypes.RECT), ("flags", wintypes.DWORD),
                    ("device", wintypes.WCHAR * 32)]

    user = ctypes.windll.user32
    user.MonitorFromPoint.argtypes = [wintypes.POINT, wintypes.DWORD]
    user.MonitorFromPoint.restype = wintypes.HANDLE
    user.GetMonitorInfoW.argtypes = [wintypes.HANDLE, ctypes.POINTER(MonitorInfo)]
    area = screen.geometry()
    monitor = user.MonitorFromPoint(wintypes.POINT(area.x() + 1, area.y() + 1), 0)
    info = MonitorInfo()
    info.size = ctypes.sizeof(info)
    if monitor and user.GetMonitorInfoW(monitor, ctypes.byref(info)):
        return info.device.rsplit("\\", 1)[-1]
    return screen.name()


def main():
    # The bundle extracts resources to a temporary directory. Keep user
    # files beside the executable, shared with the source launcher.
    frozen = getattr(sys, "frozen", False)
    root = Path(sys.executable if frozen else __file__).resolve().parent
    parser = argparse.ArgumentParser(prog=APP_NAME, description=__doc__)
    parser.add_argument("database", type=Path, nargs="?")
    parser.add_argument("--screen", default="DISPLAY3" if frozen else None,
                        help="Preferred display name, e.g. DISPLAY3")
    args = parser.parse_args()
    if frozen and args.database is None:
        default = root / "data" / "history.sqlite"
        if default.is_file():
            args.database = default
    app = QApplication(sys.argv[:1])
    app.setApplicationName(APP_NAME)
    app.setStyle("Fusion")
    app.styleHints().setColorScheme(Qt.ColorScheme.Light)
    app.setStyleSheet((Path(__file__).parent / "desktop/style.qss").read_text(encoding="utf-8"))
    settings = QSettings(str(root / ".local" / "preferences.ini"),
                         QSettings.IniFormat)
    window = Window(settings)
    screen = next((s for s in app.screens() if args.screen and
                   args.screen.upper() in (display_name(s).upper(), s.name().upper())), app.primaryScreen())
    area = screen.availableGeometry()
    window.resize(min(area.width() - 40, window.width()), min(area.height() - 60, window.height()))
    window.move(area.center() - window.rect().center())
    if settings.contains("geometry"):
        window.restoreGeometry(settings.value("geometry"))
        if args.screen and not area.contains(window.geometry().center()):
            window.move(area.center() - window.rect().center())
    window.show()
    if args.database:
        window.open_path(args.database)
    return app.exec()


if __name__ == "__main__":
    sys.exit(main())
