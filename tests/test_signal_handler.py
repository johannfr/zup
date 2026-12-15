import subprocess
import sys
import unittest


class SignalHandlerTest(unittest.TestCase):
    def test_signals_quit_idle_qt_and_restore_handlers(self):
        # Isolate real process signals from the test runner.
        for name in ("SIGINT", "SIGTERM"):
            with self.subTest(signal=name):
                subprocess.run(
                    [
                        sys.executable,
                        "-c",
                        """
import os, signal, sys
from PySide6.QtCore import QCoreApplication, QTimer
from zup.signal_handler import quit_on_signals

app = QCoreApplication([])
number = getattr(signal, sys.argv[1])
previous = signal.getsignal(number)
with quit_on_signals(app):
    QTimer.singleShot(0, lambda: os.kill(os.getpid(), number))
    result = app.exec()
assert result == 0
assert signal.getsignal(number) == previous
assert signal.set_wakeup_fd(-1) == -1
""",
                        name,
                    ],
                    check=True,
                    timeout=5,
                )
