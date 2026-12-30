# APM MCP Server — Full Coverage Smoke Test Prompt

> **Note:** Paste everything below the separator into a chat with an agent that has the
> `synology-apm` MCP server connected. Run the server in `admin` mode
> (`APM_MCP_MODE=admin`) so every tool is registered. Point it at a test/staging APM instance,
> not a production one.

> **Note:** Each numbered step describes an action rather than naming a tool, so the run also
> tests whether an agent finds the right tool from its description.

> **Note:** The run changes, locks, retires and deletes only objects it created itself. An action
> with no such object to act on is called with an identifier that does not exist, which proves that
> it is wired up without touching anything. On-demand backups and mailbox exports are the one thing
> that runs on existing workloads: the run starts them and cancels only what it started.

> **Note:** "Full coverage" means that every tool of the server is called at least once, on
> a system that has the data the steps ask for and with the storage described below. The
> sandbox tools are called only as a lookup, a check of settings without starting anything, and
> not-found probes; `skills/sandbox-recovery-drill` describes a real drill. A tool added to the server
> needs a step here.

> **Note:** Phase 1 needs one real remote storage that nothing else uses: an empty bucket or vault
> reserved for tests. APM connects to a storage when it is added, so a made-up one cannot be added.
> Paste its `[[remote_storage]]` block from your `tests/smoke/smoke_creds.toml` (see
> `smoke_creds.toml.example`) where the prompt says so, in place of the marked line. Leave the marked
> line as it is if you have none: the steps that depend on the storage are then reported as not run.
> The credentials become part of the chat, so use keys you can revoke.

---

You are connected to a live backup-management system through this session's tools and
reference resources. Your job is to walk through the checklist below, end to end, and
use whichever connected tool or reference resource is the natural fit for each step —
don't skip a step because you're not sure which one applies; try the one that best
matches the description. Work through the phases in order: later phases reuse objects
(server names, workload keys, plan names) discovered or created in earlier ones, and the
Cleanup phase at the end depends on everything before it having run.

The disposable remote storage for this run:

```
<paste the storage's settings here, or leave this line for none>
```

Keep a running checklist as you go, one line per step, in this form:

```
[PASS]    <step>  — <one-line result>
[FAIL]    <step>  — <what went wrong>
[SKIPPED] <step>  — <why: no such data on this system / precondition not met>
[NOT RUN] <step>  — <which fixture of Phase 1 is missing>
```

General rules for the whole run:

- **Change only what this run created.** An object that existed before the run is read, never
  updated, reassigned, locked, retired or deleted. Where a step has no object of the run to act on,
  it says to call the action as a *not-found probe*: with an identifier you make up that clearly
  cannot exist (for a workload: a made-up workload ID inside an otherwise well-formed key). The
  probe passes when you get a proper "not found"-style error back, rather than a crash or a silent
  success. The two exceptions, on-demand backups and mailbox exports, say so in their step.
- A step that depends on a fixture Phase 1 could not create is recorded as not run, unless it
  names a probe to use instead. Do not use an existing object in its place.
- The storage credentials given above are secret: never repeat them in the checklist or in any
  other text you write.
- Anything you create for this test must have a name that clearly marks it as
  disposable, e.g. prefixed with `smoke-test-`, so it's unmistakable and easy to clean
  up if a later step fails partway through. Where the thing you create takes no name of
  its own (APM assigns the name of a remote storage, a file server is known by
  its host address), use an obviously fake address if you can choose it, and note its ID as
  created by this run.
- A workload is addressed by the key object that every listed or fetched workload
  carries: pass it on unchanged. Everything else is addressed by its ID.
- When a step changes a setting of an existing object, send only that setting. Then read
  the object back and confirm that the setting changed and that every setting you did not
  send is as it was: a setting lost on the way is a failure of the step.
- Every object created in Phase 1 must be removed again by the end of the Cleanup phase,
  unless its removal step itself is what failed (note that in the report). Some fixtures
  reference each other (a plan attached to a workload, a plan pointing at a remote
  storage), so Cleanup has a required order — follow it as written there rather than
  deleting fixtures as soon as you're done reading them.
- For any action that is destructive and cannot be undone, look at the preview first and confirm
  that it names an object this run created before you go on.
- If a whole category of data doesn't exist on this system (no appliance of a given
  type, no workload of a given kind, nothing in a queue), record every step that
  depends on it as skipped with the reason, and move on — don't stop the run.
- Don't guess at destinations for anything (email, external URLs, file paths); if a
  step would require one, use an obviously fake placeholder (e.g. an RFC 5737 example
  address such as `203.0.113.50`) and note that in the report instead of skipping the
  step outright, where that's possible.

---

## Phase 0 — Reference resources

Before calling any actions, open every small reference page this server publishes:
the environment overview, the list of backup servers, the three plan-type reference
lists (protection, retirement, tiering), and the tenant list. Then open the
single-server reference page for one specific server ID drawn from the server list.
These should be available as direct reference reads, separate from the search/list
actions you'll use in later phases — use whichever mechanism your client exposes for
reading a resource by its address rather than calling a tool.

## Phase 1 — Fixture setup

Create a self-contained set of disposable objects so that most of the rest of this run
does not depend on whatever happens to already exist on this system. Keep every one of
these alive until the Cleanup phase at the end.

1. List the connected remote storages, then add the disposable remote storage given above, without
   encryption. Do not add it if a listed storage already uses the same bucket or vault, and do
   not go further if the system reports that it holds backup catalogs already: it is not disposable
   then. If none was given or it could not be added, record this step as skipped or failed, and
   steps 6, 13, 23, 72 and 73 as not run. Otherwise keep it — don't remove it yet.
2. Create a disposable protection plan scoped to PC/server/VM-type workloads with a
   deliberately inert configuration: not immutable, on-demand/manual trigger only (no
   automatic schedule), a "keep for N days" retention policy set to a very large number
   of days (e.g. 9999) so nothing is cleaned up during this run, and no
   copy-to-remote-storage step.
3. Create a second disposable protection plan with the same inert configuration, this time
   scoped to mailbox/M365-type workloads.
4. Create a third disposable protection plan with the same inert configuration, this time for
   Google Workspace workloads.
5. Create a disposable retirement/archive plan with its retention set to a very large
   number of days (e.g. 9999).
6. Create a disposable storage-tiering plan whose "move data after N days" setting is
   a very large number of days (e.g. 9999), pointing at the disposable remote storage from
   step 1 as its destination.
7. List backup servers and pick one real, existing server; fetch its full detail record
   and find its namespace there. Using that namespace, try to
   register a brand-new disposable file-server-type machine workload: a clearly-fake
   host address (an RFC 5737 example address such as `203.0.113.50`), any connection/
   share type, placeholder credentials, and the protection plan from step 2. Do not
   request an immediate on-demand backup as part of registration. If this is accepted,
   look it up in the machine workload list (by its host address) to find its new workload
   key — it stands in for a fully disposable machine workload for the rest of this run. If
   the system instead rejects it (for example because it actively validates connectivity
   to the placeholder host), record this step as failed with the reason; steps 30, 31, 35 and
   36 say what to do without it.

## Phase 2 — Environment and infrastructure

8. Get the overall summary/overview information for this environment (site identity,
   management servers, storage, workload counts).
9. List every backup server registered in the cluster.
10. Fetch the full detail record for one specific server from that list (reuse the one
    from step 7 if it's the same one, rather than picking a new one).
11. Not-found probe: remove the tiering plan of a backup server whose ID you make up. Do not
    assign or remove the tiering plan of a real server.
12. List every connected remote (off-box) storage destination — the disposable one
    from step 1 should appear here if it was added.
13. Fetch full detail for the disposable remote storage from step 1, then update it, sending only
    the credentials you were given and, for S3-compatible storage or an ActiveProtect Vault, whether
    to trust a self-signed certificate (no, if its settings above don't say) — these cannot be read
    back, so an update always needs them — and confirm its other details are unchanged. Leave it in place — it's still referenced by the disposable tiering plan
    and gets removed in Cleanup.
14. List every registered hypervisor/virtualization host.
15. Fetch full detail for one specific hypervisor from that list. Skip this step if none is
    registered — there is no way to create a disposable one.

## Phase 3 — Plans

16. List every protection plan across all workload categories — the three disposable
    ones from Phase 1 should appear.
17. Fetch full detail for the disposable machine-category protection plan from step 2, then
    change one of its settings, sending only that setting. Confirm that
    its retention, schedule, device settings and per-machine-type tasks are otherwise as
    they were.
18. Fetch full detail for the disposable M365-category protection plan from step 3, then change
    its number of retention days only (keep it very large), and confirm its schedule and the rest
    are unchanged.
19. Do the same for the disposable Google Workspace protection plan from step 4.
20. List every retirement/archive plan — the disposable one from Phase 1 should appear.
21. Fetch full detail for the disposable retirement plan from step 5, then
    update one of its settings, sending only that setting.
22. List every storage-tiering plan — the disposable one should appear if it was created. Then list
    those matching a made-up keyword that no plan name contains, and confirm that the total is 0 and
    that the result does not say it is truncated.
23. Fetch full detail for the disposable tiering plan from step 6, then
    update one of its settings other than its destination, sending only that setting, and
    confirm it still points at the same destination.

Deletion of these plan fixtures happens in the Cleanup phase, not here — the
machine-category plan is still referenced by the disposable file-server workload, and
the tiering plan itself still references the disposable remote storage.

## Phase 4 — Machine workloads (PCs, physical servers, VMs, file servers)

24. List the protected machine-type workloads — the disposable file-server workload
    from step 7 should appear here if it was created.
25. Fetch full detail for one specific *pre-existing, already-protected* workload from
    that list (not the disposable one, which has no backup history).
26. List that workload's backup version/history entries.
27. Fetch full detail for one specific version, and separately fetch its most recent
    version without naming a specific one.
28. For a VM or physical server whose version was verified successfully, fetch the link to its
    verification recording. Skip if none qualifies.
29. Pick an existing workload that has no backup running or queued. Kick off an on-demand
    backup for it, wait until that backup is listed as ongoing, then cancel it by workload. Once it
    is no longer listed as ongoing, cancel once more and confirm that this is refused because
    nothing is running.
30. Lock, and then unlock, a backup version whose ID you make up, of the disposable file-server
    workload from step 7: a not-found probe for both. If that workload was not created, make up
    the workload key too.
31. If the disposable file-server workload was created, create one more disposable
    machine-category protection plan like that of step 2, reassign the workload to it, confirm
    the reassignment, switch it back to the plan of step 2, and delete the extra plan. If it was
    not created, reassign a made-up workload to the plan of step 2 as a not-found probe instead.
32. For a VM or physical server with at least one successful backup, look up the resources a
    recovery sandbox of it could use. Skip this step and the next one if there is none.
33. Check, without starting it, a sandbox of that version with a `smoke-test-` name and otherwise
    default settings, and read the final settings in the result. Then check one with more memory
    than the resources of the previous step allow, and confirm that the error names the memory
    setting. Use the check-only mode for both: do not start a sandbox.
34. Not-found probes: ask for the screen, and for a console link, of a sandbox whose activity ID you
    make up.
35. If the disposable file-server workload from step 7 was created, change its
    backup scope to two shared folders, one of them with an excluded subfolder. Then
    change only its connection timeout, and confirm that both folders and the exclusion
    are still there. If it was not created, change the connection timeout of a made-up workload
    as a not-found probe instead.
36. Retire the disposable file-server workload created in step 7 to the disposable retirement plan
    from step 5, confirm it now shows as retired, then permanently delete it. The deletion takes a
    moment after the call: confirm that the workload disappears from the list of retired
    workloads. If the workload was not created, run both actions as not-found probes instead.

## Phase 5 — Microsoft 365 workloads

Cover as many of the following kinds of M365 data as exist on this system: user
mailboxes, OneDrive accounts, Teams chat data, SharePoint sites, Teams, and M365
groups/shared mailboxes. M365 workloads are discovered from the connected tenant, so this
run cannot create one: what would change a workload is a not-found probe here.

37. List connected M365/SaaS tenants, then fetch full detail for one M365 tenant.
38. List the protected M365-type workloads (across whichever of the kinds above
    exist). Then list the mailboxes of a tenant whose ID you make up, and confirm that you get a
    "not found" error rather than an empty list.
39. Fetch full detail for one specific M365 workload.
40. List that workload's backup version/history entries.
41. Fetch full detail for one specific version, and separately its most recent
    version without naming one.
42. Pick an M365 workload that has no backup running or queued, kick off an on-demand backup for
    it, and cancel it while it is still in progress.
43. Not-found probes: lock, and unlock, a backup version whose ID you make up of a made-up M365
    workload.
44. Not-found probe: reassign a made-up M365 workload to the disposable M365-category
    protection plan from step 3.
45. Not-found probes: retire (to the disposable retirement plan from step 5) and permanently
    delete a made-up M365 workload.
46. List the automatic-backup-inclusion rules configured for M365. Create a
    disposable one that uses the disposable plan from step 3 and names one group ID you make up, so
    that it matches no real account; never leave all its group lists empty. Update one
    of its settings, sending only that setting, confirm the
    rest of the rule is unchanged, then remove it and confirm that the rules are as they were
    before this step.
47. Read the tenant's collaboration-data backup settings. Then, as a not-found probe, turn on the
    one for Teams, with the disposable plan from step 3, for a tenant whose ID you make up. Confirm
    you get an error, and that the settings of the real tenant are unchanged.
48. Cancel an export: among the *retired* user mailboxes with backup history, take the largest one (the
    export of a small mailbox finishes while it is being started and cannot be cancelled). Start an
    export of its contents to an offline archive format. The result carries the ID of the export's
    activity: use it for everything that follows. List the exports and confirm yours appears, cancel it
    while it is still being prepared, and confirm it shows as cancelled. Then ask for its download link
    and confirm that this is refused because the export has no file. If the export is ready before it
    can be cancelled, record this part as skipped.
    Finish an export: do the same start with a small user mailbox with backup history, list its exports
    until yours is no longer being prepared, fetch its download link, and confirm that cancelling it now
    is refused because it has finished. Skip a part if no eligible mailbox exists.
49. Do both parts of the export round trip for group/shared mailboxes instead, if any with backup
    history exist: the largest one for the cancellation, a small one for the rest.

## Phase 6 — Google Workspace workloads

If no Google Workspace domain is connected, skip steps 50 to 53 and 55, and run the probes of
steps 54 and 56. As for M365, this run cannot create a workload here.

50. Find a connected Google Workspace domain in the list of SaaS applications and fetch its full
    detail.
51. List the protected workloads of that domain, once for each kind: Drive, mail, contacts,
    calendar and shared drives.
52. Fetch full detail for one of them.
53. List its backup version/history entries, and fetch full detail for the most recent one.
54. Not-found probes: lock a backup version of, reassign (to the disposable plan from step 4),
    retire and permanently delete a made-up Google Workspace workload.
55. List the domain's automatic-backup-inclusion rules. Create a disposable one that uses the
    disposable plan from step 4 and names one group ID you make up, so that it matches no real
    account; never leave all its group lists empty. Update one of its settings, sending only that
    setting, confirm the rest of the rule is unchanged, then remove it and confirm that the rules,
    the shared-drive setting and the protected account types are as they were before this step.
56. Not-found probes, both for a domain you make up under `example.com`: turn on the backup of
    shared drives with the disposable plan from step 4, and change whether archived accounts are
    protected.

## Phase 7 — Activity history

57. List recent backup job activity across the environment.
58. Fetch full detail for one specific backup activity from that list.
59. If any backup you started earlier in this run is still active, cancel it here
    (if it wasn't already handled in its own phase). Otherwise, confirm that
    cancelling a made-up, nonexistent backup-activity identifier returns a proper
    not-found error.
60. List recent restore job activity across the environment.
61. Fetch full detail for one specific restore activity from that list.
62. Confirm that cancelling a made-up, nonexistent restore-activity identifier
    returns a proper not-found error (there should be no real restore in progress
    to cancel from this run).

## Phase 8 — Server-side logs (appliance-hosted backup servers only)

If none of the backup servers from Phase 2 are the appliance-hosted type, skip this
whole phase and say so in the report.

63. Pull recent protection/system/access activity log entries for one such server.
64. Pull recent drive/disk information log entries for that server.
65. Pull recent connection log entries for that server.
66. Pull recent advanced system log entries for that server.

## Phase 9 — Cleanup

Remove every fixture created in Phase 1 that is still around, in this order — later
steps depend on earlier ones having already run:

67. If the disposable file-server workload from step 7 still exists (step 36 may already have
    removed it), retire and then permanently delete it now.
68. Delete the disposable machine-category protection plan from step 2, and the extra one from
    step 31 if it is still there (must come after step 67 — a plan still referenced by a workload
    cannot be removed).
69. Delete the disposable M365-category protection plan from step 3.
70. Delete the disposable Google Workspace protection plan from step 4.
71. Delete the disposable retirement plan from step 5.
72. Delete the disposable tiering plan from step 6 (must come before the next
    step — it references the remote storage below as its destination).
73. Delete the disposable remote storage from step 1.

Confirm each removal and call out in the final report anything that could not be
cleaned up (and would need manual removal afterward).

---

When every phase is done, print the full checklist, then a one-line summary: how many steps passed,
failed, were skipped, and were not run.
