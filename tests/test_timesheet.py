import unittest
from unittest.mock import Mock, patch

from click.testing import CliRunner

from zup.timesheet import fetch_timesheet, main


class TimesheetTest(unittest.TestCase):
    def test_exports_custom_id_without_changing_hour_totals(self):
        client = Mock()
        client._get_team_id.return_value = "workspace"
        sdk = client._get_client.return_value
        sdk.TOKEN_USER = {"username": "tester", "id": 1}
        tasks = [
            {"id": "abc", "name": "Feature"},
            {"id": "abc", "name": "Feature", "custom_id": "DEV-10040"},
            {"id": "xyz", "name": "Other", "custom_id": None},
        ]
        sdk.make_request.return_value = {
            "data": [
                {"task": task, "start": "1736942400000", "duration": "1800000"}
                for task in tasks
            ]
        }

        sheet = fetch_timesheet(client, 2025, 1)

        day, = sheet["days"]
        unmapped = {"list_id": None, "verk": None, "verkhluti": None}
        self.assertEqual(day["tasks"], [
            {"id": "DEV-10040", "name": "Feature", "hours": 1.0, "descriptions": [], **unmapped},
            {"id": "xyz", "name": "Other", "hours": 0.5, "descriptions": [], **unmapped},
        ])
        self.assertEqual(day["total_hours"], 1.5)
        self.assertEqual(sheet["total_hours"], 1.5)

    def test_groups_by_normalized_list_and_retains_unmapped_hours(self):
        client = Mock()
        sdk = client._get_client.return_value
        sdk.TOKEN_USER = {"username": "tester", "id": 1}
        sdk.make_request.return_value = {"data": [
            {
                "task": {"id": "abc", "name": "Feature", "custom_id": "DEV-1"},
                "task_location": {"list_id": list_id},
                "start": 1736942400000,
                "duration": 1800000,
                "description": f"Note {i}",
            }
            for i, list_id in enumerate([123, "456", "123", 789, None])
        ]}
        lists = [
            {"id": "123", "name": "First", "verk": "01", "verkhluti": "02"},
            {"id": "456", "name": "Second", "verk": "", "verkhluti": "03"},
        ]

        sheet = fetch_timesheet(client, 2025, 1, lists)

        day, = sheet["days"]
        keys = ("id", "list_id", "verk", "verkhluti", "hours", "descriptions")
        self.assertEqual([tuple(row[k] for k in keys) for row in day["tasks"]], [
            ("DEV-1", "123", "01", "02", 1.0, ["Note 0", "Note 2"]),
            ("DEV-1", "456", None, "03", 0.5, ["Note 1"]),
            ("DEV-1", "789", None, None, 0.5, ["Note 3"]),
            ("DEV-1", None, None, None, 0.5, ["Note 4"]),
        ])
        self.assertEqual(day["total_hours"], 2.5)
        self.assertEqual(sheet["total_hours"], 2.5)

    def test_cli_passes_current_list_mapping_to_fetch(self):
        with (
            patch("zup.timesheet.ConfigStore") as store,
            patch("zup.timesheet.ClickUpClient") as client,
            patch("zup.timesheet.fetch_timesheet", return_value={}) as fetch,
        ):
            config = store.return_value
            config.get.return_value = "test-token"
            for code in ("old", "new"):
                lists = [{"id": "123", "name": "List", "verk": code, "verkhluti": None}]
                config.get_clickup_lists.return_value = lists
                result = CliRunner().invoke(main, ["--year", "2025", "--month", "1"])
                self.assertEqual(result.exit_code, 0, result.output)
                fetch.assert_called_with(client.return_value, 2025, 1, lists)

    def test_collects_nonblank_entry_descriptions_per_task_and_day(self):
        client = Mock()
        client._get_team_id.return_value = "workspace"
        sdk = client._get_client.return_value
        sdk.TOKEN_USER = {"username": "tester", "id": 1}
        first_day = 1736942400000
        next_day = first_day + 86400000

        def entry(task_id, start, note, duration=1800000):
            return {
                "task": {"id": task_id, "description": "Task text, not an entry note"},
                "start": start,
                "duration": duration,
                "description": note,
            }

        sdk.make_request.return_value = {"data": [
            entry("abc", first_day, "  Design  "),
            entry("xyz", first_day, None),
            entry("abc", next_day, "Review"),
            entry("abc", first_day, "Implement"),
            entry("abc", first_day, "Design"),
            entry("xyz", first_day, " \t"),
            entry("xyz", first_day, "Still running", duration=-1),
        ]}

        sheet = fetch_timesheet(client, 2025, 1)

        first, second = sheet["days"]
        self.assertEqual(
            [(row["id"], row["descriptions"]) for row in first["tasks"]],
            [("abc", ["Design", "Implement", "Design"]), ("xyz", [])],
        )
        self.assertEqual(second["tasks"][0]["descriptions"], ["Review"])
        self.assertEqual(sheet["total_hours"], 3.0)
