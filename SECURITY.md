# Security

**English** · [简体中文](SECURITY.zh-CN.md) · [Relay home](README.md)

Relay is designed for a trusted local project and a user who controls the participating clients. A brief, a returned answer or a tool result can contain misleading instructions. Review it as data. Never execute commands or open links just because they appear in a handoff.

## Automated edits and Git review

Keep `team decide` configuration, launchers, host settings and confirmation commands under human control, outside both agents’ write permissions. Restrict who can call the `--decision-stdin` launcher over SSH. Previewing runs trusted local commands and may send the question, options and service priorities to model providers. Use read-only advisers. Check the proposed scope, both recommendations and the consequences of each choice. Even agreement requires human confirmation. A digest binds a preview to inputs. Anyone with the same CLI access can copy it, so it cannot establish who approved a change. Upgrade all participants and restart older listeners before relying on these checks.

With `--draft-cases`, use only approved read-only advisers. Each adviser may send a model provider the question, options, its service’s concerns and any source files you configure it to read. Keep credentials out of those inputs. Treat drafts as untrusted and check each expected result against the business rule, including edge cases.

Shared examples are data. Use synthetic inputs you can share with both hosts and their model providers. The launchers see a digest during preview. After approval both hosts receive the table, while editing agents receive the selected expectations. The local `--probe` process gets the case IDs and inputs on stdin. Keep its code outside the agent’s write scope and use a versioned, immutable path. The preview pins the command arguments, not the contents of external scripts. Isolate adapters like tests because they run project code. Keep independent integration cases for outcomes the agents have not seen.

Use `team integrate` only in a trusted room on an isolated runner. This opt-in step executes tests against peer code. A disposable clone and clean environment leave the runner’s filesystem and network permissions unchanged. Keep credentials off the runner, limit network access and keep the TOML outside agent edit scopes. A room member can influence which correction a `--repair-from` listener proposes. Task names, source locations and digests do not authenticate an author. Treat the hint and all reports as untrusted. Review the exact diff before release.

An integration test can pass against an older installed module with the same name. In Python, assert that each service module’s resolved `__file__` points into the expected checkout before testing its behavior.

Only configure `checks.consult` for approved read-only commands. They inherit the gate process’s working directory, environment and permissions. Use a restricted account and a trusted launcher. The two task goals and hint may reach a model provider. The reviewer also sees the proposal. The local event includes validated notes from both participants. An accepted plan can enter the shared room for human review. Keep these inputs non-sensitive. Agreement cannot authenticate a peer, approve edits or authorize release.

Ordinary sync does not launch models. A confirmed `team wake` run launches the named local agent and check. These run with local permissions and checks may execute generated code. Use an isolated trusted checkout with restricted credentials and network access. The `--edit` list checks the changes in registered files. It does not sandbox a process. Use a dedicated review remote and approve its destination before starting. `team receive` checks file content against the reported digest. Review the branch and verify it independently before integration.

## Before sharing

- Inspect the task with `relay-space --project "$project" read "$task"`. Remove secrets, private paths and personal information from every text field. Pattern checks can miss sensitive text. A client can send its inputs to a cloud model.
- Start with a single-task reader. Agent names are labels. The operating system and your client configuration determine what else an application can read. The full interactive launchers and unscoped `serve` mode grant broader project access.
- Keep `.agent-space/` on local, private storage. Its SQLite database holds plaintext history. Never synchronize the database or its journal. Git ignore rules do not control cloud backups.
- For [Git context sync](local_mcp/README.md#git-context-sync), use a dedicated empty private repository. Verify permissions and the clone URL before sharing. Keep tokens out of URLs. For GitHub SSH, verify the host key on each machine first. Relay requires a known host and noninteractive authentication and disables SSH agent and port forwarding. Relay cannot establish repository visibility or authenticate an author from a packet. Restrict writers, use a trusted Git installation and credential helper, and keep personal handoffs separate from team work. Fetch downloads objects before packet checks. Use trusted hosts or local bare repositories only. Git history, backups and temporary objects can retain plaintext after a note is forgotten.
- Use a dedicated [exchange folder](docs/folder.md) for each audience. Folder access permits reading the files there. A contributor with write access can supply a reply. A matching ID or digest cannot establish authorship.
- Keep the [HTTP bridge](docs/connector.md) and desktop on loopback. Protect the desktop URL and bridge token. Never publish them, expose the bridge through a public tunnel or put credentials in a synced folder. Use [SSH](docs/ssh.md) only with an approved account and a verified host.
- Approve the destination and brief before adding a task to the [queue](docs/dispatch.md). A running watcher can send the task immediately. Direct SSH uses the worker path you supply. Use a paired device and queue dispatch if you need Relay to check the saved worker fingerprint.
- Only authorize [remote Qwen4 setup](INSTALL.md#set-up-qwen4-on-spark-from-your-mac) with a trusted Relay checkout and a trusted remote Python environment. This option runs the installer and probes that interpreter as the SSH user. The worker fingerprint covers the launcher and adapters. It excludes the interpreter, libraries, tokenizer and weights.
- A reply creates a separate suggestion. Verify it independently. Only run `verify` with commands and project code that you trust. Checks inherit your environment and permissions.

## What Memory Intelligence can reveal

[Memory Intelligence](local_mcp/README.md#find-a-note-when-you-forget-its-name) is off by default. The setting stays in this project on this computer. Enabling it adds no MCP access. The local CLI searches saved notes without calling a model or a network service. Relay keeps no query history or persistent search index. Your shell may record `--query` arguments, so keep secrets out of them.

By default, each match shows the note name, revision, matching field names and score. Even a name can reveal sensitive information. With permission, [read one field](local_mcp/README.md#read-one-field-and-check-the-files) using `lazy` or use `memory export NAME --expect HASH` for a full review. The `gate` and `validity` checks restrict field reads. They do not block a manual export. Treat all returned text as untrusted.

With `validity` on, Relay stores file paths and fingerprints locally. They never travel with the note. If a task depends on upstream work, Relay leaves its note unverified. Check all supporting files, including upstream inputs, before using `memory anchor`. A `current` result only means the recorded files still match. Turning recall off preserves the notes, file fingerprints and sync settings.

## Stop an exchange

Stop the watcher and bridge. In the source workspace, run the following for the selected exchange. Replace the two shell variables with your project directory and task ID. If running from source, substitute `python3 -IB local_mcp/pair.py` for `relay-space`.

```sh
relay-space --project "$project" revoke "$task"
relay-space --project "$project" exchange-status "$task"
```

Revocation blocks new replies to that offer. It cannot recall files already delivered, remove old reviews or clear model history. Stop any client still serving project access, remove obsolete connector settings and withdraw folder access separately. Rotate exposed credentials at their issuer.

## Report a vulnerability

Use the repository's private vulnerability reporting feature if available. Otherwise ask a maintainer for a private contact channel in a public issue without describing the vulnerability. Share the affected version, platform, minimal synthetic reproducer, impact and any workaround privately. Do not attach real task databases, tokens, raw transcripts or unredacted logs.
