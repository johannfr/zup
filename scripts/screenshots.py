"""Run `python -m scripts.screenshots [output-directory]` from the repo root."""

import argparse
import os
from pathlib import Path
from unittest.mock import Mock, patch

from PySide6.QtCore import QPointF, QRectF, QSize, Qt
from PySide6.QtGui import QColor, QFont, QPainter, QPainterPath, QPen, QPixmap
from PySide6.QtWidgets import QApplication, QDialog, QTreeWidgetItemIterator

from zup.clickup_client import ClickUpClient
from zup.config_store import ConfigStore
from zup.configuration import Configuration, ListPickerDialog, _TreeLoaderThread
from zup.zup import LogWorkDialog

LISTS = [
    {"name": "Development", "id": "9012401", "verk": "102", "verkhluti": "TP1"},
    {"name": "Customer support", "id": "9012402", "verk": "204", "verkhluti": "SUP"},
    {"name": "Documentation", "id": "9012403", "verk": None, "verkhluti": None},
]
TREE = [
    {
        "name": "Engineering",
        "folders": [
            {
                "name": "Web platform",
                "lists": [LISTS[0], {"name": "Backlog", "id": "9012404"}],
            },
            {
                "name": "Developer experience",
                "lists": [LISTS[2], {"name": "Tooling", "id": "9012405"}],
            },
        ],
        "lists": [{"name": "Release planning", "id": "9012406"}],
    },
    {
        "name": "Operations",
        "folders": [
            {
                "name": "Service desk",
                "lists": [LISTS[1], {"name": "Onboarding", "id": "9012407"}],
            }
        ],
        "lists": [{"name": "Team meetings", "id": "9012408"}],
    },
]
ISSUE = {
    "list_name": LISTS[0]["name"],
    "name": "Improve task search",
    "custom_id": "DEV-10040",
    "id": "demo",
}
HISTORY = [
    ("10 12:00", "[Development] Improve task search  (DEV-10040)", 4),
    ("10 16:00", "[Documentation] Update setup guide  (DOC-87)", 4),
    ("11 10:00", "[Customer support] Review feedback  (SUP-215)", 2),
    ("11 12:00", "[Development] Fix keyboard navigation  (DEV-10038)", 2),
    ("11 14:00", "[Development] Improve task search  (DEV-10040)", 2),
]


def sample_config() -> Mock:
    config = Mock(spec=ConfigStore)
    config.get_clickup_lists.return_value = LISTS
    config.get.side_effect = {
        "clickup_token": "example-only",
        "schedule_list": ["10:00", "12:00", "14:00", "16:00"],
        "registration_history": [
            {
                "datetime": f"2026-12-{stamp}:00+00:00",
                "issue_title": title,
                "time_spent": hours,
            }
            for stamp, title, hours in HISTORY
        ],
    }.get
    return config


def framed_dialog(dialog: QDialog) -> QPixmap:
    """Add a GNOME-style title bar to the offscreen capture, not the live UI."""
    content = dialog.grab()
    margin, header, radius = 16, 46, 12
    size = dialog.size() + QSize(0, header)
    scale = content.devicePixelRatio()
    image = QPixmap((size + QSize(2 * margin, 2 * margin)) * scale)
    image.setDevicePixelRatio(scale)
    image.fill(Qt.GlobalColor.transparent)
    frame = QRectF(margin, margin - 4, size.width(), size.height())
    bar = QRectF(frame.left(), frame.top(), frame.width(), header)
    outline = QPainterPath()
    outline.addRoundedRect(frame, radius, radius)

    with QPainter(image) as painter:
        painter.setRenderHint(QPainter.RenderHint.Antialiasing)
        # Layer translucent rounded rectangles for a soft, offset shadow.
        painter.setPen(Qt.PenStyle.NoPen)
        for spread in range(15, 0, -1):
            painter.setBrush(QColor(0, 0, 0, 1 + (15 - spread) // 2))
            shadow = frame.translated(0, 4).adjusted(-spread, -spread, spread, spread)
            painter.drawRoundedRect(shadow, radius + spread, radius + spread)

        painter.setClipPath(outline)
        painter.drawPixmap(frame.topLeft() + QPointF(0, header), content)
        painter.fillRect(bar, QColor("#fafafa"))
        painter.fillRect(
            QRectF(bar.left(), bar.bottom() - 1, bar.width(), 1), QColor("#d6d6d6")
        )
        painter.setFont(QFont("Noto Sans", 11, QFont.Weight.Bold))
        painter.setPen(QColor("#242424"))
        painter.drawText(bar, Qt.AlignmentFlag.AlignCenter, dialog.windowTitle())

        close = QPointF(bar.right() - 23, bar.center().y())
        painter.setPen(Qt.PenStyle.NoPen)
        painter.setBrush(QColor("#e6e6e6"))
        painter.drawEllipse(close, 12, 12)
        pen = QPen(QColor("#303030"), 1.8)
        pen.setCapStyle(Qt.PenCapStyle.RoundCap)
        painter.setPen(pen)
        for dy in (-4, 4):
            painter.drawLine(close + QPointF(-4, dy), close + QPointF(4, -dy))
        painter.setClipping(False)
        painter.setPen(QPen(QColor(0, 0, 0, 42), 1))
        painter.setBrush(Qt.BrushStyle.NoBrush)
        painter.drawPath(outline)
    return image


def capture(dialog: QDialog, path: Path) -> None:
    dialog.show()
    QApplication.processEvents()
    if focus := dialog.focusWidget():
        focus.clearFocus()
    QApplication.processEvents()
    image = framed_dialog(dialog)
    if not image.save(str(path)):
        raise OSError(f"Cannot save {path}")
    print(f"{path} ({image.width()} x {image.height()})")


def main() -> None:
    parser = argparse.ArgumentParser(
        description="Render the README dialogs with fictional data."
    )
    parser.add_argument(
        "output", type=Path, nargs="?", default=Path("build/screenshots")
    )
    output = parser.parse_args().output
    output.mkdir(parents=True, exist_ok=True)
    os.environ.update(QT_QPA_PLATFORM="offscreen", QT_SCALE_FACTOR="2")
    app = QApplication([])
    app.setStyle("Fusion")
    app.setFont(QFont("Noto Sans", 10))
    config = sample_config()

    with patch.object(ClickUpClient, "get_relevant_issues", return_value=[ISSUE]):
        work = LogWorkDialog(config)
    work.resize(770, work.height())
    work.duration_selector.setCurrentText("2 h")
    work.description_edit.setText("Added filters and tested keyboard shortcuts")
    capture(work, output / "log-work.png")
    work.toggle_history_button.click()
    capture(work, output / "log-work-history.png")
    work.hide()

    settings = Configuration(config)
    settings.resize(580, 520)
    capture(settings, output / "configuration.png")
    settings.hide()

    with patch.object(_TreeLoaderThread, "start"):
        picker = ListPickerDialog(user_token="")
    picker._on_tree_loaded(TREE)
    picker._tree.expandAll()
    items = QTreeWidgetItemIterator(picker._tree)
    while item := items.value():
        if item.data(0, Qt.ItemDataRole.UserRole) in LISTS:
            item.setCheckState(0, Qt.CheckState.Checked)
        items += 1
    capture(picker, output / "configuration-lists.png")


if __name__ == "__main__":
    main()
