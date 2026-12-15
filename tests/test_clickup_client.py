import unittest
from unittest.mock import Mock, call

import requests

from zup.clickup_client import ClickUpClient

TEAMS = {"teams": [{"id": "w", "name": "Work"}, {"id": "x", "name": "Other"}]}


def response(body, status=200):
    result = Mock(status_code=status)
    result.json.return_value = body
    return result


def task(uid, status="open", **fields):
    return {"id": uid, "name": uid, "status": {"status": status}, **fields}


class ClickUpClientTest(unittest.TestCase):
    def setUp(self):
        self.client = ClickUpClient("test")
        self.addCleanup(self.client.close)
        self.get = self.client._session.get = Mock()

    def serve(self, *bodies):
        self.get.side_effect = [response(body) for body in bodies]

    def request(self, route, **params):
        return call(
            f"https://api.clickup.com/api/v2/{route}",
            params=params,
            timeout=(10, 60),
            allow_redirects=False,
        )

    def test_clients_have_independent_headers(self):
        other = ClickUpClient("other")
        self.addCleanup(other.close)
        self.assertEqual(self.client._session.headers["Authorization"], "test")
        self.assertEqual(other._session.headers["Authorization"], "other")
        self.get.assert_not_called()

    def test_timesheet_uses_first_workspace_and_caches_it(self):
        user = {"id": 9, "username": "Tester"}
        self.serve({"user": user}, TEAMS, {"data": [{"id": 1}]}, {"data": []})
        self.assertEqual(self.client.get_current_user(), user)
        self.assertEqual(self.client.get_time_entries(0, 10, "9"), [{"id": 1}])
        self.assertEqual(self.client.get_time_entries(10, 20, "9"), [])
        self.assertEqual(
            self.get.call_args_list,
            [
                self.request("user"),
                self.request("team"),
                self.request(
                    "team/w/time_entries", start_date="0", end_date="10", assignee="9"
                ),
                self.request(
                    "team/w/time_entries", start_date="10", end_date="20", assignee="9"
                ),
            ],
        )

    def test_tree_preserves_folderless_and_nested_lists(self):
        direct = {"id": "a", "name": "Direct"}
        nested = {"id": "b", "name": "Nested"}
        space = {"id": "s", "name": "Space"}
        folder = {"id": "f", "name": "Folder"}
        self.serve(
            TEAMS,
            {"spaces": [space]},
            {"lists": [direct]},
            {"folders": [folder]},
            {"lists": [nested]},
        )
        self.assertEqual(
            self.client.get_workspace_tree(),
            [{**space, "lists": [direct], "folders": [{**folder, "lists": [nested]}]}],
        )
        self.assertEqual(
            self.get.call_args_list,
            [
                self.request(route)
                for route in (
                    "team",
                    "team/w/space",
                    "space/s/list",
                    "space/s/folder",
                    "folder/f/list",
                )
            ],
        )

    def test_no_workspace(self):
        self.serve({"teams": []})
        self.assertEqual(self.client.get_workspace_tree(), [])
        with self.assertRaisesRegex(RuntimeError, "No workspace"):
            self.client.get_time_entries(1, 2, "9")
        self.get.assert_called_once()

    def test_pages_tasks_and_release_children_in_order_without_duplicates(self):
        self.serve(
            TEAMS,
            {"custom_items": [{"id": 42, "name": "Release"}]},
            {"name": "First"},
            {"tasks": [task(str(i)) for i in range(100)]},
            {"tasks": [task("r", custom_item_id=42), task("skip", "Done")]},
            {
                "tasks": [task("0"), task("child", custom_id="DEV-1")],
                "last_page": False,
            },
            {"tasks": [task("closed", "Closed"), task("second")], "last_page": True},
            {"name": "Next"},
            {"tasks": [task("child"), task("last")]},
        )
        issues = self.client.get_relevant_issues(["a", "b"])
        self.assertEqual(
            [item["id"] for item in issues],
            [str(i) for i in range(100)] + ["child", "second", "last"],
        )
        self.assertEqual(issues[100]["custom_id"], "DEV-1")
        self.assertEqual(issues[100]["list_name"], "First")
        self.assertEqual(issues[-1]["list_name"], "Next")
        self.assertEqual(
            self.get.call_args_list[3:7],
            [
                self.request(
                    "list/a/task", subtasks="false", include_closed="false", page=p
                )
                for p in (0, 1)
            ]
            + [self.request("team/w/task", parent="r", page=p) for p in (0, 1)],
        )

    def test_unavailable_list_does_not_hide_other_lists(self):
        self.get.side_effect = [
            response(TEAMS),
            response({"custom_items": []}),
            response({}, 404),
            response({"name": "Next"}),
            response({"tasks": [task("ok")]}),
        ]
        with self.assertLogs("zup.clickup_client", level="ERROR"):
            issues = self.client.get_relevant_issues(["missing", "b"])
        self.assertEqual([item["id"] for item in issues], ["ok"])

    def test_failed_reads_are_not_retried(self):
        invalid = response(None)
        invalid.json.side_effect = ValueError()
        for failure, message in (
            (requests.Timeout(), "reach ClickUp"),
            (response({}, 429), "rate limit"),
            (response({}, 302), "HTTP 302"),
            (response({}, 401), "HTTP 401"),
            (invalid, "Invalid JSON"),
            (response([]), "JSON object"),
        ):
            with self.subTest(message=message):
                self.get.reset_mock()
                self.get.side_effect = [failure]
                with self.assertRaisesRegex(RuntimeError, message):
                    self.client.get_current_user()
                self.get.assert_called_once()
