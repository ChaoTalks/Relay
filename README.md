<p align="center">
  <img src="assets/relay.svg" width="72" height="72" alt="">
</p>

<h1 align="center">Relay</h1>

<p align="center"><strong>Hand off work between AI agents without repeating the context.</strong></p>
<p align="center">
  <strong>English</strong> · <a href="README.zh-CN.md">简体中文</a>
</p>
<p align="center">
  <kbd>Python 3.11+</kbd> &nbsp; <kbd>macOS · Linux</kbd> &nbsp; <kbd>MCP</kbd> &nbsp; <a href="LICENSE"><kbd>MIT</kbd></a>
</p>
<p align="center">
  <a href="#use-cases">Use cases</a> · <a href="#quick-start">Quick start</a> · <a href="PRODUCT.md">How it works</a> · <a href="INSTALL.md">Install</a> · <a href="#connect-your-agents">Connect agents</a> · <a href="SECURITY.md">Security</a>
</p>

You fix a pagination bug with Codex. Tomorrow, you open the same project in Claude Code and ask one question.

> What if the last page is full?

With [automatic handoff](INSTALL.md#automatic-handoff) enabled for both agents, Claude Code can see that you already tested 49 and 51 rows, that a page holds 50 and that the cursor determines when to stop. It can go straight to the 100-row case.

You can skip the save and resume prompts. The next agent reads the findings and evidence, checks them against the project and takes its instructions from you. Relay keeps the note on this computer by default. A cloud agent may send it to its provider.

[Walk through the fix and the regression test →](PRODUCT.md)

## Use cases

- **Two services need the same business rule.** If a reply arrives with two review labels, should both services keep one or reject the reply? [Compare both recommendations and choose once](local_mcp/README.md#one-decision-for-two-services). Both agents wait for your decision, even when they agree. Ask both agents to draft shared examples, then check each implementation against the approved results before branch delivery. [See what needed a human after a retry](docs/dispatch.md#what-did-the-agents-miss).
- **Each upgrade works on its own, but the pair fails.** Optionally [let one agent propose a fix and the other review it](local_mcp/README.md#when-only-the-pair-fails). A veto stops the run. An agreed fix still needs your approval. [Read about a veto and a successful repair](docs/dispatch.md#one-proposal-one-review).
- **Find which repository broke a shared rule.** Two agents work in separate Git repositories. The payload still looks right, yet an integration assertion fails. Relay can [test each branch against the other service’s baseline](local_mcp/README.md#two-services-in-separate-repositories) and show which change to review. [See what happened on Mac and Spark](docs/dispatch.md#one-assertion-two-repositories).
- **Both services pass their tests, but the handoff fails.** [Test review branches together](local_mcp/README.md#test-downstream-branches-together) in a disposable checkout. If a failure points to one changed file, approve a correction by that owner. Relay waits for the new branch and reruns the checks. [See how Codex and Qwen4 handled a Unicode mismatch](docs/dispatch.md#when-two-green-branches-disagree).
- **Keep an export service in step with the orders API.** The exporter can ignore a new `total` field, but what happens when the last page returns `null` for the cursor? [Link the two tasks and declare their interfaces](local_mcp/README.md#team-handoffs). [Start a local listener](local_mcp/README.md#wake-downstream-agents-and-send-code-for-review) for each consumer. Once you confirm the change, Relay can start the affected agents, run your checks and deliver separate Git branches for review. Your team decides what to merge. [See Codex and Qwen4 pick up the same change in parallel](docs/dispatch.md#one-change-two-agents-in-parallel).
- **Keep two agents in the loop.** While a local model works on a test, your laptop agent can pick up its latest findings over [a shared folder or SSH](local_mcp/README.md#sync-one-note-across-computers). Give concurrent tasks separate notes. Share code separately. If your team requires review, [hand off a snapshot through Git](local_mcp/README.md#handoffs-through-git).
- **Hand a task to a teammate’s agent.** You own the API. Your teammate owns the web app. Does the app still show *Next* when the last page is full? Send that question and the cursor rules through a [shared folder](docs/folder.md#connect-the-reviewing-agent). Your teammate opens their agent and asks it to check the frontend code and reply. Your watcher collects the answer as a separate review.
- **Review two parts of a fix with Qwen on Spark.** Ask Codex on your Mac to send separate questions about page size and cursor handling. If you narrow the first question, [Relay can keep both reviews together](docs/dispatch.md#continue-after-a-task-changes). Open the same project in a new session and say **“Continue.”** Codex can check each reply against the code.
- **Pick up three fixes at once.** One reply is late, one fix passed its tests and one request changed. Say “Continue.” The assistant can work on the open review and skip the completed one. Relay can [find the Python files and tests changed together](docs/dispatch.md#how-relay-finds-the-files-to-check-next-time) and flag the fix for review if any of them change.
- **Pick up on a laptop tomorrow.** [Sync one progress note](local_mcp/README.md#pair-once-and-keep-syncing-after-login) and separately allow automatic updates. Check out the same code with Git. Even a read-only investigation can leave a useful clue about which test to try next.

[What happened when Codex handed three changes to Qwen4 and a new Codex session reviewed them →](docs/dispatch.md#across-machines-with-one-word)

Relay never reads your chat history. Automatic handoff depends on the agent following project instructions. Closing the session early can lose the latest update. With the Relay skill you can still say **“Save my place”** or **“Pick up where I left off.”**

Building an agent app? If you already have a user-visible conclusion and permission to save it, [pass it directly to Relay](local_mcp/README.md#reuse-a-finished-result) without asking a model to summarize it again.

## Quick start

Start on macOS or Linux with Python 3.11+ and access to [ChaoTalks/Relay](https://github.com/ChaoTalks/Relay).

**Ask your coding agent.** Open the project where you want to use Relay and send Codex this request.

> Clone https://github.com/ChaoTalks/Relay.git into a temporary directory, install Relay for Codex in this project, run the self-check and use Relay’s `auto on` to enable local handoff in `AGENTS.md`, leaving sync off.

For Claude Code, use “Claude Code”, `auto on --client claude` and `CLAUDE.md` in the request. Open a fresh session after installation and work as usual. Review the project instructions before committing. [Check the settings or turn off automatic handoff](INSTALL.md#automatic-handoff).

**Mac and Spark?** If [SSH and Qwen4 are ready](INSTALL.md#set-up-qwen4-on-spark-from-your-mac), substitute your Spark paths and send Codex this instead.

> Clone `git@github.com:ChaoTalks/Relay.git` in a temporary directory, install Relay for Codex here, enable local handoff in `AGENTS.md`, and set up and pair the Qwen4 worker on my verified SSH host `spark` using `/srv/Qwen4-35B-A3B-FP8` and `/srv/q4env/bin/python`, sending only the built-in test and leaving sync off.

Want a first code review too? Use the [one-request example](INSTALL.md#first-code-review) with a sample you can share. It limits the Spark to one review and leaves the edit and tests on your Mac.

**Try the CLI in a temporary project.** Run `git clone https://github.com/ChaoTalks/Relay.git && cd Relay` in your terminal. If you already have the source, open the directory containing `install.py`. The check below runs offline using only the Python standard library. You can try it without a GPU or a model account.

```sh
P=$(mktemp -d)
python3 -IB install.py install --project "$P" --client generic
```

Look for `ok`, `checks.mcp_read` and `checks.local_reply` all set to `true`. This checks the launcher, a scoped MCP read and a local reply. Only the temporary project has Relay installed. Next, [install it in your own project](INSTALL.md#install-in-one-project) or [test a paired worker](INSTALL.md#test-a-paired-worker).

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
| Keep a saved note current on two machines | [Note sync](local_mcp/README.md#sync-one-note-across-computers) | Updates to one named note through a shared folder or SSH |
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

Advanced guides · [Pair a device](docs/devices.md) · [Warm workers](docs/ssh.md#keep-the-model-loaded) · [Structured test cases](docs/ssh.md#generate-numeric-test-cases) · [Dispatch and cost reports](docs/dispatch.md) · [SSH protocol](docs/ssh.md)

## Security

- Keep `.agent-space/` private and local. It contains plaintext history. Sync only the dedicated exchange folder. Anyone with folder access can read the briefs, and writers can submit replies.
- Inspect all text before sharing. A model client may send it to a provider. MCP permissions apply only to that connection. Your client's existing file and shell permissions still apply.
- Treat replies as untrusted suggestions. To stop accepting new replies, run `python3 -IB local_mcp/pair.py --project "$P" revoke sample-review`. Revocation cannot recall copies already delivered.
- Keep the desktop and [HTTP bridge](docs/connector.md) on loopback. See the [security policy](SECURITY.md) for access control and vulnerability reporting.

## Contributing

Bug reports, tests and documentation improvements are welcome. Start with a small example using synthetic data. See [Contributing](CONTRIBUTING.md) for the test and packaging commands and the [changelog](CHANGELOG.md) for recent changes.

## License

[MIT](LICENSE) © Relay contributors.
