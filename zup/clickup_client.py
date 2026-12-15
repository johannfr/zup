"""
ClickUp client for fetching tasks and registering time.

The ClickUpClient class is the primary interface used by the application.
It mirrors the interface of the old TargetProcessClient:
  - get_relevant_issues(list_ids) -> list of {"id": str, "name": str}
  - submit_time_registration(issue_id, decimal_hours, description=None)

Time is expressed in decimal hours throughout the application (e.g. 0.5 = 30 min).
The client converts to milliseconds when calling the ClickUp API.

The user token is passed at construction time. The caller (zup.py) is responsible
for reading it from ConfigStore. This module has no knowledge of ConfigStore.
"""

import logging
import time

import requests

_API = "https://api.clickup.com/api/v2"

LOG = logging.getLogger(__name__)

TERMINAL_STATUSES = {"done", "closed", "complete", "completed"}

_DECIMAL_HOURS_TO_MS = 3600 * 1000


_NOT_FETCHED = object()  # sentinel distinguishing "not yet fetched" from None


class ClickUpError(RuntimeError):
    """ClickUp could not return usable data for a read request."""


class RegistrationRejected(Exception):
    """The request was not sent or ClickUp rejected it."""


class RegistrationUnconfirmed(Exception):
    """The request might have succeeded. Never retry automatically."""


class ClickUpClient:
    """Application-level ClickUp API v2 client."""

    def __init__(self, user_token: str) -> None:
        self._user_token = user_token
        self._session = requests.Session()
        self._session.headers.update({"Authorization": user_token})
        self._team_id: str | None | object = _NOT_FETCHED
        self._release_type_id: int | None | object = _NOT_FETCHED

    def close(self) -> None:
        self._session.close()

    def _get(self, route: str, **params) -> dict:
        try:
            response = self._session.get(
                f"{_API}/{route}",
                params=params,
                timeout=(10, 60),
                allow_redirects=False,
            )
        except requests.RequestException as exc:
            raise ClickUpError("Could not reach ClickUp.") from exc
        if response.status_code == 429:
            raise ClickUpError("ClickUp rate limit reached. Try again later.")
        if not 200 <= response.status_code < 300:
            raise ClickUpError(f"ClickUp returned HTTP {response.status_code}.")
        try:
            data = response.json()
        except ValueError as exc:
            raise ClickUpError("Invalid JSON from ClickUp.") from exc
        if not isinstance(data, dict):
            raise ClickUpError("Expected a JSON object from ClickUp.")
        return data

    def get_current_user(self) -> dict:
        return self._get("user")["user"]

    def get_time_entries(self, start_ms: int, end_ms: int, user_id: str) -> list[dict]:
        team_id = self._get_team_id()
        if not team_id:
            raise ClickUpError("No workspace found for this token.")
        return self._get(
            f"team/{team_id}/time_entries",
            start_date=str(start_ms),
            end_date=str(end_ms),
            assignee=user_id,
        )["data"]

    def _get_team_id(self) -> str | None:
        """Return the first workspace/team ID, cached after the first call."""
        if self._team_id is not _NOT_FETCHED:
            return self._team_id  # type: ignore[return-value]
        teams = self._get("team")["teams"]
        if teams:
            LOG.debug("Available workspaces:")
            for team in teams:
                LOG.debug("  [%s] %s", team["id"], team["name"])
            self._team_id = teams[0]["id"]
            LOG.debug("Using workspace: %s (%s)", teams[0]["name"], teams[0]["id"])
        else:
            LOG.debug("No workspaces found for this token.")
            self._team_id = None
        return self._team_id  # type: ignore[return-value]

    def _get_release_type_id(self) -> int | None:
        """
        Return the numeric custom_item_id for the "Release" task type, or None.

        The result is fetched once per session and cached on the instance.
        """
        if self._release_type_id is not _NOT_FETCHED:
            return self._release_type_id  # type: ignore[return-value]

        team_id = self._get_team_id()
        if not team_id:
            self._release_type_id = None
            return None
        try:
            custom_items = self._get(f"team/{team_id}/custom_item")["custom_items"]
            if custom_items:
                LOG.debug("Custom task types in workspace:")
                for item in custom_items:
                    LOG.debug("  [%s] %s", item.get("id"), item.get("name"))
            else:
                LOG.debug("No custom task types found in workspace.")
            for item in custom_items:
                if item.get("name", "").strip().lower() == "release":
                    self._release_type_id = int(item["id"])
                    LOG.debug(
                        "Release custom_item_id resolved to %s", self._release_type_id
                    )
                    return self._release_type_id  # type: ignore[return-value]
            LOG.debug("No 'Release' custom task type found in workspace.")
            self._release_type_id = None
        except Exception:
            LOG.exception(
                "Failed to fetch custom task types; Release expansion disabled."
            )
            self._release_type_id = None

        return self._release_type_id  # type: ignore[return-value]

    def _fetch_subtasks(self, parent_task_id: str) -> list[dict]:
        """
        Fetch direct subtasks of a task via GET /team/{team_id}/task?parent={id}.

        Returns a list of raw task dicts. Raises on API error.
        """
        team_id = self._get_team_id()
        if not team_id:
            return []
        return self._get_tasks(f"team/{team_id}/task", parent=parent_task_id)

    def _get_tasks(self, route: str, **params) -> list[dict]:
        """Both task endpoints return at most 100 tasks per zero-based page."""
        tasks = []
        page = 0
        while True:
            response = self._get(route, page=page, **params)
            batch = response["tasks"]
            if not isinstance(batch, list):
                raise ClickUpError("Expected a task list from ClickUp.")
            tasks.extend(batch)
            if not batch or response.get("last_page", len(batch) < 100):
                return tasks
            page += 1

    def get_relevant_issues(self, list_ids: list[str]) -> list[dict]:
        """
        Fetch open tasks from all given ClickUp list IDs.

        Tasks with terminal statuses (done, closed, complete, completed) are
        excluded. Results are deduplicated by task ID in case the same task
        appears in multiple lists.

        Tasks are returned grouped by list (i.e. all tasks from the first list,
        then all from the second, etc.).

        Args:
            list_ids: List of ClickUp list ID strings to fetch tasks from.

        Returns:
            Deduplicated list of dicts with keys:
              "id"        (str) – ClickUp task ID
              "name"      (str) – task name
              "list_name" (str) – name of the ClickUp list the task came from
            in the order they were encountered across lists.
        """
        release_type_id = self._get_release_type_id()
        seen_ids: set[str] = set()
        result: list[dict] = []

        for list_id in list_ids:
            try:
                list_name = self._get(f"list/{list_id}").get("name", list_id)
                tasks = self._get_tasks(
                    f"list/{list_id}/task", subtasks="false", include_closed="false"
                )
                LOG.debug(
                    "List '%s' (%s): fetched %d task(s)", list_name, list_id, len(tasks)
                )
                skipped = 0
                release_expanded = 0
                for task in tasks:
                    status = task["status"]["status"].lower()
                    if status in TERMINAL_STATUSES:
                        skipped += 1
                        continue

                    task_id = task["id"]
                    custom_item_id = task.get("custom_item_id")

                    # Release tasks: expand into direct subtasks instead.
                    if (
                        release_type_id is not None
                        and custom_item_id == release_type_id
                    ):
                        try:
                            subtasks = self._fetch_subtasks(task_id)
                            added = 0
                            for subtask in subtasks:
                                sub_status = subtask["status"]["status"].lower()
                                if sub_status in TERMINAL_STATUSES:
                                    continue
                                sub_id = subtask["id"]
                                if sub_id in seen_ids:
                                    continue
                                seen_ids.add(sub_id)
                                result.append(
                                    {
                                        "id": sub_id,
                                        "custom_id": subtask.get("custom_id"),
                                        "name": subtask["name"],
                                        "list_name": list_name,
                                    }
                                )
                                added += 1
                            LOG.debug(
                                "  Release task '%s' (%s): expanded into %d subtask(s)",
                                task["name"],
                                task_id,
                                added,
                            )
                            release_expanded += 1
                        except Exception:
                            LOG.exception(
                                "Failed to fetch subtasks for Release task %s", task_id
                            )
                        continue  # do not include the Release task itself

                    if task_id in seen_ids:
                        continue
                    seen_ids.add(task_id)
                    result.append(
                        {
                            "id": task_id,
                            "custom_id": task.get("custom_id"),
                            "name": task["name"],
                            "list_name": list_name,
                        }
                    )
                LOG.debug(
                    "  Skipped %d terminal task(s), expanded %d Release task(s)",
                    skipped,
                    release_expanded,
                )
            except Exception:
                LOG.exception("Failed to fetch tasks from list %s", list_id)

        return result

    def submit_time_registration(
        self, issue_id: str, decimal_hours: float, description: str | None = None
    ) -> bool:
        """Create one entry. Return False only if hours are confirmed but the note isn't."""
        duration = int(decimal_hours * _DECIMAL_HOURS_TO_MS)
        if not issue_id or duration <= 0:
            raise RegistrationRejected("Select a task and enter a positive duration.")
        team_id = self._get_team_id()
        if not team_id:
            raise RegistrationRejected(
                "No ClickUp workspace found. Check your settings."
            )

        payload = {
            "tid": issue_id,
            "start": time.time_ns() // 1_000_000,
            "duration": duration,
        }
        if description:
            payload["description"] = description

        # Never retry this POST automatically: a timeout may follow a successful write.
        try:
            response = requests.post(
                f"{_API}/team/{team_id}/time_entries",
                headers={"Authorization": self._user_token},
                json=payload,
                timeout=(10, 60),
                allow_redirects=False,
            )
            status = response.status_code
            if 400 <= status < 500 and status != 408:
                raise RegistrationRejected(
                    f"ClickUp rejected the registration (HTTP {status})."
                )
            if not 200 <= status < 300:
                raise RegistrationUnconfirmed()
            body = response.json()
        except (requests.RequestException, ValueError) as exc:
            raise RegistrationUnconfirmed() from exc

        # ClickUp may wrap the created entry in `data` or return it directly.
        entry = body.get("data", body) if isinstance(body, dict) else None
        if not isinstance(entry, dict):
            raise RegistrationUnconfirmed()
        task = entry.get("task") or {}
        returned_id = entry.get("tid") or task.get("id")
        if str(returned_id) != issue_id or str(entry.get("duration")) != str(duration):
            raise RegistrationUnconfirmed()
        return not description or entry.get("description") == description

    def get_workspace_tree(self) -> list[dict]:
        """
        Return the full space/folder/list hierarchy for the first workspace.

        This performs multiple API round trips and should be called from a
        background thread.

        Returns:
            List of space dicts with shape:
            [
              {
                "id": str, "name": str,
                "folders": [
                  {"id": str, "name": str, "lists": [{"id": str, "name": str}]}
                ],
                "lists": [{"id": str, "name": str}]   # folderless lists
              }
            ]
        """
        team_id = self._get_team_id()
        if not team_id:
            return []

        spaces_result = []
        for space in self._get(f"team/{team_id}/space")["spaces"]:
            space_entry: dict = {
                "id": space["id"],
                "name": space["name"],
                "folders": [],
                "lists": [],
            }

            # Folderless lists directly in the space
            try:
                for lst in self._get(f"space/{space['id']}/list")["lists"]:
                    space_entry["lists"].append({"id": lst["id"], "name": lst["name"]})
            except Exception:
                LOG.exception(
                    "Failed to fetch folderless lists for space %s", space["id"]
                )

            # Folders and their lists
            try:
                for folder in self._get(f"space/{space['id']}/folder")["folders"]:
                    folder_entry: dict = {
                        "id": folder["id"],
                        "name": folder["name"],
                        "lists": [],
                    }
                    try:
                        for lst in self._get(f"folder/{folder['id']}/list")["lists"]:
                            folder_entry["lists"].append(
                                {"id": lst["id"], "name": lst["name"]}
                            )
                    except Exception:
                        LOG.exception(
                            "Failed to fetch lists for folder %s", folder["id"]
                        )
                    space_entry["folders"].append(folder_entry)
            except Exception:
                LOG.exception("Failed to fetch folders for space %s", space["id"])

            spaces_result.append(space_entry)

        return spaces_result


# ----------------------------------------------------------------------
# Standalone test entry point
# ----------------------------------------------------------------------

if __name__ == "__main__":
    from zup.config_store import ConfigStore

    logging.basicConfig(
        level=logging.WARNING,
        format="%(levelname)-8s %(name)s: %(message)s",
    )
    LOG.setLevel(logging.DEBUG)

    _store = ConfigStore()
    token = _store.get("clickup_token")
    if not token:
        raise SystemExit(
            "No ClickUp token configured. Set it via the Zup settings dialog."
        )

    list_ids = [record["id"] for record in _store.get_clickup_lists()]
    if not list_ids:
        raise SystemExit(
            "No ClickUp lists configured. Add lists via the Zup settings dialog."
        )

    client = ClickUpClient(user_token=token)
    issues = client.get_relevant_issues(list_ids)

    LOG.info("Found %d open issue(s):", len(issues))
    for issue in issues:
        LOG.info("  [%s] %s  (%s)", issue["list_name"], issue["name"], issue["id"])
