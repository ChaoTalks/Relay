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

## Check business rules before editing

A client and an exporter see one order twice, first as `pending`, then as `paid`. Should both keep the first status (A) or the last (B)? A single page cannot distinguish the options. Two pages can.

From the source checkout, try the [synthetic proposals](orders.json) without calling any agents. Use the same jar as above.

```sh
JAR=/path/to/tla2tools.jar
python3 -IB scripts/check_council.py --jar "$JAR" --scenario formal/orders.json
```

The example checks 14 nonempty histories of up to three events. Both advisors interpret each option the same way, but prefer different options. The shortest distinguishing sequence is `pending → paid`. Relay drafts four cases, including both orders of those events. A probe receives each history as **one string with one event per line**. It returns the final business label or JSON `false` for rejection. Both probes must expose the same business observation.

### Ask two advisors

Prepare a trusted [decision file](../local_mcp/README.md#one-decision-for-two-services) without `[[cases]]`. Each advisor must support the `policy` stage. The [vLLM example](../examples/local_edit.py) supports it in consultation mode. Check where both commands run and what files they can read. Trusted commands can access remote models and incur costs. Relay does not sandbox them.

```sh
printf '%s\n' '{"events":["pending","paid"],"depth":3}' > domain.json
python3 -IB scripts/check_council.py --jar "$JAR" --scenario domain.json \
  --consult "$HOME/decision.toml" --text > proposed-cases.toml
```

Only `--consult` calls the two configured advisors. Each gets the task names, question, A and B, its own concern, events and depth. The checker never calls `wake`, chooses a rule or modifies the configuration. With `--text`, review the summary on stderr and the case file from the **same run**. A second consultation can yield different proposals.

- **Exit 0, drafted.** Review both expected outputs, the event order and the meaning of each label. Add the reviewed blocks to a trusted copy of the same decision file. Run `team decide` for a fresh preview with both probes configured. A human must still choose and confirm. A changed case invalidates a previous confirmation.
- **Exit 2, inspect.** No TOML is emitted. If both agents vote A but predict different results for A, check `witness.predictions` and clarify the rule. Keep the disputed input by adding, for example, `"include":[["pending","paid","paid"]]` to the domain on the next run. Also stop if an advisor requests inspection, the options cannot be distinguished within the bound, or a check fails.

### Model and limits

The trusted domain supplies 1–4 unique event labels and depth 1–5. Event labels start with a lowercase ASCII letter and allow lowercase letters, digits, underscores and hyphens, up to 24 characters. Each proposal contains a choice, a short assumption and a table per option. Each table has 1–6 states, starting at index 0. A row's `next` gives one target index per event in the supplied order. Its `result` is the observation in this state, either `false` or a 1–32 character ASCII label using letters, digits, underscores and hyphens. The empty history has no observation.

Only bounded integers enter the generated TLA+ data module. [Business.tla](Business.tla) first checks agreement on the meaning of **each** option over all histories. Only then does it try to disprove equivalence of A and B. [Python replay](policy.py) independently enumerates up to 1,364 histories and checks the witness and its minimum length. The draft retains the witness, up to eight explicitly included histories and representative output pairs, capped at 16 cases. Neither matching models nor the selected cases establish business correctness. Keep independent integration checks.

**Check the witness against a trusted requirement.** A disagreement can come from the translation itself. In the paired study in `benchmarks/council/README.md`, the advisors disagreed on CRLF while the real edge was a Unicode line separator. Only two of six known conflicts produced accurate witnesses. Python and TLC agreed on all ten valid pairs. A shared misunderstanding needs an independent example or invariant. The benchmark lives in Git only.

To run the model-backed regressions, including both local probes with a synthetic approval, use the following command. Omitting the environment variable runs the Python reference tests without Java.

```sh
RELAY_TLA_JAR="$JAR" python3 -B -m pytest -q -p no:cacheprovider \
  tests/test_council_policy.py tests/test_team_decide.py tests/test_local_edit.py
```
