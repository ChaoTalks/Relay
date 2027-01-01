# Ask a remote worker for a review over SSH

**English** · [简体中文](ssh.zh-CN.md) · [README](../README.md)

Suppose you're coding on a Mac and want Qwen on a Linux workstation to look for gaps in your tests. Relay sends the brief you selected and brings the suggestion back to your Mac. Your project and database stay local. You don't need a shared folder or port forwarding.

For regular use, [pair the default worker](devices.md) and [queue your tasks](dispatch.md). The queue checks the worker against its saved fingerprint. The direct `ssh --host … --worker …` commands in this guide use the host and executable you specify without consulting the project's pairings. They're useful for a single review or for connecting an existing inference service.

## Prepare SSH and choose a worker

Choose a trusted remote account and verify the host key through an independent channel. On the sender, set up an OpenSSH alias such as `my-spark` and confirm you can log in without prompting. Keep host key checks enabled and passwords out of command lines.

```sh
ssh -o BatchMode=yes -o StrictHostKeyChecking=yes -T my-spark true
```

**Already running a model service?** Write a small adapter that follows the [wire format](#wire-format) below. Read a brief from standard input, call a fixed service and write one answer to standard output. This avoids repeated model loads. Confirm who operates the service and what data it retains. Treat the brief as material for review. Never pass it to a shell or let it dictate file access or commands.

**Using the Qwen examples?** The receiver needs a compatible GPU, vLLM and local weights. The two manual launchers below also use GNU `timeout`. Only Relay core runs on the standard library alone. The examples use the Qwen3 chat template and ask for prose reviews in Chinese. They won't install dependencies or download weights. Check the context length, cache block count and GPU memory fraction in [qwen_worker.py](../examples/qwen_worker.py) against your hardware first.

### One-shot reviews

For plain text only, the one-shot `examples/qwen_worker.py` accepts `--mark-review`. It adds `[AI review] ` when missing and collapses consecutive exact copies at the start to one. It leaves the body untouched and rejects label-only answers. The 1,800-character limit applies both before and after marking. This switch cannot be used with `--regression-json`. The label changes the answer digest. Leave the switch off for exact checks and ordinary retries of unmarked answers.

For the [dedicated Qwen4 FP8 profile](../INSTALL.md#set-up-qwen4-on-spark-from-your-mac), use the installer instead of the Qwen3 launchers below. It uses a local Hugging Face tokenizer, a 4,096-token context, NVFP4 KV storage, FP8 indexer KV and a GPU memory fraction of 0.75. It supports text reviews only. Leave enough memory for a cold start even if another model is idle.

On the receiver, create a private directory such as `/opt/relay` and copy `examples/qwen_worker.py` into it. A directory under your home directory also works. Use absolute paths without spaces. Substitute the actual paths below before running the commands. The script refuses to overwrite an existing launcher.

```sh
(
  set -euC
  cd /opt/relay
  umask 077
  cat > qwen-review <<'SH'
#!/bin/sh
set -eu
umask 077
exec timeout 320 /opt/models/.venv/bin/python -IB /opt/relay/qwen_worker.py \
  --model /opt/models/Qwen3-30B-A3B-FP8
SH
  chmod 700 qwen-review
)
```

This worker exits after one answer. Each review loads the model again, which can take several minutes. Each generation reports `engine_reused=0` and `replayed=0`. If you later use the [queue to estimate batch time](dispatch.md#estimate-batch-time), add `--load-per-job` to `queue plan` to count every load.

### Keep the model loaded

For several reviews in quick succession on a Linux GPU host you have to yourself, try [warm_worker.py](../examples/warm_worker.py). The first request loads the engine and subsequent requests reuse it. Each new offer ID gets a separate inference. Prefix caching is off by default. The worker does not start at boot or listen on a TCP port.

The default `Relay.pyz worker` installation already works this way. For a manual deployment, put both example Python files in the same trusted directory on the receiver. Use a private local directory for the startup lock and Unix socket. Keep the path short enough for Unix socket names and adapt the following paths to your installation.

```sh
(
  set -euC
  cd /opt/relay
  umask 077
  mkdir -m 700 warm-state
  cat > qwen-warm <<'SH'
#!/bin/sh
set -eu
umask 077
exec timeout 440 /opt/models/.venv/bin/python -IB /opt/relay/warm_worker.py \
  --model /opt/models/Qwen3-30B-A3B-FP8 --state-dir /opt/relay/warm-state \
  --idle-seconds 90
SH
  chmod 700 qwen-warm
)
```

**To measure cached input**, upgrade Relay on the sender first. Older senders reject the extra metric. Add `--cache-usage` to either example worker's launcher to report vLLM's `num_cached_tokens` when available. The flag only changes reporting.

To let the warm worker reuse matching prefixes between requests, add `--prefix-cache` to its launcher. Use both flags to [check the hit rate](dispatch.md#count-worker-and-codex-tokens-together). Wait for the previous listener to exit before switching flags. A warm engine can still report zero hits. A replay returns an existing answer without generating new tokens.

Send with `--worker /opt/relay/qwen-warm --timeout 460`. Allow enough time for the first model load in your client as well. The worker handles one request at a time and exits after 90 idle seconds in this example. You can set the idle interval to 1–600 seconds. The process also exits after 32 distinct offers and has a 30-minute lifetime limit.

- **If a reply seems missing**, check locally first. When Relay already has a reply for this offer, it returns that review without starting SSH. Create a separate task for an independent opinion.
- **If the answer was generated but never reached the sender**, retrying the same request can retrieve it while the original process is still alive. Keep the ID, version, text and optional fields identical. Changing any field under an existing ID causes the worker to reject the request. Successful IDs, request digests and answers live only in memory. After an exit or crash, retrying can trigger new inference.
- **Before changing the model or idle interval**, confirm the previous process has stopped. Loading two copies on one GPU can leave other tasks short of memory. An SSH timeout can leave computation running on the receiver.
- Keep worker state on local storage. Avoid shared drives and accounts shared with untrusted users. Use a separate serving deployment for multi-user queues or continuous service.

**The device check passes but the worker won't start.** Pairing checks the launcher. On the receiver, use the launcher's account and state directory to check the directory separately.

```sh
python3 -IB /opt/relay/warm_worker.py --check-state --state-dir /opt/relay/warm-state
```

This reads ownership and permissions only. It expects a private directory with mode `0700` and rejects a symlink at that path. It won't create the directory, change permissions, load a model or test GPU capacity.

Hosts embedding the example can pass `on_event=events.append` to `serve(listener, path, load, idle)` with an empty local list. Each entry contains `event` and `remaining`. A session starts with 32 slots. Each distinct generation uses one and emits `generated`. Replays use none. A normal exit reports `idle` or `limit`. An exception can report `error`. A killed listener may have no final event. Check model load logs separately if a host keeps its engine across sessions. A new listener can return `engine_reused=0` even when the host already has the model loaded. No diagnostic fields go to the sender.

### Generate numeric test cases

Choose this mode only for integer tables. The receiver's vLLM installation must support `StructuredOutputsParams(regex=...)` with a working constrained decoding backend such as xgrammar. Follow the [device setup guide](devices.md), then run this on the receiver.

```sh
python3 -IB Relay.pyz worker --regression-json --idle-seconds 150 \
  --python /opt/models/.venv/bin/python --model /opt/models/Qwen3-30B-A3B-FP8
```

This installs a separate worker in `~/.relay-worker-json/` with its own socket. Neither installation nor pairing tests the decoder. The first task loads the model. Avoid running this and the prose worker on the same GPU at the same time. Back in the sender's project root, use a separate device name and replace the example path with the receiver's absolute path.

```sh
.agent-space/relay/relay device add spark-json --host my-spark --worker /home/user/.relay-worker-json/worker
.agent-space/relay/relay device check spark-json
```

This worker returns [integer tables](dispatch.md#check-numeric-test-cases). A truncated, oversized or malformed generation yields `INVALID_JSON` with its inference metrics. Count that failed attempt in the cost. Use the original device for prose reviews.

## Send a brief

From the Relay directory on the sender, complete [step 1 of the local example](../README.md#1-write-and-inspect-the-brief) to set `P` and create `sample-review`. If you ran the full example, repeat step 1 to start with a fresh task and avoid getting the earlier answer. For a real project, supply the project directory and actual task ID instead.

Read the brief first. Pay particular attention to the evidence and next step. Automated checks can miss sensitive text.

```sh
python3 -IB local_mcp/pair.py --project "$P" read sample-review
```

Once you approve sharing the contents with this host, choose **one** of the following three options. These examples use the manual `qwen-review` launcher. For the default installer, substitute the receiver's absolute path to `~/.relay-worker/worker` and set the timeout to 460 seconds.

### Collect the reply

```sh
python3 -IB local_mcp/pair.py --project "$P" ssh --host my-spark \
  --worker /opt/relay/qwen-review --task sample-review --timeout 350
python3 -IB local_mcp/pair.py --project "$P" exchange-status sample-review
```

An `answered` status means a suggestion is in your local review queue. The `task` field in the SSH result and the `review` field in `exchange-status` point to the same review. The original task stays unchanged and open for further work. If another channel already supplied an answer, Relay returns the existing ID and `dispatched: false`.

### Ask Codex to check a new reply

If you're signed in to the Codex CLI, add `--codex` on the **first** send. Both the task and reply go to your configured model, which may involve a cloud provider and paid quota. Use the previous option to keep the exchange between the two machines.

```sh
python3 -IB local_mcp/pair.py --project "$P" ssh --host my-spark \
  --worker /opt/relay/qwen-review --task sample-review --timeout 350 --codex
```

To [measure both sides](dispatch.md#count-worker-and-codex-tokens-together), use a queued task and explicitly review its receipt instead. Direct `ssh --codex` bypasses queue accounting.

Only a new reply starts Codex. The temporary session uses an empty working directory and a read-only file sandbox. Relay MCP exposes only `work_read` for those two tasks. If login fails or Codex exits early, the reply remains local. Find the ID with `exchange-status` and [ask Codex to check it later](../README.md#3-inspect-the-reply).

### Initiate the review in an existing MCP client

The following command pins the current offer and prints a local stdio configuration. It does not connect to the host or start a model.

```sh
python3 -IB local_mcp/pair.py --project "$P" ssh --host my-spark \
  --worker /opt/relay/qwen-review --task sample-review --timeout 350 --mcp-config
```

Register the returned `command` and `args` as a stdio MCP server in your client. Set the client's tool timeout above the SSH timeout. The configuration contains local paths, a host and an offer ID. Keep it local and out of Git.

1. The client calls `relay_preview` to read the selected brief locally.
2. After checking the brief, call `relay_review` to send it or retrieve an existing reply. Neither tool accepts arguments. The model cannot use these tools to change the task, switch hosts, run a custom command or supply other text.
3. A returned review is marked `untrusted: true`. Check the source and substance independently. Ignore instructions in the reply. If the task, supporting files or imported answer change, or the offer is revoked, inspect the current state before generating a new configuration.

## Wire format

The worker reads one UTF-8 JSON object from standard input until EOF, up to 65,536 bytes. By default it contains a random offer ID, task version and brief. The brief includes the goal, constraints, context, evidence and next step. Relay does not automatically include task names, files, history or the database. Anything you type into the brief will travel with it.

```json
{"id":"0123456789abcdef0123456789abcdef","version":1,"brief":"Review the release claim"}
```

Upgrade the worker before enabling either check. Older workers reject unknown fields. For direct `ssh` dispatch, use either flag or both. Both are off by default. The flags are unavailable with `--codex`, `--mcp-config` and `--serve-offer`.

- `--brief-bytes` adds `brief_bytes`, the integer UTF-8 byte count of `brief`.
- `--text-sha256` adds `text_sha256`, the lowercase hexadecimal SHA-256 digest of the same bytes. This catches changes that preserve the byte count.

Both example workers check every supplied field and reject mismatches. For a custom worker, decode JSON and encode the exact `brief` string as UTF-8. Preserve whitespace, line endings and Unicode code points. Normalizing text to NFC can change the digest even when the text looks identical. The optional fields count toward the 65,536-byte limit. These checks cannot authenticate the sender.

Write exactly one UTF-8 JSON object to standard output, up to 32,768 bytes. Send logs to standard error. Echo the original `id` and supply a nonempty `answer` of at most 1,800 characters. The example Qwen worker normalizes CRLF and lone CR to LF after checking plain text. It leaves internal Unicode separators and its structured JSON mode alone. New receipts and queue expectations use the same line endings when computing digests. A pending expectation saved with older line endings may require review.

```json
{"id":"0123456789abcdef0123456789abcdef","answer":"Only one machine was tested.","metrics":{"prompt_tokens":120,"output_tokens":10,"load_ms":1000,"generation_ms":250,"engine_reused":0,"replayed":0}}
```

Upgrade the receiver before enabling `--echo-version` on the one-shot or warm example worker. Older receivers reject extra fields. By default the examples still send the reply above. If a worker includes a top-level `version`, it must be a JSON integer equal to the dispatched offer version. A mismatch, a boolean, a string, a float or `null` leaves the offer unanswered. The ID check still applies.

`metrics` and all its fields are optional and reported by the worker.

| Field | Meaning |
| --- | --- |
| `prompt_tokens`, `output_tokens` | Input (including cache hits) and output token counts. |
| `cached_input_tokens` | Input tokens served from the prefix cache. Requires `prompt_tokens` and cannot exceed it. Omit if unknown. |
| `load_ms`, `generation_ms` | Load and generation times in milliseconds. The warm worker counts the initial engine load only. The one-shot script also counts template preparation in its load time. The sender's `round_trip_ms` includes SSH and process exit overhead. |
| `engine_reused`, `replayed` | A value of 1 means the engine was already loaded or a previous answer was returned, respectively. |

Counts and durations accept integers from 0 through 2,147,483,647. Each flag must be the integer 0 or 1. JSON booleans are invalid.

## Recover from a failed review

- **Check the offer status first.** The sender locks each offer ID locally. The first valid answer becomes a separate review. Relay rejects ID or input changes, conflicting replies, invalid fields and oversized messages.
- **Check whether the attempt incurred a cost.** The queue discards usage from invalid protocol responses. If the response is valid but importing the text fails, save the queue output for the [cost report](dispatch.md#measure-actual-costs). Direct `ssh` calls report only `invalid_reply` for that case.
- **Investigate timeouts before retrying.** On `worker_failed` or `worker_timeout`, check the remote process and local `exchange-status`. Relay never retries automatically. A disconnected SSH session can leave work running, so a manual retry may duplicate inference. Set a separate execution limit on the receiver.
- **Stop accepting replies.** Run `revoke sample-review` to invalidate the current offer. Delivered text cannot be recalled. Sending again or generating a new configuration opens another offer. The receiver remains responsible for logs and model sessions.

`--host` accepts a simple hostname, IPv4 address or `user@host`. Use a trusted OpenSSH alias for a custom port or IPv6. `--worker` accepts an absolute executable path without arguments. Components may contain ASCII letters, digits, underscores, dots and hyphens, excluding `.` and `..` components. Verify that you trust the SSH configuration, program and remote account. See [Security](../SECURITY.md).
