# Changelog

**English** · [简体中文](CHANGELOG.zh-CN.md) · [Relay home](README.md)

## Unreleased

- Added an offline replay of a blind Codex and Qwen4 review of 12 cross-service requirements. The optional TLA+ workflow produced two accurate witnesses but flagged all six compatible controls. See `benchmarks/council/README.md` in Git. Approval rules and runtime defaults are unchanged.
- Agent Council can now check two advisors’ business rules with TLA+ before editing. The optional source tool finds a short disagreement, drafts shared cases when both interpretations align and leaves approval with the operator. See `formal/README.md`.
- Developers can check dispatch, sync and Agent Council protocols offline with TLA+ and replay selected decisions against Relay. See `formal/README.md` in the source checkout.
- [Recover queue usage and check the original evidence](docs/dispatch.md#recover-the-original-usage-after-a-restart) by task version and review ID. `queue receipt --usage --evidence` reads locally and omits the brief and reply text.
- `queue report` now counts exact copies once by default when merging exports from one project. Conflicting receipts stop the report. Use `--no-deduplicate` for the previous per-row count.
- [See worker and Codex usage together](docs/dispatch.md#count-worker-and-codex-tokens-together) with `queue usage` and `queue report --inference`. Compare cached input, uncached input and output. The example workers support `--cache-usage`, and the warm worker can enable prefix caching separately.
- [Check the warm worker's state directory](docs/ssh.md#keep-the-model-loaded) without loading a model. Embedded listeners can report remaining capacity and why a session ended.

## 0.7.0

- Sync a team room or your own `relay-current` note through a [dedicated private Git repository](local_mcp/README.md#git-context-sync) using HTTPS or a GitHub SSH clone address. Existing direct SSH and folder pairings stay in place.
- [Connect three service repositories](INSTALL.md#github-team) through a GitHub team. The guide covers inherited read access and how to verify that both downstream tasks track the same proposal.
- [Install and pair over HTTPS](INSTALL.md#pair-over-https) with `--git-context`. Compare conflicting fields and select one reviewed version. Running clients can wait for the decision without starting sync.
- New projects can guard consent with `auto on --shared --if-empty`. Existing projects pair first. A reviewer can record an approved rule covering both edits with `memory resolve --reviewed-brief`.
- A paired Git watcher that cannot start now reports `blocked` instead of leaving an earlier success on screen.

- Updated the [homepage](README.md) and [product guide](PRODUCT.md) with an Agent Council demo covering parallel reviews, conflicting business rules and human approval before edits.
- Document a [first Mac–Spark review](INSTALL.md#first-code-review), including skill permissions, receipt checks and local acceptance. Pin both GitHub Actions to full release commits.

- Ask both read-only advisors to draft shared checks with `team decide --draft-cases`. Identify failures in local tests separately from shared checks. Verify Git delivery receipts against the approved destination and base.
- With `--mark-review`, remove one leading BOM and reject reviews containing only whitespace or the documented invisible characters. Keep internal text intact.
- Add optional `[[cases]]` to a two-service decision. With `--probe` on both hosts, Relay checks the selected examples before branch delivery. A mismatch can guide one local retry when approved.
- [Choose one rule for two services](local_mcp/README.md#one-decision-for-two-services) with `team decide`. See each agent’s recommendation before approving a parallel run. Agreement alone cannot start an edit.
- **Upgrade both hosts and restart old listeners.** `team wake` now stops for confirmation before an edit or correction, including under `--listen`. Confirm the exact preview with `--confirm DIGEST`.
- Opt into [one proposal and one review](local_mcp/README.md#when-only-the-pair-fails) when a regression appears only in a pair of upgraded services. The default remains manual inspection. The local vLLM example supports read-only `--consult`.
- Use `--mark-review` for copied plain-text answers in the one-shot Qwen example and `folder --reply`. Both collapse repeated exact leading labels, preserve the body and reject empty reviews. The length limit applies to both input and output.

- [Test independent Git repositories together](local_mcp/README.md#two-services-in-separate-repositories). Declare a rule change with `behavior` and opt into `compare = true` on a single assertion to isolate a regression across two branches.
- Normalize CRLF and lone CR to LF for new plain-text replies and expected answers. Keep internal Unicode separators intact and accept exact retries of older receipts.

- [Discover dependencies, keep listening and test sibling branches together](local_mcp/README.md#test-downstream-branches-together) with `team discover`, `--listen` and `team integrate`. Opt into one targeted correction with `--repair-from`.
- Use `--text-sha256` with upgraded SSH or shared-folder receivers to detect changes to the original UTF-8 brief.
- [Wake one authorized agent](local_mcp/README.md#wake-downstream-agents-and-send-code-for-review) on a verified breaking change with `team wake`. Run a local check and optionally push a review branch. Use `team receive` to verify the incoming files and commit without switching branches.
- Direct SSH and folder senders can opt into `--brief-bytes`. Upgrade readers first. The original format is still the default.

- Use `discover --all-matches` to include tests matched by name or direct import. SSH receivers also check an optional offer version. The example workers send it with `--echo-version`.
- [Check API changes](local_mcp/README.md#check-compatibility-before-asking-an-agent-to-edit) with `team track --provides` and `--accepts`. A verified, compatible revision can leave downstream work untouched. Upgrade both sides before sharing declarations.
- [Assign one downstream task](local_mcp/README.md#give-a-coding-agent-one-downstream-task) with `team serve NAME TASK`. The agent can skip compatible work or inspect an uncertain contract. After approval with `--allow-adapt --confirm DIGEST`, it can claim a change, recover an eligible interrupted claim and report a freshly verified result.
- Team sync batches SSH reads and writes when both ends support it. Pairing and channel checks still apply.
- [Team handoffs](local_mcp/README.md#team-handoffs) sync selected tasks, replies and check summaries over a paired folder or SSH. A changed upstream revision holds back affected results. A local review stays out of the plan until its inputs change.
- Use `queue list --compact` for a short public list, `queue report --targets` for versioned review IDs and `memory service NAME status --advice` to diagnose a note watcher. Existing output stays unchanged without these options.
- Shorter project instructions use `auto read --facts --compact`. Repeating the original enable command refreshes an unchanged guide Relay owns locally. The previous read formats still work.
- `queue list --pending` filters the refreshed queue. `memory conflicts NAME --compact` lists revisions without note text. Checking pairing status in a new project leaves the workspace and database untouched.

- [Find completion evidence locally](docs/dispatch.md#how-relay-finds-the-files-to-check-next-time). The assistant can track Python edits for a single review. Mixed or unrelated changes still need an explicit file list.
- `memory list --compact` keeps names and revisions while searching the full brief. `queue report --rejections` counts rejection categories. A failed receipt lookup now explains which ID to use.
- The stdio MCP reader rejects duplicate fields, invalid UTF-8 and non-JSON numbers before calling a tool. It continues with the next line.
- [Continue through several sessions](docs/dispatch.md#continue-more-than-once). A local review can be waiting, uncertain, ready for review or completed. A change to the files recorded at completion prompts another check.
- Qwen4 now gets a shorter review prompt. When a reply fails validation, the queue can show a category without retaining rejected text. The same safety rules apply.
- Fixed test discovery for Python package entry points and a rounding error at the 90% recall boundary. `serve` and `inbox` now reject invalid agent labels before opening the project.
- [Resume a split or revised review](docs/dispatch.md#continue-after-a-task-changes) in a new session. Relay keeps the active replies together on the sender, including late replies to the original request. Saving a retry never sends another copy.
- Use `read TASK --before VERSION` for older history. `create` now rejects malformed JSON and duplicate fields before opening the workspace. `check` rejects an empty or malformed `--expect` digest.
- [Set up Qwen4 on Spark from a Mac](INSTALL.md#set-up-qwen4-on-spark-from-your-mac) with `--pair spark --setup-qwen4`. The separate receiver leaves existing workers in place. Model inference requires a test or a separately approved task.
- An automatic local checkpoint for a queued task now lets a fresh agent [find the matching reply](docs/dispatch.md) without receiving other reviews or asking for a task ID.

- Relay now has its own [repository](https://github.com/ChaoTalks/Relay). Follow the [installation guide](INSTALL.md) to install it from a checkout and verify the CLI, MCP reader and local reply.
- Apps with permission to save an existing, user-visible result can [pass it to Relay](local_mcp/README.md#reuse-a-finished-result) with `auto save --expect PIN --conclusion`. It can create a note or update one in the same conclusion format.
- Enable [automatic handoff](INSTALL.md#automatic-handoff) for Codex or Claude Code with `auto on`. Project instructions ask the agent to check the current note and save meaningful progress before replying. Use `auto status` to check or `auto off` to disable it without deleting the note. Automatic updates to a synced note need separate permission.
- The updated instructions ask agents to save findings from read-only reviews and check the saved revision. `auto read --facts` returns only context and evidence from the brief. Plain `auto read`, `continue` and sync keep the full note.
- Manual handoff remains available through the project skill. `pause` saves the project’s `relay-current` note and `continue` reads it locally.
- [Read a single field and check the files](local_mcp/README.md#read-one-field-and-check-the-files) with the new `lazy` and `validity` options. Enable `gate` to hold off when several notes fit. Each option defaults to off.
- [Find saved notes by task or keywords](local_mcp/README.md#find-a-note-when-you-forget-its-name) with `memory recall`. Enable it per project on each computer with `memory intelligence on`. By default, results omit note text.
- The [shared folder guide](local_mcp/README.md#sync-one-note-across-computers) now covers Syncthing. Use `memory service NAME status` to check the last sync state and how recent the report is.
- [Pair a note once](local_mcp/README.md#pair-once-and-keep-syncing-after-login) with `memory pair`. Use `memory sync NAME --paired` to reuse the connection. Installed projects can opt into background sync at login with `memory service NAME enable`.
- Use `memory compare NAME --task TASK` to see which fields changed before saving. The result omits the note text.
- [Sync one named note](local_mcp/README.md#sync-one-note-across-computers) through a shared folder or SSH. Add `--watch` to exchange saved updates while you work. If both copies changed offline, compare them before choosing a version.
- Save, search, export and resume [working notes](local_mcp/README.md#take-a-task-to-another-computer) with `memory`. Imports leave existing tasks alone. If two computers edit the same revision independently, Relay keeps the local copy and reports the conflict.
- [Find existing pytest checks](local_mcp/README.md#find-existing-pytest-checks) with `discover` for source files or a task. Preview the selection first. An explicit `--run` runs the selected tests without creating a verification receipt.
- Desktop resume commands now accept task IDs beginning with a dash. The MCP connection check rejects boolean, floating-point and out-of-order reply IDs.
- Direct SSH and paired devices enforce the same destination limits. A worker must explicitly confirm fresh generation before the planner waives the next load allowance.
- Both shared-folder writers use the same reply publisher. File imports and direct replies now share content checks while preserving their whitespace rules.
- [Choose numeric cases locally](docs/dispatch.md#check-numeric-test-cases) with `queue cases` or check the expected outputs of a specific reply with `queue rows --resolve`. Both use a trusted table on stdin and leave the queue unchanged.
- `queue list` marks replies stale when their device binding is replaced or forgotten, including replies that arrived after a timeout.
- `work_read` no longer repeats the current version in history when the `before` cursor is ahead of it.
- Local writers now check the [shared folder limit](docs/folder.md#choose-a-folder-carefully) before adding a brief or reply. The lock coordinates writers on one machine only.
- `queue report` rejects review records with missing IDs or inconsistent routes. With `--from-plan`, it also checks the time reserved per review job, even when several jobs refer to the same reply.
- `queue receipt` and `queue rows` can read valid late replies before the queue refreshes. Both check the local device binding, including when reading numeric results.

- Read the brief and its reply together with `queue receipt TASK` or `queue receipt --test-device NAME`. Both lookups work offline and leave the queue unchanged.

- [Pair a trusted worker during installation](INSTALL.md#test-a-paired-worker) with `--pair NAME`. Add `--test-handoff` to try a fixed arithmetic question once. Repeating the command checks the same task without sending it again.

- New workspaces create a private Git ignore file even under `umask 0002`, so device checks work after a task is created from source.
- The offline installer now includes English and Simplified Chinese editions of every user guide, including [local MCP](local_mcp/README.md), [shared folders](docs/folder.md), [HTTP](docs/connector.md), [SSH](docs/ssh.md), [device pairing](docs/devices.md) and [queue dispatch](docs/dispatch.md).
- `doctor` checks the installed launcher as well as the MCP and reply paths. A missing installation-time Python environment now fails the check.
- Use `queue plan --load-per-job` for one-shot workers. Planning and dispatch then budget a model load for each job.
- Pass the full `queue plan --execute` result to `queue report --from-plan`. The report separates elapsed time, review reservations, budget overruns and unfinished counts. Add `--inference` for token totals.
- The one-shot Qwen example marks each generation as fresh and cold so reports can count it.
- Queue results retain usage from a valid worker response when the answer fails import. The rejected text stays out of the workspace.
- Worker timings and token counts accept integers from 0 through 2,147,483,647. Offline reports skip invalid counters individually.
- Use `queue window` to estimate how much longer to wait for a batch while meeting the deadline and saving time after review. It uses only the supplied numbers and never dispatches work.
- Use `queue report --inference` to count fresh input and output tokens and inspect warm round-trip P50 and P95. Replayed replies are excluded from these figures.
- Use `queue plan --explain` to see the batch size that fits the deadline and the per-job review budget that would still save time. The option leaves dispatch decisions unchanged.
- Install a separate Qwen test-data receiver with `worker --regression-json`. It uses constrained decoding for compact integer rows and leaves the free-text worker unchanged.
- Check a version-pinned reply with `queue rows TASK --widths 3,3,4,4`. This read-only operation validates the wire format and row shape. Check coverage and expected values separately.

## 0.6.0 (Preview)

- Use `queue plan` to compare local work with remote handoff costs, including model startup and review. Add `--execute` to send only an eligible, approved batch when the estimate favors handoff.
- Use `queue report` to identify receipts that need independent review.

## 0.5.0 (Preview)

- Install from a single offline Python archive or a source checkout. Project skills are available for Codex and Claude Code, with a command-line entry point for other clients.
- Check scoped MCP reads and a reply round trip during installation. Protect user changes on repeat installation and removal.
- Pair an existing trusted SSH target by name and verify its worker before use. The optional receiver installer uses local model weights and an existing vLLM environment.
- Queue approved versions for bounded processing. Keep private tasks local and flag conflicting replies for independent review.

## 0.4.0 (Preview)

### Added

- Use `peer --changes` to poll for new and removed offer IDs in a single session. A client that already holds an explicitly selected base can request a verified text delta.
- Keep one Qwen engine available for a short burst of reviews with an optional, idle-expiring Unix socket worker. Replays use a session-bound receipt. New offer IDs request independent inference.
- Review a single task version through a local HTTP MCP bridge or a dedicated exchange folder. Both reviewer interfaces default to read-only access.
- Use the reviewer-side MCP server to read a brief and, with explicit permission, queue a reply. A bounded folder watcher can collect it for Codex without copying text between apps.
- Use a separate [SSH handoff](docs/ssh.md) for a preconfigured remote host.
- Check and revoke offers from the source workspace. Replaying an identical reply returns the original receipt. A different second reply cannot overwrite it.
- Run Relay as `relay-space` or directly from source. Runtime and source ZIPs include the desktop page, guides and MIT license.

### Boundaries

- Imported replies are untrusted suggestions. They never approve or edit the source task.
- Folder delivery depends on the selected sync service and a running client. Relay cannot wake a suspended agent. Local protocol checks do not establish compatibility with a particular cloud connector.
