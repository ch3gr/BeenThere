"""Choose an export format without changing the map or the database."""
from pathlib import Path

from PySide6.QtWidgets import (QComboBox, QDialog, QFileDialog, QFormLayout, QHBoxLayout,
                               QLabel, QPushButton, QVBoxLayout, QWidget)

from location_history.exports import EXTENSIONS, Options
from .timeline import format_utc


FORMATS = {
    "csv": ("Track CSV", "UTC timestamps, geographic coordinates, source details and segment IDs."),
    "xyz": ("Timed XYZ CSV", "3D positions, elapsed seconds, segment timing and original coordinates. "
            "Use segment_id to separate curves."),
    "obj": ("Wavefront OBJ", "One polyline per continuous segment. Isolated fixes are point primitives. "
            "Use Timed XYZ CSV for playback."),
    "geojson": ("GeoJSON", "Geographic lines and isolated points. Times, altitudes and accuracy "
                "are stored in each feature’s properties."),
}


def destination(parent, fmt):
    suffix = EXTENSIONS[fmt]
    caption = FORMATS[fmt][0]
    name, _ = QFileDialog.getSaveFileName(parent, "Export to a new file", "", f"{caption} (*{suffix})",
                                          options=QFileDialog.DontConfirmOverwrite)
    if not name:
        return None
    return name if Path(name).suffix.lower() == suffix else name + suffix


class ExportDialog(QDialog):
    def __init__(self, parent, start, end, scope):
        super().__init__(parent)
        self.setWindowTitle("Export track")
        self.setFixedWidth(492)
        self.output = None
        layout = QVBoxLayout(self)
        layout.setContentsMargins(20, 18, 20, 18)
        layout.setSpacing(12)
        layout.addWidget(QLabel(scope, objectName="heading"))
        layout.addWidget(QLabel(f"{format_utc(start, 'yyyy-MM-dd HH:mm:ss.zzz')}  –  "
                                f"{format_utc(end, 'yyyy-MM-dd HH:mm:ss.zzz')} UTC", objectName="meta"))
        self.format = QComboBox()
        for key, (title, _) in FORMATS.items():
            self.format.addItem(title, key)
        layout.addWidget(self.format)
        self.description = QLabel()
        self.description.setWordWrap(True)
        layout.addWidget(self.description)
        self.geometry_options = QWidget()
        form = QFormLayout(self.geometry_options)
        form.setContentsMargins(0, 0, 0, 0)
        self.layout_mode = QComboBox()
        self.layout_mode.addItem("Local plane", "local")
        self.layout_mode.addItem("Globe", "globe")
        self.units = QComboBox()
        self.units.addItem("Metres", 1)
        self.units.addItem("Kilometres", 1000)
        form.addRow("Coordinates", self.layout_mode)
        form.addRow("Scene units", self.units)
        self.axes = QLabel(objectName="meta")
        self.axes.setWordWrap(True)
        form.addRow(self.axes)
        layout.addWidget(self.geometry_options)
        note = QLabel("Includes all pages in the selected interval. Choose a new filename. "
                      "Exported files contain private location data.", objectName="warning")
        note.setWordWrap(True)
        layout.addWidget(note)
        buttons = QHBoxLayout()
        buttons.addStretch()
        cancel = QPushButton("Cancel")
        cancel.clicked.connect(self.reject)
        buttons.addWidget(cancel)
        save = QPushButton("Choose file…", objectName="primary")
        save.setDefault(True)
        save.clicked.connect(self.choose)
        buttons.addWidget(save)
        layout.addLayout(buttons)
        self.format.currentIndexChanged.connect(self.refresh)
        self.layout_mode.currentIndexChanged.connect(self.refresh)
        self.refresh()

    def refresh(self):
        fmt = self.format.currentData()
        self.description.setText(FORMATS[fmt][1])
        self.geometry_options.setVisible(fmt in ("xyz", "obj"))
        self.axes.setText("First fix at X = Z = 0. X east, Y altitude, Z south. Best for short routes."
                          if self.layout_mode.currentData() == "local" else
                          "Spherical Earth centered at zero. Y north, Z toward the equator at Greenwich. "
                          "Use kilometres for world views.")
        self.adjustSize()

    def choose(self):
        self.output = destination(self, self.format.currentData())
        if self.output:
            self.accept()

    def options(self):
        return Options(self.format.currentData(), self.layout_mode.currentData(), self.units.currentData())


def choose_track(parent, start, end, scope):
    dialog = ExportDialog(parent, start, end, scope)
    try:
        if dialog.exec():
            return dialog.output, dialog.options()
        return None, None
    finally:
        dialog.deleteLater()
