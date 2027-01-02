<p align="center"><img src="assets/relay.svg" width="60" height="60" alt=""></p>

<h1 align="center">Relay · Agent Council</h1>

<p align="center"><strong>Your team’s coding agents review cross-service changes together in real time.</strong></p>
<p align="center">
  <strong>English</strong> · <a href="README.zh-CN.md">简体中文</a> · <a href="PRODUCT.md">How it works</a> · <a href="#quick-start">Quick start</a> · <a href="INSTALL.md">Install</a> · <a href="#security">Security</a>
</p>

You own checkout. A teammate owns invoicing. When the discount rule changes, your agent checks whether splitting an order changes the price. At the same time, your teammate’s agent checks how to refund a single item.

**Relay brings both recommendations, their reasoning and the proposed tests into one review.** You decide which rule to use and what each agent can edit.

**[Use your existing GitHub organization](INSTALL.md#github-team).** Give your GitHub team write access to a dedicated private context repository. Each engineer specifies its HTTPS URL in their own project. Your code repositories keep their own permissions. There’s no Relay server to deploy.

[![Codex on Mac and Qwen4 on Spark review the same discount rule in parallel. Full 75-second replay.](https://github.com/ChaoTalks/Relay/blob/main/assets/council/demo-en.gif?raw=true)](https://github.com/ChaoTalks/Relay/blob/main/assets/council/demo-en.gif)

<p align="center">
  <a href="https://github.com/ChaoTalks/Relay/blob/main/assets/council/demo-en.gif"><strong>75-second replay</strong></a> · <a href="https://github.com/ChaoTalks/Relay/raw/refs/heads/main/assets/council/relay-en.mp4">Download MP4 with sound</a> · <a href="https://github.com/ChaoTalks/Relay/blob/main/assets/council/relay-en.srt">English captions</a> · <a href="https://github.com/ChaoTalks/Relay/blob/main/assets/council/demo-zh-CN.gif">中文视频</a>
</p>

## Eight passing tests, one missing cent

In the demo, two sample repositories stand in for two engineers. Codex on a Mac and Qwen4 on a DGX Spark reviewed the same order. Both services passed their four unit tests. The integration check failed.

| Service | How it applies 10% off two $1.05 items | Discount | Total |
| --- | --- | ---: | ---: |
| Checkout | Round once on the order | 21¢ | $1.89 |
| Invoice | Round each line to 11¢ | 22¢ | $1.88 |

Both agents recommended rounding once per order. Comparing their reasoning exposed a question neither recommendation settled. **If the customer returns just one item, which line gets the extra cent?**

We stopped at human approval. Neither service was edited and the six proposed checks were left pending. The video reconstructs two real runs, including a separate check of the amounts in a fresh session. [See what the agents got right and wrong →](PRODUCT.md#one-order-two-totals)

## How a team uses Agent Council

1. **Identify affected services.** [Declare the contracts](local_mcp/README.md#team-handoffs) and [start a listener](local_mcp/README.md#wake-downstream-agents-and-send-code-for-review) for each consumer. Listeners poll for verified updates. In our example the field stayed an integer. An explicit change in the behavior version flagged both services.
2. **Review in parallel.** Each engineer configures a trusted agent and its scope. [Preview a joint decision](local_mcp/README.md#one-decision-for-two-services) with `team decide`. Compare both answers and check the boundary cases. Even when the agents agree, edits wait for your approval.
3. **Test the combination.** After approval each agent can run local tests and shared checks, then deliver a separate review branch. A configured [integration listener](local_mcp/README.md#test-downstream-branches-together) waits for both branches and tests them in isolation. Your team reviews and merges the code.

**Three engineers, three repositories.** Suppose Orders proposes cutting the payment window from 30 minutes to 15. The API fields stay the same. The Payments agent flags a charge that could still succeed at minute 20. The Notifications agent spots a reminder scheduled for that same minute. Both agents [track the same Orders revision](INSTALL.md#github-team). Before anyone edits code, the team can decide what to show a customer whose payment clears after the order expires.

[Set up a joint review](PRODUCT.md#run-a-joint-review) · [Connect your agents](#connect-your-agents) · [Try a local handoff](#try-a-local-handoff)

## Use cases

| When something changes | What your team can do |
| --- | --- |
| Several chats are working on one local project | [Choose one chat to collect results and next steps](docs/coordination.md). The others discuss trade-offs first and bring you unresolved questions or requests for approval. |
| The interface looks identical but an assertion fails | [Test each branch against the other service’s baseline](local_mcp/README.md#two-services-in-separate-repositories) to isolate a regression. [See a cross-repository example](docs/dispatch.md#one-assertion-two-repositories). |
| Each upgrade passes alone and only the pair fails | Inspect the mismatch or [have one agent propose a fix and the other review it](local_mcp/README.md#when-only-the-pair-fails). A veto stops the exchange. An agreed fix still needs approval. [See a real veto](docs/dispatch.md#one-proposal-one-review). |
| A teammate needs a second opinion | Send a scoped brief through a [shared folder](docs/folder.md#connect-the-reviewing-agent) or [SSH](#ssh-worker). The reply stays tied to the version reviewed. |
| Someone picks up the work in a new session | [Enable automatic handoff](INSTALL.md#automatic-handoff) to keep findings and evidence with the project. [See what happened with three overlapping tasks](docs/dispatch.md#across-machines-with-one-word). |
| You work solo and switch computers | [Start on your laptop and continue on your workstation](PRODUCT.md#switch-computers-on-your-own). The next agent can see which tests passed and what’s left to check. |

<details>
<summary>More examples and handoff options</summary>

- [Coordinate two downstream changes in parallel](docs/dispatch.md#one-change-two-agents-in-parallel), [test a Unicode mismatch](docs/dispatch.md#when-two-green-branches-disagree) and [see when a retry still needed a human](docs/dispatch.md#what-did-the-agents-miss).
- [Keep a note in sync after login](local_mcp/README.md#pair-once-and-keep-syncing-after-login) or [review a single snapshot in Git](local_mcp/README.md#handoffs-through-git).
- [Keep replies straight after a task changes](docs/dispatch.md#continue-after-a-task-changes), [recheck changed files](docs/dispatch.md#how-relay-finds-the-files-to-check-next-time) or [save an existing conclusion](local_mcp/README.md#reuse-a-finished-result).

</details>

Relay is local-first. It keeps notes in your project by default and never reads your chat history. Automatic handoff depends on the agent following project instructions. Closing a session early can lose the latest update. A cloud agent may send the context it reads to its provider.

## Quick start

**Trying this with a teammate?** [Connect your projects through GitHub](INSTALL.md#github-team), [declare your dependencies](local_mcp/README.md#team-handoffs) and [preview a joint review](PRODUCT.md#run-a-joint-review). The local self-check below leaves other agents idle.

Start on macOS or Linux with Python 3.11+ and access to [ChaoTalks/Relay](https://github.com/ChaoTalks/Relay).

**Ask your coding agent.** Open the project where you want to use Relay and send Codex this request.

> Clone https://github.com/ChaoTalks/Relay.git into a temporary directory, install Relay for Codex in this project, run the self-check and use Relay’s `auto on` to enable local handoff in `AGENTS.md`, leaving sync off.

For Claude Code, use “Claude Code”, `auto on --client claude` and `CLAUDE.md` in the request. Open a fresh session after installation and work as usual. Review the project instructions before committing. [Check the settings or turn off automatic handoff](INSTALL.md#automatic-handoff).

**Switching machines on your own?** Use [direct SSH](local_mcp/README.md#pair-once-and-keep-syncing-after-login) if one machine can reach the other. Otherwise, give both machines read and write access to an [empty private Git repository](local_mcp/README.md#git-context-sync). Follow the [HTTPS setup](INSTALL.md#pair-over-https) to install and pair in one command per device, or use your existing GitHub SSH keys. For a new project you can approve future sharing in the install request. For an existing project, pair first and review the note before sharing. After simultaneous offline edits, [compare the versions](local_mcp/README.md#review-offline-edits) and record one decision for both agents. A [shared folder](local_mcp/README.md#sync-one-note-across-computers) works too. Keep code in its own repository.

**Running Qwen4 on Spark from your Mac?** If [SSH and Qwen4 are ready](INSTALL.md#set-up-qwen4-on-spark-from-your-mac), substitute your Spark paths and send Codex this instead.

> Clone `git@github.com:ChaoTalks/Relay.git` in a temporary directory, install Relay for Codex here, enable local handoff in `AGENTS.md`, and set up and pair the Qwen4 worker on my verified SSH host `spark` using `/srv/Qwen4-35B-A3B-FP8` and `/srv/q4env/bin/python`, sending only the built-in test and leaving sync off.

Want a first code review too? Use the [one-request example](INSTALL.md#first-code-review) with a sample you can share. It limits the Spark to one review and leaves the edit and tests on your Mac.

**Try the CLI in a temporary project.** Run `git clone https://github.com/ChaoTalks/Relay.git && cd Relay` in your terminal. If you already have the source, open the directory containing `install.py`. The check below runs offline using only the Python standard library. You can try it without a GPU or a model account.

```sh
P=$(mktemp -d)
python3 -IB install.py install --project "$P" --client generic
```

Look for `ok`, `checks.mcp_read` and `checks.local_reply` all set to `true`. This checks the launcher, a scoped MCP read and a local reply. Only the temporary project has Relay installed. Next, [install it in your own project](INSTALL.md#install-in-one-project) or [test a paired worker](INSTALL.md#test-a-paired-worker).

**Several chats on one project?** Run `python3 -IB local_mcp/pair.py coord demo --output demo.html` and open the offline snapshot. [Set up session coordination](docs/coordination.md) to collect results in one chat and bring unresolved choices or approval requests to you.

To explore the desktop demo, run `python3 -IB local_mcp/pair.py desk --demo --open`. It uses a separate workspace. Keep the URL private and press Ctrl+C to stop the server.

## Try a local handoff

Run the three steps in one terminal from the Relay directory. This example uses a fresh project, a temporary folder and a scripted reply. It exercises the delivery path without contacting another machine.

### 1. Write and inspect the brief

```sh
P=$(mktemp -d)
python3 -IB local_mcp/pair.py --project "$P" create <<'JSON'
{
  "task": "sample-review",
  "goal": "Check that a paginated export never skips or duplicates rows.",
  "context": "Pages contain up to 50 rows. Stop when the response has no next cursor.",
  "evidence": "Exports of 49 and 51 rows returned the expected IDs.",
  "constraints": "Use synthetic IDs only. Keep the API unchanged.",
  "next_step": "Suggest one missing test and its expected result."
}
JSON
python3 -IB local_mcp/pair.py --project "$P" read sample-review
```

### 2. Send the brief and reply

The receiving process needs only the exchange folder and the offer ID. Some built-in labels and review instructions appear in Chinese.

```sh
BOX=$(mktemp -d)
ID=$(python3 -IB local_mcp/pair.py --project "$P" folder --folder "$BOX" --task sample-review |
  python3 -c 'import json,sys; print(json.load(sys.stdin)["id"])')
python3 -IB local_mcp/pair.py folder --folder "$BOX" --read "$ID"
printf '%s\n' 'Test two full pages. Expect exactly two requests and 100 distinct IDs.' |
  python3 -IB local_mcp/pair.py folder --folder "$BOX" --reply "$ID"
python3 -IB local_mcp/pair.py --project "$P" folder --folder "$BOX" --task sample-review
```

### 3. Inspect the reply

The last command should report `"status": "answered"`. The inbox now contains a new `relay-…` task. The original `sample-review` stays at version 1.

```sh
python3 -IB local_mcp/pair.py --project "$P" inbox --agent codex
R=$(python3 -IB local_mcp/pair.py --project "$P" exchange-status sample-review |
  python3 -c 'import json,sys; print(json.load(sys.stdin).get("review") or "")')
if [ -n "$R" ]; then
  python3 -IB local_mcp/pair.py --project "$P" read "$R"
else
  python3 -IB local_mcp/pair.py --project "$P" exchange-status sample-review
fi
```

<details>
<summary>Optional · Ask Codex to check the answer</summary>

With the Codex CLI installed and signed in, the following starts a temporary read-only review. It shares both tasks with your configured model and may use paid quota. Run it only if you approve that access.

```sh
[ -n "$R" ] && python3 -IB local_mcp/pair.py --project "$P" codex --task "$R"
```

</details>

## Connect your agents

| Where you work | Connection | What the receiver gets |
| --- | --- | --- |
| Separate service projects | [Single-task MCP](local_mcp/README.md#give-a-coding-agent-one-downstream-task) | A compatibility check for one downstream task. After approval, use `--allow-adapt --confirm DIGEST` to let the agent claim it and report a verified result. |
| Two clients on one computer | [Local MCP](#local-mcp) | Read-only access to selected tasks by default |
| Keep a saved note current on two machines | [Direct SSH](local_mcp/README.md#pair-once-and-keep-syncing-after-login), [Git](local_mcp/README.md#git-context-sync) or a [shared folder](local_mcp/README.md#sync-one-note-across-computers) | Updates to one named note |
| Two computers with a synced folder | [Shared folder](#shared-folder) | A versioned brief and, if allowed, a reply channel |
| A trusted host running a model | [SSH worker](#ssh-worker) | A brief on standard input for a preconfigured program |

[Move a note manually](local_mcp/README.md#take-a-task-to-another-computer) · [Find an older note](local_mcp/README.md#find-a-note-when-you-forget-its-name) · [Read one field or check the files](local_mcp/README.md#read-one-field-and-check-the-files)

### Local MCP

After step 1, generate a reader for a client that supports the Model Context Protocol (MCP). Use `--format codex` for Codex TOML or `--format json` for JSON clients.

```sh
python3 -IB local_mcp/pair.py --project "$P" connect --agent claude --task sample-review --format json --smoke
```

The smoke test reads a summary locally. Add the generated configuration to the intended client yourself. To include the reply after step 3, also pass `--task "$R"` with its actual ID. [Local workspace guide](local_mcp/README.md)

### Shared folder

**Repeat step 1 before each new transport.** One offer accepts one reply. A different second answer cannot replace it.

Use a dedicated folder outside both projects, for example a private folder in iCloud Drive. Set `BOX` to its actual absolute path on the sender. The first command after that publishes the approved brief and prints its `id`. The next polls for up to ten minutes.

```sh
BOX="/absolute/path/to/Relay-reviews"
python3 -IB local_mcp/pair.py --project "$P" folder --folder "$BOX" --task sample-review
python3 -IB local_mcp/pair.py --project "$P" folder --folder "$BOX" --task sample-review --watch 600
```

On the receiver, configure the following as a stdio MCP server, using local absolute paths. Replace `OFFER_ID` with the ID of the approved handoff.

```sh
python3 -IB /path/to/Relay/local_mcp/pair.py peer --folder /path/to/Relay-reviews --id OFFER_ID --allow-reply
```

The running client calls `relay_list`, `relay_read` and `relay_reply`. File sync cannot wake an agent. Omit `--allow-reply` for read-only access. Replacing `--id OFFER_ID` with `--inbox` grants access to **all current and future offers** in the folder.

With `--changes`, a client can poll `relay_changes`. Comparing two offers requires `--inbox --changes`, access to both IDs and a previous read of the base in the same session. The client must verify the text reconstructed from `relay_read_delta`. The folder retains full versions.

After `answered`, continue with step 3. On timeout, check `exchange-status sample-review` and confirm the files have synced before polling an open offer again. [Folder setup and recovery](docs/folder.md)

### SSH worker

Repeat step 1. Verify the SSH host and configure a trusted worker first. Replace `my-spark` with your SSH alias and `/opt/relay/qwen-review` with the worker's absolute path on the receiver. The [worker installer](INSTALL.md#optional-ssh-worker) uses `~/.relay-worker/worker` by default. Direct SSH does not check a saved worker fingerprint. Use [the queue](docs/dispatch.md) for that check. [Qwen example](examples/qwen_worker.py)

```sh
python3 -IB local_mcp/pair.py --project "$P" ssh --host my-spark \
  --worker /opt/relay/qwen-review --task sample-review --timeout 350
```

Inspect the answer as in step 3. On the initial request, choose `--codex` to start an authorized Codex review on a new reply, or `--mcp-config` to generate a version-pinned MCP configuration for `relay_preview` and `relay_review`. These options are mutually exclusive.

For multiple approved tasks, `queue plan` previews whether the batch can finish sooner after startup, inference and review. Supply your own time estimates. Use `--load-per-job` when every task reloads the model. Only add `--execute` when dispatch is authorized. A warm worker can reuse a loaded engine across a burst and exits after 90 idle seconds by default.

If you dispatch a review through the queue, [read the worker and Codex token counts together](docs/dispatch.md#count-worker-and-codex-tokens-together). The report separates cached input from new work and counts overlapping exports once by default.

Advanced guides · [Pair a device](docs/devices.md) · [Warm workers](docs/ssh.md#keep-the-model-loaded) · [Structured test cases](docs/ssh.md#generate-numeric-test-cases) · [Dispatch and cost reports](docs/dispatch.md) · [SSH protocol](docs/ssh.md)

## Security

- Keep `.agent-space/` private and local. It contains plaintext history. Use a dedicated location for shared context. Git history retains plaintext even after you delete a local note. Anyone with folder access can read the briefs, and writers can submit replies.
- Inspect all text before sharing. A model client may send it to a provider. MCP permissions apply only to that connection. Your client's existing file and shell permissions still apply.
- Treat replies as untrusted suggestions. To stop accepting new replies, run `python3 -IB local_mcp/pair.py --project "$P" revoke sample-review`. Revocation cannot recall copies already delivered.
- Keep the desktop and [HTTP bridge](docs/connector.md) on loopback. See the [security policy](SECURITY.md) for access control and vulnerability reporting.

## Contributing

Bug reports, tests and documentation improvements are welcome. Start with a small example using synthetic data. See [Contributing](CONTRIBUTING.md) for the test and packaging commands and the [changelog](CHANGELOG.md) for recent changes.

## License

[MIT](LICENSE) © Relay contributors.
