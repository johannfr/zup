# Zup for ClickUp

A system-tray application that pops up at configurable intervals to prompt you to
log time against your ClickUp tasks. Tasks are fetched from one or more ClickUp
lists, grouped by list in the dropdown. Tasks of type Release are expanded into
their direct subtasks.

## Usage

### Setup

Open the settings dialog from the system-tray menu. Enter your ClickUp API token
and add the lists you want to pull tasks from.

### System tray icon

The application runs in the system tray. Right-clicking the icon gives you options
to log work, open settings, or quit.

![zup-system-tray](https://raw.githubusercontent.com/johannfr/zup/assets/system-tray.png)

### Log-work window

The dropdown shows all non-terminal tasks from your configured lists. Each entry
is prefixed with the list name. Select a task, optionally enter a description,
select a duration, and click **Register** or press **Ctrl+Enter**. Pressing
Enter alone won't submit the entry. The controls are disabled while Zup
waits for ClickUp. If the result is uncertain, check ClickUp before retrying to
avoid duplicate hours. If only the description is missing, edit the existing
entry in ClickUp instead of registering it again.

The window can be snoozed if you are not ready to log time. Closing it with the
window manager's close button also snoozes it for 15 minutes.

<img src="https://raw.githubusercontent.com/johannfr/zup/assets/log-work.png" width="802" alt="Log Work with a selected task, description and duration">

Expand **Registration history** to see the five most recent local registrations.

<img src="https://raw.githubusercontent.com/johannfr/zup/assets/log-work-history.png" width="802" alt="Log Work with registration history expanded">

### Settings window

- **ClickUp API token** — found under _ClickUp → Profile → Apps_.
- **ClickUp Lists** — use **Add list…** to select lists from your workspace.
  In the selected-lists table, enter the **Verk** and **Verkhluti** for each list,
  then save. Both are text codes (for example `001` and `TP1`). Existing list
  selections are retained. You can still log hours while either code is **Not set**.

<img src="https://raw.githubusercontent.com/johannfr/zup/assets/configuration.png" width="612" alt="Settings with per-list Verk and Verkhluti codes and scheduled reminders">

### List browser

Clicking **Add list...** in the settings window opens a tree view of your ClickUp
workspace, organised by space and folder. This list can take a **LONG** time to populate,
please be patient. Expand the nodes to find the lists you want and tick their checkbox and then press **OK**.

<img src="https://raw.githubusercontent.com/johannfr/zup/assets/configuration-lists.png" width="452" alt="ClickUp list browser with three lists selected">

<!-- Regenerate from the repo root with `python -m scripts.screenshots` for a
     preview in build/screenshots, or pass an assets worktree as the output directory. -->

### Monthly timesheet export

Run `zup-timesheet --year 2026 --month 11 > timesheet.json` to export a month.
The JSON groups hours and descriptions by day, task, and ClickUp list. Each
row includes the list ID (`list_id`) and two optional job codes (`verk` and
`verkhluti`). Zup reads the codes from Settings at export time. Unset codes
appear as `null` without affecting the hours. To apply updated codes to a
previous month, export that month again.

## Credits

Inspired by [Task Reminder](http://www.sneddy.com/taskreminder/) by Árni Þór Erlendsson.
