import os
import unittest
from unittest.mock import Mock, patch

import pendulum
from PySide6.QtCore import QTimer
from PySide6.QtWidgets import QApplication

from zup.scheduler import Scheduler


class SchedulerTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        with patch.dict(os.environ, QT_QPA_PLATFORM="offscreen"):
            cls.app = QApplication.instance() or QApplication([])

    def setUp(self):
        self.now = pendulum.datetime(2026, 12, 14, 11, 0, tz="Atlantic/Reykjavik")
        self.clock = self.enterContext(
            patch("zup.scheduler.pendulum.now", return_value=self.now)
        )
        self.settings = {}
        self.config = Mock()
        self.config.get.side_effect = self.settings.get
        self.config.set.side_effect = self.settings.__setitem__
        self.scheduler = Scheduler(self.config)
        self.addCleanup(self.scheduler.deleteLater)

    def assert_next(self, expected):
        self.assertEqual(pendulum.parse(self.settings["next_run"]), expected)

    def test_start_and_minute_checks(self):
        self.settings["next_run"] = self.now.add(days=1).for_json()
        due = Mock()
        self.scheduler.registration_due.connect(due)
        self.scheduler.start()
        due.assert_called_once_with()
        (timer,) = self.scheduler.findChildren(QTimer)
        self.assertTrue(timer.isActive())
        self.assertEqual(timer.interval(), 60_000)
        self.scheduler.snooze(15)
        self.assert_next(self.now.add(minutes=15))
        timer.timeout.emit()
        self.assertEqual(due.call_count, 1)
        self.clock.return_value = self.now.add(minutes=15)
        timer.timeout.emit()
        self.assertEqual(due.call_count, 2)

    def test_fixed_times_skip_current_slot_and_roll_over(self):
        self.settings["schedule_list"] = ["06:00", "11:00", "14:30"]
        self.scheduler.schedule_next_run()
        self.assert_next(self.now.at(14, 30))
        self.clock.return_value = self.now.at(14, 30)
        self.scheduler.schedule_next_run()
        self.assert_next(self.now.add(days=1).at(6))

    def test_interval(self):
        self.settings.update(
            schedule_type="interval", interval_hours=1, interval_minutes=20
        )
        self.scheduler.schedule_next_run()
        self.assert_next(self.now.add(minutes=80))

    def test_manual_registration_preserves_future_reminder(self):
        self.settings["next_run"] = self.now.add(minutes=10).for_json()
        self.scheduler.schedule_next_run()
        self.config.set.assert_not_called()

    def test_calendar_snoozes(self):
        self.scheduler.snooze_until_tomorrow()
        self.assert_next(self.now.add(days=1).at(6))
        self.scheduler.snooze_until_monday()
        self.assert_next(self.now.add(days=7).at(6))
