"""Private, per-database Phone Photos settings."""
from pathlib import Path

from PySide6.QtWidgets import (QDialog, QDialogButtonBox, QFileDialog, QHBoxLayout,
                               QLabel, QLineEdit, QPushButton, QVBoxLayout)


class PhotoSettings(QDialog):
    def __init__(self, parent, folder, output):
        super().__init__(parent)
        self.setWindowTitle("Phone Photos")
        self.setMinimumWidth(525)
        layout = QVBoxLayout(self)
        layout.setContentsMargins(20, 18, 20, 18)
        layout.setSpacing(10)
        self.folder = QLineEdit(folder)
        self.output = QLineEdit(output)
        for title, field, browse in (("Photo folder", self.folder, self.choose_folder),
                                     ("GPS output CSV", self.output, self.choose_output)):
            layout.addWidget(QLabel(title, objectName="heading"))
            field.setAccessibleName(title)
            row = QHBoxLayout()
            row.addWidget(field)
            button = QPushButton("Browse…")
            button.clicked.connect(browse)
            row.addWidget(button)
            layout.addLayout(row)
        note = QLabel("Update scans JPEG and HEIC photos in this folder and its subfolders. "
                      "It skips photos without GPS or a reliable UTC time.\n\n"
                      "The CSV and its private index include relative photo paths. Only GPS fixes "
                      "go into the history database. Choose a new CSV name for a new folder. "
                      "Updating replaces the Phone Photos source in this database.")
        note.setWordWrap(True)
        layout.addWidget(note)
        buttons = QDialogButtonBox(QDialogButtonBox.Save | QDialogButtonBox.Cancel)
        buttons.accepted.connect(self.accept)
        buttons.rejected.connect(self.reject)
        layout.addWidget(buttons)
        save = buttons.button(QDialogButtonBox.Save)

        def validate():
            save.setEnabled(bool(self.folder.text().strip() and self.output.text().strip()))

        self.folder.textChanged.connect(validate)
        self.output.textChanged.connect(validate)
        validate()

    def choose_folder(self):
        path = QFileDialog.getExistingDirectory(self, "Photo folder", self.folder.text())
        if path:
            self.folder.setText(path)

    def choose_output(self):
        path, _ = QFileDialog.getSaveFileName(self, "Photo GPS output", self.output.text(),
                                               "GPS data (*.csv)", options=QFileDialog.DontConfirmOverwrite)
        if path:
            self.output.setText(path)

    def paths(self):
        folder, output = (Path(field.text().strip()).absolute() for field in (self.folder, self.output))
        if not output.suffix:
            output = output.with_suffix(".csv")
        return str(folder), str(output)
