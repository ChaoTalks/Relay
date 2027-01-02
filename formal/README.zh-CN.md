# 用 TLA+ 检查 Relay 协作流程

[English](README.md) · **简体中文** · [参与开发](../CONTRIBUTING.zh-CN.md)

你正看着两台机器上的进度分歧，另一台机器又传来一条离线修改。这时点确认，刚来的修改会不会被覆盖？

Relay 的确认只对预览时看到的版本有效。把模型里这道检查暂时关掉，TLC 用四步就能重现丢失修改的过程。

```text
收到版本 1 → 查看分歧 → 收到版本 2 → 沿用旧确认解决分歧
```

这条反例来自故意改坏的模型。[同步回归测试](../tests/test_memory_sync.py)用两个临时项目照这个顺序操作。虽然用户选的那一边没变，另一边的内容已经更新，旧确认必须失效。重新确认后，两边都能同步到同一版本。

## 在本机运行

准备 Python 3.11 以上版本和 Java（本次用 OpenJDK 17）。从 [TLA+ 官方 v1.8.0 发布页](https://github.com/tlaplus/tlaplus/releases/tag/v1.8.0) 下载 `tla2tools.jar`，放在项目目录外。脚本会先核对 SHA-256 值 `31fe0a81bb10c68f42b1a3fbfb9b3134122e866bfe6191869291b4d41a55191c`。每次检查用独立临时目录，单线程运行，Java 堆上限 256 MiB，超时 60 秒。检查过程全程离线，无需配置设备、模型或远端仓库。

在有 `pyproject.toml` 的目录里执行以下命令。把第一行的路径换成本机的 jar 路径。最后一条命令用到了开发环境里的 pytest 和 Git。

```sh
python3 -IB scripts/check_tla.py --jar /path/to/tla2tools.jar > /tmp/relay-tlc.json
diff -u formal/results.json /tmp/relay-tlc.json
python3 -B -m pytest -q -p no:cacheprovider tests/test_formal.py tests/test_dispatch.py tests/test_memory_sync.py tests/test_memory_git.py tests/test_team_decide.py tests/test_team_integrate.py
```

平时跑 pytest 就能核对模型摘要、回放几组关键场景，不用装 Java。改了协作规则或模型后，请重跑 TLC，逐项看过差异和反例，再更新[检查记录](results.json)。正常模型报错、状态导出不全、Python 和模型结论不一致，或注入错误后没触发指定的检查，脚本都会以非零状态退出。

## 这轮覆盖了什么

| 模型 | 不同状态数 | TLC 检查的规则 | 用 Relay 代码核对的部分 |
| --- | ---: | --- | --- |
| [任务派发](Dispatch.tla) | 100 | 一次派发授权，允许一次发送前检查失败后重试。发出后超时不能自动重发。先到的回件保留，任务变更后不能再读旧回件。 | 用临时 SQLite 队列模拟发送超时。分别验证答案相符和不符时，迟到、重复、冲突的回件如何处理，以及队列刷新前和任务变更后能读到什么。 |
| [跨机器同步](Sync.tla) | 315 | 两台机器离线改同一条记忆，左边改两次，右边改一次。每个版本送达两次，顺序任意。分支有分歧时保留双方修改，确认只对看过的版本有效。 | 逐个状态重建两台机器各自收到的版本，一共 54 种组合，含重复投递。用 `memory_sync._heads` 核对剩下哪些分支。 |
| [Agent Council](Council.tla) | 358 | 两个服务，一次预览，输入最多变一次。双方意见一致也要等人确认。两个回执都有效才算交付。联测中途输入变化，旧结论不能发布。 | 用模拟对端调用 `team_decide.run`。36 种回执组合中，只有双方回执都有效的那一组算交付。改了待确认的问题，原确认随即失效。 |

同步最终收敛有两个前提，消息最终都送到，用户也愿意确认最新的分歧。晚到的修改可能需要再确认一次。派发和 Council 只检查哪些事不能发生，不保证任务一定完成。9 种故障都只注入临时模型，每种都要触发对应的规则并给出操作顺序。

[Python 回放](replay.py)只核对部分判断。联测期间依赖变更另有[回归测试](../tests/test_team_integrate.py) `test_newer_inputs_while_running_cannot_publish`。交付成功后仍需验收，单边已交付的分支也不会自动回滚。这轮检查无法保证远端只执行一次，也没有覆盖真实网络、所有并发规模或业务规则本身是否正确。安装和日常协作都不会运行 TLC。

## 动手前先找出两边对规则的不同理解

客户端和导出服务翻到同一笔订单。第一页显示待付款，第二页显示已付款。遇到重复订单，保留第一次看到的状态（A），还是最后一次的状态（B）？只看一页，两条规则都能通过。

在源码目录里用上面同一个 jar 跑一遍[模拟提案](orders.json)。这条命令不会调用模型。

```sh
JAR=/path/to/tla2tools.jar
python3 -IB scripts/check_council.py --jar "$JAR" --scenario formal/orders.json
```

示例把两种状态最多排三页，一共检查 14 种非空顺序。两边对 A 和 B 的理解一致，偏好却不同。最短的分歧出现在第二页，`pending → paid`。Relay 起草了 4 条用例，反过来先已付款、后待付款也在里面。每条用例的输入是**一个字符串，每行一个事件**。两端的验收脚本都要返回同一项业务结果，这里是订单的最终状态。明确拒收时返回 JSON 的 `false`。

### 让两位 Agent 分别提规则

先按[两个服务只问一次](../local_mcp/README.zh-CN.md#两个服务只问一次)准备可信的决策文件，暂时别放 `[[cases]]`。两端的顾问命令都得支持 `policy` 阶段。[本地 vLLM 示例](../examples/local_edit.py)加上 `--consult` 就能使用。先核对两条命令在哪里运行、能读哪些文件。Relay 不会给它们加沙箱。如果接的是远端模型，可能会产生费用。

```sh
printf '%s\n' '{"events":["pending","paid"],"depth":3}' > domain.json
python3 -IB scripts/check_council.py --jar "$JAR" --scenario domain.json \
  --consult "$HOME/decision.toml" --text > proposed-cases.toml
```

只有显式指定 `--consult`，检查器才会并行调用两端的顾问。各自收到两个任务名、业务问题、A 和 B 两种方案、自己这一端的顾虑，以及事件列表和检查深度。检查器不会调用 `wake`、替你选方案或改动配置。加了 `--text` 后，摘要显示在终端，用例写到上面指定的文件里。请核对同一次运行的两份结果，重新问一遍可能会得到不同提案。

- **退出码 0，已起草。** 看过事件顺序、标签含义和两种预期结果后，把确认过的用例加到原决策文件的可信副本里。两端配好验收脚本，再运行 `team decide` 查看新的确认单。仍然由人选方案并确认。改过用例，旧确认就失效。
- **退出码 2，需要复核。** 不会输出 TOML。即使两位 Agent 都选 A，只要对 A 的预期不同，也会停下来。看 `witness.predictions` 就知道从哪一步开始两边说法不一样。澄清规则后，重跑时可以在事件文件里加上 `"include":[["pending","paid","paid"]]`，保留上次有争议的顺序。如果顾问要求复核、给定范围内分不出 A 和 B，或检查出错，也会停下。

### 检查范围

事件列表里可以有 1 到 4 个不同的名字，最多走 5 步。事件名以英文小写字母开头，只能用英文小写字母、数字、下划线和连字符，最长 24 个字符。每位顾问给出选择、理由和 A、B 两份状态表。每份表有 1 到 6 行，从第 0 行开始。`next` 按事件列表的顺序写明下一步跳到哪一行。`result` 说明走到这一行后应当看到什么，可以是 `false`，也可以是 1 到 32 个字符的标签，只含英文字母、数字、下划线和连字符。没有事件时不比较结果。

生成的 TLA+ 数据模块只接收范围受限的整数。[业务模型](Business.tla)先逐个选项检查双方的理解是否一致，再寻找能区分 A 和 B 的事件顺序。[Python 回放](policy.py)独立枚举最多 1,364 种顺序，核对反例能不能复现、有没有更短的反例。验收草案最多 16 条，优先保留反例和手动指定的最多 8 条顺序，剩下的按不同的预期结果组合选取。两位顾问也可能一起理解错，最后还得用独立的集成测试验收。

**找到反例后，回到原始需求核对一次。** 双机盲测（`benchmarks/council/README.zh-CN.md`）里，两边对 CRLF 的预测不一致，真正会出问题的却是 Unicode 换行符。6 道有冲突的题，只有 2 道给出了正确反例。10 对有效状态表上，Python 和 TLC 的判断一致。两边一起理解错时，还需要独立的验收用例或业务约束。盲测材料仅在 Git 仓库里提供。

下面的命令会带上 TLC 跑回归测试，包括用模拟确认和两个本地验收脚本走完整流程。省略环境变量时只跑 Python 侧的测试，不用 Java。

```sh
RELAY_TLA_JAR="$JAR" python3 -B -m pytest -q -p no:cacheprovider \
  tests/test_council_policy.py tests/test_team_decide.py tests/test_local_edit.py
```
