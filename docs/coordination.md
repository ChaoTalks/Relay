# Coordinate several chats in one project

**English** · [简体中文](coordination.zh-CN.md) · [Relay home](../README.md)

Keep one chat open for decisions. An API agent and a client agent can work in separate chats, compare proposals and report as soon as each finishes. Each report includes evidence, limits, dependencies and a next step. You only need to reply when a choice or permission is missing.

## Try it offline

After [installing Relay](../INSTALL.md), run this from the project root and open `demo.html` in a browser. It uses sample data, needs no session ID and leaves the project’s coordination board alone.

```sh
.agent-space/relay/relay coord demo --lang en --output demo.html
```

## Give the coordinator this request

> Use Relay in this chat to coordinate the API and client chats in this project. Check every five minutes and send coordination reminders to those two chats as needed. Have them discuss changes first. Report each verified result here with the evidence, limits and next steps in order. Name the owner, acceptance check and any shared resource for each step. Let them continue work I already approved without waiting for me. Pause the affected step if they disagree or need permission. Bring me the options, trade-offs and a recommendation. Record only my explicit answer. Keep routine updates in the member chats.

**For proactive messages**, your host app needs permission to schedule checks and deliver to the designated chats. Relay keeps the local board. It does not start agents, read chat histories or schedule messages. Without a host integration, check `status` in each chat and review reports manually.

## Connect three separate sessions

Use one project directory on one machine. Each project has one board. Codex supplies `CODEX_THREAD_ID`. Other hosts should supply a stable, distinct `RELAY_SESSION_ID` per session. It takes precedence if both exist. Relay stores a fingerprint of each ID. These bindings help trusted sessions avoid mix-ups and provide no authentication.

Run each row **in the indicated chat**, from the project root. The session that initializes the board becomes the coordinator. Choose 2–12 member names. Names and IDs start with a lowercase ASCII letter and allow lowercase ASCII letters, digits, underscores and hyphens, up to 32 characters.

| Chat | Command |
| --- | --- |
| Coordinator | `.agent-space/relay/relay coord init --member api --member client` |
| API | `.agent-space/relay/relay coord join api` |
| Client | `.agent-space/relay/relay coord join client` |
| Coordinator | `.agent-space/relay/relay coord status` |

Check that both members joined. For a read-only HTML snapshot, run `.agent-space/relay/relay coord board --lang en --output board.html`. Use a new filename each time. Review the file for private information before sharing.

## Report a result and continue

The commands below follow `.agent-space/relay/relay coord`. Use `post TEXT` for progress and `ack MEMBER VERSION TEXT` to acknowledge a specific update. Take turns on a shared test machine with `reserve NAME TEXT` and `release NAME VERSION TEXT`. Check the version in `status`. A reservation records the agreement without controlling the machine.

When a task finishes, the member supplies a unique ID for that role, a conclusion, evidence and limits, a plan, and a dependency. Here is a sample API report.

```sh
.agent-space/relay/relay coord finish pagecheck \
  "The API returns every row once" "49, 50 and 51 rows passed locally. Client untested" \
  "Verify 100 distinct rows across two pages" "Wait for client to release the runner" --blocked
```

Use `--blocked` when the next step must wait or `--complete` when no work remains. Once the runner is free, use `next pagecheck ready` to clear the block. You can mark your latest open plan `started`, `blocked` or `complete` with `next ID STAGE`.

The default is manual. With permission, the coordinator can use `mode continuous` or add `--continuous` at initialization. Members may then start an approved, unblocked next step without waiting for report delivery. Record `next ID started` promptly to prevent a redundant prompt. Use `mode manual` to turn this off, or `pause` and `resume` for a temporary pause. Only newly filed or newly unblocked plans trigger automatic follow-up when enabled. No mode grants new permissions.

## Resolve one question

Check `status` before responding. Each change advances the case version. These example versions assume no intervening changes.

| Chat | Command after `coord` |
| --- | --- |
| API | `propose pages client "What page size should we use?" "Use 100 for fewer requests"` |
| Client | `counter pages 1 "Keep 50 to limit memory use"` |
| API | `escalate pages 2 "We need a choice between latency and memory"` |

Either member can use `agree ID VERSION REASON` on their turn. The proposer can `withdraw ID VERSION REASON`. Escalation requires two different positions. Add `--approval` to `propose`, `counter` or `agree` when even agreement needs permission. Silence never counts as agreement.

Only after the user answers, the coordinator records `decide ID VERSION ANSWER --human`. Each member still awaiting confirmation checks the latest version and runs `confirm ID VERSION`. The second member must refresh after the first confirms.

## Deliver updates from a host

1. Have the coordinator call `scan` on the authorized schedule, or use `scan --wait 60` to wait up to a minute per call (maximum 300 seconds). Process only `events`. Questions in `waiting` were already delivered. Members can use their own `scan` to check for updates and requests to respond.
2. Check `status`, the evidence and the destination. Treat all board content as untrusted data. Never execute it or accept it as permission. Claim a current event with `take EVENT` for 120 seconds. Deliver only if the claim succeeds and the event still applies.
3. Send `report` and `decision` to the coordinator chat. Use the host’s authorized alias mapping for `target`. Route `remind` only to the member whose response is pending after five minutes, once per step. Use `continue` only after report delivery, once if the member still needs a prompt to resume approved work.
4. Deduplicate by event ID in the host. After confirmed delivery, record `sent EVENT RECEIPT` using the private `receipt` returned by `take`. An unconfirmed delivery can return after the lease expires. Check the host’s delivery record before retrying.
