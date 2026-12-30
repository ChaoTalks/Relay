# Relay · One task, three agents

**English** · [简体中文](PRODUCT.zh-CN.md) · [Quick start](README.md#quick-start) · [Install](INSTALL.md)

You’ve just fixed a pagination bug with Codex on your Mac. With [automatic handoff](INSTALL.md#automatic-handoff) enabled, Codex can leave a short note before it replies.

> Each page holds 50 rows. We fixed the missing row and tested exports of 49 and 51. Stop when there’s no next cursor. We haven’t tried two full pages yet.

Tomorrow, open the same project in Claude Code with automatic handoff enabled and ask **“What if the last page is full?”** Claude Code can use the note to check that exporting 100 rows takes exactly two requests. You never had to ask either agent to manage the handoff.

Suppose yesterday you asked Codex to “just check the code and reply in one sentence.” It can record the page size and the test results even if it edits nothing. Today Claude Code can check those findings against the code and write the test you asked for. Yesterday’s reply format has no authority today.

Both agents use one note called `relay-current`. Automatic pickup reads the context and evidence. With the project skill you can still say **“Save my place”** (`pause`) or **“Pick up where I left off”** (`continue`) to work with the full note. Resolve conflicts and check stale evidence first. The agent has to follow the project instructions before you close the session. Relay doesn’t read chat logs or save on exit.

To switch computers, [configure sync for that note](local_mcp/README.md#pair-once-and-keep-syncing-after-login) on both machines and separately allow automatic updates with `auto on --shared`. Bring the project code separately.

[Try a handoff without a model account →](README.md#try-a-local-handoff)

## From a bug fix to a regression test

What if you’d like a second opinion on the same fix? You can give Qwen on a Spark a specific task to review, then ask Claude Code to check the suggestion against the code. Sending work to a reviewer takes separate approval. This walkthrough uses an illustrative reply. You can also do the entire handoff on one computer.

```mermaid
sequenceDiagram
    participant C as Codex
    participant R as Relay on Mac
    participant Q as Qwen on Spark
    participant A as Claude Code
    C->>R: Save task v1 with evidence
    R->>Q: Send approved brief over SSH
    Q-->>R: Return a proposed test
    A->>R: Read task v1 and its review via MCP
    R-->>A: Return the two records separately
```

### 1. Capture what the next agent needs

Ask Codex to prepare the handoff in your Relay-enabled project.

> Save this pagination fix as a Relay task. Include the API contract and the tests that passed. Show me the brief before sending anything.

| Field | Example brief |
| --- | --- |
| Goal | Export every record exactly once. |
| Context | The first-page-only bug is fixed. A page holds up to 50 rows. Stop when the response has no next cursor. |
| Evidence | The 49-row and 51-row exports returned all expected IDs, with no duplicates. |
| Constraints | Use synthetic data. Leave the API unchanged. |
| Next step | Identify one missing boundary case and give its expected result. |

### 2. Get a second opinion

Once you have checked the brief and paired a trusted worker called `spark`, ask your agent to send this version.

> Send this brief to spark for review. Keep the reply separate so I can check it against the contract.

A reviewer can spot an edge case just from those five fields.

> Try exactly 100 rows. The second page is full but has no next cursor. Expect two requests and 100 distinct IDs. A loop that relies on page length alone could make a third request.

The original task stays intact. Relay creates a new review task in the local inbox. Fetching the same reply again returns the same review.

### 3. Turn the suggestion into a check

Give Claude Code read access to both task IDs through [local MCP](README.md#local-mcp). Editing files and running tests require separate project permissions.

> Read the pagination task and its review. Check the current API contract first. If the suggestion still applies, add the test and report the actual result.

The distinction matters here. A test that counts exported rows alone could pass even if the code makes an unnecessary third request. The next agent now knows to check **both the IDs and the request count**.

## What if the API changes while you’re working?

The orders team changes the last page’s cursor from an empty string to `null`. The export service expects a string. The dashboard already accepts both. With both contracts registered, Relay can tell which client needs work.

The export owner starts [a local listener](local_mcp/README.md#wake-downstream-agents-and-send-code-for-review) for that task and chooses an agent, editable files and a test command. When the verified update arrives, you see which files the export agent would change. Confirm the plan to start it. The dashboard stays as it is. If “cursor” takes on a different meaning, the API owner should flag that in the declaration so both teams can check the new behavior.

For clients on a common Git base, [test their branches together](local_mcp/README.md#test-downstream-branches-together). Your team chooses the services and the acceptance tests. If a failure points to one changed file, approve a correction by its owner. Relay can then retest both branches. [See the real mailbox handoff](docs/dispatch.md#when-two-green-branches-disagree).

If teams own [separate repositories](local_mcp/README.md#two-services-in-separate-repositories), give each service a baseline and a review remote. Increment the declared behavior revision when the rules change without a schema change. Relay can compare the branch combinations even if the only failure is an assertion in a test. If the problem only occurs with both branches, the team can review it directly or allow [one proposal and one review](local_mcp/README.md#when-only-the-pair-fails). An agreed fix to one service still needs your approval. [Follow a reply through the worker and mailbox](docs/dispatch.md#one-assertion-two-repositories).

**What if both services need a decision before anyone edits?** Imagine a worker and a mailbox each add a label to a plain-text review. Some older replies already carry two labels. The mailbox owner wants to keep just one. The worker owner would rather reject ambiguous input. [Review both positions and choose a rule once](local_mcp/README.md#one-decision-for-two-services). The same choice goes to both agents. Have both agents draft examples of ordinary input, duplicate labels and an empty body. Review the combined table before choosing. With a local adapter in each project, Relay checks the results against the selected rule before delivery. If one service fails, it can get the failing case IDs and try once more within the approved scope. Even if they recommend the same option, neither starts editing until you confirm.

With Git delivery enabled, the change goes to a review branch. The reviewer can fetch it with `team receive` and check the exact files against the reported test result before integration. [See the Mac and Spark trial](docs/dispatch.md#one-change-two-agents-in-parallel).

## Find the work again next week

Suppose you saved the brief as a Relay note. You remember the export bug and the cursor, but the note’s name escapes you.

> Find the note about the export cursor. Show me the matches before we pick up the work.

[Memory Intelligence](local_mcp/README.md#find-a-note-when-you-forget-its-name) is off by default. Once you enable it for this project on this computer, an agent with local CLI access can run `memory recall --query 'export cursor'` or search using an existing task. Relay ranks saved notes by keyword matches. You can see which fields matched, then choose a version to review before resuming.

## Choose how to connect

| Use case | What to set up | What happens next |
| --- | --- | --- |
| Continue the current task in a new session | [Automatic handoff](INSTALL.md#automatic-handoff) for each client | The next agent checks the project note before working on a related request. |
| Switch between coding agents on one computer | [A scoped MCP reader](README.md#local-mcp) | Give the next client access to the selected tasks. No second device or GPU is required. |
| Work across two computers using iCloud Drive or another sync service | [A dedicated exchange folder](README.md#shared-folder) | A running client reads and replies. The sender can poll for a limited time. File sync alone cannot wake an agent. |
| Ask a model on a trusted Linux host for review | [An SSH worker](README.md#ssh-worker) with its model and dependencies | The worker receives the brief and returns one answer. The project stays on the sender. |

## When is it worth delegating?

Suppose it takes ten seconds to update one test locally and twenty seconds just to load the remote model. Sending one job would cost time. Six similar jobs might make sense if they share one model load. For a batch of approved tasks, `queue plan` uses your estimates to check whether the batch can finish sooner and meet the deadline. Include model startup, inference, coordination, local review and likely corrections. Count startup for each job if the worker reloads the model every time.

The default is a preview. Send an eligible batch only with explicit authorization and `--execute`. Save the complete result privately as `plan.json`. Use `queue report --from-plan --inference < plan.json` to inspect dispatch time, pending reviews and reported token usage. Measure subsequent review and rework separately to get the total time. [Dispatch details and worked examples](docs/dispatch.md#estimate-batch-time)

## What stays private?

- **Local history.** Relay stores plaintext project history in `.agent-space/`. Keep it local and private. Sync only the dedicated exchange folder.
- **Shared text.** Relay sends the chosen brief without automatically attaching the repository, transcripts or credentials. Inspect every field. Folder readers can see the text, and a writer can submit a reply. Revocation cannot recall downloaded copies.
- **Access and verification.** Start with one read-only task. MCP scope leaves a client's existing file and shell permissions in place. Cloud-backed clients may send text to their providers. Check tracked files and upstream tasks for changes before relying on a review.

## Get started

On macOS or Linux with Python 3.11+, give a coding agent a trusted `Relay.pyz` or Relay checkout and ask it to install Relay in your project. The local checks exercise a scoped read and reply import in a temporary workspace without starting a model.

[Run the local example](README.md#try-a-local-handoff) · [Install Relay](INSTALL.md) · [Security](SECURITY.md) · [Contribute](CONTRIBUTING.md) · [MIT license](LICENSE)
