# Pair an SSH worker with a project

**English** · [简体中文](devices.zh-CN.md) · [README](../README.md)

Suppose you write code on a Mac and want to ask Qwen on your Spark for an occasional review. Once SSH is set up, you can give the remote worker a name and use it whenever you queue work in this project.

**Spark with Qwen4 FP8?** [Set up its separate worker from the Mac](../INSTALL.md#set-up-qwen4-on-spark-from-your-mac). That command also pairs the worker. Skip the default installation below. A name already assigned to another model needs to stay distinct, for example `spark-q4` in place of `spark`.

If you have [installed Relay](../INSTALL.md) on the Mac, verified the SSH alias `spark` and installed the default worker below, run this from your project root on the Mac.

```sh
.agent-space/relay/relay device add spark
```

The first successful pairing returns `created: true`, `verified: true` and a 64-character hexadecimal fingerprint. Pairing sends no project data and leaves the model unloaded. [Send a sample](../INSTALL.md#test-a-paired-worker) to check the round trip, or [queue a task](dispatch.md) when you're ready to share work.

## Install the worker on the Spark

Any compatible Linux host that can run the model and accept SSH connections will do. You'll need local model weights and Python 3.11 or later with vLLM installed. The model directory must contain `config.json`.

On the receiver, open the directory containing a trusted copy of `Relay.pyz`. Replace both paths with absolute paths on that machine. To install from source, substitute `install.py` for `Relay.pyz`.

```sh
python3 -IB Relay.pyz worker \
  --model /opt/models/Qwen3-30B-A3B-FP8 \
  --python /opt/models/.venv/bin/python
```

The installer writes a launcher and two Python modules to `~/.relay-worker/` under the receiving account. It leaves SSH settings alone and downloads nothing. The worker loads the model on the first request and exits after 90 idle seconds by default. See the [SSH guide](ssh.md) to adjust this interval or use an existing inference service.

## Check the connection and pair from your Mac

Confirm the host key with the administrator or another independent trusted source, then configure the alias in OpenSSH. The following command checks that login works without prompting. Investigate unknown or changed keys before proceeding. Keep host verification enabled and never give your agent a password or private key.

```sh
ssh -o BatchMode=yes -o StrictHostKeyChecking=yes -T spark true
```

Run these commands from the project root. If you're using a checkout, replace `.agent-space/relay/relay` with `python3 -IB /absolute/path/to/relay/local_mcp/pair.py --project "$PWD"`.

```sh
.agent-space/relay/relay device add spark
.agent-space/relay/relay device list
.agent-space/relay/relay device check spark
```

| Command | What it checks |
| --- | --- |
| `add spark` | On first use, connects only to `spark`, resolves `~/.relay-worker/worker` on that host, inspects the files and saves the fingerprint. There is no network scan or directory search. |
| `list` | Reads local names, task timeouts in seconds and fingerprints. Offline devices still appear. |
| `check spark` | Reconnects and compares the worker with the saved fingerprint. A result of `verified: true` means the fingerprint matches. You still need a real task to check the GPU and model output. |

Running `add spark` again keeps any settings you omit, including custom hosts and paths. An exact match returns `created: false`. Relay rejects changes to the host, worker, timeout or fingerprint and preserves the previous record.

### Use a different name or worker path

If you normally log in as `reviewer@my-spark`, you can name that worker `bench` in this project. For a custom worker, supply the full path when you first pair it.

```sh
.agent-space/relay/relay device add bench --host reviewer@my-spark \
  --worker /opt/relay/qwen-review --timeout 350
```

`--worker` takes an absolute path to a remote executable. Each component can contain ASCII letters, digits, dots, underscores and hyphens. Relay rejects `.` and `..` components. Put arguments in the launcher script. Task timeouts default to 460 seconds and accept 1–3,600 seconds. Each SSH request during pairing has a 20-second limit, or the task timeout if shorter.

### Remove or replace a device

Forget the name when you're done using the device. To pair a newer worker under the same name, verify the replacement independently before removing the old record and repeating `device add`.

```sh
.agent-space/relay/relay device forget spark
```

Only this project's pairing record is removed. The remote worker, SSH configuration, previously sent briefs and replies remain in place.

## What the fingerprint covers

OpenSSH manages the host key. Pairing requires strict host key checking and disables automatic host key updates, agent forwarding and port forwarding. Relay stores a separate worker fingerprint so you can detect changes after pairing.

- The fingerprint includes the SSH destination, absolute worker path, remote node name and account UID.
- Relay inspects the launcher and any adjacent `warm_worker.py` and `qwen_worker.py` files. It includes each file's name, owner, permissions and content digest.

A fixed Python script reads the path from standard input and inspects the files without executing the worker. Model weights, the interpreter, third-party dependencies and other external files are outside the check. The remote account could still modify files between inspection and execution. Only pair hosts, accounts and programs you trust.

## Troubleshooting

| Symptom | What to check |
| --- | --- |
| Connection or inspection failed | Test SSH login as above, then verify that `python3` is available on the receiver and the launcher is executable. |
| `qwen4_model_missing`, `qwen4_tokenizer_missing` or `qwen4_python_missing` | Check the **receiver's** paths for the model configuration, its `tokenizer-compat` directory and the vLLM interpreter. |
| `qwen4_setup_failed` | Check Python and vLLM on the Spark. A different installation or idle interval at the same location also blocks setup. Inspect the existing worker before changing anything. |
| Unsafe directory or file | Avoid symlinks anywhere in the path. Directories and scripts must belong to the login account or root and deny writes to group and others. Root-owned sticky temporary directories are allowed only as ancestors. Scripts must be regular files with a single hard link, no setuid or setgid bits and a size of 1 byte to 2 MiB each. Prefer the default private installation in the user's home directory. |
| `device_name_conflict` | Another configuration already uses that name. Check the destination before choosing a new name or removing the old record. |
| `device_changed` | A file, permission or device identity changed. Investigate the change and verify the new setup before pairing again. |
| `unsafe_device_store` or `invalid_device_store` | Check the local directory, permissions and Git ignore rules below. Preserve unfamiliar configuration while you investigate. |

Relay stores pairings in the project's `.agent-space/devices.json`. It creates the directory with mode `0700` and the file with mode `0600`. Updates use an atomic replacement in the same directory. The record contains SSH destinations and worker paths. It stores no passwords or keys.

If an older workspace reports `unsafe_device_store`, check `.agent-space/.gitignore`. A shared shell setting such as `umask 0002` could leave it writable by a group. Confirm that it is your own regular file with one link and a single line containing `*`. If so, restore its permissions with `chmod 600 .agent-space/.gitignore` and retry `device list`. Relay leaves existing files untouched.

This rule only affects new, untracked files. It cannot prevent cloud sync or protect previously committed files. Keep the whole `.agent-space/` directory local. To sync briefs, use a [dedicated exchange folder](folder.md).
