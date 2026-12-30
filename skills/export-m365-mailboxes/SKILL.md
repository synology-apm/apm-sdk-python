---
name: export-m365-mailboxes
description: "Bulk-export M365 Exchange or Group mailboxes to PST via APM's export pipeline, with polling and download links. Use when the user asks to export, download, or back up M365 mailboxes as PST files."
---

# Export M365 Mailboxes to PST

When the user asks to export, back up, or download M365 mailboxes as PST files — either
Exchange user mailboxes or M365 Group mailboxes:

See [apm-mcp-conventions](../apm-mcp-conventions/SKILL.md) for shared conventions this skill
relies on (list vs. get field completeness, pagination, permission modes).

1. Resolve the tenant: if the user doesn't give a `tenant_id`, call `list_saas_applications` and
   ask which tenant (or use the only one if there's exactly one).

2. List the target mailboxes:
   - Exchange user mailboxes: `list_m365_workloads` with `workload_type="exchange"` and the
     resolved `tenant_id`
   - Group mailboxes: `list_m365_workloads` with `workload_type="group"` and the same `tenant_id`

   Retired mailboxes are listed only with `is_retired=true`: look there too before reporting that a
   mailbox the user named does not exist.

   Keep each workload's `key`: every tool below takes it, unchanged, as `workload`.

3. For each mailbox workload, resolve the version to export: call `list_workload_versions` with its
   `key`, `status=["success", "partial"]` and `limit=1`, which returns the latest version that was
   backed up at least in part. If it returns none, there is nothing to export: tell the user, and do
   not start an export of that mailbox. The PST of a `partial` version may be incomplete: say so in step 4.

4. **Before starting anything**, present the list to the user (mailbox name, date and status of the
   version to export) and confirm scope — this is a bulk operation with real processing cost on the
   APM server.

5. Start the export for each approved mailbox with `start_m365_export`, passing its `key` and the
   resolved `version_id`:
   - Exchange only: the primary mailbox is exported unless you pass `archive_mailbox=true`; repeat
     the call with it only if the user also wants the archive mailbox. Whether a mailbox has one
     cannot be checked in advance.
   - Group mailboxes have no archive: `archive_mailbox=true` is rejected for them.
   - Starting, cancelling and downloading exports require `operator` mode or higher.
   - `export_name` sets the name of the PST file; without it APM's default applies.
   - An `invalid_operation` saying that the version holds no mailbox folders means that there is nothing
     to export; one saying that it holds no archive mailbox folders, that there is no archive mailbox.
     Report it and do not retry.
   - Keep the `activity_id` of the result: it addresses this export in every later step. If it is
     `null`, look the export up in `list_m365_exports` by the rule in the description of
     `start_m365_export`.
   - If the result's `ready_to_download` is `true`, skip polling and go to step 7 for that mailbox.

6. For exports not immediately ready, poll `list_m365_exports` with that workload's `key` until the
   `status` of the activity with that `activity_id` is no longer `preparing`:
   - `ready_to_download`, `downloaded` or `warning`: go to step 7. Tell the user about a `warning`.
   - `failed`, `canceled` or `expired`: there is no link. Report it; do not retry silently.

7. For each export that has a link, call `get_m365_export_download_url` with the workload's
   `key` and the `activity_id` to get the PST download link.

8. If the user wants to cancel in-progress exports instead, call `list_m365_exports` per workload,
   keep the entries whose `status` is `preparing`, confirm with the user, then call
   `cancel_m365_export` with the workload's `key` and each `activity_id`. The export still shows
   `preparing` for some seconds after a successful cancel.

9. If the user asks which exports exist, call `list_m365_exports` once per mailbox of step 2, the
   retired ones included; it works in `readonly` mode, and no tool lists the exports of all mailboxes at once.

10. Present a final report: mailbox name, export status, download URL (if ready) or failure
   reason (if failed) — note that each URL is time-limited, so tell the user to download
   promptly rather than treating the report as a permanent link list.
