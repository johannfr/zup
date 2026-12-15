import os
import threading
import unittest
from unittest.mock import Mock, patch

from PySide6.QtCore import QTimer
from PySide6.QtGui import QIcon
from PySide6.QtWidgets import QApplication

from zup.zup import SystemTrayIcon, resolve_icon

ISSUE = {"name": "Fix login", "id": "abc", "custom_id": "DEV-1"}


class TaskFetchTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        with patch.dict(os.environ, QT_QPA_PLATFORM="offscreen"):
            cls.app = QApplication.instance() or QApplication([])

    def setUp(self):
        self.settings = {"clickup_token": "test", "next_run": "2099-01-01T00:00:00Z"}
        self.config = Mock()
        self.config.get.side_effect = self.settings.get
        self.config.get_clickup_lists.return_value = [{"id": "123"}]
        self.client = self.enterContext(patch("zup.zup.ClickUpClient"))
        with patch("zup.zup.ConfigStore", return_value=self.config):
            self.idle = QIcon(resolve_icon("zup.png"))
            self.tray = SystemTrayIcon(self.idle)
        self.tray.wake_timer.stop()

    def tearDown(self):
        self.tray._fetch_pool.waitForDone(5000)
        self.app.processEvents()
        if self.tray._logwork_dialog is not None:
            self.tray._logwork_dialog.hide()
            self.tray._logwork_dialog.deleteLater()
        self.tray.deleteLater()

    def finish(self):
        self.assertTrue(self.tray._fetch_pool.waitForDone(5000))
        self.app.processEvents()
        if self.tray._pending_fetch is None:
            self.assertEqual(self.tray.icon().cacheKey(), self.idle.cacheKey())
        else:
            self.assertNotEqual(self.tray.icon().cacheKey(), self.idle.cacheKey())

    def test_fetch_keeps_gui_responsive_and_coalesces_reminders(self):
        started = threading.Event()
        release = threading.Event()

        def fetch(ids):
            started.set()
            release.wait(5)
            return [ISSUE]

        client = self.client.return_value
        client.get_relevant_issues.side_effect = fetch
        try:
            self.tray._log_work()
            self.assertTrue(started.wait(2))
            expected = QIcon(resolve_icon("fetching.png")).pixmap(24).toImage()
            self.assertFalse(expected.isNull())
            self.assertEqual(self.tray.icon().pixmap(24).toImage(), expected)
            self.settings["next_run"] = ""
            self.tray._timer_tick()
            self.tray._log_work()
            with patch("zup.zup.Configuration") as settings:
                QTimer.singleShot(0, self.tray._settings_action)
                self.app.processEvents()
                settings.return_value.show.assert_called_once()
            self.assertIsNone(self.tray._logwork_dialog)
        finally:
            release.set()
        self.finish()
        client.get_relevant_issues.assert_called_once_with(["123"])
        dialog = self.tray._logwork_dialog
        self.assertTrue(dialog.isVisible())
        self.assertEqual(dialog.issue_selector.currentData(), "abc")
        self.assertIs(dialog.focusWidget(), dialog.description_edit)

    def test_changed_lists_discard_pending_results_and_refetch(self):
        old, new = Mock(), Mock()
        old.get_relevant_issues.return_value = [ISSUE]
        new.get_relevant_issues.return_value = [{**ISSUE, "id": "new"}]
        self.client.side_effect = [old, new]
        self.tray._log_work()
        self.config.get_clickup_lists.return_value = [{"id": "456"}]
        self.finish()
        self.finish()
        old.close.assert_called_once()
        new.get_relevant_issues.assert_called_once_with(["456"])
        self.assertEqual(self.tray._logwork_dialog.issue_selector.currentData(), "new")

    def test_failure_releases_pending_fetch_and_allows_retry(self):
        client = self.client.return_value
        client.get_relevant_issues.side_effect = [RuntimeError("offline"), [ISSUE]]
        with self.assertLogs("zup.zup", level="ERROR"):
            self.tray._log_work()
            self.finish()
        self.assertEqual(self.tray._logwork_dialog.issue_selector.count(), 0)
        self.tray._log_work()
        self.finish()
        self.assertEqual(self.tray._logwork_dialog.issue_selector.count(), 1)
