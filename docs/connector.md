# Test a local MCP client over HTTP

**English** · [简体中文](connector.zh-CN.md) · [Relay README](../README.md)

Use the HTTP bridge to test a client running **on the same computer** as Relay. Start one bridge for one client and one task version. The client can read the brief and, if you enable replies, send one suggestion to the Codex inbox. It has to call the tools itself. The bridge cannot wake an agent, read its chat history or verify who wrote a reply.

For a review on a second machine, use a [shared folder](folder.md) or a [trusted SSH worker](ssh.md). Keep the bridge on loopback. Never publish its address, tunnel the server, forward its token or sync the token with iCloud.

## Start a private test

From the Relay directory, set `project` to a workspace with a task ready to share. Replace `example` with its ID throughout. Check the text first. Even a client running locally may send it to a model provider.

```sh
project=/absolute/path/to/workspace
python3 -IB local_mcp/pair.py --project "$project" read example
```

Start in read-only mode. If the client should also be able to reply, append `--allow-reply` to the bridge command.

```sh
private_dir=$(mktemp -d) || exit 1
printf '%s\n' "$private_dir/relay.token"
python3 -IB local_mcp/pair.py --project "$project" bridge \
  --task example --token-file "$private_dir/relay.token"
```

The first line shows the token file path. The bridge prints the URL `http://127.0.0.1:<random-port>/mcp` on the next line. Point the client at that URL. Have it read the token file, strip the trailing newline and set the `Authorization` header. Keep the token out of chat, URLs, command arguments and logs.

Use a new token file in a private, unsynced directory outside the project. Only your account should have access to that directory. The bridge creates the file with mode `0600`. Press Ctrl+C to stop. Normal shutdown, SIGTERM and SIGHUP remove the file. A crash may leave a file to remove manually. The token expires as soon as the process exits.

## Check or revoke an exchange

The bridge pins the task version and input digest at startup. Restarting with unchanged inputs can reuse the same exchange and its receipt. To check the status after stopping the bridge, run the following in the same shell.

```sh
python3 -IB local_mcp/pair.py --project "$project" exchange-status example
```

To stop accepting replies, revoke the exchange. This affects every transport using the same exchange ID. Copies already delivered remain with their recipients.

```sh
python3 -IB local_mcp/pair.py --project "$project" revoke example
```

## HTTP and MCP details

The bridge implements the JSON-response subset of MCP Streamable HTTP ([2025-06-18](https://modelcontextprotocol.io/specification/2025-06-18/basic/transports), [2025-11-25](https://modelcontextprotocol.io/specification/2025-11-25/basic/transports)). It checks a bearer token for this process only. OAuth, service discovery and event streams are unavailable.

1. POST one UTF-8 JSON-RPC message per request to the printed URL. Send `Authorization: Bearer <token>`, `Content-Type: application/json`, `Accept: application/json, text/event-stream` and the exact `Content-Length` (1–32,768 bytes). The `Host` header must match the printed IP and port. If present, `Origin` must match the scheme, IP and port. Cross-origin requests are blocked.
2. Send `initialize`, then `notifications/initialized` without a request ID. The notification returns HTTP 202. Send the negotiated `MCP-Protocol-Version` on subsequent requests. Normal responses use JSON. An authenticated GET to the endpoint returns 405.
3. Discover the available tools with `tools/list` and invoke them with `tools/call`. The server also supports `ping`. Tool results include structured content and equivalent JSON text. The bridge accepts 60 tool calls per fixed 60-second window.

| Tool | Arguments | Result |
| --- | --- | --- |
| `relay_read` | `{}` | Returns `id`, `version`, `brief` and `status` (`open` or `answered`). |
| `relay_reply` | `id` from the read and a plain-text `answer` of 1–1,800 characters | Creates a separate review task and returns `task` and `created`. Retrying an identical answer returns the same receipt with `created=false`. A different second answer fails. |

Both the brief and the answer may contain sensitive or misleading text. Check them yourself. Relay rejects common secret and path patterns, but it can miss disclosures. These tools cannot select another task, run commands or edit the original.

| Symptom | What to check |
| --- | --- |
| `isError: true` | Check the arguments, then confirm that the task and its inputs are current and the exchange is still active. |
| HTTP 401 or 403 | Check the token, `Host` and `Origin`. A token from an earlier process has expired. |
| HTTP 429 | Wait for the next 60-second window before retrying. |

## What about Muse?

A Muse connection has not been verified. If the connector runs in a remote virtual machine, `127.0.0.1` refers to that machine. The URL printed on your Mac will only work for clients running there. See [Meta’s custom connector guide](https://www.meta.com/en-gb/help/superintelligence/1687253048996149/), [the Muse virtual machine overview](https://about.fb.com/news/2026/12/meet-muse-your-personal-ai-agent-now-in-the-eu/) and the [developer documentation for public listings](https://platform.muse.ai/docs).

A remote integration would need its own HTTPS gateway, separate credentials for each side, revocable permissions that expire per user and exchange, and separate grants for reading and replying. Get explicit approval for any data leaving the device. Test the real authentication flow with a synthetic brief first. Relay ships no such gateway.

## Run the offline tests

With the [development dependencies](../CONTRIBUTING.md) installed, run this from the Relay directory.

```sh
python3 -B -m pytest -q -p no:cacheprovider tests/test_http_bridge.py
```

The tests exercise a temporary workspace and in-memory HTTP messages with a stub listener. They need no model account or open port.
