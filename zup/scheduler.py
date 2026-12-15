"""Own the reminder clock and all changes to the next registration time."""

import logging
from typing import cast

import pendulum
from PySide6.QtCore import QObject, Qt, QTimer, Signal

from zup.config_store import ConfigStore
from zup.constants import (
    DEFAULT_INTERVAL_HOURS,
    DEFAULT_INTERVAL_MINUTES,
    DEFAULT_SCHEDULE_LIST,
    DEFAULT_SCHEDULE_TYPE,
)

LOG = logging.getLogger(__name__)


class Scheduler(QObject):
    registration_due = Signal()

    def __init__(self, config: ConfigStore, parent: QObject | None = None) -> None:
        super().__init__(parent)
        self.config = config
        self._timer = QTimer(self)
        self._timer.setTimerType(Qt.TimerType.VeryCoarseTimer)
        self._timer.timeout.connect(self._tick)

    def start(self) -> None:
        # Each application launch starts with an immediate reminder.
        self.config.set("next_run", "")
        self._timer.start(60_000)
        self._tick()

    def _tick(self) -> None:
        if self.is_due():
            self.registration_due.emit()

    def is_due(self) -> bool:
        value = self.config.get("next_run", "")
        return (
            not value
            or cast(pendulum.DateTime, pendulum.parse(value)) <= pendulum.now()
        )

    def _schedule_at(self, when: pendulum.DateTime) -> None:
        LOG.debug("Next run scheduled at: %s", when)
        self.config.set("next_run", when.for_json())

    def snooze(self, minutes: int) -> None:
        self._schedule_at(pendulum.now().add(minutes=minutes))

    def snooze_until_tomorrow(self) -> None:
        self._schedule_at(pendulum.now().add(days=1).at(6))

    def snooze_until_monday(self) -> None:
        self._schedule_at(pendulum.now().next(pendulum.MONDAY).at(6))

    def schedule_next_run(self) -> None:
        # A manual registration must not replace a future reminder.
        if not self.is_due():
            return
        now = pendulum.now()
        if self.config.get("schedule_type", DEFAULT_SCHEDULE_TYPE) == "schedule":
            times = self.config.get("schedule_list") or DEFAULT_SCHEDULE_LIST
            candidates = []
            for value in times:
                hour, minute = map(int, value.split(":"))
                candidate = now.at(hour, minute)
                if candidate <= now:
                    candidate = candidate.add(days=1)
                candidates.append(candidate)
            self._schedule_at(min(candidates))
        else:
            self._schedule_at(
                now.add(
                    hours=self.config.get("interval_hours", DEFAULT_INTERVAL_HOURS),
                    minutes=self.config.get(
                        "interval_minutes", DEFAULT_INTERVAL_MINUTES
                    ),
                )
            )
