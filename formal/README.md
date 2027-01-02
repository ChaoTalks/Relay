# Checking Relay protocols with TLA+

**English** · [简体中文](README.zh-CN.md) · [Contributing](../CONTRIBUTING.md)

What happens if a second offline edit arrives while a user is reading the first conflict? The preview names the versions the user saw. Applying that decision to a different set of versions could discard work. The sync model lets TLC try every delivery order within a small bound. With the freshness guard disabled, TLC finds this sequence in four steps.

```text
Deliver(1) → Preview → Deliver(2) → Resolve
```

The faulty model gives us a [sync regression](../tests/test_memory_sync.py) named `test_late_delivery_invalidates_conflict_preview`. Two temporary projects replay this order. Even when the chosen side stays unchanged, the old confirmation must fail. Both sites converge after a fresh review.

## Run from a source checkout

Use Python 3.11+, Java (tested with OpenJDK 17) and the official [v1.8.0 tla2tools.jar](https://github.com/tlaplus/tlaplus/releases/tag/v1.8.0). Keep the jar outside the project. The runner checks SHA-256 `31fe0a81bb10c68f42b1a3fbfb9b3134122e866bfe6191869291b4d41a55191c` before starting Java. It uses temporary directories, a single worker, a 256 MiB Java heap limit and a 60-second timeout per run. No downloads, real workers, repositories or model accounts are needed for the checker.

```sh
python3 -IB scripts/check_tla.py --jar /path/to/tla2tools.jar > /tmp/relay-tlc.json
diff -u formal/results.json /tmp/relay-tlc.json
python3 -B -m pytest -q -p no:cacheprovider tests/test_formal.py tests/test_dispatch.py tests/test_memory_sync.py tests/test_memory_git.py tests/test_team_decide.py tests/test_team_integrate.py
```

Run from the directory containing `pyproject.toml`. The last command uses the usual test dependencies and local Git. Ordinary pytest checks the saved model digests and runs small Python replays without Java. Run TLC again after changing a protocol or its model. Inspect any difference, including changed counterexamples, before updating [results.json](results.json). The runner exits nonzero for a failing baseline, an incomplete state dump, a replay mismatch or a fault that misses its expected invariant.

## Scope of the checks

| Model | Distinct states | What TLC checks | What Python replays |
| --- | ---: | --- | --- |
| [Dispatch](Dispatch.tla) | 100 | One approved check, one possible preflight retry and two reply classes. No automatic resend after ambiguous delivery. Keep the first reply and hide obsolete receipts. | Temporary SQLite queue, simulated timeout, real duplicate and conflicting replies, read before refresh and invalidation after a task change. |
| [Sync](Sync.tla) | 315 | One note on two devices. Two edits on the left, one on the right. Each published packet arrives twice in arbitrary order. Keep divergent heads until a current review resolves them. | Compare the heads in every state with `memory_sync._heads` for 54 distinct packet collections including duplicates. |
| [Council](Council.tla) | 358 | Two services, one preview and up to one input change. Agreement still needs human approval. Both receipts must match. Suppress old integration reports after input changes. | Call `team_decide.run` with simulated peers and a synthetic confirmation. Of 36 receipt pairs only two valid receipts together count as delivered. A changed question invalidates the confirmation. |

The sync progress property assumes eventual delivery and a reviewer willing to resolve the current conflict, possibly twice. Dispatch and Council check safety only. The nine fault switches apply to temporary model copies. Each must produce the named invariant violation and an action trace.

[Python replay](replay.py) covers selected decisions, not every transition. The integration race has a separate [regression test](../tests/test_team_integrate.py) named `test_newer_inputs_while_running_cannot_publish`. Delivery does not merge branches or undo a peer's work. These checks do not establish worker exactly-once execution, live network behavior, business correctness or unbounded safety. No checker runs during installation, dispatch or sync.
