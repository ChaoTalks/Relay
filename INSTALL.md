# Install Relay

**English** · [简体中文](INSTALL.zh-CN.md) · [Overview](PRODUCT.md) · [README](README.md)

Relay runs on macOS and Linux with Python 3.11+. Once you have the source, installation and verification work offline. You need write access to the project. No administrator privileges or model account are required. The installer leaves global settings alone.

Cloning requires access to [ChaoTalks/Relay](https://github.com/ChaoTalks/Relay). If your GitHub account uses SSH, use `git@github.com:ChaoTalks/Relay.git` in place of the HTTPS URL. Keep access tokens out of prompts.

## Try session coordination with the single-file installer

Download `Relay.pyz` and `SHA256SUMS` from [GitHub Releases](https://github.com/ChaoTalks/Relay/releases/latest). Check the installer’s SHA-256. Run both commands in your project, replacing the path to the download. For an existing installation, follow the [upgrade steps](#change-clients-or-uninstall) first.

```sh
python3 -IB /path/to/Relay.pyz install --project . --client codex
.agent-space/relay/relay coord demo --lang en --output demo.html
```

Open `demo.html` for a sample. [Connect your chats](docs/coordination.md) when ready. Proactive delivery requires scheduling and messaging support in the host.

## Ask your coding agent

Open your target project in a coding agent that can run local commands and send this request.

> Clone https://github.com/ChaoTalks/Relay.git into a temporary directory, install Relay for Codex in this project, run the self-check and use Relay’s `auto on` to enable local handoff in `AGENTS.md`, leaving sync off.

For Claude Code, use “Claude Code”, `auto on --client claude` and `CLAUDE.md` in the request. If you already have a checkout, give your agent the path to `install.py` and skip the clone. [Automatic handoff](#automatic-handoff) is optional. Installing the skill alone leaves it off.

Working with teammates? [Connect your service repositories](#github-team). For personal progress, [pair over HTTPS](#pair-over-https) without SSH. To set up a remote SSH worker, use the [Mac and Spark request](README.md#quick-start) after checking [what the Spark needs](#set-up-qwen4-on-spark-from-your-mac).

<a id="github-team"></a>
## Share tasks across repositories in your GitHub organization

Three engineers maintain `orders-api`, `payments` and `notifications`. They want to check a proposed 15-minute payment window together. **One private context repository and your existing GitHub team are enough for sync.** No Relay server or SSH connection between machines is needed. Each engineer explicitly chooses the same repository URL. Relay never picks one from your organization.

**Set up the repository once**

1. Create an empty private repository such as `ORG/orders-context`. Skip the README, license and ignore file. Reserve it for Relay’s `relay-memory` branch. Keep the three code repositories and their permissions separate.
2. Give the participating team [Write access](https://docs.github.com/en/organizations/managing-user-access-to-your-organizations-repositories/managing-repository-roles/repository-roles-for-an-organization). Check [organization base permissions](https://docs.github.com/en/organizations/managing-user-access-to-your-organizations-repositories/managing-repository-roles/setting-base-permissions-for-an-organization) and everyone with access. With a base role of `Read`, **every organization member can read the plaintext history**, even if only one team can push. A second private repository in the same organization inherits that access too. If the audience is too broad, ask the owner for a restricted destination before sharing.
3. Check that policy allows the first push to create `relay-memory` and each publisher to push directly to it. Organization membership alone does not guarantee this. Each machine needs noninteractive Git HTTPS access, including SSO authorization where required. Keep tokens out of URLs and prompts.

**Testing with one account?** Sign in to Git over HTTPS separately on each machine. A round trip verifies both clients. To check team permissions, repeat with an authorized teammate and verify that an account outside the intended audience cannot read the repository.

**Connect each project**

From each service root, install the same Relay version using a trusted checkout. Replace the path and `ORG`. Skip installation if already set up. The installer’s `--git-context` shortcut is for [personal progress](#pair-over-https).

```sh
python3 -IB /path/to/Relay/install.py install --project . --client codex
```

In `orders-api` only, initialize the team channel once.

```sh
.agent-space/relay/relay memory pair orders --git https://github.com/ORG/orders-context.git --init
```

In `payments` and `notifications`, join without `--init`.

```sh
.agent-space/relay/relay memory pair orders --git https://github.com/ORG/orders-context.git
```

Compare the returned `channel` IDs before sharing. Pairing alone sends no notes. Leave this polling command running in a separate terminal in each project.

```sh
.agent-space/relay/relay team sync orders --watch
```

**Check both directions**

Start with three [local tasks](local_mcp/README.md#coordinate-concurrent-work), one publisher per task. Review what can be shared first. Tracking includes future updates to task text, eligible replies and check summaries. Prefix each command below with `.agent-space/relay/relay`.

| Project | What to do |
| --- | --- |
| `orders-api` | Run `team track orders api` to share the current 30-minute rule. |
| Both consumers | Run `team list orders`. Replace `API_REV` below with the full `revision` of `api`. Run `team read orders api --expect API_REV` and check the rule against the actual contract. Continue only at `ready` or `reported_done`. |
| `payments` | Run `team track orders payment --needs api=API_REV`. |
| `notifications` | Run `team track orders reminder --needs api=API_REV`. |

Back in `orders-api`, check that `team list orders` shows both downstream revisions. Joining alone only proves read access. When the Orders agent updates the task with the 15-minute proposal, run `team plan orders` in each downstream project after sync. Look for `adapt` on `payment` and `reminder`, with the same new `api` revision in `inputs`. Both agents can now review what happens at minute 20.

Sync does not launch models, push service code or approve changes. [Review the rule together](PRODUCT.md#run-a-joint-review) and get human approval before either service changes, even if both agents agree.

## Pair over HTTPS

One command on **each** machine installs Relay, checks it and pairs a personal handoff. Git carries the note. An agent on the Mac can only run the Spark half if it already has a way to run commands there. Otherwise give each local agent its part. Qwen4 needs a local host that can run the CLI. For a team room use [a named pairing](#github-team).

Use one empty **private** repository for this note. Skip the README, license and ignore file. Check its members first. Anyone with read access can read the full plaintext history. Each machine needs noninteractive Git HTTPS access. A browser login alone may not work. Keep tokens out of URLs and prompts.

**Ask your agent.** Replace the URL. Use A for a new project only when you want to grant sharing now. Use B for an existing project, even on a new computer. If in doubt, use B.

**A · New project**

> This is a new project with no previous handoff. Install Relay for Codex from the trusted checkout, check it and pair `relay-current` over HTTPS with my verified empty private repo `https://github.com/ORG/personal-context.git` as the first device. After verifying the destination, you may update `AGENTS.md` and enable automatic sharing of future progress with this channel. Show the channel ID and leave sync off.

**B · Existing project**

> Keep existing work and install Relay for Codex from the trusted checkout if needed. Run the self-check, pair `relay-current` over HTTPS with my empty private repo `https://github.com/ORG/personal-context.git` as the first device and show the channel ID. Leave sharing and sync unchanged.

**On the second device** use this request, even when the checkout is fresh.

> Install Relay from the trusted checkout if needed, run the self-check and join my existing private channel for `relay-current` at `https://github.com/ORG/personal-context.git` over HTTPS without initializing it. Show the channel ID before changing any sharing settings.

Do not uninstall an older version just to retry pairing.

From a trusted Relay checkout, replace the project path and URL. Use only the command for this device.

```sh
# First device, once
python3 -IB install.py install --project /path/to/project --git-context https://github.com/ORG/personal-context.git --init-context

# Second device
python3 -IB install.py install --project /path/to/project --git-context https://github.com/ORG/personal-context.git
```

Check `ok` and compare `pairing.channel` on both machines. Joining proves read access. Verify write access with a return update. If the installer reports `git_https_auth_required`, sign in to Git over HTTPS on that machine and rerun the same command. The installed files can stay. If the second machine reports `git_sync_not_initialized`, check the URL and wait for the first one. Keep an existing pairing intact if the destination differs.

**What happens after pairing?**

- For A, with explicit permission, run `.agent-space/relay/relay auto on --shared --if-empty`. The check and the grant happen together. If a local handoff already exists, was forgotten or has a conflict, stop and follow B. This check covers the local handoff only. It does not classify the project or inspect remote notes.
- For B, pairing keeps the note. If local automatic handoff was on, the first pairing pauses it. Check `auto status` for `channel_changed` and use `continue` locally to inspect the handoff. Only after the owner verifies the channel and approves sharing that note and future updates, run `.agent-space/relay/relay auto on --shared`.
- Start [the watcher](local_mcp/README.md#git-context-sync) separately when authorized. An existing watcher may send a note immediately after approval. If two offline edits conflict, [review them on one device](local_mcp/README.md#review-offline-edits).

## Install in one project

1. Run `git clone https://github.com/ChaoTalks/Relay.git` where you keep your source checkouts. Skip this if you already have the trusted source or a locally built `Relay.pyz`.
2. Open the **target project root**. This is the directory that `--project .` refers to. Substitute the actual installer path in the example. Choose a Python environment you intend to keep because the launcher records the interpreter path.
3. Choose a `--client` value below and run one of the install commands.

| `--client` | What you get |
| --- | --- |
| `codex` | CLI and [Codex skill](https://developers.openai.com/codex/skills/) in `.agents/skills/relay/` |
| `claude` | CLI and [Claude Code skill](https://code.claude.com/docs/en/skills) in `.claude/skills/relay/` |
| `both` | CLI and both project skills |
| `generic` | CLI only, for any client that can run local commands |

**From source**

```sh
python3 -IB "/path/to/Relay/install.py" install --project . --client codex
```

**If you already have a trusted single-file installer**

```sh
python3 -IB "/path/to/Relay.pyz" install --project . --client codex
```

Relay stores its runtime in `.agent-space/relay/`. Project skills may appear in Git. They contain no local device settings. The installer preserves other skills and existing configuration.

## Verify the installation

Read the JSON even when the command exits successfully. Look for `ok: true`, `checks.mcp_read: true` and `checks.local_reply: true`. Relay starts the installed launcher with `--help`, reads a task through MCP and imports a reply in a temporary workspace. These local checks leave your project tasks untouched. To repeat them, run this from the project root.

```sh
python3 -IB .agent-space/relay/install.py doctor --project .
.agent-space/relay/relay --help
```

- **CLI ready** — You can run `.agent-space/relay/relay` immediately. Check `skills` for the skills actually installed. Your client may discover them only in a new session.
- **`skill_permission_required: true`** — The CLI passed the checks, but the project skill still needs permission. To enable it, use the client's normal approval flow for the project's skill directory and repeat the same install command. Keep existing files and permission controls intact.

If the launcher fails after you move or delete a virtual environment, restore the original interpreter or [uninstall](#change-clients-or-uninstall) with a working Python and reinstall with a stable one. Earlier builds of `doctor` could miss a broken launcher. Check the command directly if in doubt.

Installation leaves global MCP settings alone. By default, it stays local and sends no tasks. To share context, pair a [dedicated private Git repository](local_mcp/README.md#git-context-sync) over HTTPS or with your existing GitHub SSH key. To request a review, choose a [dedicated exchange folder](docs/folder.md) or set up an SSH worker below. Keep `.agent-space/` local. Share only approved material and treat replies as suggestions. See [Security](SECURITY.md).

## Automatic handoff

From the project root, enable it once for each agent you use on this computer. These commands enable Codex and check its settings.

```sh
.agent-space/relay/relay auto on
.agent-space/relay/relay auto status
```

For Claude Code, run `.agent-space/relay/relay auto on --client claude`. Use the same `--client claude` option with `auto status` and `auto off`. Without a client option the commands refer to Codex.

Relay appends a short section to `AGENTS.md` for Codex or `CLAUDE.md` for Claude Code, preserving existing instructions. **Check your Git diff before committing.** The instructions can travel with the repository. The setting stays local to this project on this computer.

Open a fresh session and work as usual. The new instructions ask the agent to do two things.

1. Run `auto read --facts --compact` at the start of a project session. For a regular note, verify the findings against the project. For linked local reviews, follow each task’s phase. The current request determines what to do and how to reply.
2. Once it has confirmed a finding or decision, use `auto save` before replying and check the returned revision. A read-only review counts. The agent should skip private work, unrelated questions and requests to avoid memory. It should leave instructions for this turn, credentials and chat logs out of the note.

Relay blocks the save if the note changed since the read, the evidence is flagged as stale, you asked Relay to forget the note or copies conflict. The `--facts` option only changes what the command displays. The full note stays on disk and any authorized sync still carries all its fields.

This depends on the agent following project instructions. Relay never reads your chat history or watches for the app to close. A turn can go unsaved, especially if you interrupt it. A cloud-backed agent can send the brief to its provider. For a manual handoff with the project skill, say “Save my place” or “Pick up where I left off.”

**Integrating Relay into an app?** If the app already holds a result shown to the user, it can [save that conclusion directly](local_mcp/README.md#reuse-a-finished-result) with explicit permission. Project instructions alone cannot collect that result. Regular conversations and existing Relay tasks keep their usual handoff flow.

**Switching computers?** Choose a [private Git repository](local_mcp/README.md#git-context-sync), [direct SSH](local_mcp/README.md#pair-once-and-keep-syncing-after-login) or a [shared folder](local_mcp/README.md#sync-one-note-across-computers) for `relay-current`. Bring the project code separately. If the note already has a sync channel, only allow automatic updates when you approve sharing the current brief and future updates with that destination. Run `.agent-space/relay/relay auto on --shared` for Codex, adding `--client claude` for Claude Code. This grants permission to update the shared note. It does not start sync. A running watcher may send a new version immediately.

Pairing alone never publishes a local automatic handoff. If you see `memory_automatic_local_only`, review the note. To share it, pair the destination and grant permission as described above.

To turn automatic handoff off for Codex, run the following. The saved note remains available. Sync has its own controls.

```sh
.agent-space/relay/relay auto off
```

## Set up Qwen4 on Spark from your Mac

Run the installer **on your Mac**. Both machines need `python3` 3.11+. First [verify the SSH host key and noninteractive login](docs/devices.md#check-the-connection-and-pair-from-your-mac). If you connect as `USER@HOST` instead of using the alias `spark`, add `--host USER@HOST` and keep `spark` as the device name in this project.

On the Spark, you need local Qwen4 FP8 weights with `config.json` and a `tokenizer-compat/` directory, plus a trusted Python 3.11+ environment with compatible vLLM. Relay downloads neither weights nor dependencies. Use absolute **Spark** paths for `--model` and `--python`. The installer path is on the Mac.

From your project root, run the following if you want to load the model and send the built-in 9 + 8 test. Omit `--test-handoff` to install and pair without running inference.

```sh
python3 -IB /path/to/Relay/install.py install --project . --client codex \
  --pair spark --setup-qwen4 --model /srv/Qwen4-35B-A3B-FP8 \
  --python /srv/q4env/bin/python --test-handoff
```

`--setup-qwen4` sends the installer, two worker scripts and their settings over SSH. It installs in `~/.relay-worker-qwen4/` on the Spark, separate from the default worker. Relay won't overwrite a different installation, change SSH settings, sync notes or send project data. The worker exits after 90 idle seconds by default. Use `--idle-seconds` with a value from 1 to 600 to choose another interval at installation.

New paired Qwen4 installs report cached input counts when vLLM provides them. Prefix caching remains off unless enabled separately. For a manual `worker` installation, add `--cache-usage` only after upgrading the sender. [Read both sides of a review](docs/dispatch.md#count-worker-and-codex-tokens-together).

Look for `pairing.verified: true` and, if requested, [check the test reply](#test-a-paired-worker). To enable [local handoff](#automatic-handoff) for Codex, allow the edit to `AGENTS.md` and run `.agent-space/relay/relay auto on`, then `.agent-space/relay/relay auto status`. Open a new session. [Sending a real task](docs/dispatch.md) requires separate approval.

Prefer to install on the Spark yourself? Add `--qwen4` to the `worker` command below. When [pairing a custom path](docs/devices.md#use-a-different-name-or-worker-path), pass the full path to `~/.relay-worker-qwen4/worker` on the Spark, expanding `~` to the remote home directory.

## First code review

Start in a sample project with a pagination loop and a written rule for when to stop. Check GitHub access, SSH and the Spark paths [above](#set-up-qwen4-on-spark-from-your-mac). Replace the host and paths, then send one request from the project root.

> Clone `git@github.com:ChaoTalks/Relay.git` into a temporary directory, install Relay for Codex here and pair Qwen4 on my verified SSH host `spark` using a separate temporary worker with `/srv/Qwen4-35B-A3B-FP8` and `/srv/q4env/bin/python`, preserve existing installations, enable local handoff with sync off, send only this sample’s pagination rule and implementation summary through Relay for one Qwen4 review, then verify the reply, fix the code on my Mac and add tests.

This request authorizes just that summary. For a private project, first agree on what may leave the Mac. A temporary worker is for a trial. For repeat use, install at a stable path. The device name only identifies a pairing in this project.

**Keep the existing worker.** For an isolated trial, skip `--setup-qwen4`. On the Spark, create a private directory with `trial=$(mktemp -d /tmp/relay.XXXXXXXX)`. Copy only `install.py`, `examples/qwen_worker.py` and `examples/warm_worker.py` there, preserving the subdirectory. Run `HOME="$trial" python3 -IB "$trial/install.py" worker --qwen4 --model /srv/Qwen4-35B-A3B-FP8 --python /srv/q4env/bin/python` with your paths. Use the expanded value of `$trial/.relay-worker-qwen4/worker` as `REMOTE_PATH` on the Mac. Pair with `.agent-space/relay/relay device add trial --host spark --worker REMOTE_PATH` using an unused device name.

- **Check the install.** Run `python3 -IB .agent-space/relay/install.py doctor --project .`. Look for `codex` in `skills`. If missing, check the original **install** result for `skill_permission_required: true`. Approve the skill write in your client and retry the local install. A combined install with this error stopped before SSH. Check `.agent-space/relay/relay device list` and finish pairing if needed.
- **Check the review.** Run `.agent-space/relay/relay queue list --compact`, then `.agent-space/relay/relay queue receipt TASK` with the source task ID. A fingerprint check alone never loads the model. If delivery is uncertain, [check the queue](docs/dispatch.md) before sending anything again.
- **Check the fix.** Run the regression test against the original code and the fix. After Codex records completion, `.agent-space/relay/relay auto read --facts --compact` should show `phase: completed` in `local_work`. The original receipt can still say `review`. Keep it as evidence.

## Optional SSH worker

**On the receiving machine**, install the worker only when requested. Use absolute paths to existing offline model weights and a trusted Python 3.11+ environment with vLLM installed.

```sh
python3 -IB "/path/to/Relay/install.py" worker \
  --model "/absolute/path/to/model" \
  --python "/absolute/path/to/venv/bin/python"
```

The installer places the worker in `~/.relay-worker/`. It leaves SSH unchanged and downloads nothing. The model loads on the first review. For [numeric regression cases](docs/ssh.md#generate-numeric-test-cases), first verify support for constrained decoding. Add `--regression-json` to install a separate worker in `~/.relay-worker-json/` and give it a separate device name. Use the default worker for prose.

**On the sending machine**, use only an approved SSH destination with a verified host key and working noninteractive login. Replace `spark` with its SSH alias. Run these commands from the project root for the default worker.

```sh
.agent-space/relay/relay device add spark
.agent-space/relay/relay device check spark
```

A successful check verifies the saved worker fingerprint. It does not test model inference. See [device pairing](docs/devices.md) and [dispatch](docs/dispatch.md). Queue only tasks approved for this device. The agent can prepare the brief directly from the selected work.

## Test a paired worker

If the standard worker is already installed and you have verified the SSH host, you can ask your agent to pair and test it during installation.

> Install Relay for Codex from the source I provided, pair my verified SSH alias `spark`, and send just the built-in 9 + 8 test once, keeping project data local.

From the project root, substitute the actual source path and run `python3 -IB "/path/to/Relay/install.py" install --project . --client codex --pair spark --test-handoff`. If Relay is already installed, use `.agent-space/relay/relay device add spark --test-handoff`.

- **Pair only.** Omit `--test-handoff`. Pairing exchanges worker metadata over SSH and rechecks any saved fingerprint without starting the model. If the local name differs from the verified SSH destination, add `--host HOST`. These commands leave SSH and the remote worker setup alone.
- **Send the sample.** Include `--test-handoff` only with explicit permission to run the model. Relay sends a fixed arithmetic brief without project content. This gives no permission to send your work.

Check `pairing.verified` in the installer output or `verified` in the output of `device add`. If the installer reports `skill_permission_required`, it stopped before SSH. Grant the project skill permission through your client and repeat the install.

A reply ID in `handoff.review` confirms delivery. Only the exact answer `17` sets `handoff.answer_matches` to `true`. The example Qwen worker is instructed to explain its conclusion, so even a correct sum can reach `handoff.status: review`. Read that reply locally. The installer's `ok` covers completion of the requested steps. Check `answer_matches` separately.

Repeating the test in the same project with the same device name and binding returns the original task (`handoff.reused: true`). When present, `handoff.dispatched` tells you whether this invocation sent the sample. If the command fails or the reply is pending, don't resend it. Check `.agent-space/relay/relay queue list` locally, then run `.agent-space/relay/relay read REVIEW_ID` once a review ID appears.

To pick up in a new session, ask your agent to read the last built-in test for `spark` from local records only. You can also run `.agent-space/relay/relay queue receipt --test-device spark`. For [other queued tasks](docs/dispatch.md), use the original task ID.

## Change clients or uninstall

Repeating an identical installation checks file integrity. A matching `generic` install can add project skills in place. To change an existing skill selection or upgrade the installed program, uninstall first, run the new installer, then enable automatic handoff again for the agents you use. Review the destination before authorizing updates to a shared note.

**Already running the new program with older project instructions?** Check `AGENTS.md` or `CLAUDE.md` for `auto read` without `--facts`. Running [`auto on`](#automatic-handoff) again updates an intact block that Relay originally added on this computer. It leaves copied blocks alone. If someone edited the block, review it first. Turning the feature off still revokes access even if the block needs manual cleanup.

Before uninstalling, [turn off automatic handoff](#automatic-handoff) for every client you enabled. To remove a pairing, also run `.agent-space/relay/relay device forget spark` before uninstalling. To uninstall Relay from the current project, run the following.

```sh
python3 -IB .agent-space/relay/install.py uninstall --project .
```

Relay checks its manifest and stops if managed files have changed. It removes only its project runtime and skills. Tasks, replies, saved pairings, unrelated files and the remote worker remain in place.
