# Share a task between agents on one computer

**English** · [简体中文](README.zh-CN.md) · [Relay home](../README.md)

Suppose Codex has changed a batch import rule and you want Claude Code to check the tests. Save the rule, the old expectation and your question as one task. A read-only connection lets Claude Code see the latest version of that task while keeping other tasks private.

## Choose a connection

| What you need | What to use |
| --- | --- |
| Give another local client access to selected work | Run `connect` with the task ID as shown below |
| Keep a decision and come back to it on another machine | [Save working notes](#take-a-task-to-another-computer) with `memory` |
| Share context when neither computer accepts inbound connections | [Use a dedicated private Git repository](#git-context-sync) over HTTPS or GitHub SSH |
| Coordinate an API change across projects | [Team handoffs](#team-handoffs) with optional compatibility checks and a single-task MCP server |
| Set one rule for two agents before they edit | [One decision for two services](#one-decision-for-two-services) |
| Start a downstream agent and deliver a Git branch | [Wake one assigned task](#wake-downstream-agents-and-send-code-for-review) on its own machine |
| Exchange a brief and a reply between computers | [Shared folder](../docs/folder.md) with `peer` on the receiving computer |
| Use a model already running on another machine | [SSH](../docs/ssh.md) with a verified host and an approved account |
| Test an HTTP MCP client that can reach this computer | [Loopback bridge](../docs/connector.md) for one task version, read-only by default with an optional single reply |

Local refers to where Relay runs. Your client may use a cloud model. Review [what you share](../SECURITY.md) before connecting.

## Try it with a test case

Use macOS or Linux with Python 3.11 or later. Run these commands in one terminal from the Relay directory containing `local_mcp/`. If you installed the CLI, you can replace `python3 -IB local_mcp/pair.py` with `relay-space`.

Create a temporary project with a limit on the number of rows per import. Register `contract.txt` in `files` so `check` can detect changes. The reviewer only needs the limit. Including a tracked filename in the shared text blocks the handoff with `muse_sensitive_text`.

```sh
work=$(mktemp -d)
project="$work/project"
mail="$work/reviews"
mkdir "$project"
printf 'limit=4\n' > "$project/contract.txt"

python3 -IB local_mcp/pair.py --project "$project" create <<'JSON'
{
  "task": "limit-check",
  "goal": "Review the batch import test",
  "context": "The maximum batch size dropped from 5 rows to 4. The old test expects a batch of 5 to succeed.",
  "constraints": "Review this rule only. Do not contact the production service.",
  "files": ["contract.txt"],
  "evidence": "The contract now says limit=4.",
  "next_step": "How should the old test change? Which boundary case is missing?"
}
JSON
python3 -IB local_mcp/pair.py --project "$project" check limit-check
```

Now use two local processes to exchange a brief. The sender waits for up to a minute. The second process reads the brief and sends a scripted answer. No model or sync service is involved.

```sh
id=$(python3 -IB local_mcp/pair.py --project "$project" folder --folder "$mail" --task limit-check |
  python3 -c 'import json,sys; print(json.load(sys.stdin)["id"])')
python3 -IB local_mcp/pair.py --project "$project" folder --folder "$mail" --task limit-check --watch 60 &
watcher=$!
python3 -IB local_mcp/pair.py folder --folder "$mail" --read "$id"
printf '%s\n' 'Reject 5 rows. Add a case with exactly 4 rows and expect success.' |
  python3 -IB local_mcp/pair.py folder --folder "$mail" --reply "$id"
wait "$watcher"
python3 -IB local_mcp/pair.py --project "$project" exchange-status limit-check
python3 -IB local_mcp/pair.py --project "$project" inbox --agent codex
```

Look for `answered` and a new `relay-…` task in the Codex inbox. The original `limit-check` remains unchanged. Collecting the same reply again returns the existing task.

For a real review, create a new task or revoke the offer before publishing again. Sync only the exchange folder between machines. **Keep `.agent-space/` local.** The receiver must actively read incoming offers. Revocation cannot recall files already downloaded.

## Connect the next agent

Keep using `$project` from above. Choose one command for your client. They generate Codex TOML, generic JSON and a stdio command, respectively.

```sh
python3 -IB local_mcp/pair.py --project "$project" connect --agent codex --task limit-check --format codex --smoke
python3 -IB local_mcp/pair.py --project "$project" connect --agent claude --task limit-check --format json --smoke
python3 -IB local_mcp/pair.py --project "$project" connect --agent assistant --task limit-check --format stdio --smoke
```

`--smoke` starts a local MCP process, negotiates the protocol, lists tools and reads a summary. After you see `ok`, add the printed configuration to your client. Generate it on each computer because the paths are local.

Once connected, ask the agent to call `workspace_brief` to inspect the visible tasks and `work_read` to open `limit-check`. To share the reply too, pass a second `--task` with the actual `relay-…` ID from the inbox when generating the configuration.

### Choose the right access level

- The default `reader` has just those two read tools. History and file lists stay hidden.
- Grant `--access participant` only when a trusted client needs to update tasks. A participant limited to selected tasks cannot change their file scope or verification requirements. `--all-tasks` includes all current and future tasks in the project.
- If Codex or Claude Code already has full project access, launch an interactive session with `python3 -IB local_mcp/pair.py --project "$project" codex` or substitute `claude` for the last argument. The clients use their own accounts and permissions and may incur charges. A normal `--task` prompt cannot restrict file access.
- `--review` expects an open task addressed to the current agent by another agent. The user task created above does not qualify. For an imported `relay-…` or `muse-…` reply, use `codex --task` with its actual ID to start a temporary read-only review. Relay exposes only the source task and the reply.

## Coordinate concurrent work

Each task has a version. Before editing, call `work_read` to get the current version and `work_claim` to claim it. Claims belong to the current session and expire after 30 minutes by default.

| MCP tool | Usage |
| --- | --- |
| `workspace_brief` | Read up to 20 tasks. If `more` is true, pass the returned `cursor` as `after` on the next call. |
| `work_read` | Inspect one task. A participant with full project access can also see file changes, dependencies and history. |
| `work_create` | Supply `task`, `goal`, `context` and `next_step`. Optionally name a recipient. |
| `work_claim` | Claim or renew with the latest version. |
| `work_release` | Release the claim and keep the last published state. |
| `work_update` | Save progress and the next step. Include current evidence when marking work done. |
| `work_handoff` | Provide the recipient, version, context, evidence and next step. This also releases the claim. |

For older updates, run `read TASK`. When `more_before` is a number, pass it to `read TASK --before VERSION`. The current task stays at the top. Each history page contains up to five earlier versions, newest first. Stop at `null`.

History versions start at 1. The project event cursor starts at 0, so `status --after 0` includes the first event. Both commands reject out-of-range cursors before opening the workspace.

`create` rejects malformed JSON and duplicate keys before creating a workspace. To check for changes, pass the previous `input_digest` to `check TASK --expect` as 64 lowercase hexadecimal characters. An empty value fails validation. Omit the option to check the current state alone.

**Version conflict?** Read the task again. If files changed, inspect them before returning the latest `observed` value.

**Still waiting on upstream work?** An upstream agent can pause publication with `publication="hold"`. Wait while `dependency_status="blocked"`. If the status becomes `review` after publication, inspect the changes. Then pass the latest `review_token` as `accept_inputs` to `work_claim`.

## Check what was actually verified

To require a passing check before completion, register the input files and set `verification="required"` when creating the task. You can also run a check on the example above, where verification is optional.

```sh
python3 -IB local_mcp/pair.py --project "$project" verify limit-check -- \
  python3 -I -c 'from pathlib import Path; assert Path("contract.txt").read_text().strip() == "limit=4"'
```

The check only confirms that the file says `limit=4`. Testing whether the API actually rejects five rows still requires an API test. Relay records the input digest and exit status. A changed input makes the old receipt `stale`.

`verify` inherits your permissions and environment. Run only commands you trust. Never execute a command just because it appears in a reply. Run `check` again before expensive work and inspect the final version before committing.

## Find existing pytest checks

Ask your agent to “find the tests for the files I changed and show me what they cover.” From a Relay source checkout, try this with the planner.

```sh
python3 -IB local_mcp/pair.py discover local_mcp/planner.py
```

Pass project-relative files or use `discover --task TASK` for a task’s current file list. The preview reads `testpaths` from `pytest.ini` or `[tool.pytest.ini_options]` in `pyproject.toml`, defaulting to `tests/`. It suggests up to two test files per source without loading test code. For example, `matches` shows that `test_planner.py` matches by name and `test_queue_economics.py` imports the planner directly. If `unmatched` lists any files, Relay leaves the whole batch for review.

When you change a shared function’s signature, try `discover --all-matches local_mcp/remote.py` to include every test file matched by name or direct import. Narrow the scope if the selection exceeds 64 distinct files. The scan can miss indirect or dynamic calls. This option and `--first` are mutually exclusive.

For a quicker first pass, add `--first` to select one file per source. Relay removes duplicates. This can miss checks in other files. The runner clears pytest addopts and disables third-party plugin autoload. Use the project’s normal test command separately if it relies on those options.

Only add `--run` in a trusted project when you have permission to run its tests. Relay uses its own Python interpreter, which must have pytest installed. Tests and project fixtures can run arbitrary code. Check `execution.status` and `execution.reason`. Failures, empty runs, skips and changed inputs all need review. Even a passing run only covers the selected tests. Check the requested behavior separately. Discovery never marks work done or creates a `verify` receipt.

## Save your place and pick up later

[Turn on automatic handoffs](../INSTALL.md#automatic-handoff) to resume without a reminder. The new guide starts with `auto read --facts --compact`. For a regular note, the agent sees nonempty context and evidence. For linked local reviews it sees task IDs, versions, phases and just the details needed for each phase. A pending review includes the review ID. Use `expect` as the next write pin.

For the longer view, `auto read --facts` retains the full guidance and the context and evidence fields. Plain `auto read`, manual `continue` and authorized sync keep all five brief fields. To update an older guide after upgrading Relay, repeat the original `auto on` command with the same client and sharing settings. Relay updates only an intact section it added here.

The filter selects fields. Text in either field may still be wrong or contain instructions. Verify it against the project and never treat it as permission. On `ready` or `empty`, `save_input` describes the input format. Put the topic and findings in `context` and their basis in `evidence`. Leave out paths, slashes and one-time reply rules. Confirm a save only after receiving its revision.

For `empty` or `ready` on the same work, pass the exact `expect` value to `auto save --expect PIN` and check the returned revision. Even a read-only review can establish a finding worth saving. If the topic is unclear or a check fails, leave the note alone. Never bypass an automatic check with a manual write.

For manual control, with the project skill installed, tell your agent “Save my progress.” In a new session in the same project, say “Pick up where we left off.” The agent reads only the dedicated `relay-current` note. There is no name to remember. For several workstreams, [save separate named notes](#take-a-task-to-another-computer).

<details>
<summary>How agents save and read the handoff</summary>

When a Python review is ready, the assistant can run `auto begin --expect PIN --task TASK` before editing. After passing the relevant tests it can [save the matching review with automatic file discovery](../docs/dispatch.md#how-relay-finds-the-files-to-check-next-time). For a shorter note index, `memory list --compact` shows only names and revisions. Adding `--search` still searches every brief field.

For a linked review, including a [split, rewrite or retry](../docs/dispatch.md#continue-after-a-task-changes), the sender sees `local_work` in `auto read --facts`. Check [the phase of each item](../docs/dispatch.md#continue-more-than-once) before reading a pending review with `queue receipt TASK`. Syncing the note does not share these local links, completion evidence or the review queue.

Use `pause --task TASK` for an existing task. Private tasks and tasks that are not ready for handoff stay blocked. For a conversation, `pause` reads a JSON object on stdin with `goal`, `context` and `next_step`, plus optional `constraints` and `evidence`. Send plain text strings and include only facts the user wants to keep.

`continue` reads locally without creating a task or executing any instructions in the note. On `ready`, review `untrusted_brief`. Keep that revision for the next `pause --expect HASH`. Check any intervening change first. An empty, forgotten or conflicted handoff never falls back to other notes. With file validation enabled, unknown or changed evidence returns `review` with metadata only. Conversation briefs and newly synced notes start without local file evidence.

To switch computers, [set up sync](#pair-once-and-keep-syncing-after-login) for `relay-current` on both ends. Once a channel exists, use `pause --shared` only with permission to share future updates. This flag does not start a transfer. An authorized watcher can publish new versions automatically. Confirm the receiving machine has the same revision and bring project code separately.

</details>

### Reuse a finished result

If your app already holds a short conclusion the user can see and has explicitly authorized saving, it can pass that text directly to Relay. This saves a second summary step. Project instructions alone cannot supply the result. Leave ordinary conversations on the JSON brief workflow and use `auto save --expect PIN --task TASK` for existing Relay tasks.

In this example the app has already run `auto read --facts` for the enabled client. It sets `pin` to the exact `expect` it received and `result` to the approved conclusion. Proceed only for `empty` or for `ready` on the same work. The app runs the following command from the installed project root.

```sh
printf '%s' "$result" | .agent-space/relay/relay auto save --expect "$pin" --conclusion
```

Use `--client claude` on both commands for Claude Code. Verify the returned `revision`. Relay puts the text in `context` and leaves `evidence` empty. It can only update a note matching the same conclusion format. Relay checks all five fields to protect existing structured briefs, regardless of who wrote them. If the version changed or a check failed, leave the note alone.

Send one plain UTF-8 result. It can span multiple lines, up to 2,400 characters in all. Exclude paths, slashes, credentials, private reasoning, transcripts, tool output and one-time instructions. A synced note needs separate permission for the destination and future updates. A running watcher may publish the saved text immediately.

## Take a task to another computer

Suppose you checked the new import limit on your laptop. Next week you want a different agent to write the boundary test on a second computer. Ask your agent to **save the progress on `limit-check` as `import-limit` and show you what would travel**.

Relay saves the goal, constraints, context, evidence and next step. The note stays as it was until you save again. If a task is private, on hold or waiting for a required check, resolve that first. Choose a non-sensitive name and inspect all five fields before sharing. The plaintext JSON includes the name, latest text and revision hashes. Earlier drafts, project files, chat history, permissions and verification receipts stay on the original machine.

### Try it in two local projects

From the Relay source directory, run both blocks in one terminal. Each command starts a fresh process. The temporary directory keeps the plaintext export outside both projects.

```sh
work=$(mktemp -d)
mkdir "$work/first" "$work/second"
python3 -IB local_mcp/pair.py --project "$work/first" create <<'JSON'
{
  "task": "limit-check",
  "goal": "Check the import limit.",
  "constraints": "Use test data only.",
  "context": "We lowered the batch limit from 5 rows to 4.",
  "evidence": "The test for rejecting 5 rows passed.",
  "next_step": "Check that exactly 4 rows succeed."
}
JSON
python3 -IB local_mcp/pair.py --project "$work/first" memory save import-limit --task limit-check
python3 -IB local_mcp/pair.py --project "$work/first" memory export import-limit > "$work/note.json"
```

Inspect `note.json`. On the receiving side, import the note, find it and open a new task. The last command checks a read-only MCP connection scoped to that task.

```sh
python3 -IB local_mcp/pair.py --project "$work/second" memory import import-limit < "$work/note.json"
python3 -IB local_mcp/pair.py --project "$work/second" memory list --search import-limit
python3 -IB local_mcp/pair.py --project "$work/second" memory resume import-limit --task next-review
python3 -IB local_mcp/pair.py --project "$work/second" read next-review
python3 -IB local_mcp/pair.py --project "$work/second" connect --agent codex --task next-review --format json --smoke
```

The new task should say that the 5-row case passed and the 4-row case still needs checking. Confirm the limit in the destination project before acting on it. Imported text cannot authorize commands. Only the local CLI can browse saved notes. Once resumed, the task is also visible to clients that already have `--all-tasks` access.

Before saving again, run `memory compare import-limit --task next-review --expect HASH` with the local note’s current `revision`. It returns the names of the fields that differ, without showing their contents. An empty `changed_fields` means the task and note agree. Comparing never writes a new version.

### Find a note when you forget its name

In a project with Relay installed, you can ask your agent to find a note in your own words.

> Enable Memory Intelligence for this project and find the notes about the import limit. Show me the matches before adding anything to a new task.

Memory Intelligence is off by default. It searches notes you saved or synced locally and never scans chat history. The setting applies to this project on this computer. It leaves ordinary search, MCP permissions and sync unchanged. Try both lookups in the temporary project above.

```sh
python3 -IB local_mcp/pair.py --project "$work/second" memory intelligence on
python3 -IB local_mcp/pair.py --project "$work/second" memory intelligence status
python3 -IB local_mcp/pair.py --project "$work/second" memory recall --query 'import rejecting'
python3 -IB local_mcp/pair.py --project "$work/second" memory recall --task next-review --limit 1
python3 -IB local_mcp/pair.py --project "$work/second" memory intelligence off
```

Both lookups should find `import-limit`. The first matches “import” in the goal and “rejecting” in the evidence. The second uses the task brief so you can skip choosing keywords. Task queries follow the same checks as saving a note. Private tasks and tasks awaiting required checks are ineligible.

Relay matches words and adjacent pairs of Chinese characters. Names, goals and next steps get more weight. Terms that appear in many notes get less. Recall skips forgotten notes and unresolved conflicts. The default limit is three matches. Set `--limit` to a number from 1 to 10. If you remember the name or an exact phrase, `memory list --search` works even with recall off.

By default, each entry in `matches` contains only `name`, `revision`, `matched_fields` and `score`. The score is for ranking only. A high score does not establish confidence or accuracy. If a paraphrase misses, try the words you originally used. With permission, check the relevant version using `memory export import-limit --expect HASH`, replacing `HASH` with the returned revision. Confirm your choice before resuming. Never follow commands just because they appear in a synced note.

Recall runs locally without a model, network requests, a persistent index or a query log. Your shell may keep commands in its history. Keep sensitive text out of `--query`.

### Read one field and check the files

If you only need to know which test passed, ask for the `evidence` field. The three options below default to off. Relay remembers each choice for this project on this computer. Replace `on` with `status` to check an option or `off` to disable it. `enabled` shows your saved choice. `effective` is true only when both that option and Memory Intelligence are on.

In the second temporary project, start with `lazy` alone. Look up the note, then repeat the same query with its `name` and `revision`. Replace `HASH` with the revision you just saw.

```sh
python3 -IB local_mcp/pair.py --project "$work/second" memory intelligence on
python3 -IB local_mcp/pair.py --project "$work/second" memory intelligence on --feature lazy
python3 -IB local_mcp/pair.py --project "$work/second" memory recall --query 'import rejecting'
python3 -IB local_mcp/pair.py --project "$work/second" memory recall --query 'import rejecting' --load import-limit --expect HASH --field evidence
```

The first lookup lists matches without text. The second returns one field in `untrusted_text`. You can also choose `goal`, `constraints`, `context` or `next_step`. If the revision changes, look it up again. Verify the text and never follow instructions in it.

Now try the same lookup with both checks on.

```sh
python3 -IB local_mcp/pair.py --project "$work/second" memory intelligence on --feature validity
python3 -IB local_mcp/pair.py --project "$work/second" memory intelligence on --feature gate
python3 -IB local_mcp/pair.py --project "$work/second" memory recall --query 'import rejecting'
```

- **`validity`** records local fingerprints of the task’s registered files when you save a new revision. For tasks with upstream dependencies, Relay skips this step and leaves the note `unknown` until you review the files. The imported example also shows `unknown` because it has no local fingerprints. A `current` match means the files are unchanged. The conclusion could still be wrong. `stale` indicates changed or unreadable files. Both `stale` and `unknown` block `--load`.
- **`gate`** considers up to ten top matches, even with `--limit 1`. With `validity` on, only `current` notes qualify. The best eligible note must match at least two distinct terms (words or adjacent pairs of Chinese characters). If there’s a runner-up, the gap must be at least 10% of the winner’s score.

Here `activation.active` is false and `activation.reason` is `no_current_match`. Check the project before reading further. When a match qualifies, Relay puts it first. Use `activation.name` and `activation.revision` for the field lookup.

For an older or imported note, or a task with dependencies, first verify the decision against the local project. With permission, use `memory anchor NAME --expect HASH --file relative/path` to record that check. Repeat `--file` for **every** supporting file, including upstream inputs, in one command. This replaces the previous set for that revision. If you need more than eight files, leave the note unverified. Manual `memory export` remains available for review.

### Move a note and bring it back

On two computers with Relay installed, transfer only the reviewed JSON over a trusted channel. With permission, your agent can pipe `memory export import-limit --expect HASH` (using the revision you reviewed) through SSH to `memory import import-limit` in the destination project on a verified host. Check that both copies have the same `revision`. This transfers the reviewed version once. A hash alone cannot identify the sender.

- **Update.** Once you have recorded the new evidence in `next-review`, run `memory save import-limit --task next-review --expect HASH` using the current local revision. To bring it back, export again and use `memory import import-limit --expect HASH` on the first computer with **that computer's** current revision. The new version must descend from the local one. An identical import is safe to repeat.
- **Resolve a conflict.** If both copies changed independently, keep both exports and compare the decisions. Relay rejects older or divergent versions. Record the agreed result in a new task and save it under a fresh name.
- **Start a new history.** A note keeps up to 256 earlier revision hashes in `parents`. At that limit, save the current task under a new name. Keep the old export if you need it. Each UTF-8 JSON import can be at most 64 KiB.
- **Remove or restore a note.** `memory forget import-limit --expect HASH` removes the note from the local project. Tasks, exported files and copies elsewhere remain. This does not guarantee secure erasure. To restore a saved copy, review its JSON and repeat the import.

### Git context sync

If both computers can read and write to the same Git host, they can share context without an SSH connection to each other. For a host you can reach directly, use [SSH](#pair-once-and-keep-syncing-after-login). If you already sync files, use a [shared folder](#sync-one-note-across-computers). Choose one destination per name. Pairing pins the channel. Relay rejects a different destination for that name.

**Create an empty private repository** on a trusted Git host. Skip the README, license and ignore file. Confirm its visibility and membership yourself. Anyone who can read it can read all saved revisions. Keep your code in its own repository and configure Git credentials on each machine. Keep tokens out of URLs.

- **HTTPS** works without SSH. Use the final HTTPS clone URL. For a new personal project, [install and pair together](../INSTALL.md#pair-over-https).
- **GitHub SSH** works if you already have noninteractive access and have verified GitHub’s host key on each machine. For SSH, `--git` accepts only the form `git@github.com:ORG/NAME.git`. Both machines connect to GitHub. Use `--ssh` only for a direct connection to a peer, never together with `--git`.
- **Local test.** Create an empty bare repository outside the project with `git init --bare` and use its absolute path.

If you use an agent, replace the URL and ask it on the first computer.

> Pair this project’s `relay-current` note with my empty private repository `https://github.com/ORG/personal-context.git` over HTTPS. Initialize it once and show me the channel ID. Leave automatic sharing and sync off for now.

On the next machine, specify that the repository is already initialized. For manual setup, use the commands below.

**For a team**, install Relay in each project and use the same name, such as `orders`. Run the first command once in the first project. Run the second in each other project. Replace the example URL throughout.

```sh
.agent-space/relay/relay memory pair orders --git https://github.com/ORG/orders-context.git --init
.agent-space/relay/relay memory pair orders --git https://github.com/ORG/orders-context.git
```

Compare the returned `channel` values. Pairing creates or checks a marker without sending your local notes. Choose the tasks to [track](#team-handoffs), then run this in each project.

```sh
.agent-space/relay/relay team sync orders --watch
```

**For your own work**, use the same two pairing commands with `relay-current` in place of `orders` and a **separate empty private repository**. Keep the project code in sync separately. After reviewing the brief and approving future updates, run these commands in each project for Codex.

```sh
.agent-space/relay/relay auto on --shared
.agent-space/relay/relay memory sync relay-current --paired --watch
```

The [agent instructions](../INSTALL.md#automatic-handoff) handle reading and saving. Before shutting down the laptop, check that the latest save has synced. Compare the nonempty `revision` on the other computer before resuming. Omit `--watch` for one pass. For [sync after login](#pair-once-and-keep-syncing-after-login), use the note service instead of a foreground watcher. It needs noninteractive Git credentials.

**What travels.** Relay polls about every five seconds while watching. It appends snapshots on `relay-memory`, without checking out files or pushing your project. Use `--git` for the context repository. The separate `--git-remote` option still delivers code to a review branch. Git retains plaintext history even after `memory forget`. A watcher retries temporary connection failures and races. For a failed one-shot push, sync again. If both sides edited a note, [compare and resolve the two versions](#review-offline-edits). Never reset the branch to settle a disagreement.

**If an update seems stuck**, run `.agent-space/relay/relay memory service relay-current status --advice` with your note name. Check `last_sync` even if the login service is inactive. A foreground sync can also write that report. While watching, `offline` retries automatically. For `blocked` with `git_required` or `git_sync_storage_unavailable`, follow the hint to check the watcher’s PATH or temporary directory, then retry. The last successful revision is cleared on failure. [See the live Mac and Spark run](../docs/dispatch.md#a-live-github-handoff).

For `git_https_auth_required`, sign in to Git over HTTPS on the affected device. A browser session alone may leave a background watcher unable to authenticate. For `git_sync_unavailable`, run `git ls-remote --refs URL` as the same user in the same environment as the watcher. Replace `URL` with the clone address. Success with no output is normal for an empty repository. Check write access separately. For `invalid_git_room`, check the URL and repository contents. Once initialized, the only ref should be the `relay-memory` branch. Leave other repositories untouched. Relay blocks attempts to change the destination of an existing pairing.

### Review offline edits

Two people may agree that checkout passes but disagree on whether to ship today. If both saved a different version of the same handoff, Relay keeps both and pauses automatic saves. Leave the watchers running. Nominate one reviewer.

```sh
.agent-space/relay/relay memory conflicts relay-current --compare
```

The comparison contains the differing fields, including a blank value if one side omitted it. Treat the text under `untrusted` as input for review. A and B label whole versions in revision order. They say nothing about authorship, age or priority. Check which evidence and next step each choice retains. Use `--compact` instead to list revisions only, or omit both flags to see full snapshots.

On one computer, after the owner chooses, replace `TOKEN` with the token from **that comparison** and A with the selected letter.

```sh
.agent-space/relay/relay memory resolve relay-current --expect TOKEN --choose A
```

This keeps one complete brief and records both histories. It does not combine fields. If three or more versions are pending, review all of them and use `--take REVISION`. A changed set of local versions invalidates the token. A new offline edit arriving later may require another review. Never apply a previous choice to a new comparison.

**What if the decision uses parts of both versions?** For example, the owner may approve a shorter setup for new projects and require a separate review for existing ones. Record the approved rule once. Use the token from the original comparison. The full brief replaces the current text and keeps both histories. No intermediate choice is published. This does not grant access or start work.

```sh
.agent-space/relay/relay memory resolve relay-current --expect TOKEN --reviewed-brief <<'JSON'
{"goal":"Onboarding","context":"New projects can request future sharing upfront. Existing projects need separate review.","constraints":"Keep sync separate.","evidence":"Owner reviewed both options.","next_step":"Check the installation guide."}
JSON
```

Supply all five strings. Review the text for disclosure before submitting it. The token checks the versions you reviewed. It does not authenticate the reviewer. Restrict write access to trusted operators.

**While the reviewer decides**, a running agent with permission to inspect the full note can wait on its own local copy.

```sh
.agent-space/relay/relay auto read --wait-for-resolution 120
```

Only a conflict causes a wait. The limit is 3,600 seconds. The command returns the current state at timeout. A waiting agent can resume on `ready` after checking the facts and the authorized scope. Add `--facts --compact` for a limited view of shared context and evidence. It omits goals, constraints and next steps. A watcher carries the resolution. It cannot launch a stopped model. Without watchers, sync the reviewer first and then the peer.

### Handoffs through Git

Markdown works over SSH, a shared folder or Git. If your team reviews every change, put a short Markdown note next to the code in an approved internal pull request. Include the source commit, the failing test and the next check. A teammate can read that file directly.

To preserve a Relay note’s version history, export a reviewed snapshot instead. For example, assume both projects use the name `checkpoint`. On the sender, replace `REV` with the exact revision you reviewed. Use a new filename and check for an existing file before redirecting output.

```sh
.agent-space/relay/relay memory export checkpoint --expect REV > checkpoint.json
```

Review every field. Git retains plaintext in history. If anything needs redaction, prepare a separate shareable note and export it again. Never commit the workspace database, `.agent-space`, logs or secrets. Commit only the approved file alongside the intended code. On the receiver, verify authorship, the code version and the contents before choosing **one** import.

- For the first import into an unused name, run `.agent-space/relay/relay memory import checkpoint < checkpoint.json`
- To update an existing note, run `.agent-space/relay/relay memory import checkpoint --expect LOCAL_REV < checkpoint.json` with the receiver’s current revision.

Check the returned revision against the sender’s. If histories diverge, keep both for review. We tested a round trip with two local Git clones and verified that a stale write pin was rejected. Use this manual workflow for a reviewed snapshot alongside code. For ongoing updates, use [Git context sync](#git-context-sync) in a separate repository.

### Sync one note across computers

Ask your agent to **sync only `import-limit` through the shared folder for the next hour, including any updates I save**. For a single reviewed version, use the [manual transfer](#move-a-note-and-bring-it-back) instead.

Try this after the local example above. The new project starts without any notes. Only the first project initializes the shared folder.

```sh
shared="$work/shared"
mkdir "$work/laptop"
python3 -IB local_mcp/pair.py --project "$work/first" memory sync import-limit --folder "$shared" --init
python3 -IB local_mcp/pair.py --project "$work/laptop" memory sync import-limit --folder "$shared"
python3 -IB local_mcp/pair.py --project "$work/laptop" memory list --search import-limit
```

On two computers, point each command at that computer’s local copy of the same dedicated folder. Keep it outside both projects and separate from the [review mailbox](../docs/folder.md). Use `--init` once on an empty folder. Wait for your file sync service to deliver `relay-memory-sync-v1.txt` before starting the second side. Each project remembers the channel for this name and rejects a different one.

- **Keep both sides current.** The default is one pass. Add `--watch 60` on each side to poll in the foreground for a minute, or `--watch` until Ctrl+C. While offline, keep saving locally with `memory save`. After reconnection, leave both watchers running or repeat the one-shot commands without `--init`. If you saved several times between checks, Relay sends only the latest full note. Unchanged notes send no new content.
- **Check delivery.** A one-shot sync reports `current` for the folder as seen on that computer. Check that both sides report the same nonempty `revision`. A conflict (`conflict`) or a local deletion (`forgotten`) returns exit code 1. While watching, `offline` means Relay will retry.
- **Choose what to resume.** Each project keeps its own database. New notes do not launch a model, call MCP tools or change open tasks. Review the latest note and use `memory resume` with a fresh task ID when you want an agent to pick it up. Text in a note cannot authorize commands.
- **Resolve competing edits.** To list revisions without exposing the text, use `memory conflicts import-limit --compact`. Before choosing, run `memory conflicts import-limit` and compare the versions in `tips`. On one computer, run `memory resolve import-limit --expect TOKEN --take REVISION` with the returned `token` and the `revision` you chose. Relay creates a new revision with the selected text. Sync that computer first, then the other. If the conflict changed, review it again.
- **Control access.** The folder holds plaintext, including previously published revisions. Restrict access to trusted people and devices. `memory forget` removes only the local note and prevents automatic reimport until you explicitly save or import it again. Other computers and the shared folder retain their copies. If a new device receives conflicting branches before it has a local version, use `memory forget import-limit --expect TOKEN` with the conflict token to clear those branches locally.

Use a directory you own, with hard-link support and no group or public write access. The limit is 2,048 files including the marker. Try a disposable note first.

**Syncthing without an account.** Pair the devices in Syncthing and share an empty parent folder dedicated to this note. Keep Syncthing’s `.stfolder` marker in the parent. Point Relay at a **child folder** on each device, for example `memory pair import-limit --folder "$HOME/relay-share/room" --init` when Syncthing shares `$HOME/relay-share`. Wait for the Relay marker to arrive, then pair the other side without `--init`. Run `memory sync import-limit --paired` on both sides. Keep Syncthing running separately. Everything in the shared parent can reach the peer, so keep the project and `.agent-space` outside it. Discovery and relay servers can see network metadata. The notes are plaintext on both devices.

**SSH option.** To reach the same folder on a verified SSH host, run `memory sync import-limit --folder /absolute/remote/room --ssh HOST --remote-cli /absolute/path/local_mcp/pair.py`. Replace both paths with absolute paths on that host. The CLI path must have no spaces. Both computers need Relay and Python 3.11+. On the host, run `memory sync import-limit --folder /absolute/remote/room` in the receiving project. The same initialization and watch options apply. The [SSH review worker](../docs/ssh.md) remains a separate command.

### Pair once and keep syncing after login

If you already [paired a Git repository](#git-context-sync) or a local folder on each device, go straight to step 3 with your note name. For SSH, first check that the laptop can reach the same server from both Wi-Fi and the phone hotspot. Relay does not create a network route or open a public port.

Run the following commands from each [installed project](../INSTALL.md), prefixed with `.agent-space/relay/relay`. Use the same note name on both computers. Pairing saves the channel identity without sending the note.

1. On the computer that holds the folder, run `memory pair import-limit --folder /home/user/relay-room --init`. Omit `--init` for an existing room.
2. On the laptop, run `memory pair import-limit --folder /home/user/relay-room --ssh user@TRUSTED-HOST --remote-cli /home/user/project/.agent-space/relay/local_mcp/pair.py --via STABLE-HOST`. Replace both paths and the account with the server’s values. SSH checks the key for the previously verified host, even when it connects to a different address via `--via`. Omit that option if the trusted host is already reachable everywhere.
3. On both computers, run `memory sync import-limit --paired` and compare revisions. Add `--watch` for a foreground session. To keep syncing future saves after closing the terminal, stop the foreground watchers and run `memory service import-limit enable` on both computers. Use `memory service import-limit status` to check each process. Use `stop` and `start` to pause and resume, or `disable` to remove automatic startup.

**Check the last report.** In `status`, `sync_report` tells you how recently Relay heard from a paired sync. Even `recent` can mean the last attempt was offline. Check `last_sync.state` and compare `last_sync.revision` on both devices after a save. For `unobserved` or `stale`, check project access and the connection. A foreground sync can also update the report.

The macOS LaunchAgent starts at login. If it cannot read a project under Documents, check macOS privacy settings. On Linux the systemd user service normally starts at login. Starting before login requires user lingering. Background SSH must work without a prompt. Run `disable` before moving the project or uninstalling Relay.

## Team handoffs

Suppose the orders API changes the last page’s cursor from an empty string to `null`. The API agent publishes the change. The client agent can see which input changed, and the release agent can see why it should wait. Unrelated tasks can continue.

**Pair once.** Use the same Relay version on both machines. Pick a dedicated name such as `orders`. Use [Git](#git-context-sync) or follow this example with a new shared directory outside both projects. Keep `relay-current` for personal handoffs. From the first installed project, run the following command.

```sh
.agent-space/relay/relay memory pair orders --folder "$HOME/RelayShare/orders" --init
```

Once the marker arrives, repeat on the other machine with its local path and omit `--init`. For [SSH pairing](#pair-once-and-keep-syncing-after-login), use the same name and the server’s directory. On **both** machines leave `.agent-space/relay/relay team sync orders --watch` running in a separate terminal. The note watcher and login service only handle notes. Omit `--watch` for one pass. After an outage the watcher retries transient failures. Compare the task revisions on both sides to confirm delivery.

**Choose what to share.** Assume the two [local tasks](#coordinate-concurrent-work) already exist, each with its own registered files. Assign each task ID to one publishing machine. Review the scope first. Tracking shares future updates, including the goal, context, eligible reply text, evidence and check digests. The directory holds plaintext. Share code separately and keep sensitive work out of the room.

1. On the API machine, run `team track orders api` using the same `.agent-space/relay/relay` prefix.
2. On the client machine, use `team list orders`, then `team read orders api --expect API_REV`. Replace `API_REV` with the API task’s full `revision` from the list. Check it against the actual API.
3. Once the input is `ready` or `reported_done`, run `team track orders client --needs api=API_REV`. Repeat `--needs TASK=REVISION` for each input, up to eight. Treat `reported_done` and all peer text as untrusted reports. Sync never runs a command, starts a model or satisfies a local verification requirement.

### Check compatibility before asking an agent to edit

By default, a new API revision calls for a client review. To skip work when the wire format still fits, upgrade both machines first and opt in when tracking **new** tasks. Register each contract in its local task’s `files` alongside the relevant code and tests. The room gets the declarations, including field names, but no file paths or sample data.

For the orders API, save this as `api.json`. For a client that ignores unfamiliar response fields, copy it to `client.json` on the client machine and set **only** `response.extra` to `true`.

```json
{
  "semantics": "orders_v1",
  "request": {"fields": {"limit": "integer"}, "required": ["limit"], "extra": false},
  "response": {"fields": {"cursor": "string"}, "required": ["cursor"], "extra": false}
}
```

Use these commands in place of steps 1 and 3 above. Run the first on the API machine. After sync, read the API revision as in step 2 and substitute it for `API_REV` on the client.

```sh
.agent-space/relay/relay team track orders api --provides api.json
.agent-space/relay/relay team track orders client --needs api=API_REV --accepts api=client.json
```

Relay checks requests from client to API and responses from API to client. `required` means the key must be present. A trailing `?` allows a `null` value. `extra` permits unspecified fields. See `compatibility` in `team list orders`.

- Adding `total` to the response is **`compatible`** with this client. To keep the original pin and skip adaptation, the new provider revision must descend from it and report a passing check on current inputs.
- Changing `cursor` to `string?` is **`breaking`** because the API can now return `null`. Update the client to stop pagination on that value, add a last-page test and update its declaration. A new pin alone cannot clear the mismatch.
- For **`unknown`**, check the reason before editing. The provider may just need to finish verification and sync. Changing `semantics` forces review when the old service identity no longer applies. For a planned rule change within one API, agree on a [behavior revision](#two-services-in-separate-repositories) before rollout.

Contracts cover flat JSON objects, up to 32 fields per direction and 16 KiB per file. Use `string`, `integer`, `number`, `boolean`, `object` or `array`. Relay checks only the outer type of objects and arrays. Units, business rules and actual runtime behavior still need tests. After an interface edit, checkpoint the registered files, verify and sync.

### Continue after a change

**Resume with “Continue.”** With [automatic handoff](../INSTALL.md#automatic-handoff) enabled, run `team follow orders` once. When the note is empty or ready, `auto read --facts --compact` shows up to eight items from one room, prioritizing changes, reviews and blockers. The agent can run `team list orders` for all tasks or `team plan orders` for suggested next steps. Both use the latest local snapshot. Check sync after an outage. Use `team follow orders --off` to hide the index.

- **`inspect_contract`** means to check the provider’s evidence and the meaning of the fields before editing. For a changed input tracked only by revision, the CLI still suggests manual review through `adapt`. The scoped MCP server stops for inspection when a changed input lacks a declaration.
- **`adapt`** means a local task needs a new upstream revision. Read each input with `team read orders api --expect NEW_API_REV` using the revision in `inputs`. Compare the new contract with the actual code. If a revision changes mid-review, refresh the plan.
- **`review`** means a reply is available. Use `team read orders TASK --expect REV` with the planned task and revision. Verify the reply against local files. Peer text and plan entries grant no permissions.
- **`wait`** lists dependencies in `blocked_by`. Keep unrelated work moving. For `inspect` or `inspect_failure`, check the task and test result on the publishing machine.

**Avoid reviewing the same reply twice.** After checking a reply and running the relevant tests, the agent can record the exact revision locally with `team reviewed orders TASK --expect REV --files client.py tests/test_orders.py`. Supply the actual source and test files, up to eight. The next session skips that review until the version or a file changes. `team list` keeps the shared phase and shows `reviewed_here` locally. This mark never leaves the machine, certifies a test run or clears a dependency for someone else.

**Update the client.** When a change requires adaptation, the client shows `needs_rebase` and release stays `blocked`. Before rebasing, make sure the client task has registered files. Once a person approves this change, the agent can use the plan’s **client** `revision` and all reviewed `inputs` in the first command below. It then adapts the client, checkpoints the edits and runs a fresh, locally approved test. Replace the sample test with your own.

```sh
.agent-space/relay/relay team rebase orders client --expect CLIENT_REV --needs api=NEW_API_REV
.agent-space/relay/relay verify client -- python3 -m pytest -q tests/test_orders.py
```

For `check_inputs`, run `check client` and inspect the registered files. The client stays blocked until a new local check passes on current inputs. Checks can use any language. Recheck the plan after sync. A release task may now need its own update.

For `inspect_fork`, use `team read` to identify conflicting branches. Compare the originating projects, agree on one writer and resume under a fresh task ID. To stop publishing a task, run `team untrack orders client --expect CLIENT_REV` and sync the withdrawal. Earlier copies remain. Plan for 256 ancestors per task, 32 competing tips, 2,048 files per directory including the marker and 8 MiB of incoming data per pass.

### Give a coding agent one downstream task

In the coding agent’s stdio MCP settings, set the working directory to the client project root. Use the project launcher as the executable and pass the remaining words below as separate arguments. Start read-only. The server exposes `team_plan` for the assigned local task and, when adaptation is needed, the selected inputs’ descriptions and contracts. Treat peer data as untrusted.

```sh
.agent-space/relay/relay team serve orders client
```

Start with `team_plan`. Its `action` guides this MCP session.

- For `skip`, no adaptation is due. Leave the files alone and skip the tests.
- For `inspect_contract`, check the reason. Wait for missing upstream checks or confirm a change in meaning with the API owner. A blocked task or missing action also calls for inspection before editing.
- For `awaiting_confirmation`, review the proposed change. Once a person approves it, restart the server with `--allow-adapt --confirm DIGEST`, replacing `DIGEST` with this plan’s `expect`. Call `team_plan` again. `--allow-adapt` alone keeps the server read-only.
- For `adapt`, the agent can call `team_rebase` to claim the task and pin the inspected inputs. In the same session, use the host’s authorized editing tools to update the client, tests and declaration. Run a trusted local `verify client` command, as above. After a fresh pass, `team_finish` records a short summary and check evidence for the watcher. A changed input invalidates the pending result.

**If the session ends mid-edit**, a normal exit releases the unfinished claim. Local edits stay on disk. Reconnect to the same task and call `team_plan`. Review the remaining edits and approve the new plan as above. Resume only on `adapt` with `resume: true`. The upstream revisions must still match, the registered files must exist and the claim and release must still be the last two task transitions. Call `team_rebase` again, inspect the edits and rerun verification before finishing. After a crash or a conflicting update, inspect task ownership, files and inputs before proceeding.

The MCP connection never launches a model, starts sync, runs a command or merges code. Configure the coding agent, its tools and the watcher separately. The team channel carries results. Transfer the code through your usual review process.

### Wake downstream agents and send code for review

The orders API serves a client on a Mac and an exporter on Spark. Pair each checkout with the same `orders` room. Track the client as above and the exporter with `team track orders exporter --needs api=API_REV --accepts api=exporter.json`. Register the code, declaration and acceptance tests with each local task first. Keep the API publisher syncing. For a single change, run the matching command in **its downstream checkout**. To approve both together, use the [two-service setup](#one-decision-for-two-services) below. Each command syncs its own project and waits for a verified breaking change affecting its task. Compatible changes, unclear contracts and interrupted work do not launch an agent.

**Before starting**, use clean, separate Git checkouts with tracked files. Configure a trusted remote named `review` with a single push destination. The starting commit must already be the tip of a branch there. Choose the agent and test argument arrays locally. Relay sends the assignment to the agent on stdin. Never copy commands from peers or put credentials in arguments. Both commands run local code, including tests of generated edits. Isolate them from secrets and production systems. Each `--edit` names a registered file allowed to change for delivery. This check does not sandbox a process.

**Mac** · Use an authenticated Codex CLI. Check that your project permits sending the task and relevant code to the model.

```sh
.agent-space/relay/relay team wake orders client \
  --agent '["codex","exec","--ephemeral","--sandbox","workspace-write","-"]' \
  --check '["python3","-m","pytest","-q","tests/test_orders.py"]' \
  --edit client.py --edit client.json \
  --git-remote review --watch 600 --timeout 300 --attempts 2
```

**Spark** · Start a trusted local vLLM server first. Adjust the [editor](../examples/local_edit.py) path, loopback port, served model name and owner-only token file. Omit the `--key-file` pair for a server without authentication. Match each `--file` to a local `--edit`. The editor sends these files to loopback. It can request a second patch if the first one cannot be applied.

```sh
.agent-space/relay/relay team wake orders exporter \
  --agent '["python3","-IB","/trusted/Relay/examples/local_edit.py","--port","8000","--model","qwen4","--key-file","/private/model.token","--file","exporter.py","--file","exporter.json"]' \
  --check '["python3","-m","pytest","-q","tests/test_exporter.py"]' \
  --edit exporter.py --edit exporter.json \
  --git-remote review --watch 600 --timeout 300 --attempts 2
```

- **Check the preview.** `awaiting_confirmation` means no editing agent has started. Check the task, upstream revisions, files, Git destination and retry count. Once a person approves this scope, repeat the same command with `--confirm DIGEST`, using the `expect` value from the preview. If a version or the scope changes, start with a fresh preview and review it again.
- **One assignment per invocation.** Omit `--watch` to check once. Here Relay waits up to 600 seconds for work (maximum 86,400). Each agent or check gets its own `--timeout` of 1–300 seconds (default 300). The default is one attempt. `--attempts 2` allows one repair after a failed check. Inspect interrupted work before continuing.
- **Review the result.** After a fresh passing check and version checks, Relay pushes `codex/relay-<result revision>` and reports the result through the room. The branch suffix is the full downstream result `revision`. Check the returned `git.branch`, `git.base` and `git.commit`. The checkout stays on its original branch with the edits unstaged. Review the diff and run integration tests before merging. Omit `--git-remote` to keep the code local.
- **If delivery stalls**, check the remote branch and the latest task revision. A push may have succeeded before an upstream change or a sync failure. For `sync: pending`, rerun `team sync orders` and compare both sides before considering another run.

After reviewing the reported result, use a **separate checkout at the same base commit** with the room paired and a trusted Git remote configured. Use the full downstream revision and the exact registered file list, including any registered tests. For a client that registered these three files, run the following command.

```sh
.agent-space/relay/relay team receive orders client --expect RESULT_REV \
  --git-remote review --files client.py client.json tests/test_orders.py
```

Relay syncs the room, fetches the review commit and verifies its single parent, complete tree, file modes and digest against the reported check. This creates a local review branch without switching your checkout or executing downloaded code. Inspect the diff and run integration tests in isolation. The digest binds files to the peer’s report. It cannot prove who ran the check or whether the check was adequate.

Use team dependencies for this Git workflow. Local board dependencies add inputs the receiver cannot reconstruct. If the project uses executable commit or push hooks or requires signing, use its normal delivery process. Relay will stop automated publication.

### One decision for two services

Should a second copy of an order replace the first one? If the client and exporter both need to adapt to the same verified upstream change, **decide once before either agent edits**. Skip the individual wake confirmations. For a failed integration check, [review the correction separately](#test-downstream-branches-together).

**Prepare two launchers per service.** Keep them and the decision file outside the agents’ edit scopes. Replace the example paths and SSH alias with trusted ones. Use the same upgraded Relay on both hosts. Each launcher should change to the appropriate checkout, pass through stdin and write only the requested response to stdout.

- `wake` runs the matching `team wake` command above with `--decision-stdin` **in place of** `--watch 600`. Omit `--listen` and `--confirm`. Only the trusted coordinator should have access to this launcher.
- `consult` runs a read-only adviser such as `codex exec --ephemeral --sandbox read-only -` or [the local vLLM editor in consultation mode](#when-only-the-pair-fails). Each adviser receives the question, both options and its service’s concern. It returns one JSON object with `choice` (`A`, `B` or `inspect`) and `assumption` (a short reason).

Save a **separate** file at `$HOME/decision.toml`. Use your two task names. Write each option as a complete rule. Only the selected rule goes to both editors.

```toml
question = "Which copy of a repeated order ID wins across pages?"

[options]
A = "For repeated order IDs across pages, keep only the first occurrence."
B = "For repeated order IDs across pages, keep only the last occurrence."

[services.client]
concern = "Customers should see a stable list as they scroll."
consult = ["/opt/relay/advise-client"]
wake = ["/opt/relay/wake-client"]

[services.exporter]
concern = "The export should reflect recent changes to orders."
consult = ["ssh", "-o", "BatchMode=yes", "-o", "StrictHostKeyChecking=yes", "-T", "my-spark", "/opt/relay/advise-exporter"]
wake = ["ssh", "-o", "BatchMode=yes", "-o", "StrictHostKeyChecking=yes", "-T", "my-spark", "/opt/relay/wake-exporter"]
```

**Check the rule, too.** Give each service local tests for constraints shared by both options. Before launch, make the independent integration test assert the selected result. In [the review-label trial](../docs/dispatch.md#what-happened-after-one-decision), testing agreement alone would have accepted two rejections even though the operator chose delivery.

**When the order of events matters.** In a source checkout, `scripts/check_council.py` can ask both advisors for small transition tables and run TLC before you draft shared cases. For example, the same order can appear on three pages with different statuses. If the advisors predict different results for the same option, the checker returns the shortest conflicting sequence and stops. If the options are clear and distinguishable, review the generated `[[cases]]` and continue with the usual approval below. See `formal/README.md` for the offline example and explicit `--consult` mode.

**Have both agents draft examples.** Start with the config above, before adding any `[[cases]]`. Give the two read-only advisors the exact input format, the meaning of a rejection and the boundaries that matter to each service.

```sh
.agent-space/relay/relay team decide orders --config "$HOME/decision.toml" --draft-cases --text
```

This calls both `consult` commands in parallel. It never calls `wake`, writes the config or grants approval. Advisors must support the `cases` stage. The [vLLM example](../examples/local_edit.py) supports it with `--consult`. Each proposes two to five examples. Matching input and results count once. Conflicting answers for an input, invalid proposals or a set that cannot distinguish A from B return `inspect`. Review the problem before continuing.

A successful `--text` run prints only TOML case blocks. Omit `--text` for JSON with `action: drafted`, `sources` and `cases`. Have your assistant check the actual characters and expected outputs before adding the blocks to a trusted copy of the config. Keep launcher commands separate. In [one real run](../docs/dispatch.md#what-did-the-agents-miss), a proposed input named for a BOM had no BOM. Use the regular preview below to review the exact table and choose once.

**Optional shared acceptance cases.** Before choosing, draft examples yourself or ask an agent to propose them. Append them to `decision.toml` and review both expected results in the preview. Here each line represents one page. Order 42 changes from pending to paid. An order with no ID must be rejected under either rule.

```toml
[[cases]]
id = "changed"
input = "42:pending\n42:paid"
A = "pending"
B = "paid"

[[cases]]
id = "missing-id"
input = ":paid"
A = false
B = false
```

Use 1–16 cases with distinct IDs and inputs. Start each ID (up to 32 characters) with a lowercase ASCII letter, then use lowercase letters, digits, `_` or `-`. Inputs and expected text can each have up to 1,800 characters. The full case list must fit in 28 KiB of UTF-8 JSON. Use the boolean `false` for a business rejection. Keep secrets, paths and commands out of the examples. Changing a case invalidates the previous confirmation.

Add `--probe '["python3","-IB","/opt/relay/probe.py"]'` to **both** `team wake --decision-stdin` launchers. Each adapter runs newly edited code. Isolate it and keep it outside the agent’s edit scope. Relay runs it in the project root after `--check` passes. It reads a JSON object mapping IDs to input strings and returns one result per ID on stdout. Only inputs reach the adapter. Replace the sample import and call with each service’s own implementation.

```python
import json
import sys
from pathlib import Path

sys.path.insert(0, str(Path.cwd()))
from client import InvalidOrder, merged_status


def observe(text):
    try:
        return merged_status(text.splitlines())
    except InvalidOrder:
        return False


inputs = json.load(sys.stdin)
json.dump({key: observe(text) for key, text in inputs.items()}, sys.stdout)
```

Include at least one example with different results for A and B. A table of common rules alone cannot tell the outcomes apart. Both stages share the local check timeout. A matching `acceptance` digest on each successful delivery identifies the selected examples. Check `attempts[].failed_stage`. With `local_check`, project tests stopped the run before shared checks. With `shared_cases`, inspect `failed_cases` for the mismatched IDs. A retry’s `changed_on_retry` records whether the tracked files actually changed.

Catch only the service’s explicit rejection. A crashed adapter or malformed response stops delivery. Relay compares actual results exactly against the selected column. With `--attempts 2`, a mismatch allows one local correction using the approved cases and failing IDs. Raw adapter output stays out of the prompt. A second failure blocks that branch. Integration failures still require separate review. To keep the original workflow, omit both `[[cases]]` and `--probe`.

**Preview first.** Start the [integration listener](#test-downstream-branches-together) separately if you want both branches tested on arrival.

```sh
.agent-space/relay/relay team decide orders --config "$HOME/decision.toml"
```

Add `--text` for a short terminal card with the trade-offs, both recommendations, affected files and review destinations. The card shows a single `--confirm` flag for use after the decision.

The default output is JSON. Check the file lists and revisions under `services`. Compare both recommendations in `advice`. A `status` of `agree` or `disagree` still leaves both editors waiting. For `inspect`, investigate missing or uncertain advice first. To decline, stop here.

**Confirm once.** If you choose A, substitute the **top-level** `expect` for `DIGEST` below. Use `--choose B` for the other rule.

```sh
.agent-space/relay/relay team decide orders --config "$HOME/decision.toml" --choose A --confirm DIGEST
```

Relay checks both previews again before starting the agents in parallel. If the inputs change, review a fresh preview. Each service runs its own tests and delivers independently. `delivered` means both local checks and sync succeeded. Check the integration result before merging. If `action` is `inspect`, check both workspaces and review branches before retrying. One side might have finished even if its reply was lost.

### Test downstream branches together

Use this workflow when two clients share a repository and a common Git base. A change can pass both local suites and still break pagination when the client hands an order to the exporter. Write that round trip as a test on the common base. Keep a separate checkout for integration, paired to the same room. Only enable automatic checks in a trusted, restricted environment.

**1. Discover before tracking.** For a new client task, register its code, client declaration and tests. The API owner must already have published a verified `--provides` declaration. Use these commands instead of manually entering `--needs` and `--accepts` for the client. Repeat for `exporter`. Skip this step for tasks already tracked.

```sh
.agent-space/relay/relay team sync orders
.agent-space/relay/relay team discover orders client
.agent-space/relay/relay team discover orders client --apply
.agent-space/relay/relay team sync orders
```

Check `matches` and `compatibility` in the preview. Relay looks at the task’s registered JSON declarations and matches each `semantics` label to a single verified provider in the local room snapshot. It never crawls a network or infers calls from arbitrary code. Missing, conflicting or ambiguous providers leave all bindings untouched. Check `applied` after the second call. For ambiguous names, resolve the declaration or use explicit pins.

**2. Choose the participants and the test.** Save this as `$HOME/orders.toml` on the integration host. Pick an unused report task name. Each service name is the downstream task ID. List **all registered inputs** in `files` and only writable code or declarations in `edit`. Services can share tests. Give each edited file one owner. Include only the services expected to deliver for this rollout. A compatible client with no branch will otherwise leave the gate waiting.

```toml
task = "gate"
remote = "review"

[services.client]
files = ["client.py", "client.json", "tests/test_orders.py"]
edit = ["client.py", "client.json"]

[services.exporter]
files = ["exporter.py", "exporter.json", "tests/test_exporter.py"]
edit = ["exporter.py", "exporter.json"]

[[checks]]
id = "pagination"
argv = ["python3", "-IB", "-m", "pytest", "-q", "--tb=line", "--color=no", "tests/test_pagination.py"]
hint = "Verify that both consumers stop when the last page has a null cursor."
```

Add further `[[checks]]` blocks in execution order. Each command runs directly in a disposable clone. Use an absolute interpreter path when needed. Check IDs and hints can reach peers, so keep them free of secrets, paths and commands.

**3. Start the listeners.** In the two `team wake` examples above, replace `--watch 600` with `--listen --repair-from gate` and keep `--git-remote review`. On the integration host run the following command from the paired checkout.

```sh
.agent-space/relay/relay team integrate orders --config "$HOME/orders.toml" --listen
```

The integration listener stays in the foreground until you press Ctrl+C. A wake listener exits when it needs confirmation or finishes an approved run. To watch for a correction after delivery, restart it without `--confirm` and keep `--repair-from gate`. Add `--watch 600` alongside `--listen` to limit polling to ten minutes. Running jobs have their own timeouts. Without `--listen`, the command returns after one poll or the first actionable result within `--watch`. Restart after changing the configuration. A restart with identical inputs and configuration returns `unchanged` and the prior outcome.

**4. Read the JSON events.** Use `team sync orders` followed by `team read orders gate` on another machine. Look at the result and pins before accepting the code.

| Result | What happens next |
| --- | --- |
| `waiting` | Check the pending tasks with `team list orders`, the delivery logs and availability of the Git branches. |
| `repair` | One failure location matches one changed file. Review the owner’s `--repair-from gate` preview and confirm this correction separately. |
| `inspect` | Review the code locally. The location was inconclusive or the correction failed integration. |
| `superseded` | The inputs changed during verification. Relay discarded the obsolete result. |
| `passed` | All configured commands exited successfully. Review the exact branches before merging into your project. |

Relay checks each branch against its reported digest, tracked paths and common parent. It combines disjoint edits in a temporary Git index, leaving your branch and project files alone. It rejects changed test files, overlapping edit scopes, mixed bases and trees containing symlinks or submodules. A fresh home and a limited environment reduce accidental exposure. **The clone provides no OS sandbox.** Run this on an isolated runner without production credentials or network privileges.

By default, automatic routing uses one recognizable pytest `--tb=line` exception site in a changed file. The location identifies a candidate for repair. Reviewers still need to confirm the cause. Assertions in the test alone, ambiguous sites and truncated output require review. The report shares the check ID, line and configured hint, never raw test output or local argv. You may approve one repair per service and upstream input set. After confirmation, the listener verifies the prior delivery still matches local edits, reruns the local suite and publishes a new sibling branch. Integration then starts from the first check. An interrupted agent or exhausted local retries need inspection. Relay never promotes a branch to main.

[See the Mac and Spark run](../docs/dispatch.md#when-two-green-branches-disagree).

### Two services in separate repositories

Suppose the API now returns `"END"` for the last page. The cursor is still a string. A consumer that calls `.upper()` will also stop on a valid cursor named `"end"`. Both clients can pass their usual tests and silently drop orders.

**Declare the rule change.** Upgrade the room participants first. Set `"behavior": 1` alongside `semantics` in the provider and both client declarations before discovery. This positive integer belongs to the declaration only. For a new rule on the same API, keep `semantics` stable, describe the rule in the task and tests, then increment the provider to `2`, verify and sync. A verified increase reports `behavior_changed`. Both consumers wait for human confirmation. If neither side declares a revision, the original shape checks still apply. A missing revision on one side, a downgrade or a different service label requires review. Relay cannot detect an unannounced change to business logic.

**Prepare three checkouts on the integration host.** Use a trusted Git repository containing the committed integration tests. Pair it to the same room, leave the top-level `services/` path unused and run `team integrate` there. Clone each consumer separately at the exact base its developer uses. Reserve the task name `integration` for the test repository. Check each clone's `review` remote, including its push URL. Keep the local TOML outside agent edit scopes. Use this configuration in place of the common-base example, without a top-level `remote`.

```toml
task = "gate"

[services.client]
repo = "/srv/review/client"
remote = "review"
files = ["client.py", "contract.json", "tests/test_client.py"]
edit = ["client.py", "contract.json"]

[services.exporter]
repo = "/srv/review/exporter"
remote = "review"
files = ["client.py", "contract.json", "tests/test_client.py"]
edit = ["client.py", "contract.json"]

[[checks]]
id = "cursor"
compare = true
argv = ["python3", "-IB", "-m", "pytest", "-v", "--tb=line", "--color=no", "-p", "no:cacheprovider", "tests/test_wire.py::test_rule"]
hint = "Only uppercase END terminates pagination. A lowercase end is a valid cursor."

[[checks]]
id = "suite"
argv = ["python3", "-IB", "-m", "pytest", "-q", "tests"]
hint = "Check the complete pagination round trip."
```

Replace the absolute paths, task IDs and file lists with yours. Keep the same discovery and listener commands above. For every check Relay assembles fresh copies under `services/client/` and `services/exporter/` in a disposable copy of the test repository. Your test must actually exercise those copies. With `-I`, explicitly load the code by path or start the services in their respective directories. Independent repositories can have identical filenames. Relay verifies each delivery against its own parent and digest. Keep credentials off this runner.

**Start with one stable assertion.** Separate-repository configurations accept up to eight services. Enable `compare = true` only for two, on one explicit, non-parametrized pytest case under `tests/` using the verbose line format above. Keep the fixture deterministic and reset external state between runs. Choose an invariant that already passes on the old pair, such as preserving the lowercase cursor. Put checks for new requirements in the subsequent suite.

If the new pair fails, Relay tries both bases, each branch alone and the new pair again. Relay proposes a repair only if exactly one branch reproduces the same test and assertion line on its own. The local JSON event lists each run under `checks`, with `active` naming the new branches. The repair message includes the check ID, `method=comparison` and your hint. It contains no guessed implementation line, test log or command. Treat the result as a lead for code review.

By default, a failure only with both branches returns `inspect` with `interaction_only`. Two failing branches, a failing baseline, inconsistent failures or unreadable output also stop automatic assignment. If a correction fails, review the pinned versions before another rollout. [See the two-repository trial](../docs/dispatch.md#one-assertion-two-repositories).

### When only the pair fails

Leave the configuration above as it is to send this case to a person. For a well-defined rule you can allow **one proposal and one review**. Use this only if one service can make the fix on its own. A migration requiring coordinated releases or a decision about who owns the rule belongs with the team.

Insert this table after the `hint` for the single `compare = true` check, **before** the next `[[checks]]`. Match the two task names. Order matters. In this example the client proposes and the exporter reviews. Either service may own the fix.

```toml
[checks.consult]
client = ["codex", "exec", "--ephemeral", "--sandbox", "read-only", "-"]
exporter = ["ssh", "-o", "BatchMode=yes", "-o", "StrictHostKeyChecking=yes", "-T", "my-spark", "/srv/relay/review-exporter"]
```

These are example commands that **you** authorize on the gate host. Run the gate from the trusted integration repository. Replace the SSH alias and executable with your own. A read-only wrapper on the worker can invoke the following command with an already running loopback model. Adapt the paths, port and model name. Use `--file` only to add specific local files the advisor may read.

```sh
python3 -IB /srv/relay/examples/local_edit.py --consult --model qwen4 --port 8000 --key-file /srv/relay/worker.key
```

Write the input, the order in which the services see it and the required outcome in `hint`. For example, “The original review is unmarked. It goes through the worker and then the mailbox. Either switch or both together should produce exactly one label.” Start both `team wake` listeners with `--repair-from gate` and no confirmation and restart the integration listener after changing the TOML.

- Relay consults the agents only after the old pair and both single upgrades pass, and the new pair fails twice at the same assertion. The input on stdin ends with a JSON line containing the two task goals, the hint, `stage`, `task` and `peer`. The second advisor also receives the proposal and the name of the service that would stay unchanged.
- Each command returns one JSON object on stdout. The first supplies `assumption`, `owner` (one task name or `inspect`) and `plan`. The second supplies `assumption` and a boolean `accept`. Use short, single-line text without paths, quotes or credentials. These commands run with the gate operator’s permissions outside the disposable test tree. [Review the trust boundary](../SECURITY.md#automated-edits-and-git-review).
- Check `consultation.status` in the local event. Only `agreed` produces a repair proposal for the pinned pair. Check the owner and the plan before confirming the correction with `team wake`. The other service keeps its commit. Relay reruns the checks from the beginning. A veto, deferral, invalid reply or timeout leaves the gate at `inspect`. No second round runs automatically. Review the local notes and both revisions before changing the requirement or the deployment plan.

[Follow a veto and a successful repair on the same task](../docs/dispatch.md#one-proposal-one-review).

## Open the desktop demo

On macOS, double-click `启动接力台.command` in the Relay directory, or use the command below.

```sh
python3 -IB local_mcp/pair.py desk --demo --open
```

The demo saves progress in `Relay-Demo`. The page listens on loopback only. Keep the URL private and press Ctrl+C to stop the server.

Use **MCP 连接** to generate a single-task configuration. **Muse 文件交接** writes a brief and a reply template to a separate `Muse-Exchange` directory for manual exchange by file or chat. That flow runs independently of the folder watcher above. Importing a reply never starts a model or accepts a suggestion on your behalf.
