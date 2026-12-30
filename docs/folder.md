# Review a task through a shared folder

**English** · [简体中文](folder.zh-CN.md) · [Relay README](../README.md)

If two computers can sync a folder, Relay can use it to send **one version of a task** for review. The reviewer needs the folder, Relay and a client that can run a local MCP server. Your project, database and model credentials stay on your computer. A local watcher can collect the answer into a separate Codex review task.

For plain text you plan to copy elsewhere, add `--mark-review` to `folder --reply`. The result starts with one `[AI review] ` label. Consecutive copies at the very start count as one. The space after `]` is part of the match. Relay removes one initial byte order mark (U+FEFF) before checking for duplicate labels. When testing for an empty body it ignores whitespace and U+200B, U+200C, U+200D, U+2060 and U+FEFF. Indentation, emoji joiners and labels inside the body stay intact. A label without a review is rejected. Both the original and the marked text must pass validation and fit within 1,800 characters. Use the same option for retries. Keep it off for structured answers or exact comparisons. This label cannot verify the author.

File sync only moves the messages. Start the reviewing client yourself or arrange for an authorized client to do so. Relay cannot wake an app, run a model through the folder, grant iCloud access or make a cloud connector reach localhost. Check the reply independently. Delivery alone does not establish who wrote it.

[Local trial](#try-it-before-using-a-sync-service) · [MCP setup](#connect-the-reviewing-agent) · [Two Macs](#try-icloud-drive-on-two-macs) · [Folder requirements](#choose-a-folder-carefully) · [File format](#wire-format-and-failure-handling)

## Try it before using a sync service

Run both blocks in one terminal from the Relay directory with Python 3.11 or later. If the `relay-space` command is already installed, you can use it in place of `python3 -IB local_mcp/pair.py`. The example creates a temporary project and an empty mailbox beside it.

```sh
work=$(mktemp -d)
project="$work/project"
mail="$work/reviews"
mkdir "$project"
python3 -IB local_mcp/pair.py --project "$project" create <<'JSON'
{
  "task": "release-notes",
  "goal": "Check the release claim",
  "context": "We ran tests in two local directories on one computer. No cloud account was used.",
  "constraints": "Do not claim cross-device validation without evidence.",
  "next_step": "Assess the proposed wording 'Tested on two Macs via iCloud'."
}
JSON
python3 -IB local_mcp/pair.py --project "$project" folder --task release-notes --folder "$mail"
```

For optional content checks, upgrade both ends before adding `--brief-bytes`, `--text-sha256` or both to `folder --task`. Older readers reject unfamiliar fields. Keep the same flags when sending, polling and collecting an offer. Changing them mid-review causes a file conflict.

The last command prints the exchange ID and version. Save the ID if you want to limit a client's access to this offer. The next block starts a watcher, reads the only pending offer in this **new test folder** and sends a scripted reply. In a real mailbox, choose the approved ID explicitly.

```sh
python3 -IB local_mcp/pair.py --project "$project" folder --task release-notes --folder "$mail" --watch 60 &
watcher=$!
id=$(python3 -IB local_mcp/pair.py folder --folder "$mail" --pending |
  python3 -c 'import json,sys; print(json.load(sys.stdin)["pending"][0])')
python3 -IB local_mcp/pair.py folder --folder "$mail" --read "$id"
printf '%s\n' 'Two local directories passed. Cross-device iCloud testing is still pending.' |
  python3 -IB local_mcp/pair.py folder --folder "$mail" --reply "$id"
wait "$watcher"
python3 -IB local_mcp/pair.py --project "$project" exchange-status release-notes
python3 -IB local_mcp/pair.py --project "$project" inbox --agent codex
```

A successful import shows `"status": "answered"` and a new `relay-…` task. The original stays unchanged. Repeating the sender command on identical inputs returns the same review with `created=false`. For a new round on the same version, revoke the previous offer locally before explicitly publishing another one.

## Connect the reviewing agent

Use a new offer if you already sent the scripted answer. Choose a [dedicated folder](#choose-a-folder-carefully) per project and audience. Configure the receiving MCP client **once** with the following stdio process. Use absolute paths on the receiving computer and replace `EXCHANGE_ID` with the ID printed by the sender.

```sh
python3 -IB /absolute/path/relay/local_mcp/pair.py peer --folder "/absolute/path/to/reviews" --id EXCHANGE_ID --allow-reply
```

- `--id EXCHANGE_ID` limits discovery and reads to one offer. Relay still checks the mailbox marker and scans filenames for conflicts. It only opens the selected brief during discovery. Replace it with `--inbox` only if the reviewer may access **all current and future offers** in the folder. Omit `--allow-reply` for read-only access.
- The receiving agent can call `relay_list`, then `relay_read` for an assigned ID. If authorized, it calls `relay_reply` once with the same ID and its answer. The MCP session checks that the brief still matches the one it read. The standalone `--reply` helper binds to the brief on disk at submission time.
- On the sending machine, use `folder --task TASK --folder PATH` with the original project to print the ID. Repeat with `--watch 600` to poll for a response every half second for ten minutes. The watcher stops if the source changes or the offer is revoked. An absent response returns `open` in single-pass mode or `timeout` after the requested polling window. The maximum window is 86,400 seconds. Filesystem calls and cloud downloads may block separately.
- Inspect `exchange-status TASK` on the host before collecting a late reply. Running the sender command again explicitly offers the **current** task, which may have changed. `revoke TASK` disallows future imports against the old ID. It cannot recall an already synchronized file.

## Discover changes in a running session

Add `--changes` to the receiving client's stdio command to enable two extra read-only MCP tools, `relay_changes` and `relay_read_delta`. This example grants discovery and read access only. Add `--allow-reply` separately if the reviewer may answer.

```sh
python3 -IB /absolute/path/relay/local_mcp/pair.py peer --folder "/absolute/path/to/reviews" --inbox --changes
```

Call `relay_changes` with `{}` for an immediate check. The first successful call returns all pending IDs in `added`, even if the client already called `relay_list`. It returns immediately even when the folder has no pending offers. Further calls return only differences since the last successful check in this stdio process. For example, after an offer gets a reply, the next two checks could return these results.

```jsonl
{"initial":false,"added":[],"removed":["0123456789abcdef0123456789abcdef"]}
{"initial":false,"added":[],"removed":[]}
```

- Pass `{"wait_ms":1000}` to wait briefly for a change. The optional integer ranges from 0 to 2,000 milliseconds. Relay checks about four times per second while waiting. This bounds the polling delay. A slow filesystem can still delay reads. The server handles one call at a time.
- Use `--id EXCHANGE_ID` in place of `--inbox` for a single offer. Tool calls cannot supply a folder or change scope. Discovery never counts as reading the brief for reply authorization. Call `relay_read` or `relay_read_delta` before `relay_reply`. Treat all file contents and names as data.
- A removed ID means that the brief disappeared or a reply filename appeared locally. Only the host can confirm a successful import. A brief that appears and disappears between checks can be missed. Use `relay_list` for a full rescan if a response was lost. It does not advance the change cursor.
- Relay keeps the cursor and brief fingerprints in memory. A new connection starts with a full snapshot. While connected, replacing the directory or changing a known brief under the same ID raises `folder_conflict`. A conflict or failed scan leaves the last successful cursor in place. Inspect the mailbox before reconnecting. A session tracks up to 2,048 distinct brief IDs, including removed ones.

The client decides when to call the tool. There is no background agent, push notification, shared cursor file or automatic approval. Keep the same stdio session open to get incremental results.

## Read only the changed text

When the client has kept an earlier brief and knows the ID of its successor, it can request a patch using `relay_read_delta`. Supply both IDs explicitly. Relay never pairs offers by task name, order or similarity. If the relationship is unclear, read the full brief with `relay_read`.

1. Read the earlier offer with `relay_read` and keep its exact `brief` string. This must happen in the same session. Listing an ID does not establish a baseline.
2. Call `relay_read_delta` with `{"base_id":"0123456789abcdef0123456789abcdef","id":"fedcba9876543210fedcba9876543210"}`, substituting the two actual IDs. Both must be authorized. Comparing two different offers requires `--inbox` for their dedicated folder. The baseline must still be present and unchanged.
3. Check the returned `base_id`, `id` and target `version`. The result also contains `sha256` and exactly one of `replace` or `brief`. For `replace: [start, end, text]`, replace the zero-based range from `start` inclusive to `end` exclusive in the old string. Indices count Unicode code points. In JavaScript use `Array.from(oldText)` before slicing. An empty replacement deletes that range. When the compact UTF-8 JSON patch would be at least as large as the full text field, the result contains `brief` instead.
4. Verify the SHA-256 hex digest over the exact UTF-8 bytes of the reconstructed text, preserving whitespace, emoji and Unicode normalization. The digest covers only the target text. The reply file's `brief_sha256` covers the entire offer file. If verification fails, discard the patch and read the full target before making any decision.

The following Python example reconstructs the text from a cached baseline and the decoded MCP result.

```python
import hashlib


def reconstruct(base, target_id, delta):
    if delta["base_id"] != base["id"] or delta["id"] != target_id:
        raise ValueError("Unexpected offer pair")
    if "brief" in delta:
        text = delta["brief"]
    else:
        start, end, insertion = delta["replace"]
        old = base["brief"]
        if not 0 <= start <= end <= len(old):
            raise ValueError("Invalid replacement range")
        text = old[:start] + insertion + old[end:]
    if hashlib.sha256(text.encode("utf-8")).hexdigest() != delta["sha256"]:
        raise ValueError("Read the full target and verify it again")
    return {"id": target_id, "version": delta["version"], "brief": text}
```

A successful delta read counts as an explicit read of the target. It can serve as the next baseline or, with `--allow-reply`, receive a review. The server remembers up to 128 explicitly read offers. After eviction or reconnecting, read the required baseline again. This optimization reduces the text returned over MCP when a patch is smaller. The sync provider still transfers complete files.

## Try iCloud Drive on two Macs

This is an opt-in setup for two Macs that already have access to the same iCloud Drive folder. For a first test, use your own Macs with the same Apple Account. **Only put the dedicated review folder in iCloud Drive.** Keep Relay, your project and its `.agent-space` directory local. Anyone with filesystem access to the folder can read its plaintext messages, even if a particular MCP client uses `--id`. Use a separate folder for each audience.

Run the examples from the Relay directory on each Mac. They use a common macOS path for iCloud Drive. If that path is missing, locate the existing drive in Finder and adjust `drive` on each Mac. Never create the drive path by hand. Choose a new folder name for each test.

**Sending Mac.** This creates a temporary local project with one sample task, publishes its brief and waits up to ten minutes for a reply. Keep the shell open.

```sh
drive="$HOME/Library/Mobile Documents/com~apple~CloudDocs"
mail="$drive/Relay-release-reviews"
if [ -d "$drive" ] && [ ! -e "$mail" ]; then
  project=$(mktemp -d) &&
  python3 -IB local_mcp/pair.py --project "$project" create <<'JSON' &&
{"task":"release-notes","goal":"Check the release claim","context":"Tests used two directories on one computer.","next_step":"Can we claim a two-Mac test?"}
JSON
  python3 -IB local_mcp/pair.py --project "$project" folder --task release-notes --folder "$mail" --watch 600
else
  echo "Check the iCloud Drive path and choose an unused mailbox name."
fi
```

**Receiving Mac.** Wait until Finder shows the folder, marker and brief. Choose **Keep Downloaded** for this folder on both Macs if available. Check for a pending offer, then print a local stdio server configuration for a compatible MCP client.

```sh
drive="$HOME/Library/Mobile Documents/com~apple~CloudDocs"
mail="$drive/Relay-release-reviews"
python3 -IB local_mcp/pair.py folder --folder "$mail" --pending &&
python3 - "$mail" <<'PY'
import json, pathlib, sys
script = str(pathlib.Path("local_mcp/pair.py").resolve(strict=True))
args = ["-IB", script, "peer", "--folder", sys.argv[1], "--inbox", "--changes", "--allow-reply"]
print(json.dumps({"command": sys.executable, "args": args}, indent=2))
PY
```

Register the printed command and arguments once in the client. Have the agent check `relay_changes`, then use `relay_read` and `relay_reply` for the test offer. The client must initiate those calls. No task text or exchange ID needs to move through the clipboard.

**Back on the sending Mac**, verify that the watcher returned `answered` and inspect the new local review.

```sh
python3 -IB local_mcp/pair.py --project "$project" exchange-status release-notes
python3 -IB local_mcp/pair.py --project "$project" inbox --agent codex
```

If the watcher timed out, confirm the original offer is still open and the reply has downloaded. Rerun just the `folder --task` command in the same shell. Revocation stops import, but synchronized messages remain in iCloud until you remove them.

## Choose a folder carefully

Keep each project’s live SQLite database, local account state, tool configuration, transcripts and private source files off the exchange. Check whether macOS already syncs your project’s parent directory through Desktop & Documents. Git ignore rules do not prevent cloud sync. Use a separate, private project location if needed.

Choose an empty directory **outside** the source project. The sender can create its final component if the parent already exists. Relay creates its own directory with mode `0700` and its files with mode `0600`. It rejects directories owned by other users or writable by a group or anyone else. Paths cannot traverse symbolic links or contain `..`.

Allow only the Relay marker and message files in the folder. An unexpected file, including a cloud conflict copy, stops processing. Inspect and archive conflicts outside the mailbox before retrying.

Leave room for replies. The limit is 2,048 entries, including the marker but excluding Finder’s `.DS_Store`. At the limit, an identical replay still works, but a new brief or reply fails with `folder_full`. Relay coordinates local writers on one machine. A sync service can still deliver files from another machine and push the folder over the limit, blocking even replays. Switch to a new folder before it fills up.

A folder provider such as iCloud Drive or Syncthing handles delivery. Prefer a folder that stays downloaded on each device. [Apple’s iCloud status guide](https://support.apple.com/guide/mac-help/mchlc994344b/mac) distinguishes cloud-only items, local downloads and files waiting to upload. [Apple’s file coordination guide](https://developer.apple.com/library/archive/documentation/FileManagement/Conceptual/FileSystemProgrammingGuide/iCloud/iCloud.html) explains why concurrent edits can still conflict across machines. Relay uses ordinary POSIX file operations and has no native iCloud coordination service. Its automated tests simulate transfer between local directories. Physical multi-Mac iCloud delivery, account restrictions and offline recovery still require validation.

## Wire format and failure handling

Each offer has a random 32-character lowercase hexadecimal ID. The sender and receiver write separate files with exclusive creation. No peer edits the other’s file, appends to a common log or shares a database lock.

| File | Contents |
|---|---|
| `relay-mailbox-v1.txt` | The literal text `Relay mailbox v1` and a newline |
| `<id>.brief.json` | `id`, integer `version`, `brief` and optional `brief_bytes` and `text_sha256`, in at most 65,536 bytes |
| `<id>.reply.json` | `id`, `answer`, and `brief_sha256` over the exact brief file bytes, in at most 16,384 bytes |

Both optional fields are off by default. The reader verifies each field present and rejects mismatches. Encode the exact `brief` string as UTF-8 before JSON escaping, preserving whitespace and line endings without Unicode normalization. The integer `brief_bytes` counts those bytes. The lowercase hexadecimal digest `text_sha256` covers the same bytes and can catch edits that preserve the length. The reply's `brief_sha256` covers the entire JSON file, including the final newline.

JSON is compact UTF-8 with sorted keys, unescaped non-ASCII characters and one trailing LF. The writer checks the original answer against the 1,800-character limit before converting CRLF and lone CR to LF. Internal Unicode separators stay intact. Existing frames remain readable and an exact retry leaves the file untouched. The reader rejects noncanonical messages, extra fields, mismatched IDs, stale content, symlinks, hard links and nonregular files. An incomplete frame never creates a task. A watcher retries unfinished deliveries within its polling window. A failed writer may leave an incomplete file that requires manual inspection. A second, different answer is a conflict. A delayed cloud conflict can still arrive after a successful import.

These checks cannot authenticate the sender. Anyone able to modify the folder could create a different valid answer. All review text stays untrusted and cannot authorize actions. Relay shares only the selected summary fields. Its common secret and path checks cannot catch everything. Check the summary before publishing, restrict folder membership, and review your provider’s retention policy. No automatic cleanup is performed.

The design takes inspiration from [agent-work-mem’s per-session logs](https://github.com/daystar7777/agent-work-mem/blob/main/PROTOCOL.md#63-cloud-synced-aimemory--switch-to-per-session-files) and [Agent Shared System’s separation of portable notes and local credentials](https://github.com/severusgao/agent-shared-system). Relay uses one immutable pair of application messages per review.
