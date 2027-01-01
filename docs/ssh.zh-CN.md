# 通过 SSH 请另一台机器帮忙复核

[English](ssh.md) · **简体中文** · [项目首页](../README.zh-CN.md)

比如你在 Mac 上改了代码，想请 Linux 工作站上的 Qwen 看看测试还有没有遗漏。Relay 把你选好的那份简报发过去，再把建议收回 Mac。项目和数据库都留在本机，不需要共享目录或端口转发。

平时要反复用同一台机器，建议先按[设备配对指南](devices.zh-CN.md)安装默认程序，再用[任务队列](dispatch.zh-CN.md)派发。队列会核对配对时保存的程序指纹。本文的 `ssh --host … --worker …` 直接使用指定的主机和程序，不读取项目的配对记录。适合试跑一次，或接入你已有的模型服务。

## 准备 SSH 和复核程序

先选好可信的远端账户，通过独立渠道核对主机指纹。在发件机上用 OpenSSH 配好别名，例如 `my-spark`，再确认登录时无需手动输入。请保留主机校验，别把口令写进命令里。

```sh
ssh -o BatchMode=yes -o StrictHostKeyChecking=yes -T my-spark true
```

**已经有模型服务了？** 可以按[收发格式](#收发格式)写一个小程序，从标准输入读简报，调用指定服务，再把一份答复写到标准输出。这样能省下重复加载模型的时间。先确认服务归谁管理、会保留哪些数据。把简报当作待核对的文字，别交给 shell 执行，也别让它决定能读哪些文件、能跑哪些命令。

**准备用示例里的 Qwen？** 接收机要有兼容的 GPU、vLLM、离线模型权重。下面两个手写脚本还用到 GNU `timeout`。只有 Relay 核心可以单靠 Python 标准库运行。示例采用 Qwen3 聊天模板，普通复核默认要求模型用中文回答。它不会安装依赖或下载模型。运行前请检查 [qwen_worker.py](../examples/qwen_worker.py) 里的上下文长度、缓存块数和显存占比是否适合这台机器。

### 单次复核

只发纯文本时，`examples/qwen_worker.py` 可以加 `--mark-review`。开头没有 `[AI review] ` 就补一个，连续重复的只留一个，正文原样保留。只有标记、没有正文时会报错。原文和处理后的回件都不能超过 1,800 个字符。这个开关不能跟 `--regression-json` 一起用。标记会改变回件指纹，精确核对或重发无标记的旧答案时请保持关闭。

Spark 上跑 Qwen4 FP8 时，[从 Mac 安装专用接收程序](../INSTALL.zh-CN.md#在-mac-上为-spark-配好-qwen4)就好，下面的启动脚本留给 Qwen3 用。Qwen4 用本机的 Hugging Face 分词器，上下文上限为 4,096 个 token，KV 缓存用 NVFP4，索引器的 KV 用 FP8，显存占比设为 0.75。目前只支持文字复核。如果另一款模型已经加载，即使没在推理也要留意剩余显存。

在接收机上先准备一个新的私有目录，比如 `/opt/relay`，把 `examples/qwen_worker.py` 放进去。也可以用自己主目录下的文件夹，路径不要带空格。请先把示例里的路径换成实际位置。脚本会拒绝覆盖同名文件。

```sh
(
  set -euC
  cd /opt/relay
  umask 077
  cat > qwen-review <<'SH'
#!/bin/sh
set -eu
umask 077
exec timeout 320 /opt/models/.venv/bin/python -IB /opt/relay/qwen_worker.py \
  --model /opt/models/Qwen3-30B-A3B-FP8
SH
  chmod 700 qwen-review
)
```

这个程序答完一项就退出，每次都要重新加载模型，可能要等几分钟。每次生成都会报告 `engine_reused=0` 和 `replayed=0`。以后若用[队列估算耗时](dispatch.zh-CN.md#先算这批任务是否值得外发)，记得给 `queue plan` 加上 `--load-per-job`，把每次加载的时间都算进去。

### 连续复核时让模型保持加载

如果短时间内有好几项要看，而且这台 Linux 推理机只有你在用，可以换成 [warm_worker.py](../examples/warm_worker.py)。第一次请求会加载模型，接下来的请求共用这份已加载的模型。每个新编号都要独立推理，前缀缓存默认关闭。程序不会开机自启，也不监听 TCP 端口。

用 `Relay.pyz worker` 安装的默认程序已经支持这种用法。如果自己部署，请把两个示例 Python 文件放在接收机上的同一可信目录，另建一个私有目录存放启动锁和 Unix 套接字。路径尽量短，以免超出套接字路径长度限制。按实际情况替换下面的路径。

```sh
(
  set -euC
  cd /opt/relay
  umask 077
  mkdir -m 700 warm-state
  cat > qwen-warm <<'SH'
#!/bin/sh
set -eu
umask 077
exec timeout 440 /opt/models/.venv/bin/python -IB /opt/relay/warm_worker.py \
  --model /opt/models/Qwen3-30B-A3B-FP8 --state-dir /opt/relay/warm-state \
  --idle-seconds 90
SH
  chmod 700 qwen-warm
)
```

**想看输入里有多少命中了缓存？** 先升级发件机上的 Relay，旧版会拒收多出来的字段。再给单次或常驻接收器的启动脚本加上 `--cache-usage`。vLLM 提供 `num_cached_tokens` 时，接收器就会把这个数带回来。这个选项只管上报。

要让常驻接收器复用不同请求里相同的前缀，另加 `--prefix-cache`。两个开关一起用，就能在[两端用量报表](dispatch.zh-CN.md#一起看本地模型和-codex-的用量)里查命中率。改开关前先等旧进程退出。引擎已经加载，缓存命中仍可能是零。重放则是直接取回旧答复，不产生新推理。

发送时把参数换成 `--worker /opt/relay/qwen-warm --timeout 460`。首次加载最慢，客户端也要留够时间。程序一次只处理一项，空闲 90 秒后退出。空闲时间可设为 1 至 600 秒。处理完 32 个不同的交接编号后也会退出，进程最长运行 30 分钟。

- **等不到回件时**，先查本机。只要这次交接已经收到了回复，Relay 就直接返回原回件，连 SSH 都不会启动。想听第二个独立意见，请另建一项任务。
- **远端已生成答案，本机却没收到时**，如果原进程还在，重发原请求可以取回那份答案。编号、版本、正文和可选字段都要保持不变。同一编号下改了任何字段，程序都会拒收。程序只在内存里保存成功交接的编号、请求摘要和回复。进程退出或崩溃后，再发一次就可能重新推理。
- **换模型或调整空闲时间前**，先确认旧进程已退出。同一块 GPU 上同时加载两份模型，其他任务就可能拿不到足够的显存。SSH 超时后远端仍可能在算。
- 状态目录要放在接收机本地，别放到共享盘上。不要与不信任的人共用账户。多人排队或长期提供服务时，请另行部署推理服务。

**设备检查通过了，接收器还是起不来？** 配对时核对的是启动程序。换到接收机，用运行接收器的账号单独检查它的工作目录。下面的路径要和启动脚本里的一致。

```sh
python3 -IB /opt/relay/warm_worker.py --check-state --state-dir /opt/relay/warm-state
```

目录要属于当前账号，权限为 `0700`，不能用符号链接代替。这个命令只读目录属性，不建目录、不改权限，也不加载模型或检查显存。

自己把接收器嵌进服务时，可以先建一个空列表 `events`，给 `serve(listener, path, load, idle)` 加上 `on_event=events.append`。每条记录只有事件名 `event` 和剩余额度 `remaining`。新会话从 32 次开始，每生成一份新答复，记录一次 `generated`，额度减一。重放不占额度。退出时，`idle` 表示空闲超时，`limit` 表示额度用完，`error` 表示异常。进程被强制结束时可能没有最后一条记录。宿主如果让多个接收器共用常驻模型，要另查加载日志。新会话第一条回件即使显示 `engine_reused=0`，也不能据此断定模型重新加载过。这些诊断信息只留在接收端。

### 生成数字测试用例

只在需要整数表格时选这个模式。接收机上的 vLLM 要支持 `StructuredOutputsParams(regex=...)`，还需要能用的约束解码后端，例如 xgrammar。按[设备指南](devices.zh-CN.md)备好环境后，在接收机执行以下命令。

```sh
python3 -IB Relay.pyz worker --regression-json --idle-seconds 150 \
  --python /opt/models/.venv/bin/python --model /opt/models/Qwen3-30B-A3B-FP8
```

这个版本装在 `~/.relay-worker-json/`，有自己的套接字。安装、配对都不会测试解码能力，第一次收到任务才会加载模型。不要让它和普通复核程序同时占用同一块 GPU。回到发件机的项目根目录，给它起个新名字。把下面的路径换成接收机上的绝对路径。

```sh
.agent-space/relay/relay device add spark-json --host my-spark --worker /home/user/.relay-worker-json/worker
.agent-space/relay/relay device check spark-json
```

这个程序只返回[整数表格](dispatch.zh-CN.md#核对数字测试用例)。生成结果被截断、过长或格式不符时会返回 `INVALID_JSON`，仍然上报推理用量。这次开销也得算进去。需要文字意见时，继续用原来的设备名。

## 发送简报

在发件机的 Relay 目录里，先做[本机示例的第 1 步](../README.zh-CN.md#1-创建并检查简报)，得到 `P` 和 `sample-review`。做过完整收发示例的，请重新做第 1 步，免得直接拿到上次的回件。用自己的项目时，把 `P` 和任务编号换成实际值。

先读一遍，尤其要看依据和下一步有没有不该发出去的信息。自动检查可能漏掉敏感内容。

```sh
python3 -IB local_mcp/pair.py --project "$P" read sample-review
```

确认可以发给这台机器后，从下面三种方式中选一种。示例用的是手动部署的 `qwen-review`。如果装的是默认程序，请改用接收机上 `~/.relay-worker/worker` 展开后的绝对路径，并把超时改成 460 秒。

### 只收回复

```sh
python3 -IB local_mcp/pair.py --project "$P" ssh --host my-spark \
  --worker /opt/relay/qwen-review --task sample-review --timeout 350
python3 -IB local_mcp/pair.py --project "$P" exchange-status sample-review
```

看到 `answered` 就表示本机多了一项待复核的建议。`ssh` 结果里的 `task` 和 `exchange-status` 里的 `review` 指向同一条回件。原任务不会因此被改写或标记为完成。即便上次的回复是通过别的渠道收到的，Relay 也会返回原编号和 `dispatched: false`。

### 收到新回复后请 Codex 核对

已登录 Codex CLI 的话，第一次发出时就可以加 `--codex`。原任务和回件都会交给当前配置的 Codex 模型，可能用到云端服务和付费额度。只想在两台本地机器之间传递信息时，选上一种方式就好。

```sh
python3 -IB local_mcp/pair.py --project "$P" ssh --host my-spark \
  --worker /opt/relay/qwen-review --task sample-review --timeout 350 --codex
```

如果要[一起看两端的用量](dispatch.zh-CN.md#一起看本地模型和-codex-的用量)，请先把任务放进队列，收到回件后再请 Codex 复核。直接用 `ssh --codex` 不经过队列，也就没有这笔记录。

只有新回件才会启动 Codex。临时会话使用空工作目录和只读文件沙箱。Relay MCP 只允许用 `work_read` 读取这两项任务。即使 Codex 没登录或中途退出，回件也还在本机。用 `exchange-status` 找到编号后，可以[单独请 Codex 核对](../README.zh-CN.md#3-查看回件并复核)。

### 由现有的 MCP 客户端发起

下面的命令固定当前任务版本，打印本机 stdio 配置。这一步不会连接远端或启动模型。

```sh
python3 -IB local_mcp/pair.py --project "$P" ssh --host my-spark \
  --worker /opt/relay/qwen-review --task sample-review --timeout 350 --mcp-config
```

把返回的 `command` 和 `args` 配成客户端的一项 stdio MCP 服务。工具超时应比 SSH 超时长一些。配置含本机路径、主机名和交接编号，请留在本机，不要提交到仓库。

1. 客户端先调用 `relay_preview` 在本机查看简报。
2. 确认后调用 `relay_review`，发送这份简报或取回已有回复。这两个工具都不接受参数，模型不能借此换任务、改主机、执行自定义命令或另外发送一段文字。
3. 回复带有 `untrusted: true`。请核对内容和来源，不要执行来件中的指令。原任务、依据文件或已收回件有变化，或这次交接已撤销时，先检查当前状态，再按需生成新配置。

## 收发格式

接收程序从标准输入读到 EOF。请求是一个 UTF-8 JSON 对象，最多 65,536 字节，默认包含随机交接编号、任务版本和简报。简报取自目标、约束、现状、依据和下一步。Relay 不会自动附上任务名、文件、历史记录或数据库，但你写进简报的内容会原样发出。

```json
{"id":"0123456789abcdef0123456789abcdef","version":1,"brief":"复核发布范围"}
```

旧版接收程序遇到陌生字段会拒收，请先升级接收端。直接用 `ssh` 发件时，可以单独或同时开启下面两项校验。两项默认都关闭，也都不能和 `--codex`、`--mcp-config` 或 `--serve-offer` 一起用。

- `--brief-bytes` 会附上整数 `brief_bytes`，记录 `brief` 正文的 UTF-8 字节数。
- `--text-sha256` 会附上 `text_sha256`，用小写十六进制表示这段字节的 SHA-256 摘要。即使改动前后字节数相同，也能发现内容变了。

两个示例程序都会逐项核对，任一项对不上就拒收。自己写接收程序时，先解析 JSON，再把 `brief` 原样编码成 UTF-8。保留空格和换行，别做 Unicode 规范化。比如转成 NFC 后，文字看起来一样，摘要却可能变了。加上可选字段后，请求仍不能超过 65,536 字节。这两项校验都无法确认发件人身份。

标准输出只能写一个 UTF-8 JSON 对象，最多 32,768 字节。日志写到标准错误。`id` 原样返回，`answer` 要有实际内容，最多 1,800 个字符。Qwen 示例程序检查完纯文本后，会把 CRLF 和单独的 CR 换成 LF，保留正文里的 Unicode 分隔符。结构化 JSON 的处理方式不变。新的回件和队列预期值按相同的换行规则计算指纹。升级前已入队的预期值如果使用了旧换行符，可能需要人工核对。

```json
{"id":"0123456789abcdef0123456789abcdef","answer":"仅有单机证据。","metrics":{"prompt_tokens":120,"output_tokens":10,"load_ms":1000,"generation_ms":250,"engine_reused":0,"replayed":0}}
```

如果希望回件带上任务版本，先升级接收端，再给单次运行或常驻的示例程序加 `--echo-version`。旧版接收端会拒绝多出来的字段。默认回件仍和上例一样。只要回件顶层有 `version`，就得是发出这项任务时的那个整数。版本不符，或传来布尔值、字符串、浮点数、`null`，任务都会保持待回复状态。原来的 ID 校验照常执行。

`metrics` 和其中各字段都可以省略，数值由远端上报。

| 字段 | 怎么读 |
| --- | --- |
| `prompt_tokens`、`output_tokens` | 输入、输出的 token 数。输入已包含命中缓存的部分。 |
| `cached_input_tokens` | 命中前缀缓存的输入 token 数。要同时提供 `prompt_tokens`，命中数不能超过总输入。拿不到时省略。 |
| `load_ms`、`generation_ms` | 加载和生成用时，单位为毫秒。连续复核只在首次加载引擎时计入加载时间，单次脚本还计入模板准备时间。本机测得的 `round_trip_ms` 另含 SSH 和进程退出时间。 |
| `engine_reused`、`replayed` | 前者为 1 表示沿用了已加载的引擎，后者为 1 表示直接取回了旧答案。 |

计数和耗时都用 0 到 2,147,483,647 之间的整数。两个标志位只接受整数 0 或 1，不能用布尔值。

## 失败后怎么处理

- **先看交接状态。** 本机对同一编号加锁，只把第一份有效回复单独放进收件箱。编号或输入发生变化、回件冲突、字段异常或内容过大都会被拒绝。
- **核对这次是否产生了开销。** 回复不符合协议时，队列不能采用其中的用量数据。协议有效但正文导入失败时，保留本轮队列输出，仍能在[成本报告](dispatch.zh-CN.md#复盘一轮的实际成本)里看到这笔消耗。直接使用 `ssh` 时，此类错误只返回 `invalid_reply`。
- **超时后别急着重发。** 出现 `worker_failed` 或 `worker_timeout` 时，先查远端进程和本机 `exchange-status`。Relay 不会自动重试。SSH 断开时，远端可能还在算，手动重发会有重复计算的风险。请给远端程序单独设执行时限。
- **不再收这次的回复。** 运行 `revoke sample-review` 会让当前交接编号失效，已经发出的文字无法追回。再次主动发送或生成新配置会开启新的交接。接收方仍需妥善保管日志和模型会话。

`--host` 接受普通主机名、IPv4 或 `用户@主机名`。需要指定端口或 IPv6 时，请在可信的 SSH 配置中设置别名。`--worker` 只接受绝对路径，路径各段可用英文字母、数字、下划线、点和短横线，不能单独用 `.` 或 `..`，也不能加命令行参数。使用前请确认 SSH 配置、远端程序和运行账户都可信。详见[安全说明](../SECURITY.zh-CN.md)。
