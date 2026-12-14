"""
Handles reading and writing configuration to a file.
"""

import json
import logging
import os
import re
from typing import Any, TypedDict

from appdirs import user_config_dir
from PySide6.QtCore import QMutex, QMutexLocker

from zup.constants import APPLICATION_AUTHOR, APPLICATION_NAME

LOG = logging.getLogger(__name__)


class ClickUpListRecord(TypedDict):
    id: str
    name: str
    verk: str | None
    verkhluti: str | None


def _optional_text(value: Any) -> str | None:
    if value is None:
        return None
    return str(value).strip() or None


class ConfigStore:
    """
    A class for managing the application's configuration data.
    """

    _instance: "ConfigStore | None" = None
    _lock = QMutex()
    _config: dict[str, Any]

    def __new__(cls):
        if cls._instance is None:
            with QMutexLocker(cls._lock):
                if cls._instance is None:
                    cls._instance = super(ConfigStore, cls).__new__(cls)
                    cls._instance._config = cls._instance._read_config()
        return cls._instance

    def _get_config_path(self) -> str:
        """Returns the path to the configuration file."""
        config_dir = user_config_dir(APPLICATION_NAME, APPLICATION_AUTHOR)
        return os.path.join(config_dir, "config.json")

    def _read_config(self) -> dict:
        """
        Reads the configuration JSON-file.
        """
        try:
            with open(self._get_config_path(), "r") as f:
                return json.load(f)
        except (FileNotFoundError, json.JSONDecodeError):
            return {}

    def get(self, parameter: str, default_value: Any = "") -> Any:
        """
        Reads the specified configuration parameter.
        """
        return self._config.get(parameter, default_value)

    def get_clickup_lists(self) -> list[ClickUpListRecord]:
        """Read selected lists without writing a migration until Settings is saved."""
        if "clickup_list_records" in self._config:
            rows = self.get("clickup_list_records")
        else:
            names = {}
            for entry in self.get("clickup_lists_display", []):
                match = re.fullmatch(r"(.*)\s+\(([^)]+)\)", str(entry).strip())
                if match:
                    names[match[2].strip()] = match[1].strip()
            # Preserve the original task-fetch order. For display-only configs,
            # the IDs parsed from their labels are the selection.
            ids = self.get("clickup_lists", names)
            rows = [{"id": i, "name": names.get(str(i).strip())} for i in ids]

        records: list[ClickUpListRecord] = []
        seen: set[str] = set()
        for row in rows:
            if not isinstance(row, dict):
                continue
            list_id = _optional_text(row.get("id"))
            if not list_id or list_id in seen:
                continue
            seen.add(list_id)
            records.append(
                {
                    "id": list_id,
                    "name": _optional_text(row.get("name")) or list_id,
                    "verk": _optional_text(row.get("verk")),
                    "verkhluti": _optional_text(row.get("verkhluti")),
                }
            )
        return records

    def set(self, parameter: str, value: Any) -> None:
        """
        Sets the value of the specified configuration parameter and writes it to disk.
        """
        self._config[parameter] = value
        self._write_config()

    def get_legacy_tp_keys(self) -> list[str]:
        """
        Returns any config keys that start with 'tp_'.

        Used by the migration prompt in main() to detect stale TargetProcess config.
        """
        return [k for k in self._config if k.startswith("tp_")]

    def remove_keys(self, keys: list[str]) -> None:
        """
        Removes the given keys from config and writes to disk.
        """
        for key in keys:
            self._config.pop(key, None)
        self._write_config()

    def _write_config(self) -> None:
        """
        Writes the configuration to disk.
        """
        config_path = self._get_config_path()
        os.makedirs(os.path.dirname(config_path), exist_ok=True)
        with open(config_path, "w") as f:
            json.dump(self._config, f, indent=4)
