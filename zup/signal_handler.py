"""Wake Qt on process signals without polling the Python interpreter."""

import signal
import socket
from collections.abc import Iterator
from contextlib import ExitStack, contextmanager

from PySide6.QtCore import QCoreApplication, QSocketNotifier


@contextmanager
def quit_on_signals(app: QCoreApplication) -> Iterator[None]:
    watched = (signal.SIGINT, signal.SIGTERM)
    with ExitStack() as stack:
        reader, writer = socket.socketpair()
        for sock in (reader, writer):
            stack.enter_context(sock)
            sock.setblocking(False)

        def on_readable() -> None:
            # Python writes a byte for every signal with a Python handler.
            if any(number in watched for number in reader.recv(4096)):
                app.quit()

        notifier = QSocketNotifier(reader.fileno(), QSocketNotifier.Type.Read)
        notifier.activated.connect(on_readable)
        stack.callback(notifier.setEnabled, False)
        previous_fd = signal.set_wakeup_fd(writer.fileno())
        stack.callback(signal.set_wakeup_fd, previous_fd)
        for number in watched:
            previous = signal.signal(number, lambda *_: None)
            stack.callback(signal.signal, number, previous)
        yield
