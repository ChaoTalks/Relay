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
