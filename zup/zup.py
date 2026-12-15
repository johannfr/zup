"""
A PySide6 (Qt6) application for registering time spent on ClickUp tasks.
"""

import logging
import os
import re
import signal
import sys
from typing import cast

import pendulum
from PySide6.QtCore import (
    QEvent,
    QObject,
    QRunnable,
    Qt,
    QThreadPool,
    QTimer,
    Signal,
    Slot,
)
from PySide6.QtGui import QCloseEvent, QIcon, QKeyEvent, QKeySequence, QShortcut
from PySide6.QtWidgets import (
    QApplication,
    QComboBox,
    QCompleter,
    QDialog,
    QHBoxLayout,
    QLabel,
    QLayout,
    QLineEdit,
    QMenu,
    QMessageBox,
    QPushButton,
    QSystemTrayIcon,
    QToolButton,
    QVBoxLayout,
    QWidget,
)

from zup.clickup_client import ClickUpClient, RegistrationRejected
from zup.config_store import ConfigStore
from zup.configuration import Configuration
from zup.constants import (
    DEFAULT_INTERVAL_HOURS,
    DEFAULT_INTERVAL_MINUTES,
    DEFAULT_SCHEDULE_LIST,
    DEFAULT_SCHEDULE_TYPE,
)

LOG = logging.getLogger(__name__)


def resolve_icon(filename: str) -> str:
    return os.path.join(os.path.dirname(os.path.abspath(__file__)), "icons", filename)


_DURATION_TOKEN = re.compile(r"(\d+(?:\.\d+)?)\s*(h|m|d)", re.IGNORECASE)


def _parse_duration(text: str) -> float:
    """
    Parse a human-readable duration string into decimal hours.

    Supported units: h (hours), m (minutes), d (day = 8 hours).
    Multiple tokens are summed: e.g. "1 h 30 m" -> 1.5.
    Raises ValueError for unrecognised content.
    """
    text = text.strip()
    matches = _DURATION_TOKEN.findall(text)
    if not matches:
        raise ValueError(f"no valid tokens found in {text!r}")
    remainder = _DURATION_TOKEN.sub("", text).strip()
    if remainder:
        raise ValueError(f"unrecognised content {remainder!r}")
    total = 0.0
    for value, unit in matches:
        n = float(value)
        if unit.lower() == "h":
            total += n
        elif unit.lower() == "m":
            total += n / 60
        elif unit.lower() == "d":
            total += n * 8
    return total


class TaskFetchSignals(QObject):
    finished = Signal(object, list)


class TaskFetchWorker(QRunnable):
    def __init__(self, token: str, list_ids: list[str]) -> None:
        super().__init__()
        self.signals = TaskFetchSignals()
        self.token = token
        self.list_ids = list_ids

    @Slot()
    def run(self) -> None:
        client = None
        try:
            client = ClickUpClient(user_token=self.token)
            issues = client.get_relevant_issues(self.list_ids)
        except Exception:
            LOG.exception("Failed to fetch ClickUp tasks")
            if client is not None:
                client.close()
            self.signals.finished.emit(None, [])
        else:
            # Hand off the client with its cached workspace for registration.
            self.signals.finished.emit(client, issues)


class RegistrationSignals(QObject):
    saved = Signal(bool)
    failed = Signal(str)


class RegistrationWorker(QRunnable):
    def __init__(
        self, client: ClickUpClient, issue_id: str, hours: float, note: str | None
    ):
        super().__init__()
        self.signals = RegistrationSignals()
        self.client = client
        self.issue_id = issue_id
        self.hours = hours
        self.note = note

    @Slot()
    def run(self) -> None:
        try:
            verified = self.client.submit_time_registration(
                self.issue_id, self.hours, self.note
            )
        except RegistrationRejected as exc:
            self.signals.failed.emit(str(exc))
        # Always release the pending dialog, even for unexpected worker errors.
        except Exception as exc:  # noqa: BLE001
            LOG.warning("Unconfirmed time registration: %s", type(exc).__name__)
            self.signals.failed.emit(
                "Could not confirm the registration. Check ClickUp before retrying "
                "to avoid logging the same hours twice."
            )
        else:
            self.signals.saved.emit(verified)


class LogWorkDialog(QDialog):
    """
    This is the main log-work dialog of this application.
    """

    def __init__(
        self,
        config_store: ConfigStore,
        client: ClickUpClient | None,
        raw_issues: list[dict],
        parent: QWidget | None = None,
    ) -> None:
        QDialog.__init__(self, parent)
        self.config_store = config_store
        self.setWindowTitle(self.tr("Log Work"))
        self.installEventFilter(self)
        self.internal_close_flag = False
        self.submit_thread_pool = QThreadPool(self)
        self.pending_registration: dict | None = None

        self.cu_client = client
        if client is not None:
            self.destroyed.connect(client.close)

        self.issue_selector = QComboBox(self)
        self.issue_selector.setEditable(True)
        relevant_issues = []
        for issue in raw_issues:
            list_prefix = f"[{issue['list_name']}] " if issue.get("list_name") else ""
            issue_display_string = (
                f"{list_prefix}{issue['name']}  ({issue['custom_id']})"
            )
            relevant_issues.append(issue_display_string)
            self.issue_selector.addItem(issue_display_string, issue["id"])

        completer = QCompleter(relevant_issues)
        completer.setCaseSensitivity(Qt.CaseSensitivity.CaseInsensitive)
        completer.setFilterMode(Qt.MatchFlag.MatchContains)
        self.issue_selector.setCompleter(completer)

        popup = completer.popup()
        popup.setWindowFlags(Qt.WindowType.ToolTip)

        self.description_edit = QLineEdit(self)
        self.description_edit.setPlaceholderText(self.tr("Description (optional)"))
        self.description_edit.setAccessibleName(self.tr("Description"))

        self.duration_selector = QComboBox()
        self.duration_selector.setEditable(True)
        duration_values = [
            self.tr("4 h"),
            self.tr("1 h"),
            self.tr("8 h"),
        ]
        for label in duration_values:
            self.duration_selector.addItem(label)
        register_button = QPushButton(
            QIcon(resolve_icon("log-work.png")), self.tr("&Register"), self
        )
        register_button.clicked.connect(self._register_action)
        register_button.setToolTip(self.tr("Register (Ctrl+Enter)"))
        submit_shortcut = QShortcut(self)
        submit_shortcut.setKeys(
            [QKeySequence("Ctrl+Return"), QKeySequence("Ctrl+Enter")]
        )
        submit_shortcut.setAutoRepeat(False)
        submit_shortcut.activated.connect(register_button.click)
        cancel_button = QPushButton(
            QIcon(resolve_icon("cancel.png")), self.tr("&Cancel")
        )
        cancel_button.clicked.connect(self._cancel_action)

        snooze_button = QToolButton(self)
        snooze_button.setIcon(QIcon(resolve_icon("snooze.png")))
        snooze_button.setPopupMode(QToolButton.ToolButtonPopupMode.InstantPopup)
        snooze_menu = QMenu(self)
        snooze_menu.addAction(self.tr("15 minutes"), lambda: self._snooze(15))
        snooze_menu.addAction(self.tr("30 minutes"), lambda: self._snooze(30))
        snooze_menu.addAction(self.tr("1 hour"), lambda: self._snooze(60))
        snooze_menu.addAction(self.tr("4 hours"), lambda: self._snooze(4 * 60))
        snooze_menu.addAction(self.tr("Next day"), lambda: self._snooze(-1))
        snooze_menu.addAction(self.tr("Next Monday"), lambda: self._snooze(-2))
        snooze_button.setMenu(snooze_menu)

        task_layout = QVBoxLayout()
        task_layout.addWidget(self.issue_selector)
        task_layout.addWidget(self.description_edit)

        center = Qt.AlignmentFlag.AlignVCenter
        input_layout = QHBoxLayout()
        input_layout.addWidget(snooze_button, 0, center)
        input_layout.addLayout(task_layout, 1)
        input_layout.addWidget(self.duration_selector, 0, center)
        input_layout.addWidget(register_button, 0, center)
        input_layout.addWidget(cancel_button, 0, center)
        QWidget.setTabOrder(self.issue_selector, self.description_edit)
        QWidget.setTabOrder(self.description_edit, self.duration_selector)

        self.toggle_history_button = QToolButton()
        self.toggle_history_button.setText("Registration history")
        self.toggle_history_button.setToolButtonStyle(
            Qt.ToolButtonStyle.ToolButtonTextBesideIcon
        )
        self.toggle_history_button.setArrowType(Qt.ArrowType.RightArrow)
        self.toggle_history_button.setCheckable(True)
        self.toggle_history_button.setChecked(False)
        self.toggle_history_button.setStyleSheet("QToolButton { border: none; }")
        self.toggle_history_button.toggled.connect(self.toggle_log_content)

        self.log_widget = QWidget()
        self.log_layout = QVBoxLayout(self.log_widget)
        for item in reversed(self.config_store.get("registration_history", [])):
            item_datetime = cast(
                pendulum.DateTime, pendulum.parse(item["datetime"])
            ).format("YYYY-MM-DD HH:mm:ss")
            self.log_layout.addWidget(
                QLabel(
                    f"{item_datetime}: {item['issue_title']}: {item['time_spent']} hours"
                )
            )
        self.log_layout.addStretch(1)
        self.log_widget.setVisible(False)

        last_issue_id = self.config_store.get("last_registration_issue_id", "")
        if last_issue_id:
            last_index = self.issue_selector.findData(last_issue_id)
            if last_index >= 0:
                self.issue_selector.setCurrentIndex(last_index)

        base_layout = QVBoxLayout()
        base_layout.addLayout(input_layout)
        base_layout.addWidget(self.toggle_history_button)
        base_layout.addWidget(self.log_widget)
        base_layout.setSizeConstraints(
            QLayout.SizeConstraint.SetDefaultConstraint,
            QLayout.SizeConstraint.SetFixedSize,
        )
        self.setLayout(base_layout)
        self.setWindowFlag(Qt.WindowType.WindowStaysOnTopHint)
        self.description_edit.setFocus()
        self.show()

        # Center the dialog on the screen
        screen = QApplication.primaryScreen()
        dialog_geometry = self.frameGeometry()
        center_point = screen.geometry().center()
        dialog_geometry.moveCenter(center_point)
        self.move(dialog_geometry.topLeft())

    @Slot(bool)
    def toggle_log_content(self, checked):
        if checked:
            self.toggle_history_button.setArrowType(Qt.ArrowType.DownArrow)
            self.toggle_history_button.setText("")
        else:
            self.toggle_history_button.setArrowType(Qt.ArrowType.RightArrow)
            self.toggle_history_button.setText("Registration history")
        self.log_widget.setVisible(checked)

    def internal_close(self):
        self.internal_close_flag = True
        self.close()
        self.internal_close_flag = False

    def closeEvent(self, event: QCloseEvent) -> None:
        LOG.debug("EventHandler: closeEvent")
        event.ignore()
        if self.pending_registration is not None:
            return
        if self.internal_close_flag:
            LOG.debug("EventHandler: closeEvent: Internal close. Not doing anything.")
            self.hide()
            return
        next_run = self.config_store.get("next_run")
        if (
            len(next_run) == 0
            or cast(pendulum.DateTime, pendulum.parse(next_run)) < pendulum.now()
        ):
            LOG.debug("Snoozing due to closeEvent")
            self._snooze(15)
        else:
            LOG.debug("Just closing.")
            self.hide()

    def eventFilter(self, widget, event: QEvent) -> bool:
        if (
            event.type() == QEvent.Type.KeyPress
            and isinstance(event, QKeyEvent)
            and event.key()
            in (
                Qt.Key.Key_Enter,
                Qt.Key.Key_Return,
                Qt.Key.Key_Escape,
            )
        ):
            LOG.debug("Ignoring keystroke")
            return True
        else:
            return super().eventFilter(widget, event)

    def _snooze(self, duration: int) -> None:
        if duration > 0:
            LOG.debug("Snooze: Normal duration: %d", duration)
            next_run = pendulum.now().add(minutes=duration)
        else:
            LOG.debug("Snooze: Special duration: %d", duration)
            if duration == -1:
                next_run = pendulum.tomorrow().add(hours=6)
            elif duration == -2:
                next_run = pendulum.now().next(pendulum.MONDAY).add(hours=6)
            else:
                raise ValueError(f"Unknown snooze duration: {duration}")

        self.config_store.set("next_run", next_run.for_json())
        self.hide()

    def _schedule_next_run(self) -> None:
        next_run = self.config_store.get("next_run")
        if (
            len(next_run) == 0
            or cast(pendulum.DateTime, pendulum.parse(next_run)) < pendulum.now()
        ):
            LOG.debug("Schedule run in the future")
            if (
                self.config_store.get("schedule_type", DEFAULT_SCHEDULE_TYPE)
                == "schedule"
            ):
                scheduled_run = None
                for time_value in self.config_store.get(
                    "schedule_list", DEFAULT_SCHEDULE_LIST
                ):
                    hours, minutes = time_value.split(":")
                    pendulum_time = pendulum.today().add(
                        hours=int(hours), minutes=int(minutes)
                    )
                    if pendulum_time > pendulum.now():
                        scheduled_run = pendulum_time
                        break
                if scheduled_run is None:
                    hours, minutes = self.config_store.get(
                        "schedule_list", DEFAULT_SCHEDULE_LIST
                    )[0].split(":")
                    scheduled_run = pendulum.tomorrow().add(
                        hours=int(hours), minutes=int(minutes)
                    )
            else:
                interval_hours = self.config_store.get(
                    "interval_hours", DEFAULT_INTERVAL_HOURS
                )
                interval_minutes = self.config_store.get(
                    "interval_minutes", DEFAULT_INTERVAL_MINUTES
                )
                scheduled_run = pendulum.now().add(
                    hours=interval_hours, minutes=interval_minutes
                )
            LOG.debug("Next run scheduled at: %s", scheduled_run)
            self.config_store.set("next_run", scheduled_run.for_json())
        else:
            LOG.debug("We were probably executed manually. Won't schedule.")

    def _register_action(self) -> None:
        if self.pending_registration is not None:
            return
        issue_id: str = self.issue_selector.currentData()
        issue_title: str = self.issue_selector.currentText()
        if (
            self.cu_client is None
            or not issue_id
            or issue_title
            != self.issue_selector.itemText(self.issue_selector.currentIndex())
        ):
            QMessageBox.warning(
                self,
                self.tr("No task selected"),
                self.tr("Choose a ClickUp task from the list."),
            )
            return
        try:
            decimal_hours = _parse_duration(self.duration_selector.currentText())
            if decimal_hours <= 0:
                raise ValueError("Duration must be positive.")
        except ValueError as e:
            QMessageBox.warning(
                self,
                self.tr("Invalid duration"),
                self.tr(
                    f"Could not parse duration: {e}\n\n"
                    "Use units: h (hours), m (minutes), d (day = 8 h).\n"
                    'Examples: "1 h", "30 m", "1 h 30 m", "0.5 h"'
                ),
            )
            return

        worker = RegistrationWorker(
            self.cu_client,
            issue_id,
            decimal_hours,
            self.description_edit.text().strip() or None,
        )
        worker.signals.saved.connect(self._registration_saved)
        worker.signals.failed.connect(self._registration_failed)
        self.pending_registration = {
            "datetime": str(pendulum.now()),
            "issue_id": issue_id,
            "issue_title": issue_title,
            "time_spent": decimal_hours,
        }
        self.setEnabled(False)
        self.submit_thread_pool.start(worker)

    @Slot(str)
    def _registration_failed(self, message: str) -> None:
        self.pending_registration = None
        self.setEnabled(True)
        QMessageBox.warning(
            self, self.tr("Registration failed or unconfirmed"), message
        )

    @Slot(bool)
    def _registration_saved(self, note_verified: bool) -> None:
        record = self.pending_registration
        if record is None:
            return
        self.setEnabled(True)
        warnings = []
        if not note_verified:
            warnings.append(
                self.tr(
                    "ClickUp did not confirm the description. Check the existing entry and "
                    "edit it if needed. Do not register the hours again."
                )
            )
        try:
            history = self.config_store.get("registration_history", [])
            self.config_store.set("registration_history", [*history[-4:], record])
            self.config_store.set("last_registration_issue_id", record["issue_id"])
            self._schedule_next_run()
        except OSError:
            warnings.append(
                self.tr("Could not save local history or reminder settings.")
            )
        if warnings:
            QMessageBox.warning(
                self, self.tr("Hours registered in ClickUp"), "\n".join(warnings)
            )
        self.pending_registration = None
        self.hide()

    def _cancel_action(self) -> None:
        self._schedule_next_run()
        self.close()


class SystemTrayIcon(QSystemTrayIcon):
    """
    Create a system-tray icon for Zup and add our very basic menu to it.
    """

    def __init__(self, icon: QIcon, parent: QWidget | None = None) -> None:
        QSystemTrayIcon.__init__(self, icon, parent)
        self._idle_icon = icon
        self._fetching_icon = QIcon(resolve_icon("fetching.png"))
        self._parent_widget = parent
        self.config_store = ConfigStore()
        self._logwork_dialog: LogWorkDialog | None = None
        self._fetch_pool = QThreadPool(self)
        self._pending_fetch: tuple[str, list[str]] | None = None
        self._settings_dialog: Configuration | None = None
        self.setToolTip(self.tr("Log work to ClickUp"))
        self.main_menu = QMenu(parent)
        log_work_item = self.main_menu.addAction(self.tr("Log work now"))
        log_work_item.triggered.connect(self._log_work)
        log_work_item.setIcon(QIcon(resolve_icon("log-work.png")))

        settings_item = self.main_menu.addAction(self.tr("Settings"))
        settings_item.setIcon(QIcon(resolve_icon("settings.png")))
        settings_item.triggered.connect(self._settings_action)

        exit_ = self.main_menu.addAction(self.tr("Exit"))
        exit_.triggered.connect(self._exit_action)
        exit_.setIcon(QIcon(resolve_icon("exit.png")))

        self.main_menu.addSeparator()
        self.setContextMenu(self.main_menu)
        self.activated.connect(self._activated_action)

        # Set up a wake-timer that checks every minute if it is time to show a
        # LogWorkDialog.
        self.wake_timer = QTimer(self._parent_widget)
        self.wake_timer.setTimerType(Qt.TimerType.VeryCoarseTimer)
        self.wake_timer.timeout.connect(self._timer_tick)
        self.wake_timer.start(60 * 1000)
        self._timer_tick()

    def _activated_action(self, reason: QSystemTrayIcon.ActivationReason) -> None:
        LOG.debug(reason)

    def _settings_action(self) -> None:
        LOG.debug("Open settings window")
        if self._settings_dialog is not None:
            self._settings_dialog.close()
            self._settings_dialog.destroy()
        self._settings_dialog = Configuration(self.config_store, self._parent_widget)
        self._settings_dialog.show()

    def _exit_action(self) -> None:
        if (
            self._logwork_dialog is None
            or self._logwork_dialog.pending_registration is None
        ):
            QApplication.quit()

    def _task_settings(self) -> tuple[str, list[str]]:
        token = self.config_store.get("clickup_token", "")
        list_ids = [row["id"] for row in self.config_store.get_clickup_lists()]
        return token, list_ids

    def _log_work(self) -> None:
        if self._pending_fetch is not None:
            return
        if self._logwork_dialog is not None:
            if self._logwork_dialog.pending_registration is not None:
                self._logwork_dialog.raise_()
                self._logwork_dialog.activateWindow()
                return
            self._logwork_dialog.internal_close()
            self._logwork_dialog.deleteLater()
            self._logwork_dialog = None

        settings = self._task_settings()
        if not settings[0]:
            self.setIcon(self._idle_icon)
            if self._settings_dialog is None or not self._settings_dialog.isVisible():
                self._settings_action()
            return
        self._pending_fetch = settings
        self.setIcon(self._fetching_icon)
        worker = TaskFetchWorker(*settings)
        worker.signals.finished.connect(self._tasks_ready)
        self._fetch_pool.start(worker)

    @Slot(object, list)
    def _tasks_ready(self, client: ClickUpClient | None, issues: list[dict]) -> None:
        settings = self._pending_fetch
        self._pending_fetch = None
        # Settings may have been saved while ClickUp was responding.
        if settings != self._task_settings():
            if client is not None:
                client.close()
            self._log_work()
            return
        self.setIcon(self._idle_icon)
        self._logwork_dialog = LogWorkDialog(
            self.config_store, client, issues, self._parent_widget
        )

    def _timer_tick(self) -> None:
        if self._logwork_dialog is not None and self._logwork_dialog.isVisible():
            LOG.debug("Window is already open.")
            return

        if not self.config_store.get("clickup_token", ""):
            LOG.debug("No ClickUp token configured. Opening settings.")
            if self._settings_dialog is None or not self._settings_dialog.isVisible():
                self._settings_action()
            return

        next_run = self.config_store.get("next_run")
        if len(next_run) == 0:
            LOG.debug("We have never executed. We should do that right now..")
            self._log_work()
        else:
            next_run_dt = cast(pendulum.DateTime, pendulum.parse(next_run))
            LOG.debug("Next run at/after: %s", next_run_dt)
            if next_run_dt <= pendulum.now():
                LOG.debug("It's time to pop up the registration window")
                self._log_work()


def _maybe_migrate_tp_config(config_store: ConfigStore) -> None:
    """
    If legacy TargetProcess keys are present in config, prompt the user to
    remove them. This runs once at startup before the main window is shown.
    """
    legacy_keys = config_store.get_legacy_tp_keys()
    if not legacy_keys:
        return

    msg = QMessageBox()
    msg.setWindowTitle("Legacy configuration found")
    msg.setText(
        "Your configuration contains legacy TargetProcess settings:\n\n"
        + "\n".join(f"  {k}" for k in sorted(legacy_keys))
        + "\n\nWould you like to remove them? "
        "(Keeping stale access tokens in your config is not recommended.)"
    )
    msg.setStandardButtons(
        QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No
    )
    msg.setDefaultButton(QMessageBox.StandardButton.Yes)
    if msg.exec() == QMessageBox.StandardButton.Yes:
        config_store.remove_keys(legacy_keys)
        LOG.debug("Removed legacy TP keys: %s", legacy_keys)
    else:
        LOG.debug("User chose to keep legacy TP keys.")


def main() -> None:
    config_store = ConfigStore()
    config_store.set("next_run", "")
    logging.basicConfig(
        level=logging.DEBUG,
        format="%(levelname)-8s %(funcName)s:%(filename)s:%(lineno)d %(message)s",
    )
    app = QApplication(sys.argv)
    signal.signal(signal.SIGINT, lambda *_: (LOG.info("Exiting"), app.quit()))
    sigint_timer = QTimer()
    sigint_timer.start(500)
    sigint_timer.timeout.connect(lambda: None)
    _maybe_migrate_tp_config(config_store)
    root_widget = QWidget()
    tray_icon = SystemTrayIcon(QIcon(resolve_icon("zup.png")), root_widget)
    tray_icon.show()
    sys.exit(app.exec())


if __name__ == "__main__":
    main()
