# Relay · Agent Council + TLA+

## 朋友圈

两个 Agent 都说“同意”，就能放心改代码了？

这次让 Mac 上的 Codex 和 Spark 上的 Qwen4 评审同一个需求。两边都选了 A，碰到同一个 é，一个保留原始字节，一个先做字符归一化。结果连摘要都对不上。

我给 Relay 的 Agent Council 加了个实验性的 TLA+ 检查，让分歧在写代码前就能复现。不过，两边要是信了同一份过期文档，还得靠独立的验收规则兜底。

https://github.com/ChaoTalks/Relay/blob/codex/relay-tla/benchmarks/council/README.zh-CN.md

## LinkedIn

Two agents voted for the same change. They still disagreed about a single character.

In a Relay Agent Council review, Codex on a Mac and Qwen4 on a DGX Spark both chose “use standard wire text.” For a decomposed é, one service would hash the original bytes. The other would normalize them first.

I’ve added an experimental TLA+ check to Relay. Before either agent edits code, each writes down how its service would behave. Relay looks for the shortest sequence of events that makes their predictions disagree.

We tried it on 12 requirements from Relay’s own tests and cross-service exercises. It surfaced two accurate counterexamples among six known conflicts. It also flagged all six compatible cases. At this scale, exhaustive Python replay found the same disagreements.

The most useful finding came from four more tests. We gave both agents the same outdated memo. Every run raised an alert, and every alert pointed to the wrong part of the problem.

My takeaway for teams building with agents is simple. Keep one critical acceptance rule independent of the agents drafting the change. Agreement alone can’t tell you whether the brief is still right.

The experimental branch includes the cases, results and offline replay.

https://github.com/ChaoTalks/Relay/blob/codex/relay-tla/benchmarks/council/README.md

#AgentCouncil #TLAPlus #AIEngineering
