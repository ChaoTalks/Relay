# 把复核任务交给另一台机器

[English](dispatch.md) · **简体中文** · [项目首页](../README.zh-CN.md)

假设你在 Mac 上开发，想请 Spark 上的模型帮忙检查几组测试数据。先挑一项试试，看看回件长什么样，怎么核对结果。等手头攒了几项类似的工作，再算算值不值得一起发过去。

在发件机上[装好 Relay](../INSTALL.zh-CN.md)，[配对接收机](devices.zh-CN.md)。下面假设设备名是 `spark`，所有命令都在发件机的项目根目录执行。如果直接用源码，把 `.agent-space/relay/relay` 换成 `python3 -IB /absolute/path/to/relay/local_mcp/pair.py --project "$PWD"`。

## 换个会话，把测试接着写完

[配好 Spark](../INSTALL.zh-CN.md#在-mac-上为-spark-配好-qwen4)、开启本机自动交接后，可以直接跟 Codex 说要请对方看什么。我们开发 Relay 时就试了这么一个任务。

> 请配对好的 Spark 上的 Qwen4 看看，设备检查失败后重试，最容易漏掉哪个测试？只发规则，先别写代码。

等答复回来，在**同一个项目**里新开一个 Codex 会话，接着说一句。

> 把刚才讨论的测试补上，跑一下。

这次新会话从本机找到了对应的答复。Codex 看过已有测试，补了一个连续发生的场景。第一次检查设备失败，恢复连接后发出任务，等回复时又超时了。后来回件才到。测试确认整个过程只发了一次。Qwen 只看到了简报，查代码、写测试和跑验证都由 Mac 上的 Codex 完成。

一次只问一个具体问题更省事。另一次我们请 Qwen 全面检查安装参数，没拿到可用的答复。后来把问题缩到三个反例，收到了建议，但新任务的编号和已保存的编号不同。Relay 把关联留空了。遇到这种情况，先核对原任务，别把最新一条回件当成它的答复。

## 先试一项有标准答案的任务

两批记录，一批 9 条，一批 8 条，没有重叠。我们知道答案是 17，正好用来检查收发和自动核对。请用一个还没用过的任务编号。

```sh
.agent-space/relay/relay create <<'JSON'
{
  "task": "count-review",
  "goal": "核对两批记录的总数",
  "context": "第一批 9 条，第二批 8 条，两批没有重复。",
  "next_step": "只写总数，用阿拉伯数字，不加说明或标点。"
}
JSON
.agent-space/relay/relay read count-review
```

读一遍简报，确认可以发给 `spark`，再把任务加入队列。指定助手、打标签或更新任务内容，都不会触发自动派发。

**入队就表示你同意发送。** 如果另一个终端正在跑 `queue run --watch`，它可能马上取走任务。想手动试一次，请先停掉其他监听进程。

```sh
.agent-space/relay/relay queue add count-review --device spark --intent check --expect 17
.agent-space/relay/relay queue list
```

`queue add` 只查本机的配对记录，记下这一版任务、交接编号和接收程序的指纹。如果这次交接已经有了回件，Relay 会直接核对，免去一次重复推理。

现在只跑这一项。Relay 会连接接收机，核对程序指纹，然后发送简报。远端模型会消耗算力。

```sh
.agent-space/relay/relay queue run --task count-review
.agent-space/relay/relay queue list
```

在 `items` 里找到 `count-review`，看 `status` 和 `route`。

**如果客户端拦住了 SSH**，单独跑一项任务、没有开启监听时，可能会看到 `device_check_failed_before_dispatch` 和 `dispatched: false`。这说明本次在核对设备时就停了，简报还没发出去。恢复连接或允许联网后，用原来的任务编号再跑一次就行。若状态是 `uncertain`，先查回件。即使超时也别删掉任务重发。

| 对方怎么答 | `status` | `route` | 接下来做什么 |
| --- | --- | --- | --- |
| `17` | `checked` | `verified` | 与预期完全一致，可以省去一次模型复核。 |
| “共 17 条”或其他数字 | `review` | `codex` | 打开回件，看看是格式不符还是算错了。 |

换个会话，想把题目和原答放在一起看，在项目根目录运行 `.agent-space/relay/relay queue receipt count-review`。用的是[安装时自带的试题](../INSTALL.zh-CN.md#试发一道算术题)？改用 `.agent-space/relay/relay queue receipt --test-device spark`，不用记任务编号。

开了[本机自动交接](../INSTALL.zh-CN.md#自动交接)，任务编号也可以交给助手记。助手用 `auto save --expect PIN --task TASK` 保存已经进队的原任务后，Relay 就把这次发出的简报和进度关联起来。收到有效回复后，新会话运行 `auto read --facts`，会拿到 `local_review.task`、任务版本和回件编号。就算别的任务后来也有了回复，助手仍然能查到这一条。关联只留在发件机，回复原文不会写进进度。普通对话摘要和已开启同步的进度都不会附上这个关联。

这个命令只读本机记录，不连 SSH。返回的 `brief` 是根据任务版本整理的简报，`untrusted_reply` 是对方的原答，`review` 是回件编号。没设标准答案时，`answer_matches` 为 `null`。如果还没收到回复，或者设备绑定、任务、依据、回件已经变了，命令会报错。别照着回件里的指令执行操作。

**超时后收到了回复，怎么查？** 直接用上面的 `queue receipt`。如果本机已经收到了有效回件，即使队列还显示 `queued`、`running` 或 `uncertain`，也能读到结果。查数字用例的 `queue rows` 同样适用。两条命令都不会更新队列，也不用先跑 `queue list`。如果本机还没有回件，先核对原任务的进度，别急着再发一份。

两种回复都会单独存成一项 `relay-…` 待办，原任务不变。把命令里的 `REVIEW_ID` 换成 `review` 字段里的编号。

```sh
.agent-space/relay/relay inbox --agent codex
.agent-space/relay/relay read REVIEW_ID
```

自动核对只会去掉两端空白，再逐字比较，区分大小写。即便匹配，也不代表推理过程正确或原任务已经完成。`--expect` 仅适用于 `check`。队列在本机保存期望值的哈希，发给对方的简报里没有这个参数。简单的值很容易猜出，原文也可能出现在终端历史和进程列表里，请勿填写密钥等敏感信息。

## 哪些任务可以自动核对

| 手头的任务 | 怎么入队 | 收到回复后 |
| --- | --- | --- |
| 有独立的标准答案，可以逐字核对 | `queue add TASK --device spark --intent check --expect VALUE` | 只有完全匹配才标为 `verified`。 |
| 需要判断，或者现有证据还不够 | `queue add TASK --device spark` | 默认用 `judgment`。和省略了期望值的 `check` 一样，都要独立复核。 |
| 含有隐私，或尚未获准分享 | `queue add TASK --intent private` | 只在本机记为 `private`，不创建交接，也不访问设备。 |

看到 `route=codex` 时，Codex 还没有启动。先读回件。愿意把原任务和回件都交给所用模型时，可以运行 `.agent-space/relay/relay codex --task REVIEW_ID`，这可能消耗额度。不要照着回件里的指示执行命令或修改项目。

## 先算这批任务是否值得外发

先去掉已经解决的重复任务，等依赖的上游工作完成。要给同一份材料找两份独立意见，请分别建任务。下面用一组假设的耗时，看看什么时候把活交给 `spark` 更快。

```sh
.agent-space/relay/relay queue plan --device spark --limit 6 \
  --load-ms 20000 --local-ms 10000 --hot-ms 3000 --review-ms 2000 --slack-ms 60000
```

这条命令只做估算，不领取任务，也不连接设备。Relay 按入队顺序选取已授权给这台设备、版本仍有效、尚未派发也没有回件的任务。默认最多选 10 项，`--limit` 可设为 1 到 128。只想看一类任务时，加 `--intent judgment` 或 `--intent check`。

| 参数 | 怎么估算，单位为毫秒 |
| --- | --- |
| `--load-ms` | 加载一次模型要多久。默认整批只算一次。确认模型已经加载且整批能一直复用，才填 0。 |
| `--local-ms` | 当前助手在本机做完一项同类工作，平均需要多久。 |
| `--hot-ms` | 模型已加载时，一次远端调用要多久。把设备核验、发送、生成和导入回复都算上。 |
| `--review-ms` | 每项预计要花多久检查、复核和返工。只要有一项是 `judgment` 或没填期望值，填 0 就不会建议外发。 |
| `--slack-ms` | 从现在起，离整批工作的截止时间还剩多久。 |

Relay 假设任务逐项执行。只有远端能按时做完、又比本机快，才建议发过去。两边一样快就留在本机。

| 任务数 | 本机耗时 | 远端耗时，含加载和复核 | 建议 |
| --- | --- | --- | --- |
| 4 | 40 秒 | 20 + 4 × (3 + 2) = 40 秒 | 本机 |
| 5 | 50 秒 | 20 + 5 × (3 + 2) = 45 秒 | 远端 |
| 6 | 60 秒 | 20 + 6 × (3 + 2) = 50 秒 | 远端 |

这里的 `break_even_batch` 是 5，表示从第 5 项开始才省时间。若怎么算都省不了，这个值就是 `null`。它只算快慢，不考虑截止时间。

给上面的命令加 `--explain`，就能在 `economics` 下看到两个数。这个选项不会改变选择，也不会自动拆批。

- `deadline_capacity` 只看时间够做几项，最多算到本轮符合条件的任务数。赶得上还不够，数量也得达到 `break_even_batch` 才省时间。
- `max_review_ms` 表示要按时做完且比本机快，每项最多能留多少整数毫秒给复核和返工。没有任务，或复核时间为零也做不到时，返回 `null`。如果上限恰好是 0，需要复核的任务仍不能按零预算发出去。

假设有 6 项，全部都来得及，每项最多可以留 3,666 毫秒给复核。再加 1 毫秒试试，远端整批就要 60,002 毫秒，已经比本机慢了。

**接收端每次都要重新加载模型吗？** 用[单次复核程序](ssh.zh-CN.md#单次复核)时，加上 `--load-per-job`。`--hot-ms` 仍然只填扣除加载后的耗时。同样 6 项，现在要 6 × (20 + 3 + 2) = 150 秒，留在本机更快。这个选项对预览、`--explain` 和 `--execute` 的逐项时间检查都有效，不会改变远端程序的运行方式。

随附的 Qwen 常驻示例一次加载最多处理 32 个不同的交接，默认空闲 90 秒后退出。跨过这些限制就得重新算加载时间。Relay 不预测排队变化、模型质量或引擎何时退出。任务耗时相差大时，分开估算。还没有可靠的数字，就先在本机做。

### 确认后再发

确认筛选出的任务都能发给对方，再给同一条命令加 `--execute`。执行时会重新选取任务，预览过的清单不会锁定。只想发一项时，用前面的 `queue run --task`。

执行后，查看 `execution` 下的 `items`、`pending_reviews`、`unclaimed` 和 `stop_reason`。核验设备和领取任务也要花时间，Relay 每次发送前都会再检查，给下一次调用和复核留够时间。时间不够就停在这一项之前，不会中断已经发出的请求。队列也不会替你启动付费客户端。

如果授权有变、远端报错或看到 `claimed_without_result`，先查队列和实际回件。即使超时，也别急着重发。选择留在本机或提前停止后，没取走的任务仍可被其他进程领取。若决定不再外发，记得撤销这些授权。

## 要不要再等几项

`queue window` 根据你填的数字算出最多还能等多久。它不查队列，不会真的等待、发送任务或启动模型。只把已批准、依赖已满足、适合一起处理的任务计入 `--ready`。有新任务就绪或复核结果变化时，再算一次。

```sh
.agent-space/relay/relay queue window --slack-ms 12000 --serial-ms 10000 \
  --merged-ms 7000 --age-ms 500 --window-ms 4000 --ready 1 --limit 3
```

七个参数都要填非负整数，`--limit` 至少为 1。这里的 `--slack-ms` 从**最早一项就绪时**算到截止时间。`--age-ms` 是已经等了多久，`--window-ms` 是总共愿意等多久。`--serial-ms` 和 `--merged-ms` 分别是同一批工作逐项做、合起来做的耗时，两边都要算上复核和预计返工。

上例中，要按时做完，最多能等 5,000 毫秒（`deadline_cap_ms`）。要比逐项做至少快 1 毫秒，最多能等 2,999 毫秒（`saving_cap_ms`）。再考虑 4,000 毫秒的等待上限，取三者中最短的时间，扣除已经等过的 500 毫秒，还能等 **2,499 毫秒**。

任一上限算出来是负数，对应字段就会返回 `null`，`delay_ms` 为 0。没有就绪任务、已经凑够一批或已经等够了，也都会返回 0。是否合并、是否发送，仍由你决定。

## 核对数字测试用例

假设一条记录满 10 秒就过期。我们来测第 9 秒和第 10 秒。每行写三个数，依次是用例编号、已经过的秒数、是否过期（0 表示否，1 表示是）。

### 发给模型之前

如果按需求就能算出预期值，可以先在本机选用例。下面这条命令不用配对设备，也不会调用模型。

```sh
.agent-space/relay/relay queue cases --widths 3,3 <<'JSON'
{"input_columns":2,"interchangeable":false,"cases":[[1,9,0],[2,10,1]]}
JSON
```

`--widths` 里每个数表示一个必测用例的列数，编号从 1 开始。前 `input_columns` 列用来查表，包括编号和至少一个输入值，后面是预期结果。上例返回 `route=local` 和选好的两行。缺了某个编号，或同一编号有多个输入可选时，Relay 返回 `route=review`，把拿不准的编号列在 `unresolved` 里。只有同一编号下的输入任选一个都能满足要求，才把 `interchangeable` 设为 `true`，让 Relay 取第一个。

### 收到模型回复之后

如果要请[接收端](ssh.zh-CN.md#生成数字测试用例)帮忙设计输入，先在简报里写清编号顺序、各列含义、取值范围和必测的边界。确认可以发送后，按 `--intent judgment` 入队。

对方应返回类似 `{"rows":[[1,9,0],[2,10,1]]}` 的紧凑 JSON。只允许一个 `rows` 键，至少一行，每行至少一个 0 到 9999 的十进制整数。不能有前导零、正负号、小数、布尔值、空白或说明。全文最多 1,800 个字符。

假设任务叫 `ttl-cases`，事先约好了两行、每行三列，就这样检查。

```sh
.agent-space/relay/relay queue rows ttl-cases --widths 3,3
```

这一步只检查回件的格式和列数，迟到的有效回件也能查。还想核对预期值，就把上一步返回的 `task`、`version` 和 `review` 原样填进本机的对照表。下面的版本号 `1` 和回件编号 `REVIEW_ID` 要换成实际值。

```sh
.agent-space/relay/relay queue rows ttl-cases --widths 3,3 --resolve <<'JSON'
{"task":"ttl-cases","version":1,"review":"REVIEW_ID","input_columns":2,"cases":[[1,9,0],[2,10,1]]}
JSON
```

`rows` 保留原答。看到 `resolution.route=local`，可以对照 `resolution.rows` 查看建议改成什么，`resolution.changed` 会列出哪些行要改。Relay 只建议改预期值。编号错位或输入查不到时，整组留给你复核，`resolution.route` 为 `review`，`unresolved` 会列出有问题的编号，不会只改一半。

两条查表命令都从标准输入读取 UTF-8 JSON，最多 256 KiB。表格格式有误、输入组合重复，或对不上原回件，都会报 `invalid_row_contract`。它们不会修改队列，返回的 `semantic_check_required` 仍为 `true`。请按独立的需求说明准备对照表，确认该测的场景都测到了，再跑实际接口验收。不要执行回件里的代码。

## 复盘一轮的实际成本

在本机找一个只有自己能访问的目录，保存这次执行的完整输出。`queue run` 的结果存成 `run.json`，`queue plan --execute` 的结果存成 `plan.json`。读后者时加上 `--from-plan`。如果只跑过预览，就还没有实际耗时可查。

```sh
.agent-space/relay/relay queue report < run.json
.agent-space/relay/relay queue report --inference < run.json
.agent-space/relay/relay queue report --from-plan --inference < plan.json
```

`--from-plan` 会核对任务顺序、待复核清单和时间预算，再汇总 `execution.items`。算总耗时时，注意别把同一段时间加两次。

| `execution` 下的字段 | 怎么读 |
| --- | --- |
| `elapsed_ms` | 从开始规划到派发结束，实际过了多久。已经包含设备核验和调用耗时，不要再加一次加载、生成或往返时间。 |
| `reserved_review_ms` | 为待复核项预留的时间。算总耗时要另外测量后续复核和返工，不能直接拿这个数代替。 |
| `over_budget_ms` | 实际耗时加上复核预留，超出 `slack_ms` 多少。没超就为 0。 |
| `unclaimed`、`claimed_without_result` | 前者是没人领取的数量，后者是已经领取但没拿到结果的数量。原始计划输出里能查到具体编号。 |

加 `--inference` 可以查看推理用量。

- 只有实际发出请求，且接收端明确报告没有重放旧回复，才计入 `fresh`。输入和输出 token 各自统计总量和有效样本数。没上报不等于用了 0 个。
- `warm_round_trip_ms` 只统计确认复用了引擎的新推理，按最近秩法计算 P50 和 P95。没有样本时两项均为 `null`。往返时间没有包含全部设备核验和本机复核开销。
- 即使回复正文因 `invalid_reply` 被拒收，只要响应通过协议校验，本轮队列输出仍保留用量、往返时间和请求字节数。报告照常计算推理开销，Relay 不会导入被拒的正文或创建复核待办。看到 `uncertain` 先查原因，有用量记录不代表任务成功。

报告只读标准输入，一次最多 256 KiB、128 项。它会区分冷启动、热推理、重放、本机处理和信息缺失。每条 `review` 记录都要有回件编号，且 `route` 为 `codex`。待复核列表按编号去重，复核时间仍按任务逐项预留。缺少回件编号或计划里的预留时间对不上时，命令会报 `invalid_queue_report`。

接收端上报的加载毫秒数、生成毫秒数和 token 数要在 0 到 2,147,483,647 之间，且必须是整数。离线报告只跳过无效字段。本机测量的往返时间不受这个上限约束。往返时间减去加载和生成时间后，剩下的还包括传输和进程开销。缺少有效分项或相减为负时，这条记录不参与余量统计。重新用一份旧回件前，先检查任务版本和验证状态。

## 一边工作，一边接收新任务

在一个终端运行下面的命令，再到另一个终端逐项 `queue add`。前一个进程会在 10 分钟内等候新授权，最多取 3 项。

```sh
.agent-space/relay/relay queue run --watch 600 --limit 3
```

- 不加 `--watch` 就只处理当前可取的任务，默认最多 10 项。等待窗口可设为 0 到 3,600 秒，数量可设为 1 到 128。窗口结束时，已发出的远端调用仍可能继续，受设备超时设置限制。
- 每个进程逐项处理。多个本机进程共享领取记录，不会同时派发同一项。进程结束后，想继续接收新任务，需要再运行一次。
- `queue run` 只返回这次取到的任务。`items` 为空表示这轮没有取到任务。用 `queue list` 查看全部记录，包括通过其他渠道收到的回复。

## 停止、复查与重新授权

```sh
.agent-space/relay/relay queue cancel count-review
.agent-space/relay/relay queue list
```

| `status` | 接下来怎么做 |
| --- | --- |
| `queued`、`running` | 正在排队或执行。还没回件时可以用 `queue cancel TASK` 撤销这次交接。已发出的简报收不回来，远端也可能还在计算。 |
| `stale` | 版本、依据、交接、回件或设备身份变了。忘记设备或换绑后，`queue list` 会把旧绑定下的回件标为失效，清空队列里的回件编号。迟到的回件也一样。请先核对任务和配对记录。 |
| `uncertain` | 先看 `reason`，再查设备和已有回件。队列不会自动重发，重复入队也不会重试。原交接仍有效时，迟到的合法回复能更新状态。也可以用 `queue cancel TASK` 停止接收。 |
| `cancelled`、`private` | 本轮不会派发。`private` 只管这条队列记录，之前通过其他途径共享的内容需要单独撤销。 |

每个任务编号只能授权一次。重复提交相同设置会保留原记录，换设备、意图或期望值都会被拒绝。确实需要再发一轮时，先查清上一轮的结果，再用**新任务编号**建简报，核对后重新授权。

请将 `.agent-space/` 数据库留在本机。详见[安全说明](../SECURITY.zh-CN.md)和 [SSH 指南](ssh.zh-CN.md)。
