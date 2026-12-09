"""The Program page: which test program this engineer build runs.

An operator release carries one program and names it in variant.ini, so the page is
built only for an FT-Eng package (main_window adds it there). Switching program goes
through the station, because the runner, the device panel and the health check all
have to settle on the new step table before Start is offered again.
"""
from PyQt5.QtCore import Qt
from PyQt5.QtWidgets import (QAbstractItemView, QGroupBox, QHBoxLayout, QLabel,
                             QListWidget, QListWidgetItem, QPushButton, QVBoxLayout,
                             QWidget)


class ProgramTab(QWidget):
    """Every program in this package, with the loaded one marked."""

    def __init__(self, station, parent=None):
        super().__init__(parent)
        self.station = station
        self._programs = []

        root = QVBoxLayout(self)

        self._current = QLabel("No program loaded.")
        self._current.setWordWrap(True)
        root.addWidget(self._current)

        group = QGroupBox("Programs in this release")
        group_layout = QVBoxLayout()

        self._list = QListWidget()
        self._list.setSelectionMode(QAbstractItemView.SingleSelection)
        self._list.itemDoubleClicked.connect(lambda _item: self._load_selected())
        group_layout.addWidget(self._list)

        buttons = QHBoxLayout()
        self._refresh_button = QPushButton("Refresh")
        self._refresh_button.clicked.connect(self.refresh)
        self._load_button = QPushButton("Load Selected")
        self._load_button.clicked.connect(self._load_selected)
        buttons.addWidget(self._refresh_button)
        buttons.addWidget(self._load_button)
        buttons.addStretch(1)
        group_layout.addLayout(buttons)

        group.setLayout(group_layout)
        root.addWidget(group, 1)

        self._status = QLabel("")
        self._status.setWordWrap(True)
        root.addWidget(self._status)

        self.station.program_ready.connect(self._on_program_ready)
        self.station.program_error.connect(self._on_program_error)
        self.refresh()

    def refresh(self):
        """List what the package carries; mark the one variant.ini names."""
        self._list.clear()
        self._programs = self.station.available_programs()
        loaded = self.station.program_name
        marked = 0
        for test_type, model in self._programs:
            item = QListWidgetItem(f"{test_type} / {model}")
            item.setData(Qt.UserRole, (test_type, model))
            self._list.addItem(item)
            if self.station.program == f"{test_type.lower()}-{model}":
                item.setSelected(True)
                self._list.setCurrentItem(item)
                marked += 1
        self._status.setText(
            f"{len(self._programs)} program(s) in this release"
            + ("" if loaded else " - load one before starting a run"))

    def _load_selected(self):
        item = self._list.currentItem()
        if item is None:
            return
        test_type, model = item.data(Qt.UserRole)
        if not self.station.select_program(test_type, model):
            self._status.setText(f"could not load {test_type} / {model}")

    def _on_program_ready(self, payload):
        self._current.setText(f"Loaded: {payload.get('name', '')}")
        self._status.setText("")

    def _on_program_error(self, message):
        self._status.setText(message)
