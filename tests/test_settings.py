import json
import os
import unittest
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import patch

from PySide6.QtCore import Qt
from PySide6.QtWidgets import QApplication, QDialog

from zup.config_store import ConfigStore
from zup.configuration import Configuration


class SettingsTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        with patch.dict(os.environ, QT_QPA_PLATFORM="offscreen"):
            cls.app = QApplication.instance() or QApplication([])

    def setUp(self):
        self.path = Path(self.enterContext(TemporaryDirectory())) / "config.json"
        self.enterContext(
            patch.object(ConfigStore, "_get_config_path", return_value=str(self.path))
        )
        self.enterContext(patch.object(ConfigStore, "_instance", None))

    def test_legacy_selection(self):
        self.path.write_text(
            json.dumps(
                {
                    "clickup_lists": [12, "34"],
                    "clickup_lists_display": ["Build (internal) (34)"],
                }
            )
        )
        store = ConfigStore()
        self.assertEqual(
            store.get_clickup_lists(),
            [
                {"id": "12", "name": "12", "verk": None, "verkhluti": None},
                {
                    "id": "34",
                    "name": "Build (internal)",
                    "verk": None,
                    "verkhluti": None,
                },
            ],
        )
        self.assertNotIn("clickup_list_records", json.loads(self.path.read_text()))
        store.set("clickup_list_records", [])
        self.assertEqual(store.get_clickup_lists(), [])

    def test_display_only_and_structured_codes(self):
        store = ConfigStore()
        store.set("clickup_lists_display", ["Planning (a)"])
        self.assertEqual(
            store.get_clickup_lists(),
            [{"id": "a", "name": "Planning", "verk": None, "verkhluti": None}],
        )
        store.set(
            "clickup_list_records",
            [{"id": 8, "name": "Other", "verk": 27, "verkhluti": " "}],
        )
        self.assertEqual(
            store.get_clickup_lists(),
            [{"id": "8", "name": "Other", "verk": "27", "verkhluti": None}],
        )

    def test_picker_edits_cancel_and_save(self):
        store = ConfigStore()
        store.set("clickup_lists_display", ["Build (a)"])
        before = self.path.read_bytes()
        dialog = Configuration(store)
        table = dialog._lists_widget
        self.assertFalse(table.item(0, 0).flags() & Qt.ItemFlag.ItemIsEditable)
        self.assertEqual(table.cellWidget(0, 1).placeholderText(), "Not set")
        table.cellWidget(0, 1).setText("discard")
        dialog._cancel_action()
        self.assertEqual(self.path.read_bytes(), before)

        dialog = Configuration(store)
        table = dialog._lists_widget
        self.assertEqual(table.cellWidget(0, 1).text(), "")
        dialog.clickup_token.setText("token")
        with patch("zup.configuration.ListPickerDialog") as picker:
            picker.return_value.exec.return_value = QDialog.DialogCode.Accepted
            picker.return_value.selected_lists.return_value = [
                {"id": "a", "name": "Build"},
                {"id": "b", "name": "Test"},
            ]
            dialog._add_list_action()
        self.assertEqual(table.rowCount(), 2)
        table.cellWidget(1, 1).setText(" 001 ")
        table.cellWidget(1, 2).setText("  ")
        table.selectRow(0)
        dialog._remove_list_action()
        self.assertEqual(self.path.read_bytes(), before)
        dialog._save_action()
        self.assertEqual(
            json.loads(self.path.read_text())["clickup_list_records"],
            [{"id": "b", "name": "Test", "verk": "001", "verkhluti": None}],
        )
        reopened = Configuration(store)
        self.assertEqual(reopened._lists_widget.cellWidget(0, 1).text(), "001")
        self.assertEqual(reopened._lists_widget.cellWidget(0, 2).text(), "")
        reopened._lists_widget.cellWidget(0, 2).setText(" TP1 ")
        reopened._save_action()
        self.assertEqual(store.get_clickup_lists()[0]["verkhluti"], "TP1")
