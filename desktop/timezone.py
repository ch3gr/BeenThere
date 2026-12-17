"""Explicit CSV timezone selection, with a searchable local timezone catalog."""
from functools import lru_cache
from zoneinfo import available_timezones

from PySide6.QtCore import QDateTime, Qt, QTimeZone
from PySide6.QtWidgets import (QComboBox, QCompleter, QDialog, QDialogButtonBox,
                               QLabel, QVBoxLayout)

from location_history.readers import parse_zone


def offset_name(minutes):
    return f"{'+' if minutes >= 0 else '-'}{abs(minutes) // 60:02}:{abs(minutes) % 60:02}"


@lru_cache(maxsize=1)
def zone_names():
    offsets = [offset_name(m) for m in range(-12 * 60, 14 * 60 + 1, 15)]
    return sorted(available_timezones()) + offsets


def system_zone():
    name = bytes(QTimeZone.systemTimeZoneId()).decode()
    if name in zone_names():
        return name
    # Some Windows custom zones have no IANA identifier.
    return offset_name(QDateTime.currentDateTime().offsetFromUtc() // 60)


class ZoneDialog(QDialog):
    def __init__(self, parent):
        super().__init__(parent)
        self.setWindowTitle("App Usage timezone")
        self.setMinimumWidth(440)
        layout = QVBoxLayout(self)
        layout.setContentsMargins(20, 18, 20, 18)
        layout.setSpacing(12)
        layout.addWidget(QLabel("Timezone of the selected CSV files", objectName="heading"))
        self.combo = QComboBox()
        self.combo.setEditable(True)
        self.combo.setInsertPolicy(QComboBox.NoInsert)
        self.combo.setMaxVisibleItems(14)
        self.combo.addItems(zone_names())
        self.combo.setCurrentText(system_zone())
        self.combo.setAccessibleName("CSV timezone")
        self.combo.lineEdit().selectAll()
        completer = self.combo.completer()
        completer.setCompletionMode(QCompleter.PopupCompletion)
        completer.setFilterMode(Qt.MatchContains)
        completer.setCaseSensitivity(Qt.CaseInsensitive)
        layout.addWidget(self.combo)
        note = QLabel("The computer's current timezone is preselected. Search by city or "
                      "enter a fixed offset such as +02:00. Ambiguous or nonexistent local "
                      "times will be rejected and reported.")
        note.setWordWrap(True)
        layout.addWidget(note)
        self.warning = QLabel(objectName="warning")
        self.warning.setWordWrap(True)
        self.warning.hide()
        layout.addWidget(self.warning)
        buttons = QDialogButtonBox(QDialogButtonBox.Ok | QDialogButtonBox.Cancel)
        buttons.accepted.connect(self.accept)
        buttons.rejected.connect(self.reject)
        layout.addWidget(buttons)

    def accept(self):
        value = self.combo.currentText().strip()
        match = self.combo.findText(value, Qt.MatchFixedString)
        if match >= 0:
            value = self.combo.itemText(match)
        try:
            parse_zone(value)
        except (ValueError, OSError):
            self.warning.setText("Choose a listed timezone or enter a valid ±HH:MM offset.")
            self.warning.show()
            self.combo.setFocus()
            return
        self.zone = value
        super().accept()
