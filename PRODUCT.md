# Relay · Agent Council

**English** · [简体中文](PRODUCT.zh-CN.md) · [Quick start](README.md#quick-start) · [Install](INSTALL.md)

You own checkout. Your teammate owns invoicing. A new discount rule lands upstream. Can your agents review it together before anyone changes code?

**Agent Council** is how two service owners review a change together in real time. Their agents work in parallel, each with its own service’s constraints. Relay puts their recommendations, reasoning and proposed tests side by side. Your team decides what to change.

[Watch the 75-second demo](https://github.com/ChaoTalks/Relay/blob/main/assets/council/demo-en.gif) · [Download MP4](https://github.com/ChaoTalks/Relay/raw/refs/heads/main/assets/council/relay-en.mp4) · [English captions](https://github.com/ChaoTalks/Relay/blob/main/assets/council/relay-en.srt) · [Run a joint review](#run-a-joint-review)

## One order, two totals

We used two example repositories to simulate the two owners. Codex reviewed checkout on a Mac. Qwen4 reviewed invoicing on a DGX Spark. Each service passed its four unit tests. An integration check compared the discounts and failed.

Two items cost $1.05 each, with 10% off. Both services round half up to the nearest cent.

| Service | When it rounds | Discount | Total |
| --- | --- | --- | --- |
| Checkout | Once on $2.10 | 21¢ | $1.89 |
| Invoice | On each $1.05 line, from 10.5¢ to 11¢ | 22¢ | $1.88 |

The API still returned an integer called `discount_cents`. The upstream owner had **declared a behavior change** from version 1 to 2. Relay matched the registered contracts and flagged both services with `behavior_changed`. If the meaning changes silently, the field type alone cannot tell Relay which rule changed.

We asked the agents to choose between rounding **once per order (A)** and rounding **each line (B)**. Checkout needed the same total however the items were grouped. Invoicing needed to refund a single line independently.

**Both recommended A. One explanation was wrong.** Qwen4 warned that B would allocate an extra cent across two separate refunds. Under B, 11¢ plus 11¢ adds up to exactly 22¢. Checking that argument exposed the question the team would face under A.

> If two identical items share a 21¢ discount, which line gets 11¢ and which gets 10¢?

Relay stopped at `awaiting_confirmation`. The preview included six proposed checks we wrote for the demo. We left the rule open. Neither agent edited a service, ran those six checks or delivered a branch.

## Run a joint review

1. **Connect the projects.** Pair both projects with the same team room over [direct SSH](local_mcp/README.md#pair-once-and-keep-syncing-after-login), [Git](local_mcp/README.md#git-context-sync) or a [shared folder](local_mcp/README.md#team-handoffs). Register the upstream contract and what each service accepts. Verify and sync the upstream task. Use [dependency discovery](local_mcp/README.md#test-downstream-branches-together) to check the matches. Each owner chooses the agent, files and test command locally.
2. **Ask both sides.** For [one decision across two services](local_mcp/README.md#one-decision-for-two-services), specify the question, two alternatives and the concern for each service. Run `team decide` with that configuration for a read-only preview. You can ask both agents to draft examples with `--draft-cases`. Review the actual inputs and expected results before adding them to the decision file.
3. **Approve the rule and scope.** Check the revisions, editable files, retry limits and Git destinations. Even unanimous recommendations leave both editors waiting. If a relevant input changes, review a fresh preview.
4. **Test the chosen outcome.** Once approved, the editors can work in parallel. With shared cases and a local adapter on each side, both services must pass their own tests and match the selected results before delivery. A configured retry can return failing case IDs to the responsible agent. Assert the chosen result in integration too. Two services can agree on the wrong answer.

For an ongoing rollout, [downstream listeners](local_mcp/README.md#wake-downstream-agents-and-send-code-for-review) can poll for verified changes. A listener stops when confirmation is needed. For a joint decision, use the shared approval flow in place of individual edit approvals. Run the integration listener separately to check arriving review branches. Your team still reviews and merges the code.

**When order matters, check the sequence.** A client and an exporter both recommend keeping the first copy of an order. One of them still switches to “paid” if that status appears twice. An optional TLA+ check in the source checkout can surface the three-page example before either editor starts. It compares the advisors’ proposed rules. You still need probes to check the code.

**What if both agents are wrong?** In four stress tests the agents followed the same outdated memo. Each pair disagreed about a different input while missing the shared mistake. Keep a check from outside the conversation, such as a test that requires a human confirmation even after two yes votes. The study is in `benchmarks/council/README.md` in the Git checkout.

## When only the combination fails

A real example from Relay involved a worker and a mailbox. Both could add an `[AI review]` label. Each upgrade alone produced one label. Together they produced two.

With [separate repositories](local_mcp/README.md#two-services-in-separate-repositories), you can enable comparison for a stable integration assertion. Relay checks the old pair, each upgrade alone and the new pair again. If only the combined upgrade fails, the default is `inspect`. For a clear rule that one service can fix alone, optionally allow [one proposal and one review](local_mcp/README.md#when-only-the-pair-fails). A veto stops the exchange. An agreed repair still needs human approval.

[See the veto and the revised proposal](docs/dispatch.md#one-proposal-one-review) · [Trace a failure to a single branch](docs/dispatch.md#one-assertion-two-repositories)

## Pick up the evidence in another session

You’ve just fixed a pagination bug with Codex on your Mac. With [automatic handoff](INSTALL.md#automatic-handoff) enabled, Codex can leave a short note before it replies.

> Each page holds 50 rows. We fixed the missing row and tested exports of 49 and 51. Stop when there’s no next cursor. We haven’t tried two full pages yet.

Tomorrow, open the same project in Claude Code with automatic handoff enabled and ask **“What if the last page is full?”** Claude Code can use the note to check that exporting 100 rows takes exactly two requests. You never had to ask either agent to manage the handoff.

Suppose yesterday you asked Codex to “just check the code and reply in one sentence.” It can record the page size and the test results even if it edits nothing. Today Claude Code can check those findings against the code and write the test you asked for. Yesterday’s reply format has no authority today.

Both agents use one note called `relay-current`. Automatic pickup reads the context and evidence. With the project skill you can still say **“Save my place”** (`pause`) or **“Pick up where I left off”** (`continue`) to work with the full note. Resolve conflicts and check stale evidence first. The agent has to follow the project instructions before you close the session. Relay doesn’t read chat logs or save on exit.

### Switch computers on your own

You can leave your laptop after the 49- and 51-row tests and pick up the 100-row case at your workstation. Once the note has synced and the same code is checked out, ask the next agent to continue. You won’t have to explain the bug or list the tests you already ran.

Pair `relay-current` on both machines. If you can [connect directly over SSH](local_mcp/README.md#pair-once-and-keep-syncing-after-login), use the trusted host. Otherwise, pair an [empty private Git repository](local_mcp/README.md#git-context-sync) over HTTPS or with GitHub SSH keys. Once Git pushes your note, you can close the laptop. Use a separate repository for each pairing name, away from your team room and source code.

Pairing alone sends no note. To share the note and future updates, [enable automatic handoff](INSTALL.md#automatic-handoff) with `--shared` for each client. Run `.agent-space/relay/relay memory sync relay-current --paired --watch` on both machines or enable the sync service.

[See how a fresh Codex session picked up a Qwen4 review over GitHub](docs/dispatch.md#a-live-github-handoff), including what happened when both computers edited the same note.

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

A test that counts exported rows alone could pass even if the code makes an unnecessary third request. The next agent now knows to check **both the IDs and the request count**.

## What if the API changes while you’re working?

The orders team changes the last page’s cursor from an empty string to `null`. The export service expects a string. The dashboard already accepts both. With both contracts registered, Relay can tell which client needs work.

The export owner can [start a listener](local_mcp/README.md#wake-downstream-agents-and-send-code-for-review) and inspect the files affected when a verified update arrives. The export agent waits for approval. The dashboard can stay as it is.

For clients sharing a Git base, [test their branches together](local_mcp/README.md#test-downstream-branches-together). If a failure points to one changed file, review and approve a correction by its owner. Relay can then retest both branches. [See the real mailbox handoff](docs/dispatch.md#when-two-green-branches-disagree).

A policy question may need both owners. Should a mailbox collapse duplicate labels from older clients or reject the reply? [Compare the agents’ positions](docs/dispatch.md#what-if-both-agents-agree) and [see why one approved change still needed a maintainer](docs/dispatch.md#what-happened-after-one-decision).

With Git delivery enabled, the change goes to a review branch. The reviewer can fetch it with `team receive` and check the exact files against the reported test result before integration. [See the Mac and Spark trial](docs/dispatch.md#one-change-two-agents-in-parallel).

## Find the work again next week

Suppose you saved the brief as a Relay note. You remember the export bug and the cursor, but the note’s name escapes you.

> Find the note about the export cursor. Show me the matches before we pick up the work.

[Memory Intelligence](local_mcp/README.md#find-a-note-when-you-forget-its-name) is off by default. Once you enable it for this project on this computer, an agent with local CLI access can run `memory recall --query 'export cursor'` or search using an existing task. Relay ranks saved notes by keyword matches. You can see which fields matched, then choose a version to review before resuming.

## Choose how to connect

| Use case | What to set up | What happens next |
| --- | --- | --- |
| Review an upstream change with a teammate | [A team room](local_mcp/README.md#one-decision-for-two-services), two service tasks and a decision file | Compare both recommendations before approving edits. |
| Continue the current task in a new session | [Automatic handoff](INSTALL.md#automatic-handoff) for each client | The next agent checks the project note before working on a related request. |
| Switch between coding agents on one computer | [A scoped MCP reader](README.md#local-mcp) | Give the next client access to the selected tasks. No second device or GPU is required. |
| Work across two computers using iCloud Drive or another sync service | [A dedicated exchange folder](README.md#shared-folder) | A running client reads and replies. The sender can poll for a limited time. File sync alone cannot wake an agent. |
| Ask a model on a trusted Linux host for review | [An SSH worker](README.md#ssh-worker) with its model and dependencies | The worker receives the brief and returns one answer. The project stays on the sender. |

## When is it worth delegating?

Suppose it takes ten seconds to update one test locally and twenty seconds just to load the remote model. Sending one job would cost time. Six similar jobs might make sense if they share one model load. For a batch of approved tasks, `queue plan` uses your estimates to check whether the batch can finish sooner and meet the deadline. Include model startup, inference, coordination, local review and likely corrections. Count startup for each job if the worker reloads the model every time.

The default is a preview. Send an eligible batch only with explicit authorization and `--execute`. Save the complete result privately as `plan.json`. Use `queue report --from-plan --inference < plan.json` to inspect dispatch time, pending reviews and reported token usage. Measure subsequent review and rework separately to get the total time. [Dispatch details and worked examples](docs/dispatch.md#estimate-batch-time)

## What stays private?

- **Local history.** Relay stores plaintext project history in `.agent-space/`. Keep it local and private. Use a dedicated folder or private repository for shared context. Git history retains plaintext revisions even if you forget a note locally.
- **Shared text.** Relay sends the chosen brief without automatically attaching the repository, transcripts or credentials. Inspect every field. Folder readers can see the text, and a writer can submit a reply. Revocation cannot recall downloaded copies.
- **Access and verification.** Start with one read-only task. MCP scope leaves a client's existing file and shell permissions in place. Cloud-backed clients may send text to their providers. Check tracked files and upstream tasks for changes before relying on a review.

## Get started

On macOS or Linux with Python 3.11+, give a coding agent a trusted `Relay.pyz` or Relay checkout and ask it to install Relay in your project. The local checks exercise a scoped read and reply import in a temporary workspace without starting a model.

[Run the local example](README.md#try-a-local-handoff) · [Install Relay](INSTALL.md) · [Security](SECURITY.md) · [Contribute](CONTRIBUTING.md) · [MIT license](LICENSE)
