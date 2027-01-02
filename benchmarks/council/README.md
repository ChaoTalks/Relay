# Can two services agree and still mean different things?

**English** · [简体中文](README.zh-CN.md) · [How to check an actual proposal](../../formal/README.md)

**Keep this optional.** On a Relay digest change, both advisors chose A, “use standard wire text.” For the same decomposed spelling of é, the sender would hash the original bytes and the worker would normalize first. Checking the proposed rules exposed a concrete mismatch before any edits. Across the study, it also raised alarms on **all six compatible controls**.

## What we ran

January 2, 2027 · Relay `8fc691e25a9916e68b435a4229e2043a54139da3`. The [protocol](protocol.md), [briefs and sources](briefs.json), prompts and [executable reference](reference.py) were frozen before scoring. The models were blind to the other service's constraint, response, reference and item ID. The authors knew the labels. No production changes or approvals were attempted.

- Twelve short requirements drawn from Relay's own cross-service exercises and regression tests. R01 and R05 reuse deliberately divergent rules from historical exercises. We changed one service's rule in R04, R07, R09 and R11. Six controls share semantics, sometimes with different preferences. These are bounded test scenarios, not twelve customer incidents.
- Each side received one natural-language concern, both options and a supplied vocabulary of two or three events, with depth two or three. Agents independently voted, drafted ordinary examples and translated both options into state tables in separate calls. They did not write executable TLA+. Relay validated the data and checked it against a fixed [TLA+ model](../../formal/Business.tla). This evaluates a bounded translation task, not automatic discovery of all relevant events.
- Mac Codex CLI 0.155.1, `gpt-6-sol`, low effort, fresh read-only processes. DGX Spark GB10, Qwen4-35B-A3B-FP8, vLLM 0.36.0, greedy, no thinking, seed 42, prefix cache reset per prompt. [Worker settings](spark.py) include 1.5 GiB of NVFP4 KV and a compatible local tokenizer. No agent had access to the code or to tools for the task. Codex used its hosted model.
- Primary study of 36 concurrent pairs, 72 real calls, one run per side and stage, no retry. All six stage orders occur twice. First-service assignments balance within positives and controls. The comparison reuses the same stage results. It exercises Relay's actual advice, example and policy checks via study adapters, without running an edit or a full deployment workflow.

## Results

A conflict means that the service references predict different outputs for **the same option and history**. Out of 233 nonempty histories, 34 differ. The unit of analysis is a requirement. A split vote counts as a screening alert even when it only reflects a preference. Evidence earns credit only when the returned example identifies a differing option and predicts **both** sides correctly. An invalid submission triggers inspection. It can never count as a clean result.

| Check | Alerts on 6 conflicts | With correct evidence | Missed alerts | False alerts on 6 controls | Deferred without alert | Extra review flags | Total seconds |
|---|---:|---:|---:|---:|---:|---:|---:|
| Vote | 1 | 0 | 5 | 2 | 1 | 4 | 47.069 |
| Examples | 0 | 0 | 6 | 0 | 12 | 12 | 70.983 |
| Ordinary Council, vote + examples | 1 | 0 | 5 | 2 | 9 | 12 | 118.052 |
| Formal proposals + TLC alone | 4 | 2 | 2 | 6 | 2 | 12 | 76.151 |
| Vote + formal | 4 | 2 | 2 | 6 | 2 | 12 | 123.220 |
| Ordinary Council + formal | 4 | 2 | 2 | 6 | 2 | 12 | 194.203 |

Misses include deferred positives. With the stricter evidence rule, ordinary Council missed 6 and the add-on missed 4. Ordinary Council deferred four negative items without an alert. Count an extra review flag once per requirement with any alert or inspection. The usual approval gate is separate and unchanged. No users were asked to decide cases. Human time and the number of interventions in real deployment are unknown.

**The ordinary baseline broke down.** All 12 Qwen example drafts repeated an input. Relay correctly rejected them. The vote-only row shows the effect of including that failing stage. The formal add-on consumed 24 additional calls. This comparison gives it more compute. It does not establish superiority over a working example generator or an equal-budget strategy.

| Item | What the add-on actually found |
|---|---|
| R01 · digest | Correct witness on `decomposed`. Both voted A. |
| R04 · changed preview | Invalid proposal. No semantic verdict. |
| R05 · line folding | Flagged CRLF, where both rules produce LF. Unicode line separators reveal the real conflict. |
| R07 · integration | Flagged a change while still running. The real conflict requires a later pass. |
| R09 · uncertain retry | Invalid state table. No semantic verdict. |
| R11 · approval | Correct witness on `agree` under B. Votes already differed. |

### Two kinds of agreement

1. **Same vote, different interpretations.** Eight ordinary vote pairs agreed. Four had a real conflict. Formal checking alerted on three, but only R01 supplied the right evidence. All four compatible same-vote pairs also triggered false alerts.
2. **Same wrong assumption.** The primary run had no observed identical wrong output against both references for the same option on a valid pair. In a separate [stress test](common.py), both agents received the same deliberately outdated memo on stale integrations, uncertain retries, unanimous advice and partial delivery. We withheld the independent rule from each existing project test. All four ordinary votes agreed on A. Both agents' A tables followed the bad memo on the critical input in **4/4**. Every reported disagreement concerned **B on the other input**. The checker localized **0/4** shared mistakes. One formal advisor also requested inspection. No approvals were issued. This measures an injected failure mode, not how often it arises naturally.

In a separate deterministic regression, copying the same faulty authorization table to both sides yields a draft that would accept agreement as permission. A draft grants no permission. Keep one independently sourced assertion per critical rule, such as “two yes votes without human approval must leave both editors idle.”

### Where the time and errors came from

Each pair is timed once, including process and transport overhead. We add disjoint generation and check times to reconstruct serial workflows. The median rose from 9.59 to 15.60 seconds. The mean increase was **6.35 s per item** (paired 95% bootstrap interval 5.91–6.82). Of 76.15 extra seconds, 69.09 went to the additional advisor pairs and 7.06 to validation and checking. One-time Spark loading took 59.35 s outside this warm-model comparison. Setup, reference grading and human labor are excluded.

On the same ten valid pairs, Python enumeration and TLC gave the same classifications. Two more pairs failed validation. The TLC path including jar checks added about **0.59 s per offered item** over Python alone. The observed extra evidence came from comparing explicit tables. No incremental detection was demonstrated for TLC over exhaustive Python at these bounds.

Codex reproduced both expected outputs on all 233 histories for its sides. Qwen returned 10 valid tables across 12 requirements, one fully correct pair of options and 63 exact histories across the 233 offered. Invalid tables earn no credit. A valid string such as `accepted` can still disagree with `accept`. Role, decoding and prompting matter. This is not a model ranking.

The paired improvement in grounded detection was 33 percentage points (95% bootstrap interval 0–67, six positives, 10,000 draws, seed 104). These small-sample intervals describe sensitivity to the sampled requirements. They omit repeat-generation variability.

### Sensitivity checks

- All positives used service-relative wording. Three also had a side where A and B were equivalent, making a differentiating example difficult. Before unsealing, we added [six compatible twins](matched.py), keeping the question and one reply fixed. The full add-on still alerted on five and deferred one. The ordinary workflow alerted on one and deferred five.
- After scoring, we repeated only Qwen's example and table calls using a [JSON-object constraint](grammar.py) instead of nested schema decoding. Same prompts, Codex responses and validators. Duplicate-input drafts fell from 12 to 3, eight example pairs reached comparison, none supplied correct conflict evidence. Formal evidence stayed at 2/6, false alerts fell to 4/6 and two controls deferred. This changed which cases were found.
- These checks add 18, 24 and 16 calls for twins, decoding and the outdated memos respectively. They are separate from the main comparison. Do not pool them or count histories as independent samples.

**Decision — HOLD for default use.** The false-alert criterion failed. First check whether each table reproduces independently maintained boundary examples, then compare it with a working example baseline at equal compute. Preserve human approval and integration tests.

## Reproduce from a Git checkout

Python 3.11+ suffices for offline replay. Use the [pinned TLC jar and Java instructions](../../formal/README.md) for the optional second pass. The scripts and study data stay outside the installer and release ZIPs.

```sh
b=benchmarks/council
python3 -B "$b/summary.py" | diff -u "$b/results.json" -
python3 -B "$b/replay.py"
python3 -B -m pytest -q -p no:cacheprovider "$b"
python3 -B "$b/replay.py" --jar "$JAR"
```

[Measurements](measurements.json) contain per-item timings, usage, reason codes and pin hashes. [Tables](tables.json) retain validated transitions, votes and failure codes with explanations removed. [Results](results.json) contain paired comparisons. Replay reconstructs the evidence from valid tables. Rejected proposals retain the original error codes and any valid peer table. Raw replies are excluded.

### Optional live rerun

Requires an authorized Codex CLI, known SSH host, a compatible offline vLLM environment, and locally provisioned weights with `tokenizer-compat`. Set `SPARK` to the SSH destination, `Q4_PYTHON` to the remote Python interpreter, `Q4_MODEL` to the remote model directory and `JAR` to the local pinned jar. Use an idle device. Each live command invokes models and can incur charges. Only use reviewed public briefs. Never commit the output directory. Client availability, versions and latency can change.

```sh
set -eu
umask 077
b=benchmarks/council
out=$(mktemp -d)
python3 -B "$b/trial.py" --live "$out/main"
python3 -B "$b/matched.py" --live "$out/twins"
python3 -B "$b/grammar.py" --live "$out/decoding"
python3 -B "$b/common.py" --live "$out/common"
python3 -B "$b/grade.py" "$out/main" --matched "$out/twins" --diagnostic "$out/decoding" --jar "$JAR" > "$out/measurements.json"
python3 -B "$b/summary.py" "$out/measurements.json"
python3 -B "$b/replay.py" --export "$out/main" "$out/common" > "$out/tables.json"
python3 -B "$b/replay.py" --tables "$out/tables.json" --jar "$JAR"
```

For a primary-only run, omit the three supplements, the `--matched` and `--diagnostic` flags and the two final table commands. Grade locally. Verify labels and provenance before sharing any derived data.
