---
name: review-verification-videos
description: "Review backup-verification videos for VM/PS workloads and flag workloads whose backups failed verification. Use when the user asks to check backup verification status or review verification videos."
---

# Review Backup Verification Videos

When the user asks to review, check, or find backup-verification videos for VM/PS workloads
(verification confirms a backup is bootable/recoverable):

See [apm-mcp-conventions](../apm-mcp-conventions/SKILL.md) for shared conventions this skill
relies on (list vs. get field completeness, pagination, permission modes).

1. Call `list_machine_workloads` with `workload_types=["ps", "vm"]`, or only the type the user asked
   for, and collect all pages. If the user only wants workloads that failed verification, one call with
   `verify_status=["failed","partial","canceled"]` and one with `status=["failed","canceled"]` are
   enough.

2. Find the `verify_status` to judge:
   - The listed workload's own `verify_status` is that of its latest version.
   - A workload whose `status` is `failed` or `canceled` has a latest version without a verification.
     Take the latest successful version instead: `list_workload_versions` with its `key`,
     `status=["success"]` and `limit=1`.
   - A workload with no version (`no_backups`, or an empty list) is reported as not backed up yet.
   - For a time window, call `list_workload_versions` with `since` (and `until`) and
     `status=["success", "partial"]`, and judge every version it returns.

3. Group by `verify_status`:
   - `success` — a verification video is available; proceed to step 4 if the user wants it
   - `failed` / `partial` / `canceled` — flag as a workload needing attention (no usable video)
   - `verifying` / `waiting` — verification in progress or queued but not yet started
   - `not_supported` / `not_enabled` / missing — verification isn't configured for this
     workload; do not report it as a failure

4. For workloads with `verify_status == success`, call `get_machine_verification_video_url`
   with the workload's `key` and the version's `version_id` to get a time-limited download URL. When
   step 2 needed no version, `get_workload_version` without `version_id` returns the latest one.
   Rely on `verify_status`, not on the call: the tool does not check it, and a URL returned for
   another version does not mean that there is a video.

5. Present:
   - Summary: count by verification outcome (success / failed / in-progress / not configured)
   - For each `success` workload: name, version date, video URL (it expires after a time the tool does not
     report: tell the user to download or open it promptly)
   - Workloads with `failed`/`partial`/`canceled` verification: name, last version date —
     recommend investigating with the `investigate-backup-failure` skill or re-running backup.
   - When everything is `not_enabled`: verification is turned on in the protection plan, with
     `enable_verification` in `vm_config` or `ps_config`. Changing it needs `admin` mode; see
     [manage-apm-resource](../manage-apm-resource/SKILL.md).

6. There is no bulk "download all" tool — hand back the list of URLs for the user to fetch
   individually.
