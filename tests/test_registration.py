import os
import unittest
from unittest.mock import Mock, patch

import requests
from PySide6.QtCore import Qt
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QApplication, QMessageBox

from zup.clickup_client import ClickUpClient
from zup.zup import LogWorkDialog, SystemTrayIcon


class RegistrationTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        with patch.dict(os.environ, QT_QPA_PLATFORM="offscreen"):
            cls.app = QApplication.instance() or QApplication([])

    def setUp(self):
        issue = {"name": "Fix login", "id": "abc", "custom_id": "DEV-10040"}
        self.config = Mock()
        self.config.get.side_effect = {
            "next_run": "2099-01-01T00:00:00Z",
            "clickup_token": "test",
            "registration_history": [
                {
                    "datetime": "2026-12-14T10:00:00Z",
                    "issue_title": "Fix login",
                    "time_spent": 4,
                }
            ],
        }.get
        self.config.get_clickup_lists.return_value = [{"id": "123", "name": "Work"}]
        self.scheduler = Mock()
        self.dialog = LogWorkDialog(
            self.config, self.scheduler, ClickUpClient("test"), [issue]
        )
        self.dialog.cu_client._team_id = "workspace"
        self.dialog.description_edit.setText("  Tested login  ")
        self.warning = self.enterContext(patch.object(QMessageBox, "warning"))
        self.post = self.enterContext(patch("zup.clickup_client.requests.post"))
        self.post.return_value.status_code = 200
        self.entry = {
            "task": {"id": "abc"},
            "duration": "14400000",
            "description": "Tested login",
        }
        self.post.return_value.json.return_value = {"data": self.entry}

    def tearDown(self):
        self.dialog.hide()
        self.dialog.deleteLater()

    def test_close_snoozes_only_when_due(self):
        self.scheduler.is_due.return_value = False
        self.dialog.close()
        self.scheduler.snooze.assert_not_called()
        self.dialog.show()
        self.scheduler.is_due.return_value = True
        self.dialog.close()
        self.scheduler.snooze.assert_called_once_with(15)
        self.assertFalse(self.dialog.isVisible())

    def finish(self):
        self.assertTrue(self.dialog.submit_thread_pool.waitForDone(5000))
        self.app.processEvents()
        self.assertIsNone(self.dialog.pending_registration)
        self.post.assert_called_once()

    def test_ctrl_return_submits_from_description_but_plain_enter_does_not(self):
        field = self.dialog.description_edit
        self.app.processEvents()
        self.assertTrue(field.hasFocus())
        QTest.keyClick(field, Qt.Key.Key_Return)
        QTest.keyClick(field, Qt.Key.Key_Enter, Qt.KeyboardModifier.KeypadModifier)
        self.assertIsNone(self.dialog.pending_registration)
        self.post.assert_not_called()
        QTest.keyClick(field, Qt.Key.Key_Return, Qt.KeyboardModifier.ControlModifier)
        self.finish()
        self.assertFalse(self.dialog.isVisible())

    def test_ctrl_keypad_enter_submits_from_duration(self):
        field = self.dialog.duration_selector
        field.setFocus()
        self.app.processEvents()
        QTest.keyClick(
            field,
            Qt.Key.Key_Enter,
            Qt.KeyboardModifier.ControlModifier | Qt.KeyboardModifier.KeypadModifier,
        )
        self.finish()
        self.assertFalse(self.dialog.isVisible())

    def test_history_toggle_fits_height_and_preserves_user_width(self):
        dialog = self.dialog
        dialog.resize(dialog.width() + 100, dialog.height())
        self.app.processEvents()
        collapsed = dialog.size()
        for _ in range(3):
            dialog.toggle_history_button.click()
            self.app.processEvents()
            self.assertGreater(dialog.height(), collapsed.height())
            self.assertEqual(dialog.height(), dialog.sizeHint().height())
            dialog.toggle_history_button.click()
            self.app.processEvents()
            self.assertEqual(dialog.size(), collapsed)

    def test_waits_for_confirmation_and_prevents_duplicate_submission(self):
        self.dialog._register_action()
        self.dialog._register_action()
        self.dialog.close()
        tray = Mock(_logwork_dialog=self.dialog, _pending_fetch=None)
        with patch("zup.zup.LogWorkDialog") as replacement:
            SystemTrayIcon._log_work(tray)
            replacement.assert_not_called()
        self.assertTrue(self.dialog.isVisible())
        self.assertFalse(self.dialog.description_edit.isEnabled())
        self.config.set.assert_not_called()
        self.finish()
        args, kwargs = self.post.call_args
        self.assertEqual(
            args[0], "https://api.clickup.com/api/v2/team/workspace/time_entries"
        )
        self.assertIn("timeout", kwargs)
        payload = kwargs["json"]
        self.assertIsInstance(payload["start"], int)
        self.assertEqual(payload["tid"], "abc")
        self.assertEqual(payload["duration"], 14400000)
        self.assertEqual(payload["description"], "Tested login")
        self.warning.assert_not_called()
        self.assertFalse(self.dialog.isVisible())
        saved = dict(call.args for call in self.config.set.call_args_list)
        self.assertEqual(saved["last_registration_issue_id"], "abc")
        self.assertEqual(len(saved["registration_history"]), 2)
        self.assertEqual(saved["registration_history"][-1]["time_spent"], 4)

    def test_empty_description_and_flat_response(self):
        self.dialog.description_edit.setText("  ")
        self.post.return_value.json.return_value = {"tid": "abc", "duration": 14400000}
        self.dialog._register_action()
        self.finish()
        self.assertNotIn("description", self.post.call_args.kwargs["json"])
        self.warning.assert_not_called()

    def test_missing_note_warns_but_records_hours(self):
        self.entry["description"] = ""
        self.dialog._register_action()
        self.finish()
        self.assertIn("Do not register", self.warning.call_args.args[2])
        self.config.set.assert_any_call("last_registration_issue_id", "abc")
        self.assertFalse(self.dialog.isVisible())

    def test_rejection_preserves_input_without_history(self):
        self.post.return_value.status_code = 403
        self.dialog._register_action()
        self.finish()
        self.assertIn("403", self.warning.call_args.args[2])
        self.config.set.assert_not_called()
        self.assertTrue(self.dialog.isVisible())
        self.assertTrue(self.dialog.isEnabled())
        self.assertEqual(self.dialog.description_edit.text(), "  Tested login  ")

    def test_timeout_or_mismatched_response_never_auto_retries(self):
        for error in (requests.Timeout(), None):
            with self.subTest(error=error):
                self.post.reset_mock()
                self.post.side_effect = error
                self.entry["duration"] = "3600000"
                self.dialog._register_action()
                self.finish()
                self.config.set.assert_not_called()
                self.assertIn(
                    "Check ClickUp before retrying", self.warning.call_args.args[2]
                )
                self.assertTrue(self.dialog.isEnabled())
