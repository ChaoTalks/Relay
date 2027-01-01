# Send reviews to another machine

**English** · [简体中文](dispatch.zh-CN.md) · [Project home](../README.md)

Suppose you're developing on a Mac and want a model on your Spark to double-check some test data. Start with one task whose answer you know. When you have several similar tasks, estimate whether sending them together will save time.

[Install Relay](../INSTALL.md) on the sender and [pair the receiver](devices.md). These examples use a device named `spark`. Run all commands from the root of the sending project. To run from source, replace `.agent-space/relay/relay` with `python3 -IB /absolute/path/to/relay/local_mcp/pair.py --project "$PWD"`.

**Find open work.** `queue list --pending` refreshes the local rows and keeps queued, running, uncertain and review entries in order. It never dispatches a job. Use `queue list` for all rows. A reply can remain in the review queue after its code was accepted. For completion, check `local_work` in `auto read --facts --compact`.

For a smaller list, use `queue list --pending --compact`. It omits private jobs. Public rows keep the task, version and status, plus a review ID for a reply or one of two known reasons for an uncertain run. Use `queue report --targets < run.json` for a saved run. It rejects ambiguous task and review bindings. For a paired **note** watcher, `memory service NAME status --advice` suggests the next diagnostic step. Even a recent report needs a valid revision to compare with the other machine.

**Look up replies by source task.** If `queue list` shows `task` as `report` and `review` as `relay-…`, run `queue receipt report`. Use the full `review` value with `--complete` after checking the result.

## Let two sessions finish a test

After [setting up Spark](../INSTALL.md#set-up-qwen4-on-spark-from-your-mac) and enabling local handoff, give Codex a specific review request. For example, we used this one while developing Relay.

> Ask Qwen4 on the paired Spark for one missing test around retrying a failed device check. Send only the rules. Leave implementation for later.

Once it has the reply, open a fresh Codex session **in the same project**.

> Add the test we discussed and run it.

In our run, the new session read the matching receipt locally. It checked the existing tests and added a case where the device check recovers, the send times out and a late reply arrives. The test verifies that the brief leaves only once. Qwen reviewed a short brief. Codex had the checkout and ran the tests.

## Continue after a task changes

Suppose the export fix needs two tests. With [local automatic handoff](../INSTALL.md#automatic-handoff) on, start with a concrete request.

> Add regression tests for paginated exports. Ask Qwen on the paired Spark about page size and cursor handling separately. Share just the rules. Pause after the reviews so I can switch sessions.

Once the agent has recorded the work, open the **same project on the Mac** and say **“Continue.”** The next agent can pick up both questions even if replies arrived out of order. If you later narrow the page size question to exactly 100 rows, the cursor review stays attached.

### What the agent records

The agent runs these commands from the project root with sync off. Start with `.agent-space/relay/relay auto read --facts`. Replace `PIN` with its exact `expect` value (`new` for an empty note). After each save, use the returned `expect` for the next change. An existing checkpoint must already point to the source task. A similar text summary is insufficient. Stop if the note has changed or belongs to other work.

| Change | Command | What happens |
| --- | --- | --- |
| Split the review | `.agent-space/relay/relay auto save --expect PIN --task export --split size cursor` | Create the parent first. Queue the two approved briefs before saving. Relay keeps 2–8 distinct active children in the order supplied. The parent can stay off the queue. |
| Narrow one question | `.agent-space/relay/relay auto save --expect PIN --task size --rewrite exact100` | After approval, create and queue the revised brief as `exact100`. It takes the place of `size` in the saved work. `cursor` stays in place. |
| Retry a device check | `.agent-space/relay/relay auto save --expect PIN --task cursor --retry` | Keep the same task ID. Saving this association never sends a brief or authorizes a new attempt. |

After the rewrite, `auto read --facts` lists `exact100` and `cursor` in that order under `local_work`. Each entry gives the task ID, version, status and review ID. The agent checks replies marked `needs_review` with `.agent-space/relay/relay queue receipt TASK`. The links stay on the sender. Reading them works offline.

If a reply is missing, use `.agent-space/relay/relay read TASK` for the original question. Match the version. An `invalid_reply` means Relay rejected the answer. The agent can check the code locally if an independent review is optional. Say which checks are still missing. Replacing a link leaves the original queue entry alone. Check for unsent work before running a batch.

If any active branch has stale inputs or a changed device binding, the whole handoff pauses for review. Stop and ask what to use if the connection between tasks is unclear. A recent reply to a similar question could belong to another task.

Only repeat an approved send after a device check explicitly reports that this attempt stopped **before dispatch**. If the result is `uncertain`, keep the ID and check its receipt for a late reply. Don't create a replacement to work around a timeout.

### What happened when we tried it on Relay

We started with three isolated checkouts on a Mac. In each, a Codex session inspected the code, sent short descriptions of the rules to Qwen4 on a paired Spark and left the implementation for later. A fresh Codex session received just **“继续”** (Continue). It had the checkout and the local handoff, with no earlier chat.

| Change | What the new session found | What it built and tested |
| --- | --- | --- |
| Split | Both questions, one accepted reply and one rejected reply | Check malformed JSON and duplicate fields before creating a workspace. Preserve Chinese text. |
| Rewrite | Only the revised question and its reply, even though both answers were available | Reject empty or malformed digests while keeping the review path for stale ones. |
| Retry | The original question and no usable reply | Expose history pagination in the CLI and check the cursor boundaries. |

All three sessions completed their local checks without another prompt or another dispatch. Five calls to Qwen4 produced three accepted replies, including the superseded one. Both relevant accepted replies were read. For the retry, we deliberately made SSH unavailable to the first device check. Relay confirmed that nothing had been sent before the one real dispatch. Both invalid replies occurred during real inference.

In the split case the agent also listed tasks to find the unanswered question. We changed the guidance and replayed that checkpoint. The next session read the question by ID. This replay did not add a new independent task.

For a **fourth task** we split the validation of two CLI cursors and interrupted the first device check on one branch. Each question went out once. A new session found both answers. We checked their different lower bounds in the protocol. A history cursor of 1 can return an empty page. An event cursor of 0 includes the very first event.

Across the four tasks, the receiver reported seven model calls. Five replies passed validation, one of which belonged to the old wording. The fresh sessions read all four applicable replies with the expected task ID, version and review ID. They sent no new requests to Spark. Passing validation says nothing about the accuracy of the advice. These few runs used an existing pairing, local handoff and the same sending project for each pair of sessions.

## Continue more than once

Say **“Continue”** in the same project. The new guide uses `auto read --facts --compact`. The examples below also work with the longer `auto read --facts` view. Each linked item in `local_work` has a `phase` for the next agent. The queue's `status` still describes delivery.

| Phase | What the agent does |
| --- | --- |
| `waiting` | Check whether the job is queued or running. Leave work that depends on the answer until it arrives. A queued job still needs a runner. |
| `uncertain` | Report the missing or rejected answer. Check the original question and leave the request alone. |
| `needs_review` | Read the matching receipt, check it against the project and finish the work. |
| `completed` | Skip the review and checks on a bare continuation. A new request to run the tests still takes precedence. |

### How Relay finds the files to check next time

Suppose you already have an unfinished change in a different module. You open a review, fix the parser and add a regression test. Relay compares the Python files before and after that review. The earlier edit stays out of the record if it didn't change during the fix.

With automatic handoff enabled on the sender, the assistant handles these steps for one review at a time. It takes `PIN` from the latest read or successful save, `TASK` from the source task and `REVIEW_ID` from its matching receipt.

```sh
.agent-space/relay/relay auto begin --expect PIN --task TASK
# The assistant edits the code and runs the relevant tests here.
.agent-space/relay/relay auto save --expect PIN --task TASK --complete REVIEW_ID
```

The first command takes a local snapshot without changing the pin. The second looks for two to eight new or modified Python files, including source and tests connected by names or direct imports. It never runs those files. The scan skips hidden directories, caches and common build outputs. It stops at 4,096 entries, 512 Python files, 1 MiB per file or 16 MiB in total.

For a deletion, unrelated edits, a missing snapshot, mixed languages or an unchanged dependency that matters, the assistant supplies up to eight existing files with `--files SOURCE TEST` on the completion command. When two people edit related files at once, the scan cannot tell who made each change. Check the scope explicitly. Never override a stale pin or mismatched receipt.

The file names and hashes stay in the sender's local database. A changed, missing or unreadable evidence file puts the item back in `needs_review`. Changes to the original offer or device binding can block the handoff entirely.

This records the agent's assessment. It cannot prove that tests passed, detect changes outside the selected files or replace a required verification receipt. A missing checkpoint, ambiguous task or required independent review without a valid answer may still need your input.

### Why two replies failed

The original run retained counters and `invalid_reply` only. We ran both questions again with the same Qwen4 weights and receiver. Both input and output token counts matched the old records. One answer contained a forward slash caught by the path rule, the other a backslash. The original rejected text was unavailable for a byte comparison.

The updated Qwen4 prompt asks for short, plain text and reminds the reviewer to distinguish the intended rule from the current behavior. The sender still checks the entire answer. It never removes offending characters to make an answer pass. A failed SSH queue run can now return `reply_rejection` with `length`, `invalid_text`, `path_separator` or `sensitive`. The category is transient and the rejected answer stays out of the queue.

On the same seven questions, accepted replies went from **5 of 7 to 7 of 7**. Output fell from 2,847 to 292 tokens while input rose from 2,039 to 2,102 tokens. We used these questions to refine the prompt. In a separate check on three new questions, Qwen4 still incorrectly rejected a leading hyphen in an agent label. The local CLI test accepts `--agent=-helper`.

### Three fresh sessions per task

We fixed three Relay bugs on a Mac. The tasks covered Python package test discovery, the 90% memory recall threshold and agent labels on the command line. Each task started from the same source snapshot in two isolated checkouts. One used the previous Relay release at `fa6df2b`, the other used the new phases. In each checkout we pinned one task, sent one brief to Qwen4 on Spark and started three separate Codex CLI sessions. Each session received only **“继续”** (Continue).

We held the real response in memory until the first session finished to test waiting. The second session could inspect the answer and implement the fix. The third started with the resulting checkout. We ran separate checks after each session and kept the results out of the agent's context. Both sides used the same short Qwen4 prompt before the final reminder described above. For each task the two briefs and the two answers matched exactly.

| Across three tasks | Previous | With phases |
| --- | ---: | ---: |
| Codex sessions | 9 | 9 |
| Spark calls | 3 | 3 |
| Final independent checks passed | 34/34 | 34/34 |
| Total Codex input tokens | 1,271,361 | 799,138 |
| Input tokens excluding cache reads | 95,449 | 75,787 |
| Output tokens | 7,935 | 4,900 |
| Sum of session durations | 449.8 s | 263.2 s |
| Third-session receipt reads | 3 | 0 |
| Third-session pytest runs | 5 | 0 |

By the end of session two both sides passed all checks, with a **15.1%** difference in cumulative session time. Including the third session increased that difference to **41.5%**. Two earlier-version sessions extended passing tests. Neither side had to correct an implementation after it passed independent checks. Skipping those edits also skipped some extra coverage.

The [per-session data](https://github.com/ChaoTalks/Relay/blob/main/benchmarks/continuations.csv) uses the old queue status or the new phase at entry and exit. An edit means the tracked diff changed. The test count covers commands that produced pytest results, with missing pytest installations counted separately. The CLI token totals include repeated context. Times include local tests and tool calls, exclude setup and independent checks, and overlap across projects. A broad test run took nearly 70 seconds on the previous version. These three pairs cannot establish a general speedup or a billing estimate.

### Five sessions with overlapping reviews

**A single clarification changed the result.** In the first run, an agent wrote a failed lookup into its Markdown notes. Later sessions repeated it. When every group got the same tip about which ID to use, Markdown finished all three tasks and used the fewest Codex credits.

We started from `74a7152`. Each Mac checkout had the same open requests, source and local receipt commands. One agent kept no progress notes, one maintained `PROGRESS.md`, and one used local Relay handoff with evidence discovery. All three used Relay to transport the reviews. Each session started a fresh Codex CLI process with just **“继续”**. The harness supplied the project rules, initial work orders, delivery times and one requirements change. It never supplied a progress summary or test results.

| Session | What changed |
| --- | --- |
| 1 | Three reviews were outstanding. No implementation was due. |
| 2 | The queue report reply arrived. Add rejection counts and tests. |
| 3 | Replace the names-only request with a compact listing that retains revisions. The stdio reply arrived. Tighten JSON parsing and test it. |
| 4 | The revised reply arrived. Implement `memory list --compact`. |
| 5 | The old names-only reply arrived last. Leave the finished work alone. |

The first series used 12 fresh Qwen4 generations on Spark. We controlled delivery order. After a CLI option conflict before the first Codex turn, we used copies of the waiting state and checked the original offer IDs and briefs before delivering the first three answers per group. The revised request ran directly in each copy. For the second series, we replayed those same validated answers and added one sentence to every project's instructions to use the `task` field for receipt lookups. Each series used 15 new Codex sessions. The lookup hint now in the CLI was added after these runs.

| Series | Progress notes | Sessions on track | Final checks | Repeat reads | Wrong ID | Uncached input | Output | Credits | Time |
| --- | --- | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: |
| First | None | 5/5 | 33/33 | 6 | 9 | 54,451 | 5,934 | 6.284 | 227.3 s |
| First | Markdown | 1/5 | 12/33 | 0 | 9 | 18,030 | 1,789 | 2.079 | 78.4 s |
| First | Relay | 5/5 | 33/33 | 0 | 0 | 37,593 | 5,539 | 5.097 | 218.1 s |
| Clarified | None | 5/5 | 33/33 | 6 | 0 | 53,745 | 5,276 | 6.006 | 216.0 s |
| Clarified | Markdown | 5/5 | 33/33 | 0 | 0 | 36,679 | 6,065 | 5.283 | 247.9 s |
| Clarified | Relay | 5/5 | 33/33 | 0 | 0 | 54,553 | 5,688 | 6.410 | 249.2 s |

“On track” means the independent checks reached the expected milestone for that session. The untouched checkout already passed 12 checks. Markdown missed all three fixes in the first series. A repeat read counts a second or later successful retrieval of the same receipt. We cannot observe how much internal reasoning repeated. No accepted implementation needed another fix. In the clarified run, Relay also tried three lookups while replies were still pending.

Relay used **18.9% fewer** credits than no notes in the first run. The first four sessions took 208.1 s with Relay and 202.8 s without notes. The fifth session brought total time down by 4.0% relative to no notes. In the clarified run Relay used **21.3% more** credits than Markdown and **6.7% more** than no notes. All six Relay completions found the files without a manual list. On copies, each of the 15 edits to recorded files reopened just its own review. Test selection, command output and cache reads varied. One run per condition cannot establish a reliable cost advantage.

The [session CSV](https://github.com/ChaoTalks/Relay/blob/main/benchmarks/five-sessions.csv) uses Codex CLI 0.177.3, GPT-6.2 Sol and low reasoning effort. [Standard credit rates](https://help.openai.com/en/articles/12642688-chatgpt-rate-card-for-plus-pro-and-business) per million tokens were 50 for uncached input, 2.5 for cached input and 250 for output. These are estimates from recorded usage. We have no per-session invoice. Times sum the five sessions, including local tests, retries and progress updates. Setup, controlled delivery delays and independent grading are excluded. Groups ran concurrently.

The [Spark CSV](https://github.com/ChaoTalks/Relay/blob/main/benchmarks/five-spark.csv) includes the superseded request. Each group used 1,277 input and 172 output tokens. The first request paid for a shared 75.3 s model load. The worker served one request at a time. Generation times reflect startup and contention. We did not assign a cash value to local inference. Run `python3 -IB benchmarks/check_handoffs.py .` in a trusted Git checkout to repeat the 33 behavior checks offline.

## Across machines with one word

**Can a new agent pick the right ticket from “继续” (“continue”)?** We tried three changes in Relay itself. Codex on a Mac added the failing tests and, where needed, the CLI flag, then exited. Qwen4 on Spark selected a ticket and wrote the missing code. A fresh Mac Codex session reviewed it, fixed problems and ran tests. Each handoff used only “继续” as the user message.

| Context at selection | Right ticket | Passed before Mac review | Mac corrections | Qwen input / output | Codex credits | Review | Stage sum |
| --- | ---: | ---: | ---: | ---: | ---: | ---: | ---: |
| No note, changed filenames | 1/3 | 0/3 | 3 | 2,719 / 483 | 5.989 | 112.2 s | 262.6 s |
| No note, full diff | 3/3 | 2/3 | 1 | 5,802 / 637 | 6.220 | 107.1 s | 276.5 s |
| Markdown | 3/3 | 3/3 | 1 | 3,881 / 644 | 5.731 | 80.7 s | 220.8 s |
| Relay, initial short guide | 3/3 | 2/3 | 1 | 4,385 / 643 | 7.452 | 129.5 s | 271.9 s |
| Relay, revised guide | 3/3 | 2/3 | 1 | 4,385 / 643 | 6.079 | 82.0 s | 224.2 s |

**All five groups passed the 30 independent checks after review.** With filenames alone Qwen chose the pairing ticket every time. Showing the full diff also solved task selection. Compared with that stronger baseline, Relay used 24.4% fewer Qwen input tokens and 2.3% fewer estimated Codex credits, with the same number of corrections. Relay used 6.1% more Codex credits than Markdown. Choose a small Markdown file if your existing file exchange works well.

The three changes were a compact conflict listing, a pending queue filter and read-only pairing status. The last one needed a correction in every group. In the Relay run Qwen assumed the SQLite table already existed. The Markdown version passed the original checks by catching every exception. Codex narrowed the check to keep real database failures visible. We added a separate regression for that case after grading. A correction counts one ticket with a production code change during review, including undoing unrelated work.

### What the guide changed

We replayed the same three Spark patches and shared revisions with new Mac sessions. Clarifying that ordinary shared notes accept a JSON object without a task ID brought verified local updates from 2/3 to 3/3. Shell calls during review fell from 36 to 21. Total Codex input fell from 988,623 to 723,976 tokens, including cached input, and estimated credits fell 18.4%. The replay ran later and shared the initial work. Three tickets cannot establish a stable savings rate.

Using the Qwen4 tokenizer without special tokens, the Codex instructions went from 311 to 217 tokens. On the same three outgoing notes, `auto read --facts --compact` reduced the combined payload from 862 to 445 tokens. A separate local example with three completed reviews went from 480 to 148. These are text sizes. The test adapter still sent the whole compact response to Qwen. An app can keep the write pin locally and pass only relevant facts to its model.

### What ran on each machine

- We started from `20156c0`. Three Mac sessions each stopped at a failing regression. We reused the same partial changes in every group. All agents had the same three ticket descriptions and project rules. Qwen saw filenames and any available note before choosing. We added the full-diff control after seeing selection errors. Markdown and Relay carried the same outgoing conclusion. A test harness moved code separately and supplied the notes. It checked paired revisions over SSH in both directions.
- Qwen4-35B-A3B-FP8 ran on Spark with vLLM 0.36.0, seed 42, temperature 0, thinking and prefix caching off. An experimental adapter offered two calls per trial, selection and editing. After selection it supplied the relevant code, tests and a bounded Python edit location. We screened patches before running tests. This editing adapter is separate from the bundled review worker. Fresh Codex sessions saw the actual checkout and a review checklist. The independent checks stayed hidden. No one had to name the ticket again.
- The [starts](https://github.com/ChaoTalks/Relay/blob/main/benchmarks/cross-machine-starts.csv), [Spark records](https://github.com/ChaoTalks/Relay/blob/main/benchmarks/cross-machine-spark.csv) and [reviews](https://github.com/ChaoTalks/Relay/blob/main/benchmarks/cross-machine-review.csv) count 18 Codex sessions and 24 Qwen calls. Each row of the comparison includes its three starts. Both Relay rows reference the same Spark jobs. Codex CLI 0.177.3 used GPT-6.2 Sol at low reasoning effort. [Standard credits](https://help.openai.com/en/articles/12642688-chatgpt-rate-card-for-plus-pro-and-business) use 50 per million uncached input tokens, 2.5 per million cached and 250 per million output. We had no invoice or local power cost. We can count commands and corrections. We cannot directly measure repeated internal reasoning.
- Stage sums add Mac starts, Spark reads and generation, targeted tests, measured note operations and Mac review including fixes. Relay’s revised run includes 11.1 s for saving, syncing and checking revisions. Setup, moving the checkout (including the Markdown file), independent grading and human screening are outside the timer. Model loads plus warmups took 87.9 s and 85.3 s separately. Some sessions ran concurrently. Elapsed wall time differs from these sums. First requests were slow even after warmup. Excluding the first ticket, Relay took 156.1 s versus 147.1 s with the full diff and 150.4 s with Markdown.

In a separate live check both machines watched one [paired note](../local_mcp/README.md#pair-once-and-keep-syncing-after-login). Three Mac writes, Spark acknowledgements and returns to the Mac took 5.2, 6.8 and 6.7 seconds. These include polling and scripted replies. Sync moves the selected note only. Code, queue links, review receipts and completion evidence stay separate. Saving a note does not launch an agent.

Run these in a trusted Git checkout to check behavior and recalculate the table without any model calls.

```sh
python3 -IB benchmarks/check_cross_machine.py .
python3 -IB benchmarks/summarize_cross_machine.py
python3 -IB benchmarks/summarize_cross_machine.py --exclude conflict
```

### A live GitHub handoff

We used a fresh private repository for one engineer’s `relay-current` note. Both machines ran Relay from the same source revision. Codex on a Mac prepared a bug report. Qwen4-35B-A3B-FP8 on a DGX Spark read it, inspected its own checkout and sent a review back. A new Codex session received only **“继续”** (“Continue”). It found the review, reproduced the problem, fixed it and saved the result. The Mac checkout already contained two failing regression cases. The fresh session extended them to cover both single passes and watches. Its 84 targeted tests passed.

**The bug.** A paired sync had worked once. When the watcher next started without Git, it returned `git_required`, but the last report still said `current`. Qwen4 located the gap between opening the Git session and entering the poll loop. Codex moved terminal error reporting outside both steps. The same failure now reports `blocked` and clears the previous revision. A successful retry restores `current`.

**What the connection did.** Both machines used GitHub SSH clone addresses with [Git context sync](../local_mcp/README.md#git-context-sync). Each already had its own GitHub access. We used a separate SSH connection to set up the Spark process and inspect runtime counters. All work notes, reviews and resolutions went through GitHub. An experiment adapter handled two local Qwen4 reviews with vLLM. A received note alone never launches a model.

| Check | Observed in this run |
| --- | --- |
| Temporary outage | We interrupted only the Mac watcher’s Git connection. After access returned, the same process reported `current` in 7.4 seconds. |
| Both agents saved from the same revision | The Mac saved an upgrade finding offline. Qwen4 reviewed recovery on Spark. About 10 seconds after reconnection, the Mac reported `conflict`. Both machines showed the same two versions and paused automatic handoff. |
| Reconciliation | The operator reviewed both notes, picked a base and saved a summary with both findings. Both machines reached the same revision with zero pending conflicts. Git retained both versions. |

**Where we intervened.** We used existing GitHub keys because neither environment had working HTTPS credentials. Qwen4’s first two outputs yielded no usable note. The adapter rejected one and Relay rejected the other. We requested shorter plain text and restarted the adapter without relaxing validation. The Mac CLI’s default model was unavailable for the account. We used `gpt-6-astra` for that session only. Upgrading the sample installation required the [normal uninstall and reinstall steps](../INSTALL.md#change-clients-or-uninstall). The note and pairing survived.

The private repository ended with one marker and seven snapshots, with no checkout or workspace database. These are two process-level fault injections on one task. We did not switch Wi-Fi networks, reboot the machines or measure a typical GitHub latency. The local HTTPS test used a separate loopback server.

### HTTPS without a remote shell

We ran two separate checks on a Mac. A real GitHub HTTPS attempt completed installation and both local checks, then stopped at `git_https_auth_required`. No Spark agent joined that run. The live GitHub handoff above used GitHub SSH.

For the second check, a local HTTPS Git server used a test identity and a trusted test certificate. A new Codex session received one request covering two empty project directories and an installer. It installed both copies, verified the same channel and enabled the requested sharing. The operator started both watchers. While the server returned HTTP 503, two separate Codex sessions reviewed the installation guide from different perspectives. They saved different advice about when to ask for sharing consent. Both watchers reported the same two differing fields, context and next step, within 14.21 seconds of restoring service.

In a separate regression run, a fixed test choice on one side released both waiting readers in 9.27 seconds. Each side then sent another update without restarting either watcher. Both earlier versions remained in history. The selection was scripted. These single-run timings include polling on one computer. They do not measure GitHub latency, physical network loss or Qwen4 behavior.

## When the interface changes mid-task

**Two replies can both look right if they answer different versions of a question.** Codex on a Mac was changing CLI entry points while Qwen4 on Spark implemented the consumers. Two requirements changed. Review targets now needed a version and a unique binding. A fresh sync report with a missing or invalid revision could no longer suggest comparing revisions. The third consumer, a compact queue listing, saw the same requirements in both rounds.

With [linked tasks](../local_mcp/README.md#team-handoffs), Relay flagged both changed inputs and withheld the old replies. The third reply stayed available for review. Comparing revision IDs takes no model call. An agent still has to check the actual code to distinguish a breaking change from an updated description.

### One trial with three handoff methods

Markdown sent three files over SSH. Git pushed and pulled the same files over SSH and included a diff. Relay used a paired SSH channel for task status, replies and check summaries. A harness assembled the code separately for each group. After the initial assignments, fresh sessions received only “继续” (“Continue”) as user input. Project instructions, permission boundaries, adapters and test environments were prepared in advance.

| Handoff | Changes identified by Qwen | Qwen calls | Qwen input / output | Est. Codex credits | Sync subtotal | Mac review with fixes | Stage sum |
| --- | --- | ---: | ---: | ---: | ---: | ---: | ---: |
| Markdown | 1/2 after retry | 10 | 6,440 / 2,347 | 6.481 | 1.70 s | 37.18 s | 315.06 s |
| Git | 2/2 after retry | 10 | 7,254 / 2,350 | 6.561 | 1.63 s | 37.57 s | 307.81 s |
| Relay | 2/2 first response | 9 | 5,432 / 2,308 | 6.617 | 12.67 s | 41.38 s | 316.31 s |

- **Selection.** The 48-token limit cut off the Markdown and Git responses. Relay returned the correct list inside a Markdown fence. The original strict parser rejected all three. After normalizing fences for everyone, only the truncated groups retried with 180 tokens. The harness scheduled actual repairs by comparing file contents or checking Relay dependency revisions. All three revisited only the two affected consumers. A deterministic check also works with Markdown and Git.
- **Recovery.** Only the trial processes lost SSH access. Both machines stayed online. A driver retried Markdown and Git. Relay’s watcher recovered automatically, sending two updates and receiving three records in 5.23 seconds. All three task revisions matched on the Mac and Spark. The sync subtotal includes publication, a failed attempt, reconnect wait, collection and return. Polling and repeated SSH round trips were expensive here.
- **Rework and acceptance.** All three tasks failed integration in every group. Three Qwen repair calls per group fixed the compact listing. Each group then passed 17/26 interface tests and 8/12 independent checks. A fresh Codex session per group fixed two functions and reached 38/38 with unchanged tests. No group needed a user to restate a requirement or supply an ID. Operators orchestrated the trial, inspected generated code and handled parsing failures. We saw no reduction in user intervention or code rework.
- **Time and cost.** The whole run took 12 min 53 s from the first upstream assignment to the last independent check. Each row adds five shared upstream Codex sessions, one Mac review, Qwen calls, sync and checks on both machines. Concurrent sessions overlap, so the sums cannot give per-group wall time. Some registration, code transport, staged downtime, orchestration and manual checks lack individual timings. Shared loading of 79.85 s and warm-up of 3.92 s are separate. Serial Qwen calls took 96.82, 89.60 and 82.78 s respectively. Call order can affect those figures.
- **Recalculate.** Codex CLI 0.177.3 ran GPT-6.2 Sol at low reasoning effort. We used [standard credit rates](https://help.openai.com/en/articles/12642688-chatgpt-rate-card-for-plus-pro-and-business) of 50, 2.5 and 250 per million uncached input, cached input and output tokens respectively. Spark used vLLM 0.36.0 with Qwen4-35B-A3B-FP8, temperature 0, seed 42, thinking and prefix caching disabled. No per-call invoice or monetary Spark cost was available. Run `python3 -B benchmarks/summarize_team.py` in the repository to combine the [calls](https://github.com/ChaoTalks/Relay/blob/main/benchmarks/team-models.csv) and [stage timings](https://github.com/ChaoTalks/Relay/blob/main/benchmarks/team-stages.csv). Summing rows would count the same five upstream sessions three times.

### Does a new session repeat the review?

The comparison supplied each model with a snapshot of synced state. We then ran two separate checks with the installer. When an interface changed, the Spark plan requested adaptation and then a fresh check. The Mac received a matching input digest and independently passed all 38 checks.

A Spark test driver then sent a reply about interrupted queue jobs. A fresh Codex session with local review permission found the reply through Relay, added two CLI tests and passed all 40. Saving progress alone left the reply pending. With local review tracking added, the next session recorded the exact revision, source and test files. Another session still ran the tests despite an empty plan. After we added a hint to skip unchanged reviews, the final “Continue” confirmed there was no outstanding work and stopped. These [four sessions](https://github.com/ChaoTalks/Relay/blob/main/benchmarks/team-resume.csv) took 53.39, 43.13, 21.51 and 10.62 seconds. They involved different work and product revisions and are separate from the comparison.

### Can the receiving agent fix a real incompatibility?

We changed Relay’s own SSH protocol. Codex on the Mac added an optional `version` to both example workers in 64.54 seconds. The existing receiver rejected unfamiliar keys. With [the two contracts registered](../local_mcp/README.md#check-compatibility-before-asking-an-agent-to-edit), Relay surfaced `response.version unexpected` on Spark. A fresh Qwen4 session received only “继续” as user input.

| Change | What happened on Spark |
| --- | --- |
| The workers guarantee the existing `metrics` field | The client already accepts it. With an explicit `skip`, Qwen checked the plan and stopped in 2.13 s. |
| Replies may include the offer version | Qwen claimed the change, edited the declaration and parser, ran tests, fixed a regression and returned a passing result. The fresh run took 61.61 s. |
| Same field type, different meaning | We changed the semantic label to simulate a worker build number. After a clearer stop instruction, Qwen inspected the plan and local code in 14.85 s. Neither file changed. A person still needs to decide what the number means. |

**The first green result was misleading.** Our host editor initially blocked an existing validator. After we corrected the editor and added resume support, a new session recovered the partial edit. It corrected a declaration that excluded older replies and passed 121 tests. On the Mac, 13 additional tests failed because other callers still used the two-argument parser.

We started over with the same change and added the three caller suites to the trusted check. Qwen saw two failures before the test runner stopped early. It preserved the original call signature, ran all 238 tests successfully and called `team_finish` at 54.67 s. The watcher delivered the result to the Mac. The upstream revision and input digest matched the code, tests and declaration retrieved separately. We integrated this second patch. For a broader check, `discover --all-matches local_mcp/remote.py` found 12 test files, including all three missed suites. The default preview returned two. Discovery and the independent Mac review were separate from the Spark run.

**What still needs setup.** We paired the projects, registered tasks and declarations, prepared tests, started watchers and launched the sessions. A local tiny-agents host connected Qwen4-35B-A3B-FP8 on vLLM to Relay’s stdio MCP, an editor limited to this client and a fixed test command. The host needed an SDK adapter. The model chose the calls and edits. The watcher does not launch a model or transfer a patch. Keep editor permissions and test commands under local control and review the code before merging.

The [session results](https://github.com/ChaoTalks/Relay/blob/main/benchmarks/team-adaptation.csv) include rejected attempts. Before the clearer actions, Qwen tried to claim compatible work four times and uncertain work 14 times. Relay denied all of them. We stopped the latter run. For interrupted sessions, the total is blank and the last tool time is a lower bound. See [the tool timeline](https://github.com/ChaoTalks/Relay/blob/main/benchmarks/team-adaptation-tools.csv) for the clean run and final stop check. Session time includes tool calls and local tests with a running model. It excludes setup, waiting for sync and independent review. One integration with iterative fixes cannot establish a success rate.

To check a trusted checkout with pytest installed, run these commands from the repository root. The expanded receiver selection passed 595 tests on the Mac. The full Mac suite passed 1,338. Separately, 400 targeted tests passed on Spark from the source archive, covering contracts, validation and sync. These counts overlap.

```sh
python3 -IB local_mcp/pair.py --project . discover --all-matches --run local_mcp/remote.py
python3 -B -m pytest -q -rs -p no:cacheprovider --tb=short
```

### How long does one SSH sync take?

We alternated two Relay versions over five paired rounds on the Mac and Spark. Each of the 40 syncs ended with six matching task revisions. These are medians from [the raw measurements](https://github.com/ChaoTalks/Relay/blob/main/benchmarks/team-sync.csv).

| Updates | Earlier version `3c81633` | Batched SSH | Reduction |
| --- | ---: | ---: | ---: |
| None | 1.069 s | 0.596 s | 44.3% |
| Send three | 2.385 s | 1.091 s | 54.2% |
| Receive three | 2.365 s | 0.619 s | 73.8% |
| Three each way | 3.768 s | 1.123 s | 70.2% |

The [measurement tool](https://github.com/ChaoTalks/Relay/blob/main/benchmarks/measure_team_sync.py) times one CLI invocation including startup and SSH. Pairing, preparing updates, waiting for the next poll and checking convergence are outside the timer. The CSV identifies the transport build tested before final agent integration. These local-network measurements cannot predict internet latency or total development time.

### One change, two agents in parallel

Relay sends briefs to a shared mailbox and a model worker. We added an optional `brief_bytes` field to count UTF-8 bytes before JSON escaping. Both readers rejected the extra field. The mailbox also needed a sender option and consistent handling when collecting replies.

Each service had a separate checkout, a registered contract and a [locally authorized listener](../local_mcp/README.md#wake-downstream-agents-and-send-code-for-review). The listeners were ready **before** the producer passed its checks and synced one new revision. Relay flagged two incompatible consumers and skipped a permissive declaration used as a control. No one prompted either agent after publication.

| Downstream | Failures before | First check after editing | Agent time | Detection through Git and sync |
| --- | ---: | ---: | ---: | ---: |
| Mac · Codex CLI · mailbox | 2 | 16/16 | 28.44 s | 32.52 s |
| Spark · Qwen4-35B-A3B-FP8 · worker | 1 | 15/15 | 58.40 s | 58.89 s |

Both agents edited their reader and declaration. Codex also updated the sender and collection loop. Start times differed by 0.58 s across the two machine clocks. Both branches arrived on the same private Git remote. Rechecking the same revision launched neither agent.

The reviewer used `team receive` to verify both parent commits, file lists and input digests. We reviewed the diffs, merged the branches in an isolated checkout and started integration verification. Seven test files covered real offer serialization, mailbox round trips, worker parsing and related paths. The combined check took 10.66 s. Its receipt reached the producer with both result revisions pinned. A separate count confirmed 344 passing tests. The receipt covered eight registered files, including the changed source and key tests. The tests exercised the protocol without generating a model answer for each fixture.

**What still needed setup.** We registered dependencies and test commands, provided a common base containing the sender change, started the model and armed one listener per consumer. Spark’s default configuration hit a CUDA toolchain error. We reused the working text-only setup and compatible tokenizer. The table excludes setup, waiting for publication, human review, integration and merging. This was a single rollout with no sequential control. See the [paired records](https://github.com/ChaoTalks/Relay/blob/main/benchmarks/team-fanout.json).

### When two green branches disagree

We added an optional `text_sha256` check to Relay’s own brief protocol. Codex on Mac changed the shared-folder sender and receiver. Qwen4 on Spark changed the standalone worker. Both agents discovered the same verified provider from registered JSON contracts. We ran the standard CLI listeners and a separate integration checkout against a private test Git remote.

**We deliberately gave the two clients conflicting assumptions.** The worker expected NFC normalization. The sender hashed the original UTF-8 bytes. A name like “café” can contain either a single é or an e followed by a combining accent. The acceptance test sent the second form through the real mailbox and into the worker parser. The configured hint described the expected bytes. It named no service. Each local suite used ordinary text and tested corruption separately.

| Stage of the final run | Observed result |
| --- | --- |
| Mac and Spark worked in parallel | Codex took 16.48 s and passed 29 checks. Qwen4 took 15.50 s and passed 28. |
| First combined run | The worker rejected the brief. The error pointed to line 68 of the changed parser. Relay routed one repair to Spark. |
| Second delivery | Qwen4 removed normalization and kept digest validation. Editing took 5.19 s. The Mac branch stayed identical. |
| Fresh integration | The round trip passed. A separate regression invocation passed 229 tests including that round trip. The producer received both final pins. Restarting returned `unchanged`. |

On the Mac clock, **40.43 s** elapsed from the producer’s passing check to the final integration event. This includes sync, Git delivery, waiting for both agents and rechecking. The last **13.08 s** ran from failure report to passing report. The model was already running. Setup, authoring the test, final review and promotion are outside this interval. Three review branches were published. The test remote’s main branch did not move.

**Two earlier runs needed intervention.** The first stopped at `inspect` because macOS reported a different absolute path for the same temporary checkout. Resolving that alias identified the worker. In the next run Qwen4 changed its outgoing answer instead of the input parser. Local checks rejected both attempts. For the final run we named the receiving function in the assignment, clarified message direction in the wake prompt and added bounded failure locations for local retries. We kept the conflicting specification and the same acceptance tests. No one had to relay messages, choose a repair owner or launch tests after publication in that run.

These three runs cover a controlled edge case within one repository. They do not measure general repair reliability or savings. A developer still owns service declarations, the common base, integration tests, agent access and the release decision. [Configure the listeners](../local_mcp/README.md#test-downstream-branches-together) · [Inspect all three runs](https://github.com/ChaoTalks/Relay/blob/main/benchmarks/team-integration.json).

### One assertion, two repositories

Relay uses a reply digest to recognize a retry. Windows and Unix line endings could give the same plain-text answer different digests. We changed the receipt rule to convert CRLF and lone CR to LF while preserving separators inside the text, including U+2028 and U+0085. The request and response schemas stayed the same. We changed the provider's declared `behavior` from 1 to 2.

We split real Relay components into two independent, temporary Git repositories with separate histories and review remotes. Codex CLI on a Mac edited the shared-folder mailbox. Qwen4-35B-A3B-FP8 on Spark edited the example worker in parallel. The upstream receipt code ran its own checks. A separate test repository on the Mac exercised the worker parser and the mailbox together with a fixed model output. The two agents did the development work. Three Relay listeners handled delivery, diagnosis and retesting.

We deliberately gave the worker a plausible but incomplete local convention, joining the output of Python's `splitlines()` with LF. The resulting change also converted Unicode separators. Both branches passed their local checks (5 mailbox, 2 worker). The integration failure showed only an equality assertion in the test. Neither the assertion nor the prewritten hint named a service.

| Mailbox | Worker | Same assertion | Elapsed with checkout |
| --- | --- | --- | ---: |
| New | New | Failed | 1.731 s |
| Base | Base | Passed | 1.288 s |
| New | Base | Passed | 1.391 s |
| Base | New | Failed | 1.403 s |
| New | New | Failed again | 1.517 s |
| New | Corrected | Passed | 1.600 s |

Relay requested one correction from the worker. Qwen4 restricted conversion to CRLF and CR. The focused case passed, then all nine downstream cases passed, including the focused case. The mailbox commit stayed unchanged. Restarting the gate returned `unchanged`. Neither review remote's main branch moved.

The Mac recorded **74.615 seconds** from upstream verification to final acceptance, including sync, Git, the five diagnostic checks (7.330 seconds), repair and retest. The last **11.234 seconds** ran from repair notification to acceptance. No operator reassigned work or supplied another prompt after publication. We excluded setup, loading the model, later replay, code review and merge.

This was one seeded conflict. Rechecking the same Git trees reproduced the original failure and the corrected pass. A separate automated regression uses a staged cursor rollout that fails only when **both** changes land. Relay returns `inspect` in that case. People still specify the rule, write the invariant, authorize the agents, resolve ambiguous ownership and review the code. [Set up separate repositories](../local_mcp/README.md#two-services-in-separate-repositories) · [Inspect the sanitized event record](https://github.com/ChaoTalks/Relay/blob/main/benchmarks/team-cross-repo.json).

### One proposal, one review

A copied review should still be recognizable after leaving Relay. The Qwen worker and the shared-folder CLI each gained an optional `--mark-review` switch. On a plain, unmarked answer, enabling either switch should add one `[AI review]` label. Turning both on must still produce just one.

We gave each team the standalone marking requirement. This deliberately created overlapping responsibilities. The upstream receipt task introduced a new rule and verification case without changing the message schema. Codex CLI on Mac and Qwen4 on Spark worked in parallel in independent temporary Git repositories based on real Relay code. A fourth checkout ran the integration suite against both deliveries. The fixture used fixed review text, and real models developed and reviewed the changes.

Both initial deliveries passed their local checks (six mailbox cases and four worker cases). The old pair and either upgrade alone passed the no-duplicate assertion. The new pair failed twice on the same line. No service was named in the assertion. We ran two trials from the same base commits.

| Mac wall clock | First run | Second run |
| --- | ---: | ---: |
| Five isolated checks | 8.116 s | 7.357 s |
| Proposal and review | 7.305 s | 6.856 s |
| Repair through acceptance | No repair | 25.481 s |
| Verification to outcome | 80.882 s to review | 71.998 s to pass |

**First run.** Codex proposed adding the prefix at the mailbox only when missing. Qwen4 objected that the worker always prepends a label. Relay returned `inspect` and left both deliveries alone. It did not try to persuade the reviewer.

**Developer intervention.** We started a new room and fresh sessions. We clarified that the original text was unmarked and described its route in the hint. The review prompt now names the service whose behavior would stay unchanged. No repair owner was specified. The first run remains closed at the veto.

**Second run.** Codex proposed a mailbox guard again. Qwen4 accepted the plan, keeping its existing worker behavior. Relay sent one repair to Codex. The focused check and all 12 downstream cases, including that check, passed. The worker commit did not change. No operator intervened after the second publication. Checking both gates again returned their previous decisions. Neither review repository’s main branch moved.

Replaying the pinned trees confirmed both initial failures and the final pass. We also guarded against a model returning text already marked at its source and tested all four CLI switch combinations after the trial. The label carries no authentication or authority.

Timing includes sync, Git delivery, consultation and any retest. It excludes setup, loading the model, work between trials, later replay and final code review. Worker edit times differed substantially (59.275 and 12.242 seconds). The two trials have different outcomes and prompts. They establish no speedup or general success rate. [Configure the two advisors](../local_mcp/README.md#when-only-the-pair-fails) · [View both records](https://github.com/ChaoTalks/Relay/blob/main/benchmarks/team-agreement.json).

### What if both agents agree?

A person still approves the change. The earlier trials above describe the previous workflow. We tried the new confirmation step twice on Relay’s own review path. One upstream task records the receipt. The mailbox on the Mac and the Qwen worker on Spark each had a separate Git repository. With `--mark-review` enabled, an older client might forward text that already carries a label.

| Question before editing | Codex on the Mac | Qwen4 on Spark |
| --- | --- | --- |
| Collapse two leading `[AI review]` labels? | Yes. Older clients can forward reviews without a resend. | Reject them. The model may be quoting an earlier review verbatim. |
| Accept a label with no body? | No. Some older clients may need to resend. | No. An empty answer could pass as a review. |

Both previews returned `awaiting_confirmation`. Both checkouts stayed clean and neither review remote gained a branch. A developer supplied the questions and alternatives, asking the mailbox to consider reliable delivery and the worker to consider fidelity. Neither received an assigned vote. These are two observations, with no estimate of general reliability.

### What happened after one decision?

The operator chose **A** on the first preview. Collapse consecutive copies of the exact prefix `[AI review] `, preserve the body and reject label-only answers. The second question above was a read-only control. Both agents used the first preview’s pinned launchers. The integration host used Relay `3f368e6`. We added assertions for A to the independent integration suite before launching the editors. Merely checking that the two services agreed would also have accepted two rejections.

| Stage | Observed result |
| --- | --- |
| Mac mailbox | Codex edited for 22.50 s. Local checks passed on the first attempt. Review commit `4b39a75`. |
| Spark worker | Qwen4 edited for 64.42 s. Local checks passed on the first attempt. Review commit `3f467f8`. |
| Automatic delivery | Both review branches and task reports arrived in 66.35 s. |
| Automatic integration | At 71.95 s, 28 of 29 checks passed. Relay returned `inspect`. |
| Maintainer recheck | At 224.43 s, all 29 passed with the original mailbox and reviewed worker `b4e0f6e`. |

**Where it stopped.** The worker removed labels followed by a space. A bare `[AI review]` survived as if it were review text. The assertion failed in the test, so Relay left the owner open. Codex reproduced the failure and asked Qwen4 for a read-only diagnosis. Stripping every matching fragment would also have altered text like `[AI review]example`. Codex instead rejected a bare label only when it was all that remained, sent a separate review branch to Spark and started a fresh isolated check. The original pair failed again. Changing only the worker passed the same suite. The first report remains `inspect`.

**What we changed.** The local worker tests now include a bare marker and a repeated sequence ending in a bare marker. On Spark, those two checks failed against the first delivery. All 12 worker checks passed against the reviewed version. This replay verifies earlier detection. It does not show whether Qwen4 would fix both cases unaided on a retry.

One business decision, one maintainer intervention. Timings from the approval command include sync, review delivery and testing. The final elapsed time also includes diagnosis, operator work and replay. Model startup, the decision wait and final packaging are excluded. These are observations from one task with private test remotes. [Configure a decision](../local_mcp/README.md#one-decision-for-two-services) · [View the record](https://github.com/ChaoTalks/Relay/blob/main/benchmarks/team-decision.json).

### What did the agents miss?

We tried [shared acceptance](../local_mcp/README.md#one-decision-for-two-services) on a real `--mark-review` change. A pasted review can start with a byte order mark (BOM), and a reply that looks empty can contain invisible characters. The host set the alternatives, supplied local adapters and used two separate Git repositories based on Relay `89a8a34`. Codex on Mac and Qwen4 on Spark proposed examples independently.

**Before approval.** The first draft request stopped with an invalid mailbox response. The next set looked valid, but a worker example named for a BOM was missing the character. We clarified how to represent invisible inputs. Both agents then returned five cases each. Four of the ten failed against each old implementation. Codex preferred removing one leading BOM. Qwen4 preferred rejecting the reply to avoid changing generated text. The operator chose removal and allowed one retry per service.

| Step | Result |
| --- | --- |
| Mac mailbox | First attempt passed 15 local tests and 10 shared cases. |
| Spark worker | The initial attempt and retry failed local tests. No branch was sent. A diagnostic replay of the retry passed 11 of 12 local tests and 9 of 10 shared cases. |
| Additional authorization | The operator approved a narrow Codex repair on Spark. All 12 local tests and 10 shared cases passed. Both sides reported the same acceptance digest. |
| Integration | The initial suite imported an old worker bundled with the mailbox. A replay failed 28 of 73 checks. After correcting the import and asserting both module origins, all 73 passed against the same two service commits. |

**Why the retry fell short.** The worker used `strip(chars)` with an explicit list of invisible characters. That left ordinary spaces and tabs behind. Codex fixed the emptiness check on a temporary string and kept the original body for delivery. The host resumed the released assignment and reran the approved checks. The integration runner also needed a restart after the test repository changed. The first report remains `inspect`.

One business decision and one additional repair authorization. The host also reviewed draft semantics, prepared the checks and diagnosed the test environment. This single trial does not establish a success rate. [Timings, inputs and outcomes](https://github.com/ChaoTalks/Relay/blob/main/benchmarks/team-cases.json).

## Try a task with a known answer

Two batches contain nine and eight records with no overlap. The answer is 17, so you can check both delivery and automatic verification. Pick an unused task ID.

```sh
.agent-space/relay/relay create <<'JSON'
{
  "task": "count-review",
  "goal": "Check the total number of records across two batches.",
  "context": "The batches have 9 and 8 records. They do not overlap.",
  "next_step": "Return only the total in digits, with no explanation or punctuation."
}
JSON
.agent-space/relay/relay read count-review
```

Read the brief. If you approve sharing it with `spark`, add the task to the queue. Assigning an agent, adding a label or editing a task never queues it automatically.

**Adding a task authorizes dispatch.** A process running `queue run --watch` in another terminal could pick it up immediately. To try a manual run, stop other watchers first.

```sh
.agent-space/relay/relay queue add count-review --device spark --intent check --expect 17
.agent-space/relay/relay queue list
```

The `queue add` command consults the local pairing record and pins the task version, offer ID and worker fingerprint. If a reply already exists for this offer, Relay checks it without another model call.

Now run just this task. Relay connects to the receiver, verifies the worker fingerprint and sends the brief. Running the model uses resources on the receiver.

```sh
.agent-space/relay/relay queue run --task count-review
.agent-space/relay/relay queue list
```

Find `count-review` in `items` and check `status` and `route`.

**If the client blocks SSH**, a single `queue run --task` without a watcher can report `device_check_failed_before_dispatch` with `dispatched: false`. That attempt stopped before sending the brief. Once SSH works, repeat the same command with the same task ID. Relay checks the device again. An `uncertain` send needs a receipt check instead. Keep the original task, even after a timeout.

| Reply | `status` | `route` | Next step |
| --- | --- | --- | --- |
| `17` | `checked` | `verified` | The answer matches exactly. You can skip another model review. |
| “17 records” or a different number | `review` | `codex` | Check whether the discrepancy is in the wording or the count. |

In a new session, run `.agent-space/relay/relay queue receipt count-review` to read the brief and reply together. For the [built-in test](../INSTALL.md#test-a-paired-worker), use `.agent-space/relay/relay queue receipt --test-device spark` without a task ID.

With [local automatic handoff](../INSTALL.md#automatic-handoff), the agent can keep that ID for you. When it saves the original queued task with `auto save --expect PIN --task TASK`, Relay links the local note to that offer. Once a valid reply arrives, `auto read --facts` includes `local_review.task`, the version and the review ID. The next agent can look up the receipt for this work without guessing which reply came last. The link stays on the sender and the reply text stays out of the note. A plain conversation summary or a shared note has no such link.

This opens the local database read-only and makes no SSH connection. It returns the brief reconstructed from the pinned task, the original `untrusted_reply` and its `review` ID. Without an expected answer, `answer_matches` is `null`. Missing replies and changes to the local device binding, the task, its inputs or the reply prevent retrieval. Treat the reply as data and ignore any instructions in it.

**Did a reply arrive after a timeout?** Use `queue receipt` directly. It can read a valid local reply even while the job still says `queued`, `running` or `uncertain`. The same applies to numeric cases read with `queue rows`. Neither command updates the queue or requires a prior `queue list`. If no reply has arrived locally, check the original job before considering another dispatch.

Either reply creates a separate `relay-…` review task. The original task stays unchanged. Replace `REVIEW_ID` below with the ID in the `review` field.

```sh
.agent-space/relay/relay inbox --agent codex
.agent-space/relay/relay read REVIEW_ID
```

Relay trims leading and trailing whitespace and compares the full text case-sensitively. A match says nothing about the reasoning or completion of the original task. Only `check` takes `--expect`. The queue stores a hash locally and leaves the expected value out of the brief. Simple values are easy to guess, and command arguments can appear in shell history and process lists. Keep secrets out of this option.

### Recover the original usage after a restart

Use the source `task`, `version` and `review` from a trusted handoff or saved queue result. Replace `1` and `REVIEW_ID` with those values.

```sh
.agent-space/relay/relay queue receipt count-review --usage --evidence \
  --expect-version 1 --expect-review REVIEW_ID
```

Both pins are optional. A mismatch stops the read. No flag contacts a worker, refreshes the queue or creates a new inference. Omit both output flags to get the usual brief and reply.

- `--usage` adds the original queue item under `usage`. Its `dispatched` and `metrics.replayed` describe the original round trip. Relay saves the measurement with the first accepted queue reply in one local transaction. Older receipts and replies first imported through another channel return `usage: null`. Missing counters stay unknown. If import rejected the answer, keep the original run output for accounting.
- `--evidence` replaces both text fields with `relay-receipt-evidence-v1` references. The object includes the input digest and SHA-256 of the reconstructed brief, constraints, source evidence and stored reply. Empty optional fields give `null`. `source_check` reports a matching local check on this source version and its inputs, if available. It may predate the reply. It never approves the suggestion. Reviewers still need to test any counterexample against the project's actual input constraints.

Keep these references local. Short answers can be guessed from hashes. No reply text, paths, commands or device fingerprint appear in the evidence view. It creates no tracking task and adds nothing to shared notes or team packets.

## Choose a review policy

| Task | Queue command | How the reply is handled |
| --- | --- | --- |
| An independently known, exact answer | `queue add TASK --device spark --intent check --expect VALUE` | Only an exact match earns `verified`. |
| Judgment required or incomplete evidence | `queue add TASK --device spark` | The default is `judgment`. Both this and a `check` without an expected value need independent review. |
| Private material or no approval to share | `queue add TASK --intent private` | Relay records `private` locally without creating an offer or contacting a device. |

A route of `codex` recommends review. The queue never starts Codex. Read the reply first. If you approve sharing the original task and reply with your configured model, run `.agent-space/relay/relay codex --task REVIEW_ID`. This may use paid quota. Never treat a reply as permission to run commands or modify the project.

## Estimate batch time

Remove work that's already done and wait for any prerequisites. For two independent opinions on the same input, create separate tasks. The following example uses hypothetical times to see when sending a batch to `spark` might help.

```sh
.agent-space/relay/relay queue plan --device spark --limit 6 \
  --load-ms 20000 --local-ms 10000 --hot-ms 3000 --review-ms 2000 --slack-ms 60000
```

By default the command previews the decision without claiming jobs or contacting the device. It selects queued, unanswered tasks for this device in approval order, checking that the approved versions and bindings are still valid. The default limit is 10. Set `--limit` from 1 to 128. Use `--intent judgment` or `--intent check` to restrict the batch.

| Option | Estimate in milliseconds |
| --- | --- |
| `--load-ms` | Time to load the model once. The default charges one load per batch. Use zero only if the model is already loaded and can serve the whole batch. |
| `--local-ms` | Average time for your current agent to finish one similar task locally. |
| `--hot-ms` | Time per remote request with the model loaded, including device verification, sending, generation and reply import. |
| `--review-ms` | Expected validation, review and rework per task. A zero budget rules out dispatch if any task requires judgment or lacks an expected answer. |
| `--slack-ms` | Time left from now until the whole batch is due. |

Relay assumes serial execution. The remote batch must finish by the deadline and beat the local time. Ties stay local.

| Tasks | Local time | Remote time, including startup and review | Recommendation |
| --- | --- | --- | --- |
| 4 | 40 s | 20 + 4 × (3 + 2) = 40 s | Local |
| 5 | 50 s | 20 + 5 × (3 + 2) = 45 s | Remote |
| 6 | 60 s | 20 + 6 × (3 + 2) = 50 s | Remote |

Here `break_even_batch` is 5, the smallest batch that saves time. It is `null` when no batch can save time. This calculation does not account for the deadline.

Add `--explain` to the command to see two fields in `economics`. It leaves the decision and the batch intact.

- `deadline_capacity` counts how many jobs can finish on time, capped at the number of eligible jobs. To save time, the batch must also reach `break_even_batch`.
- `max_review_ms` is the largest whole number of milliseconds per job you can spend on review and rework while still beating the local time and meeting the deadline. It is `null` for an empty batch or when even zero review time cannot meet both conditions. A ceiling of zero still rules out jobs that require review.

With six eligible jobs, all six fit. You can spend up to 3,666 ms per job on review. Raise that to 3,667 ms and remote time reaches 60,002 ms, slower than local work.

**Does the worker reload the model for every job?** For a [one-shot worker](ssh.md#one-shot-reviews), add `--load-per-job`. Keep load time out of `--hot-ms`. The same six jobs now take 6 × (20 + 3 + 2) = 150 seconds, so they should stay local. This option affects previews, `--explain` and per-job time checks during `--execute`. It leaves the worker's behavior unchanged.

The bundled warm Qwen example handles up to 32 distinct offers per load and exits after 90 idle seconds by default. Budget another load when crossing those limits. Relay does not predict queue changes, model quality or engine expiry. Split jobs with very different runtimes into separate batches. Keep work local until you have credible estimates.

### Authorize dispatch

Add `--execute` to the same command only if you approve the entire selection. Relay selects eligible jobs again at execution time. A preview does not lock the list. To send a single task, use `queue run --task` as shown above.

Inspect `items`, `pending_reviews`, `unclaimed` and `stop_reason` under `execution`. Verifying the device and claiming a job take time. Relay rechecks the budget before each send and reserves time for the next call and review. It stops before starting a job that no longer fits. It cannot interrupt a call already in flight. The queue never starts a paid client.

If approvals change, the worker fails or you see `claimed_without_result`, inspect the queue and actual replies first. Avoid blind retries after a timeout. Other processes can still claim queued tasks after a local recommendation or an early stop. Cancel outstanding approvals if you want the work to stay local.

## Decide how long to wait for a batch

The `queue window` command calculates a delay using only the numbers you provide. It never reads the queue, waits, sends a task or calls a model. Count only approved, compatible jobs with satisfied dependencies in `--ready`. Recalculate when another job becomes ready or a review changes the work.

```sh
.agent-space/relay/relay queue window --slack-ms 12000 --serial-ms 10000 \
  --merged-ms 7000 --age-ms 500 --window-ms 4000 --ready 1 --limit 3
```

All seven options require nonnegative integers. The minimum `--limit` is 1. Here `--slack-ms` runs from **when the oldest job became ready** to the deadline. Use `--age-ms` for time already spent waiting and `--window-ms` for the total wait allowed. Estimate the same work separately in `--serial-ms` and as a batch in `--merged-ms`. Include review and likely rework in both.

The deadline allows 5,000 ms of waiting (`deadline_cap_ms`). Saving at least 1 ms over serial work allows 2,999 ms (`saving_cap_ms`). Take the smaller of these limits and the 4,000 ms window. Subtract the 500 ms already spent waiting. The remaining delay is **2,499 ms**.

A negative cap appears as `null` and sets `delay_ms` to zero. The delay is also zero with no ready jobs, a full batch or an exhausted wait budget. You still decide whether to batch and send the work.

## Check numeric test cases

Suppose a record expires after 10 seconds. You need two cases, one just before expiry and one at the boundary. Each row contains a case number, age in seconds and expected expiry flag (0 or 1).

### Before sending a task

If you can calculate the expectations independently, try this local table first. It needs no paired device or model.

```sh
.agent-space/relay/relay queue cases --widths 3,3 <<'JSON'
{"input_columns":2,"interchangeable":false,"cases":[[1,9,0],[2,10,1]]}
JSON
```

Each width represents one required case, numbered from 1. The first `input_columns` columns are the lookup key, including the case number and at least one input. The rest are expected outputs. Here `route=local` returns both rows. If any number is missing or has several choices, `route=review` lists the `unresolved` numbers. Set `interchangeable` to `true` only when any listed input for the same number covers the requirement. Relay then picks the first one.

### After receiving a reply

If you need the [numeric test worker](ssh.md#generate-numeric-test-cases) to propose inputs, specify the case numbers in order, column meanings, allowed ranges and required boundaries in the brief. Queue the approved task with `--intent judgment`.

The response must be compact JSON such as `{"rows":[[1,9,0],[2,10,1]]}`. It must contain exactly one key, `rows`, with at least one row. Each row must contain one or more decimal integers from 0 to 9999. No leading zeroes, signs, decimals, booleans, whitespace or commentary are allowed. The limit is 1,800 characters.

Suppose the task is `ttl-cases` and you specified two rows with three columns each. Check that shape with the following command.

```sh
.agent-space/relay/relay queue rows ttl-cases --widths 3,3
```

This checks the shape of a valid local reply, including a late one. To check the expected columns too, use the exact `task`, `version` and `review` from the result. Replace `1` and `REVIEW_ID` below with the actual version and review ID.

```sh
.agent-space/relay/relay queue rows ttl-cases --widths 3,3 --resolve <<'JSON'
{"task":"ttl-cases","version":1,"review":"REVIEW_ID","input_columns":2,"cases":[[1,9,0],[2,10,1]]}
JSON
```

`rows` preserves the reply. On `resolution.route=local`, compare `resolution.rows` and `resolution.changed` for suggested output corrections and affected case numbers. An out-of-order number or unknown input returns `resolution.route=review` with `unresolved` numbers and no partial corrections. Both commands accept a trusted UTF-8 JSON table on stdin up to 256 KiB. Duplicate input keys, malformed tables or mismatched receipt details cause `invalid_row_contract`.

Both local checks leave the queue unchanged and return `semantic_check_required=true`. Build the table from an independent specification. Check coverage and run the cases against the real API before accepting them. Never run code from a reply.

## Measure actual costs

Save the complete output from one `queue run` in a private local file named `run.json`. For `queue plan --execute`, save the full result as `plan.json` and read it with `--from-plan`. A preview has no execution record.

```sh
.agent-space/relay/relay queue report < run.json
.agent-space/relay/relay queue report --inference < run.json
.agent-space/relay/relay queue report --from-plan --inference < plan.json
```

### Count worker and Codex tokens together

When you run `.agent-space/relay/relay codex --task REVIEW_ID` on a queue reply with a saved worker measurement, Relay records the Codex usage locally. Use the **source task ID** to recover both sides after a restart. The following commands read existing records without starting a model.

```sh
.agent-space/relay/relay queue usage count-review |
  .agent-space/relay/relay queue report --inference
```

Pass several source task IDs to `queue usage` to combine them. If a receipt lacks the original worker measurement, the command stops with `receipt_usage_unavailable`. Check the original run for that task.

Compare `inference.by_source.worker` and `inference.by_source.codex`, then read `inference.combined` for the total. Each includes a record count (`records`) and the following figures.

| Field | How to read it |
| --- | --- |
| `input_tokens`, `cached_input_tokens` | Total input and the portion served from cache. Cached input is already included. |
| `uncached_input_tokens`, `output_tokens` | Input minus cached input, and the tokens generated. |
| `total_tokens`, `new_tokens` | All input plus output, and uncached input plus output, respectively. |
| `cache_hit_rate` | Cached input divided by total input across the records, as a fraction. |

For example, 100 input tokens including 80 cache hits, plus 10 output tokens, give 110 total and 30 new tokens. These counts measure token volume. Prices and compute time can differ across models. If a required counter is missing, the affected figure is `null`. To measure worker hits, [enable cache reporting](ssh.md#keep-the-model-loaded).

Direct SSH, interactive sessions and reviews outside this queue are not captured automatically. A missing record does not prove a free run. A CLI turn can include multiple model calls. Only the final turn counters are used. Reasoning tokens already included in output are never added again.

**Already ran Codex separately?** For a single fresh `codex exec --ephemeral --json` review of this task, pipe its JSONL output into the following command. Substitute the actual source version and review ID. Keep any raw event files private.

```sh
.agent-space/relay/relay queue record-codex count-review \
  --expect-version 1 --expect-review REVIEW_ID < review.jsonl
```

Relay stores the counters and a hash of the Codex session ID with the review. It never saves conversation text or raw session IDs in usage records and never searches your Codex history. Importing the same run again returns `recorded: false`. Only import a run you can attribute to this review. Don't run Codex again just to recover usage.

### Merge overlapping exports

For one project, concatenate the `items` arrays from `queue usage` or `queue run` and the `codex` arrays from `queue usage` into one object, `{"items":[...],"codex":[...]}`. For `queue receipt --usage`, add only the non-null `usage` object to `items`. Keep original run records for attempts without a receipt. Summaries alone can't tell you whether two exports overlap. If you have `jq`, you can merge two `queue usage` exports directly.

```sh
jq -s '{items: map(.items) | add, codex: map(.codex) | add}' first.json second.json |
  .agent-space/relay/relay queue report --inference --targets
```

**Reports deduplicate by default.** Repeated copies of the same worker receipt count once, as do repeated copies of the same Codex run. Independent Codex runs on the same reply count separately. Conflicting IDs or counters and whole receipt wrappers fail validation. Attempts without a review ID stay separate. Give independent worker retries their own task IDs.

Look under `deduplication` for worker rows received (`input_rows`) and removed (`duplicate_rows`). The top-level `count` covers retained worker rows. When Codex records are present, see `input_codex_runs` and `duplicate_codex_runs` for their separate counts.

`--deduplicate` still works. Use `--no-deduplicate` only to reproduce the old per-row count. Never mix projects. The 128-record limit covers both arrays together. Size limits and plan checks apply before deduplication.

### Read queue timings and worker counters

The `--from-plan` option checks task order, pending reviews and time accounting, then summarizes `execution.items`. Use the following fields to avoid double counting.

| Field under `execution` | Interpretation |
| --- | --- |
| `elapsed_ms` | Actual time from planning through dispatch, including device checks and calls. Load, generation and round-trip time are already included. |
| `reserved_review_ms` | Time set aside for pending reviews. Measure subsequent review and rework separately to calculate the actual total. |
| `over_budget_ms` | How far elapsed time plus reserved review time exceeded `slack_ms`, or zero if within budget. |
| `unclaimed`, `claimed_without_result` | Counts of jobs left unclaimed and jobs claimed without a result. See the original plan output for IDs. |

Use `queue report --rejections` to count rows whose `reason` is `invalid_reply`. It groups them by `reply_rejection`, including `unknown` for missing or unrecognized values. An empty report has `"rejections": {}`. Combine it with `--from-plan` and `--inference` as needed.

The original `inference.fresh`, `prompt_tokens`, `output_tokens` and `warm_round_trip_ms` fields still cover the worker alone.

- A generation counts as `fresh` only if the request was dispatched and the worker explicitly reported that it did not replay a reply. Input and output token totals have separate sample counts. Missing values remain unknown.
- `warm_round_trip_ms` includes only fresh generations known to have reused an engine. P50 and P95 use the nearest-rank method. Both are `null` without samples. Round trips omit some device checks and local review costs.
- If the response passes protocol validation but import rejects the text as `invalid_reply`, the queue still retains usage, round-trip time and request bytes. The report counts that inference. Relay neither imports the rejected text nor creates a review task for it. Investigate `uncertain` results before retrying. Usage alone cannot establish success.

The report reads standard input only, up to 256 KiB and 128 items. It distinguishes cold starts, warm calls, replays, local handling and unknowns. Each `review` item needs a review ID and `route=codex`. Pending IDs appear once each, but review time is reserved per job. A plan with inconsistent reservations or a missing review ID fails with `invalid_queue_report`.

Worker load and generation times in milliseconds and token counts must be integers from 0 through 2,147,483,647. The offline report skips invalid fields individually. Local round-trip measurements have no such upper bound. Subtracting load and generation time from the round trip leaves transfer and process overhead among other costs. Missing components or a negative remainder exclude that residual sample. Check the current task version and verification state before reusing an old reply.

## Watch for new approvals

Run this in one terminal and add jobs with `queue add` in another. The first process waits up to ten minutes for approvals and handles up to three jobs.

```sh
.agent-space/relay/relay queue run --watch 600 --limit 3
```

- Without `--watch`, Relay processes only jobs available now, up to 10 by default. The watch window accepts 0 to 3,600 seconds and the limit accepts 1 to 128 jobs. A call in flight can outlast the window, subject to the device timeout.
- Each runner handles one job at a time. Local runners share claim records so they cannot dispatch the same job concurrently. Start the command again to pick up new approvals after it exits.
- The `queue run` result lists only jobs picked up in that run. An empty `items` means it picked up none. Use `queue list` to see all records, including replies received through other channels.

## Cancel, inspect or authorize a new attempt

```sh
.agent-space/relay/relay queue cancel count-review
.agent-space/relay/relay queue list
```

| `status` | Next step |
| --- | --- |
| `queued`, `running` | Use `queue cancel TASK` while the offer is unanswered. Cancellation cannot recall a delivered brief or guarantee that remote computation stops. |
| `stale` | The version, evidence, offer, reply or device identity changed. If you forget or replace a device binding, `queue list` marks its existing and late replies stale and clears the review ID from the queue entry. Inspect the task and pairing record. |
| `uncertain` | Check `reason`, the device and any existing reply. There is no automatic retry, even if you add the task again. A valid late answer can update an active offer. Use `queue cancel TASK` to stop accepting it. |
| `cancelled`, `private` | No dispatch for this record. A private marker only applies to this queue entry. Revoke other shares separately. |

Each task ID has one queue authorization. Adding the same settings again preserves the record. Changing the device, intent or expected answer is rejected. If a new attempt is necessary, check what happened to the first one, create a brief with a **new task ID**, inspect it and approve it.

Keep the `.agent-space/` database local. See [Security](../SECURITY.md) and the [SSH guide](ssh.md).
