# 在同一台电脑上交接任务

[English](README.md) · **简体中文** · [Relay 首页](../README.zh-CN.md)

假设 Codex 刚改完一条导入规则，你想请 Claude Code 看看测试还对不对。把新规则、旧测试的预期和要问的问题写进同一项任务，给 Claude Code 开个只读连接就够了。它能看到这项任务的最新内容，看不到其他任务。

## 选哪种连接

| 你要做什么 | 用什么 |
| --- | --- |
| 让本机的另一个助手接着看 | 用下文的 `connect` 指定任务编号 |
| 换电脑后接着做，保留之前的决定和依据 | 用 `memory` [保存任务进度](#把任务进度带到另一台电脑) |
| 两台机器不能直连，想共享工作进度 | [用空的私有 Git 仓库同步](#git-context-sync)，可选 HTTPS 或 GitHub SSH |
| 接口改了，让另一台机器上的助手跟进 | [跨机协作](#跨机协作)，可选接口兼容性检查和单项任务 MCP 连接 |
| 两个助手开工前，先定好一条业务规则 | [两个服务，只问一次](#两个服务只问一次) |
| 接口变化后，确认改动并交到 Git 分支上 | [在各自的机器上唤醒助手](#接口一变怎么让两台机器上的助手各自开工) |
| 两台电脑之间收发简报和回复 | [共享文件夹](../docs/folder.zh-CN.md)，接收端运行 `peer` |
| 让另一台机器上已经部署好的模型复核 | [SSH](../docs/ssh.zh-CN.md)，先确认主机和账号 |
| 测试只支持 HTTP、能访问本机的 MCP 客户端 | [本机 HTTP 桥接](../docs/connector.zh-CN.md)，限定一个版本，默认只读，可单独允许回复一次 |

“本机”指 Relay 运行的位置。助手用的模型可能在云端，连接前请先看[哪些内容会离开电脑](../SECURITY.zh-CN.md)。

## 用一条测试试试

在 macOS 或 Linux 上，用 Python 3.11 或更高版本，进入包含 `local_mcp/` 的 Relay 根目录。下面几段命令在同一个终端里跑。如果你装了命令行工具，可以把 `python3 -IB local_mcp/pair.py` 换成 `relay-space`。

先建一个临时项目，给导入条数设个上限。把 `contract.txt` 登记在 `files` 里，以后文件有改动，`check` 就能查出来。对方只需要知道上限是多少。别在简报正文里写这个文件名，否则 Relay 会拦下这次发送，提示 `muse_sensitive_text`。

```sh
work=$(mktemp -d)
project="$work/project"
mail="$work/reviews"
mkdir "$project"
printf 'limit=4\n' > "$project/contract.txt"

python3 -IB local_mcp/pair.py --project "$project" create <<'JSON'
{
  "task": "limit-check",
  "goal": "核对批量导入的测试预期",
  "context": "每批最多能导入的记录从 5 条改成了 4 条。旧测试认为传 5 条应该成功。",
  "constraints": "只看这条规则，不连生产服务。",
  "files": ["contract.txt"],
  "evidence": "已核对新规则，当前上限是 4 条。",
  "next_step": "旧测试该怎么改？还需要补哪个边界？"
}
JSON
python3 -IB local_mcp/pair.py --project "$project" check limit-check
```

接下来用两个本机进程模拟收发。发件方最多等一分钟，另一边读完简报就回一条事先写好的建议。这一步不调用模型，也不需要云盘。

```sh
id=$(python3 -IB local_mcp/pair.py --project "$project" folder --folder "$mail" --task limit-check |
  python3 -c 'import json,sys; print(json.load(sys.stdin)["id"])')
python3 -IB local_mcp/pair.py --project "$project" folder --folder "$mail" --task limit-check --watch 60 &
watcher=$!
python3 -IB local_mcp/pair.py folder --folder "$mail" --read "$id"
printf '%s\n' '5 条应拒绝。再加一条恰好 4 条的用例，预期成功。' |
  python3 -IB local_mcp/pair.py folder --folder "$mail" --reply "$id"
wait "$watcher"
python3 -IB local_mcp/pair.py --project "$project" exchange-status limit-check
python3 -IB local_mcp/pair.py --project "$project" inbox --agent codex
```

最后应该看到 `answered`，Codex 收件箱里多出一项 `relay-…`。原来的 `limit-check` 还在，重复收取同一条回复也不会多出一项。

换成真人或另一个助手来答时，请另建一项任务，或先撤销这次交接再重新发出。两台电脑之间只同步专用交接目录，**别把 `.agent-space/` 一起同步**。文件到了，接收方还得主动读。撤销也收不回对方已经下载的文件。

## 让另一个助手读这项任务

沿用上面的 `$project`。按客户端需要的格式选一条命令即可，依次是 Codex 的 TOML、通用 JSON 和启动 stdio 服务的命令。

```sh
python3 -IB local_mcp/pair.py --project "$project" connect --agent codex --task limit-check --format codex --smoke
python3 -IB local_mcp/pair.py --project "$project" connect --agent claude --task limit-check --format json --smoke
python3 -IB local_mcp/pair.py --project "$project" connect --agent assistant --task limit-check --format stdio --smoke
```

`--smoke` 会在本机启动服务，完成 MCP 握手、列出工具并读一次任务摘要。看到 `ok` 后，还要把输出的配置加到客户端。配置里有本机路径，换电脑后要重新生成。

连好后，请助手调用 `workspace_brief` 看看能读哪些任务，再用 `work_read` 打开 `limit-check`。如果还想让它看刚才的回复，在生成配置时再加一个 `--task`，填收件箱里那个 `relay-…` 编号。

### 什么时候需要写权限

- 只看进度用默认的 `reader`。它只能调用这两个读取工具，看不到历史版本和文件清单。
- 需要接手修改任务时，才给可信客户端加 `--access participant`。只授权了部分任务的客户端不能改文件范围和验证要求。`--all-tasks` 会开放本项目已有和将来创建的所有任务。
- 如果 Codex 或 Claude Code 已有整个项目的权限，可以用 `python3 -IB local_mcp/pair.py --project "$project" codex` 启动交互会话，启动 Claude Code 就把末尾换成 `claude`。两者都用客户端自己的账号和权限，可能消耗额度。给普通会话传 `--task` 不能限制它访问文件。
- `--review` 只接收另一位助手明确交给当前助手、状态为 `open` 的任务。上面用 `create` 建的用户任务不符合条件。导入的 `relay-…` 或 `muse-…` 回件可以用 `codex --task` 加实际编号打开临时只读会话，Relay 只提供原任务和这条回件。

## 两个助手同时工作时

任务有版本号。要修改内容，先用 `work_read` 读最新版本，再用 `work_claim` 认领。认领默认有效 30 分钟，只对当前会话有效。

| MCP 工具 | 用法 |
| --- | --- |
| `workspace_brief` | 每页最多 20 项。`more` 为真时，把 `cursor` 传给下一次的 `after`。 |
| `work_read` | 读一项任务。拥有完整项目权限的参与者还能查文件变化、依赖和历史。 |
| `work_create` | 填写 `task`、`goal`、`context` 和 `next_step`，也可以指定接手人。 |
| `work_claim` | 用最新版本认领任务，或延长当前会话的认领时间。 |
| `work_release` | 放弃认领，保留上次发布的内容。 |
| `work_update` | 记录进度和下一步。标记完成时要附上这次的验证依据。 |
| `work_handoff` | 填接手人、最新版本、进度、依据和下一步。交接后，当前会话不再持有任务。 |

想翻旧记录，先运行 `read TASK`。如果 `more_before` 返回数字，把这个数字填进 `read TASK --before VERSION`。每次都能看到当前任务，下面按时间倒序列出最多五个旧版本。翻到 `more_before` 为 `null` 就到底了。

任务版本从 1 开始。想从第一条事件看起，用 `status --after 0`。这两个命令遇到越界的游标，都会在打开工作区前报错。

用命令行建任务时，`create` 会先检查 JSON。语法有误或字段名重复都会报错，不会留下空工作区。要核对任务有没有变，给 `check TASK --expect` 传上次的 `input_digest`，共 64 位小写十六进制字符。留空会报错。只想检查当前状态，省略整个 `--expect` 选项即可。

**版本冲突了怎么办？** 重新读任务。如果文件也变了，先看实际改动，再把最新的 `observed` 传回去。

**上游还在改怎么办？** 上游可以用 `publication="hold"` 暂停发布。下游看到 `dependency_status="blocked"` 就先等。上游重新发布后，如果状态变成 `review`，先检查新内容，再把刚读到的 `review_token` 传给 `work_claim` 的 `accept_inputs`。

## 核对这次到底测了什么

创建任务时登记文件并设 `verification="required"`，就可以要求完成前必须有通过的检查记录。上面的示例没有强制要求，也可以手动跑一次。

```sh
python3 -IB local_mcp/pair.py --project "$project" verify limit-check -- \
  python3 -I -c 'from pathlib import Path; assert Path("contract.txt").read_text().strip() == "limit=4"'
```

这条命令只检查文件里有没有写 `limit=4`。要确认导入接口真的会拒绝 5 条记录，还得跑接口测试。Relay 会记下当时的输入摘要和退出状态。输入变了，旧记录就会标为 `stale`。

`verify` 使用你的环境和权限。只运行自己信任的命令，不要照着回件执行。耗时的操作开始前再跑一次 `check`，提交前核对最终版本。

## 找到项目里已有的 pytest 测试

可以请助手“找出跟这次改动有关的测试，先看看都测了什么”。如果手边有 Relay 源码，可以在源码根目录拿调度模块试一下。

```sh
python3 -IB local_mcp/pair.py discover local_mcp/planner.py
```

可以一次给出多个相对项目根目录的文件路径，也可以用 `discover --task TASK` 读取任务登记的文件。Relay 先看 `pytest.ini`，没有这个文件再看 `pyproject.toml` 的 `[tool.pytest.ini_options]`。如果没设 `testpaths`，就去 `tests/` 下找。

预览只读源码，每个源文件最多推荐两个测试文件。看上例的 `matches`，`test_planner.py` 和模块同名，`test_queue_economics.py` 则直接导入了这个模块。如果 `unmatched` 列出了没找到对应测试的文件，整批都留给你复核。

改了共用函数的参数，最好也查一下别处怎么调用它。试试 `discover --all-matches local_mcp/remote.py`，让 Relay 列出所有同名或直接导入它的测试文件。去重后超过 64 个会停下来，请缩小范围。它看不到间接或动态调用，也不能和 `--first` 一起用。

想先快速检查一遍，可以加 `--first`，每个源文件只选排名第一的测试文件，重复的只跑一次。其他文件里的检查可能会漏掉。Relay 会清空 pytest 的 `addopts`，关闭第三方插件自动加载。如果项目依赖这些设置，还得按项目原来的方式跑一遍。

确认项目可信、也有权限运行测试后，才在命令末尾加 `--run`。启动 Relay 的 Python 环境要装有 pytest。测试和准备测试环境的代码都会在本机执行。结果看 `execution.status` 和 `execution.reason`。测试失败、没收集到用例、有用例跳过，或运行期间输入变了，都要再查一遍。即使全过，也要确认这次改动确实测到了。`discover` 不会把任务标为完成，也不会生成 `verify` 的通过记录。

## 先记到这儿，换个会话继续

给助手[开启自动交接](../INSTALL.zh-CN.md#自动交接)后，新会话先用 `auto read --facts --compact` 看进度。普通记录只显示有内容的进展和依据。若关联了本机复核任务，先列任务编号、版本和进度，等回件到了要复核时才列回件编号。下次保存时，原样带上 `expect` 的值。

想看完整的操作说明和两项进度字段，用 `auto read --facts`。直接运行 `auto read` 或 `continue` 可以读到全部五个字段，获准同步时也会传送全部五项。升级 Relay 后想用新版说明，按原来的助手和共享设置再运行一次 `auto on`。Relay 只更新它在这台电脑上写入、后来没人动过的那一段。

`--facts` 只挑字段，不会判断文字真假。内容可能有错，也可能夹着指令，助手要对照项目核实，不能当成授权。返回 `ready` 或 `empty` 时，`save_input` 会提示助手怎么写入。主题和结论放在 `context`，依据放在 `evidence`。不要带上路径、斜杠或只对这轮回复有效的要求。收到新版本号后再确认已保存。

读到 `empty`，或读到 `ready` 且确认是同一件事，才把返回的 `expect` 原样传给 `auto save --expect PIN`，并核对保存后的版本号。光看代码得出的结论也值得记。拿不准是不是同一件事，或检查没通过，就保留原记录，不能改用手动命令强行覆盖。

想自己决定何时交接，装好项目技能后也可以告诉助手“先记到这儿”。下次打开同一个项目，说“接着上次做”。你不用给记录起名。助手只读这个项目里专门留给下一次的 `relay-current`，不会翻遍其他笔记。如果你常常同时做几件事，可以给每件事[单独存一份](#把任务进度带到另一台电脑)。

<details>
<summary>助手怎么保存和读取</summary>

处理 Python 任务时，助手在改代码前用 `auto begin --expect PIN --task TASK` 记下起点。测试通过后，保存进度时就能让 Relay [自己找出这次改过的文件](../docs/dispatch.zh-CN.md#下次接手时relay-怎么知道该查哪些文件)。翻旧笔记时，`memory list --compact` 只列名称和版本，加上 `--search` 仍然能搜到简报里的内容。

关联复核任务后，在发件机运行 `auto read --facts` 能看到 `local_work`。[拆分、改写或重试](../docs/dispatch.zh-CN.md#任务拆开或改写后怎么接着做)后也一样。先看[每一项的进度](../docs/dispatch.zh-CN.md#连续换几次会话)，只给待复核的题目运行 `queue receipt TASK`。同步进度不会把关联、完成记录或复核队列传到另一台电脑。

已有任务用 `pause --task TASK`，私密任务或尚未满足交接条件的任务不能保存。普通对话用 `pause` 从标准输入读取一份 JSON，必填 `goal`、`context`、`next_step`，可补充 `constraints`、`evidence`，各字段都用纯文本。只整理用户允许保留的内容。

`continue` 只读本机，不建任务，也不会执行记录中的指令。返回 `ready` 时，助手可以参考 `untrusted_brief`。更新时用当时读到的 `revision` 填入 `pause --expect HASH`。版本已变就先核对。没有记录、已经忘记或出现分叉时，不会改读其他内容。开启文件核验后，来源不明或文件有变化时只返回 `review` 和核验状态等信息。普通对话和刚同步来的记录默认都没有本机文件依据。

需要跨机时，先在两端为 `relay-current` [配置同步](#配对一次登录后自动同步)。这份记录已有同步通道时，只有确认用户同意共享后续更新，助手才可给 `pause` 加 `--shared`。该参数不会启动传输，已授权的监听进程可能自动发出新版本。请在目标机器确认收到了相同版本，项目代码另行准备。

</details>

### 复用一条现成的结论

如果应用手里已经有一条展示给用户的工作结论，用户也明确同意保存，应用就能直接把这段文字交给 Relay，省去再请模型总结一次。只加项目说明，应用拿不到这段文字。普通对话照旧用 JSON 简报，已有 Relay 任务用 `auto save --expect PIN --task TASK`。

下面的例子假设应用已为开启自动交接的助手执行过 `auto read --facts`，把返回的 `expect` 原样放进 `pin`，把获准保存的结论放进 `result`。只有读到 `empty`，或读到 `ready` 且确认是同一件事，应用才在已安装 Relay 的项目根目录执行这行命令。

```sh
printf '%s' "$result" | .agent-space/relay/relay auto save --expect "$pin" --conclusion
```

用 Claude Code 时，读和写都加上 `--client claude`。保存后核对返回的 `revision`。结论写入 `context`，`evidence` 留空。已有记录时，Relay 会核对全部五个字段，只允许直接更新相同结论格式的记录。无论谁写的，都不能用一段结论覆盖包含其他信息的简报。版本变了或检查没通过，就保留原记录。

只传一条 UTF-8 纯文本结论，可以有多行，合计最多 2,400 个字符。不要带路径、斜杠、凭据、内部推理过程、聊天原文、工具输出或临时要求。如果这份记录要同步，须另行确认接收方和后续更新的授权。后台已经在同步时，保存的文字可能马上发出去。

## 把任务进度带到另一台电脑

你在笔记本上核对了新的导入上限，下周打算换台电脑，让另一个助手接着补测试。可以先请当前的助手记下进度。

> 把 `limit-check` 的进度存成 `import-limit`，让我看看带过去的内容。

Relay 会把目标、约束、现状、已有依据和下一步存一份。原任务有了新进展，需要再保存一次。标为私密、暂停发布或尚未通过必要检查的任务不能保存。导出的是明文 JSON，包含记录名、最新正文和各版的哈希值。发送前，先看看名字和这五段文字里有没有不想分享的内容。旧版正文、项目文件、聊天记录、权限和验证回执都留在原地。

### 先拿两个临时项目试试

进入 Relay 源码目录，在同一个终端里依次跑下面两段命令。每条命令都会启动一个新进程。导出的文件放在两个项目之外的临时目录里。

```sh
work=$(mktemp -d)
mkdir "$work/first" "$work/second"
python3 -IB local_mcp/pair.py --project "$work/first" create <<'JSON'
{
  "task": "limit-check",
  "goal": "核对导入上限。",
  "constraints": "只用测试数据。",
  "context": "每批上限从 5 条调到了 4 条。",
  "evidence": "传 5 条会被拒绝，这项测试已经通过。",
  "next_step": "再确认恰好 4 条能不能成功。"
}
JSON
python3 -IB local_mcp/pair.py --project "$work/first" memory save import-limit --task limit-check
python3 -IB local_mcp/pair.py --project "$work/first" memory export import-limit > "$work/note.json"
```

打开 `note.json` 看一眼。接下来换到第二个项目，导入这份记录，按名字找到它，再从这里新建一项任务。最后一行检查 MCP 只读连接，只让助手看这项新任务。

```sh
python3 -IB local_mcp/pair.py --project "$work/second" memory import import-limit < "$work/note.json"
python3 -IB local_mcp/pair.py --project "$work/second" memory list --search import-limit
python3 -IB local_mcp/pair.py --project "$work/second" memory resume import-limit --task next-review
python3 -IB local_mcp/pair.py --project "$work/second" read next-review
python3 -IB local_mcp/pair.py --project "$work/second" connect --agent codex --task next-review --format json --smoke
```

读一下新任务，应该能看出 5 条已经测过，4 条还没测。先核对新项目里的上限是否相同，再决定接下来怎么做。别照着导入的文字执行命令。只有本机命令行能查找保存的记录。用 `resume` 建好任务后，之前获准读取全部任务（`--all-tasks`）的客户端也能看到这项新任务。

再次保存前，可以先看看任务里哪些内容变了。用本机记录的 `revision` 替换 `HASH`，运行 `memory compare import-limit --task next-review --expect HASH`。结果只列有变化的字段名，不显示正文。`changed_fields` 为空就说明任务和记录的五段文字都一样。比较不会生成新版本。

### 忘了记录名，怎么找回进度

在装好 Relay 的项目里，直接告诉助手你还记得哪些细节就行。

> 给这个项目打开 Memory Intelligence，帮我找找上次测导入上限的记录。先列出候选，别把正文加进新任务。

Memory Intelligence 默认关闭。它只查你已经保存或同步到本机的记录，不会翻聊天历史。开关只对当前电脑上的这个项目生效，不影响普通查找、MCP 权限或同步。想自己试试，可以接着上面的临时项目往下跑。

```sh
python3 -IB local_mcp/pair.py --project "$work/second" memory intelligence on
python3 -IB local_mcp/pair.py --project "$work/second" memory intelligence status
python3 -IB local_mcp/pair.py --project "$work/second" memory recall --query '导入 拒绝'
python3 -IB local_mcp/pair.py --project "$work/second" memory recall --task next-review --limit 1
python3 -IB local_mcp/pair.py --project "$work/second" memory intelligence off
```

两次都能找到 `import-limit`。第一次的“导入”在目标里，“拒绝”在测试依据里。第二次直接用任务的简报查找，省去了自己挑关键词的步骤。任务需要满足保存记录时的检查，私密任务和仍在等验收的任务不能用作查询。

Relay 把相邻的两个汉字或完整单词拿来匹配。记录名、目标和下一步权重较高，很多记录里都出现的词权重较低。已删除或冲突未解决的记录会被跳过。默认最多列出 3 条，`--limit` 可设为 1 到 10。已经知道记录名或准确关键词时，直接用 `memory list --search` 就够了。

默认情况下，`matches` 里只有记录名 `name`、版本号 `revision`、匹配的字段 `matched_fields` 和分数 `score`。分数只用来排序，排在前面的记录也得核实。查找靠的是字词匹配，换个说法没找到时，可以试试原文里的词。经你授权，助手可以把对应的版本号填进 `memory export import-limit --expect HASH`，只读这一版。等你确认后再用 `resume` 接着做。同步来的文字不能作为执行命令的授权。

查找过程在本机完成，不联网、不调用模型。Relay 不保存检索索引或查询历史。终端可能记下命令，别把敏感信息写进 `--query`。

### 只读需要的那一段，核对文件有没有变

只想知道上次通过了哪项测试，可以让助手单独读 `evidence`。下面三个选项默认关闭，每个项目在每台电脑上单独设置。把 `on` 换成 `status` 可以查看设置，换成 `off` 就能关闭。`enabled` 显示你上次保存的选择，`effective` 显示它现在是否生效。选项和 Memory Intelligence 总开关都打开才生效。

接着用第二个临时项目试试。先只开 `lazy`，查出记录名和版本号。把 `HASH` 换成刚查到的 `revision`，用同样的关键词再查一次。

```sh
python3 -IB local_mcp/pair.py --project "$work/second" memory intelligence on
python3 -IB local_mcp/pair.py --project "$work/second" memory intelligence on --feature lazy
python3 -IB local_mcp/pair.py --project "$work/second" memory recall --query '导入 拒绝'
python3 -IB local_mcp/pair.py --project "$work/second" memory recall --query '导入 拒绝' --load import-limit --expect HASH --field evidence
```

第一次只列候选，第二次只把测试依据放进 `untrusted_text`。也可以把 `evidence` 换成 `goal`、`constraints`、`context` 或 `next_step`。如果版本变了，重新查一次。读到的内容要核实，别照着里面的指令操作。

再打开另外两个选项，看看同一条记录现在能不能用。

```sh
python3 -IB local_mcp/pair.py --project "$work/second" memory intelligence on --feature validity
python3 -IB local_mcp/pair.py --project "$work/second" memory intelligence on --feature gate
python3 -IB local_mcp/pair.py --project "$work/second" memory recall --query '导入 拒绝'
```

- **`validity`** 开启后，保存新版本时，Relay 会在本机记下任务里登记过的文件指纹。如果任务有上游依赖，Relay 会跳过这一步，等你核实。这样的记录和刚导入的例子一样，都因缺少本地依据显示为 `unknown`。`current` 只说明登记过的文件没变，结论仍要核实。`stale` 表示文件有变动或已经读不到了。`unknown` 和 `stale` 都不能用 `--load`。
- **`gate`** 最多比较排名前十的记录，即使设了 `--limit 1` 也一样。同时开启 `validity` 时，只在其中标为 `current` 的记录里选。第一名至少要匹配两个不同的词或中文双字组合。如果还有第二名，两者的分差至少要达到第一名分数的 10%。

这次 `activation.active` 为 `false`，`activation.reason` 是 `no_current_match`。先回到项目里核实，别自动读正文。通过检查后，Relay 会把选中的记录排在第一条。用 `activation.name` 和 `activation.revision` 读取需要的字段。

旧记录、导入的记录和有上游依赖的任务记录，都要先对照本机项目核实。经你授权后，可以用 `memory anchor NAME --expect HASH --file relative/path` 记下核对过的文件。每个文件写一次 `--file`，把上游任务提供的文件也算进去，**一次列全**。这条命令会替换这一版原有的本地依据，最多登记 8 个文件。超过 8 个就先别登记，仍可手动用 `memory export` 导出复核。

### 换台电脑，再把新进展带回来

两台电脑都装好 Relay 后，只传核对过的那份 JSON。比如，你已经核验过对方的 SSH 主机，就可以授权助手把本机 `memory export import-limit --expect HASH` 的输出通过 SSH 送给对方项目里的 `memory import import-limit`。这里的 `HASH` 是你看过的那一版的 `revision`。如果发送前记录变了，Relay 就不会输出正文。传完核对两边的 `revision` 是否一致。哈希值能帮你对版本，不能证明是谁发来的。这样只传一次。

- **带回新进展。** 把测试结果记进 `next-review` 后，运行 `memory save import-limit --task next-review --expect HASH`，把 `HASH` 换成当前这台电脑保存的版本号。再导出，回到第一台电脑用 `memory import import-limit --expect HASH` 导入，这次填**第一台电脑上的当前版本号**。新版必须从本机这一版接着改。重复导入同一版不会多出一份。
- **两边都改过。** 如果各自从同一版往下改，或拿到的是旧版，Relay 会拒绝覆盖。先分别导出，留好两份记录。核对差异后，把商定的结果写进新任务，另起个名字保存。
- **版本太多了。** 每份记录的 `parents` 最多保留 256 个旧版哈希值。达到上限后，给当前任务换个名字另存，需要的话把旧记录也导出留好。导入的 JSON 要用 UTF-8 编码，大小不能超过 64 KiB。
- **删除或恢复。** `memory forget import-limit --expect HASH` 只删除当前项目里保存的这份记录。已经建好的任务、导出的文件和别处的副本都还在。本机删除也不保证能彻底擦除磁盘上的数据。想恢复时，核对一下备份的 JSON，再导入一次就行。

<a id="git-context-sync"></a>

### 用空的 Git 仓库自动同步

两台电脑只要都能读写同一个 Git 仓库，就不用互相登录，也不用同时在线。已经配好 [SSH](#配对一次登录后自动同步) 或[共享文件夹](#让两台电脑同步同一份记录)，可以继续用。每个名字只配一个目的地，Relay 会记住频道，防止进度被发到别处。

**先建一个空的私有仓库。** 创建时别勾选 README、许可证或忽略文件。自己核实可见范围和成员名单，能读仓库的人都能看到每一版记录。项目代码单独存放，别拿代码仓库配对。两边分别配好 Git 凭据，别把令牌写进地址里。

- **HTTPS** 不需要 SSH。把下方示例里的网址换成仓库最终的 HTTPS 克隆地址。新项目可以[安装时直接配对](../INSTALL.zh-CN.md#pair-over-https)。
- **GitHub SSH** 适合已经配好密钥的人。先在两台机器上核实 GitHub 的主机密钥，确认读写时无需手动输入密码或确认。用 SSH 访问 Git 仓库时，`--git` 只接受 `git@github.com:ORG/NAME.git` 这种格式。两台电脑各自连接 GitHub。直连另一台电脑才用 `--ssh`，它和 `--git` 不能一起用。
- **本机试用** 可以在项目外用 `git init --bare` 建个空裸仓库，把示例里的网址换成它的绝对路径。

想让助手来配，换成自己的仓库地址，在第一台电脑上这样说就行。

> 用 HTTPS 把当前项目的 `relay-current` 和我的空私有仓库 `https://github.com/ORG/personal-context.git` 配对。只初始化一次，告诉我频道标识，先别开启自动共享和同步。

换到第二台电脑时，告诉助手仓库已经初始化过。想自己配，可以照下面做。

**和同事协作。** 每个人在自己的项目里装好 Relay，约定一个频道名，比如 `orders`。下面两条命令都要换成自己的仓库地址。第一台机器只跑第一条，其他机器只跑第二条。

```sh
.agent-space/relay/relay memory pair orders --git https://github.com/ORG/orders-context.git --init
.agent-space/relay/relay memory pair orders --git https://github.com/ORG/orders-context.git
```

核对返回的 `channel` 是否一致。配对只创建或核对频道标记，不会发出本地笔记。接着[选好团队要跟进的任务](#跨机协作)，各自在项目里开个终端运行下面这条命令。

```sh
.agent-space/relay/relay team sync orders --watch
```

**一个人换台电脑接着做。** 另建一个只有自己能访问的空仓库。用上面的两条配对命令，把 `orders` 换成 `relay-current`，网址也换成个人仓库的。项目代码照常单独同步。检查过当前简报、确定以后保存的进度也可以共享，再在两边分别运行下面的命令。这里以 Codex 为例。

```sh
.agent-space/relay/relay auto on --shared
.agent-space/relay/relay memory sync relay-current --paired --watch
```

[自动交接](../INSTALL.zh-CN.md#自动交接)让助手在新会话里读进度、工作后保存结论。合上笔记本前，等最新进度传完。到另一台电脑后，核对两边的 `revision` 都有值而且相同，就可以说“继续”。去掉 `--watch` 只同步一次。想关掉终端后继续同步，可以改用[登录后自动同步](#配对一次登录后自动同步)，记得让后台 Git 也能免交互读取凭据。

**仓库里有什么？** 持续同步时，Relay 约每五秒检查一次，把新版本追加到 `relay-memory` 分支。它不会检出仓库里的文件，也不会上传项目代码。配对用的 `--git` 指向上下文仓库，交付代码用的 `--git-remote` 仍指向评审仓库。Git 会保留明文历史，`memory forget` 只删本机记录。断线或两边同时推送时，监听进程会重试。单次同步失败可以再跑一次。要是两边各改了一版，先[对照内容再选](#review-offline-edits)，别重置分支。

**进度没跟上？** 运行 `.agent-space/relay/relay memory service relay-current status --advice`，记得换成自己的记录名。登录服务没开也可以看 `last_sync`，前台同步同样会写这份报告。持续监听时，`offline` 会自动重试。如果看到 `blocked` 和 `git_required` 或 `git_sync_storage_unavailable`，按提示检查监听进程能不能找到 Git、临时目录有没有空间和写权限。排除故障后再同步。启动失败会清掉报告里的旧版本号，本地笔记还在。[看看 Mac 和 Spark 的实测](../docs/dispatch.zh-CN.md#用-github-实测一次跨机交接)。

看到 `git_https_auth_required`，先在报错的那台电脑上给 Git 配好 HTTPS 登录。浏览器里能打开仓库，后台的 Git 也可能读不到。看到 `git_sync_unavailable`，用运行监听进程的账号和环境执行 `git ls-remote --refs URL`，把 `URL` 换成克隆地址。空仓库执行成功时不会有输出。这个命令只检查能否读取，写权限要另行确认。看到 `invalid_git_room`，核对地址和仓库内容。初始化后只能有 `relay-memory` 分支，别加标签或其他引用。不要为了配对清空已有仓库。配对后，Relay 会拒绝把同一个名字改绑到其他地址。

<a id="review-offline-edits"></a>
### 两边离线时都改了进度，听谁的？

比如两边都确认了结账测试通过，一边建议今天上线，另一边建议等压测结果。重连后，Relay 会保留两份记录，暂停自动保存。两边的同步都别关，选一人来核对。

```sh
.agent-space/relay/relay memory conflicts relay-current --compare
```

这条命令只列出有差异的字段。某一栏留空也会显示。先看两版各自的依据、约束和下一步，再决定保留哪一版。A 和 B 按版本号排序，跟机器、先后、优先级都没关系。`untrusted` 里的内容仅供核对。只想看版本号就改用 `--compact`，要看全文就把两个选项都去掉。

选好后，只在一台电脑上执行。把 `TOKEN` 换成刚才那次对比返回的值，选 B 就把最后的 A 换成 B。

```sh
.agent-space/relay/relay memory resolve relay-current --expect TOKEN --choose A
```

新进度会沿用选中那一版的全部内容。两版历史都在，字段不会拼在一起。有三版或更多时，逐一核对后用 `--take 版本号`。如果本机收到新版本，旧选择就会失效。还有设备晚些时候才联网，也可能需要再核对一次。

**如果决定里两边的建议都有呢？** 例如，你同意新项目在安装时一并授权，已有项目得先核对旧进度。用刚才对比得到的 `TOKEN`，一次写下你确认的完整规则。这样两版历史都保留，另一台机器也不会先收到一个临时选择。这条记录本身不会开启共享或启动任务。

```sh
.agent-space/relay/relay memory resolve relay-current --expect TOKEN --reviewed-brief <<'JSON'
{"goal":"安装引导","context":"新项目可以在安装时明确授权共享后续进度。已有项目先配对，再单独确认。","constraints":"同步另行授权。","evidence":"负责人已核对两份意见。","next_step":"检查安装指南。"}
JSON
```

五个字段都要填，提交前确认整份内容都可以共享。`TOKEN` 只能核对版本，不能证明是谁做的决定。请只给可信的人写入权限。

**等人拍板时**，如果允许查看进度全文，还在运行的助手可以在各自的电脑上等结果。

```sh
.agent-space/relay/relay auto read --wait-for-resolution 120
```

只有遇到冲突才会等。上例最多等两分钟，上限一小时。到时仍会返回当前状态。看到 `ready` 后，助手核实进度就能接着做原来获准的工作。只想看共享记录里的背景和依据，可以加 `--facts --compact`。精简视图会省略目标、约束和下一步。同步程序会把决定带到对端，已经退出的助手需要另行启动。如果没开监听，先同步做决定的那台，再同步另一台。

### 用 Git 交接

Markdown 是普通文本，走 SSH、共享目录或 Git 都行。如果公司要求每次交接都有人审核，可以在内网仓库的合并请求里附一份简短的 Markdown，写清楚对应的提交、哪条测试还没过、下一步该查什么。同事的助手拿到代码就能直接读。

想保留 Relay 的版本关系，也可以导出一份核对过的记录。假设两边都叫它 `checkpoint`，把 `REV` 换成刚才看过的版本号。先选一个不会覆盖已有文件的位置。

```sh
.agent-space/relay/relay memory export checkpoint --expect REV > checkpoint.json
```

提交前逐项检查，Git 历史里会留下明文。发现不宜外传的内容，另存一条可以分享的记录再导出。只提交审核通过的文件和相关代码，别把 `.agent-space`、数据库、日志或凭据带进去。接收方核对提交人、代码版本和记录内容，再按情况选一条命令。

- 本机还没有这条记录，用 `.agent-space/relay/relay memory import checkpoint < checkpoint.json`。
- 本机已经有了，用 `.agent-space/relay/relay memory import checkpoint --expect LOCAL_REV < checkpoint.json`。`LOCAL_REV` 填接收方现有的版本号。

导入后对照两边的版本号。如果两边都改过，先保留两份，核对后再决定。我们用两个本地 Git 克隆跑通了一来一回，也确认旧版本号不能覆盖新进展。只想随代码评审交一份快照，可以用这种方法。要持续同步，另建一个[专用仓库](#git-context-sync)。

### 让两台电脑同步同一份记录

可以直接告诉助手：“接下来一小时，只同步共享文件夹里的 `import-limit`。我保存新进展后，也把新版带过去。”如果只想发这次核对过的版本，用前面的[单次交接](#换台电脑再把新进展带回来)就好。

接着上面的例子，再建一个空白项目，看看能不能收到第一台电脑上保存的进度。只有第一条同步命令带 `--init`。

```sh
shared="$work/shared"
mkdir "$work/laptop"
python3 -IB local_mcp/pair.py --project "$work/first" memory sync import-limit --folder "$shared" --init
python3 -IB local_mcp/pair.py --project "$work/laptop" memory sync import-limit --folder "$shared"
python3 -IB local_mcp/pair.py --project "$work/laptop" memory list --search import-limit
```

换成两台电脑时，`--folder` 分别填同一个共享文件夹在两边的本地路径。用一个专门的空目录，放在两个项目之外，和[收发简报的目录](../docs/folder.zh-CN.md)分开。只在一边用 `--init` 初始化一次。等同步软件把 `relay-memory-sync-v1.txt` 送到另一边，再启动那边的同步。项目会记住这份记录对应的目录标识，换了标识就会拒绝同步。

- **随时接着做。** 默认只同步一次。两边都加上 `--watch 60` 就会在前台持续检查一分钟。只写 `--watch` 则一直运行，按 Ctrl+C 停止。断网时照常用 `memory save` 保存在本机。恢复联网后，让两边继续运行，或各跑一次不带 `--init` 的同步命令。两次检查之间保存了好几版，只传最新一版的完整正文。版本没变就不重传正文。
- **确认对方收到了。** 单次同步返回 `current` 只表示本机跟它看到的目录内容一致。要确认另一台电脑也收到了，核对两边的 `revision` 是否都有值且相同。遇到冲突（`conflict`）或本机已删除记录（`forgotten`）时，退出码是 1。持续检查时看到 `offline`，Relay 会自动重试。
- **决定什么时候接手。** 两边各用自己的数据库。收到记录不会启动模型、调用 MCP 工具或修改任务。先读一遍最新进展，再用 `memory resume` 和新任务编号交给助手。记录里的文字不能当作执行命令的授权。
- **两边各改了一版。** 只想看版本号，用 `memory conflicts import-limit --compact`。决定保留哪一版前，运行 `memory conflicts import-limit`，对照 `tips` 里的各版内容。选好要保留的那版后，在一台电脑上运行 `memory resolve import-limit --expect TOKEN --take REVISION`。把 `TOKEN` 换成刚才查到的 `token`，`REVISION` 换成选中那版的 `revision`。Relay 会用选中那版的正文生成新版本。先同步这台电脑，再同步另一台。如果冲突又变了，先重新核对。
- **谁能看到。** 共享目录会保留已发布的各版明文，只给信任的人和设备开放。`memory forget` 只删除本机记录。除非你明确重新保存或导入，否则它不会自动回来。共享目录和其他电脑上的副本都还在。如果新设备第一次接收就遇到分叉，还没有本机版本，可用 `memory forget import-limit --expect TOKEN` 清掉本机待处理的分支。

两边的本地目录都要归当前用户所有，支持硬链接，并且不能给用户组或其他人写权限。一个目录最多放 2,048 个文件，含标识文件。建议先用一份临时记录试试。

**不想注册账号，可以用 Syncthing。** 先在 Syncthing 里给两台设备配对，为这条记录单独共享一个空目录。比如，Syncthing 同步 `$HOME/relay-share`，它的 `.stfolder` 留在这里。Relay 只用里面的**子目录**。在一边运行 `memory pair import-limit --folder "$HOME/relay-share/room" --init`，等另一边收到目录标识，再去掉 `--init` 配对。两边各运行 `memory sync import-limit --paired`。Syncthing 要单独保持运行。共享目录里的其他文件也会传给对方，别把项目或 `.agent-space` 放进去。设备发现和中继服务可能看到网络地址等信息，两台设备上保存的记录都是明文。

**也可以走 SSH。** 如果共享目录在已核验的 SSH 主机上，本机可以运行 `memory sync import-limit --folder /absolute/remote/room --ssh HOST --remote-cli /absolute/path/local_mcp/pair.py`。两个路径都换成远端绝对路径，程序路径不能含空格。两台电脑都需要 Relay 和 Python 3.11 或更新版本。在远端项目里运行 `memory sync import-limit --folder /absolute/remote/room` 就能读写同一个目录。初始化和持续检查的选项都一样。请另一台机器的模型复核任务，仍然用原来的 [SSH 接收端](../docs/ssh.zh-CN.md)。

### 配对一次，登录后自动同步

已经[配好 Git 仓库](#git-context-sync)或共享目录的话，直接看第 3 步，把记录名换成自己的。走 SSH 的话，先确认笔记本在家里和换到手机热点后都能连上同一台主机。Relay 不会替你打通两个网络，也不会在公网开放端口。

在两台电脑上分别进入[装好 Relay 的项目](../INSTALL.zh-CN.md)，给下面的命令加上前缀 `.agent-space/relay/relay`。两边用同一个记录名。配对时只记住频道标识，不发送记录正文。

1. **存放目录的电脑**运行 `memory pair import-limit --folder /home/user/relay-room --init`。如果目录已经初始化过，去掉 `--init`。
2. **笔记本**运行 `memory pair import-limit --folder /home/user/relay-room --ssh user@TRUSTED-HOST --remote-cli /home/user/project/.agent-space/relay/local_mcp/pair.py --via STABLE-HOST`。两个路径和账号都填对方电脑上的实际值。`TRUSTED-HOST` 填已经核验过的主机名，`STABLE-HOST` 填换网后仍能连通的地址。SSH 仍会核对原主机的密钥。如果原来的地址就能用，省略 `--via STABLE-HOST`。
3. **两边**各跑一次 `memory sync import-limit --paired`，核对版本号。加上 `--watch` 可以在前台持续同步。如果关掉终端后还想继续，先停掉前台监听，再在两边运行 `memory service import-limit enable`。用 `memory service import-limit status` 查看运行状态。临时暂停和恢复用 `stop`、`start`，取消自动启动用 `disable`。

**怎么看有没有同步成功？** `status` 里的 `sync_report` 表示最近一次配对同步的报告有多新。即使显示 `recent`，上一次也可能没连上。先看 `last_sync.state`，再保存一次进展，核对两边的 `last_sync.revision`。看到 `unobserved` 或 `stale`，检查一下项目权限和连接。前台同步也会更新这份报告。

Mac 上的 LaunchAgent 在登录后启动。如果它读不到“文稿”里的项目，检查一下系统隐私权限。Linux 上的 systemd 用户服务通常也在登录后启动。希望开机后没人登录也能运行，需要为该用户开启 linger。后台连接 SSH 时不能等人输入密码。卸载或移动项目前，先用 `disable` 取消自动启动。

## 跨机协作

比如，订单接口原来在最后一页返回空字符串，现在改成返回 `null`。负责接口的助手把改动记下来，写客户端的助手就能看出哪一项依赖变了。负责发布的助手也知道该等谁改完。其他任务可以照常做。

**先把两台机器配好。** 两边装同一版 Relay。给团队单独起个配对名，比如 `orders`。可以[用 Git 配对](#git-context-sync)，也可以照下面的例子，在两个项目之外新建一个专用共享目录。`relay-current` 留给个人交接。在第一台机器的项目根目录运行下面这行。

```sh
.agent-space/relay/relay memory pair orders --folder "$HOME/RelayShare/orders" --init
```

等另一台机器收到目录标记，再用那边的本地路径运行同一条命令，去掉 `--init`。也可以[通过 SSH 配对](#配对一次登录后自动同步)，配对名保持一致，目录填服务器上的路径。接着在**两台机器上**各开一个终端，运行 `.agent-space/relay/relay team sync orders --watch`。之前给笔记开的同步和登录服务只管笔记。只同步一次就去掉 `--watch`。持续同步遇到临时断线会重试，重连后对照两边的任务版本号，就能确认是否收齐。

**选好要共享的任务。** 假设两边各有一项[本机任务](#两个助手同时工作时)，都登记了相关文件。一个任务编号只让一台机器发布。开启前先核对共享范围，今后更新的目标、进度、通过校验的回件正文、验收依据和校验摘要都会发过去。共享目录保留明文，敏感任务留在本机，代码另行同步。

1. 在接口端运行 `team track orders api`。这里和下文的短命令都要加上 `.agent-space/relay/relay` 前缀。
2. 在客户端运行 `team list orders`，找到接口任务的完整版本号 `revision`，填到 `API_REV` 的位置。用 `team read orders api --expect API_REV` 看这一版，再对照实际接口核实。
3. 等接口任务显示 `ready` 或 `reported_done`，运行 `team track orders client --needs api=API_REV`。有多项依赖就逐项加上 `--needs TASK=REVISION`，最多八项。`reported_done` 只表示对方说做完了，收到的内容还得自己核实。同步不会执行命令、启动模型或替本机验收。

### 先看看客户端要不要改

默认情况下，接口任务一换版本，助手就会提醒你核对客户端。想让 Relay 先筛掉兼容的改动，两台机器都要先升级，再给**新任务**开启接口检查。把各自的 JSON 文件连同相关源码和测试登记到本机任务的 `files` 里。接口声明会随任务同步，里面有字段名，不含文件路径和样例数据。

订单接口这边把下面的内容存成 `api.json`。假设客户端会忽略响应里不认识的字段，在客户端项目里另存一份 `client.json`，只把 `response.extra` 改成 `true`。

```json
{
  "semantics": "orders_v1",
  "request": {"fields": {"limit": "integer"}, "required": ["limit"], "extra": false},
  "response": {"fields": {"cursor": "string"}, "required": ["cursor"], "extra": false}
}
```

用下面两条命令替换上面的第 1 步和第 3 步。先在接口端运行第一条。等同步完成，按第 2 步核对版本，把完整版本号填到 `API_REV` 的位置，再去客户端运行第二条。

```sh
.agent-space/relay/relay team track orders api --provides api.json
.agent-space/relay/relay team track orders client --needs api=API_REV --accepts api=client.json
```

Relay 顺着数据传递的方向检查。客户端可能发出的请求，接口都得能处理。接口可能返回的响应，客户端都得能读懂。`required` 表示必须带上这个字段，类型末尾加 `?` 表示值可以是 `null`，`extra` 表示允许出现声明以外的字段。用 `team list orders` 查看 `compatibility`。

- 响应里多了个 `total`，这个客户端仍然能读懂。只要新版是在原版基础上改的，接口端也用当前输入通过了检查，Relay 就会标为 **`compatible`**。客户端可以保留原先的版本号，不用跟着改。
- 接口把 `cursor` 改成了 `string?`，客户端却只收字符串，Relay 就会标为 **`breaking`**。要让客户端遇到 `null` 就停止翻页，补一条末页测试，再更新客户端的声明。光换个版本号没用。
- 看到 **`unknown`**，先看原因，别急着改代码。有时只需等接口端跑完检查再同步。换了服务标记 `semantics`，双方就得重新核对。还是同一个接口，只想改业务规则，可以提前约定[怎么给规则标版本](#两个服务分属不同仓库)。

每个 JSON 文件最多 16 KiB，请求和响应各能声明 32 个字段。可用类型有 `string`、`integer`、`number`、`boolean`、`object`、`array`。对象和数组只看最外层类型。字段单位、业务规则和运行时表现还得靠测试确认。改过接口后，把本机任务的进度更新到最新版，重新验证再同步。

### 接着处理有变化的任务

**换个会话，说声“继续”。** [打开自动交接](../INSTALL.zh-CN.md#自动交接)后，运行一次 `team follow orders`。进度为空或可用时，助手用 `auto read --facts --compact` 就能看到一个协作组的简表，最多八项，优先列出依赖变化、待复核和受阻的任务。想看全部任务，用 `team list orders`。想知道下一步该做什么，用 `team plan orders`。两条命令都看本机已有的记录，断线后要先确认同步进度。用 `team follow orders --off` 可隐藏简表。

- **`inspect_contract`** 表示先别改。检查上游是否已验过，字段含义有没有变。只登记了版本依赖时，命令行仍会提示 `adapt`，让你核对改动。遇到没有声明的变更，单任务 MCP 会停下来请你确认。
- **`adapt`** 表示本机任务依赖的上游换了版本。助手按 `inputs` 给出的版本逐项核对。比如用 `team read orders api --expect NEW_API_REV` 看接口变动，再对照代码确认要改哪里。核对期间版本又变了，就重新看计划。
- **`review`** 表示回件到了。把计划里的任务编号和版本号填入 `team read orders TASK --expect REV`，再按本机文件核实答复。回件和计划都不能替用户授权。
- **`wait`** 表示要等 `blocked_by` 列出的上游任务，其他工作可以继续。遇到 `inspect` 或 `inspect_failure`，回到发布这项任务的机器查进度和测试结果。

**看过的回件，下一次别再看了。** 助手核对回件、跑过测试后，可以用 `team reviewed orders TASK --expect REV --files client.py tests/test_orders.py` 记下这次复核。换成实际核对过的源码和测试，最多八个文件。下次接手就会跳过这一项。回件换了版本，或者本机文件有改动，就会重新提醒。用 `team list` 仍能看到对方的状态。旁边的 `reviewed_here` 只在本机有效，不能当作测试凭证，也不会替同事解除依赖。

**让客户端跟上接口变化。** 需要适配时，客户端会显示 `needs_rebase`，依赖它的发布任务会显示 `blocked`。先确认客户端任务已登记相关文件。你确认这次改动后，助手在第一行填入计划里**客户端**的 `revision`，再把核对过的 `inputs` 全部列上。接着改客户端代码，更新本机任务进度，再跑一次本机认可的测试。第二行里的测试换成项目自己的那条。

```sh
.agent-space/relay/relay team rebase orders client --expect CLIENT_REV --needs api=NEW_API_REV
.agent-space/relay/relay verify client -- python3 -m pytest -q tests/test_orders.py
```

看到 `check_inputs`，先运行 `check client` 核对登记过的文件。只有针对当前输入重新跑过本机检查并通过，客户端才会解除阻塞。项目用什么语言都行。同步后再看一次计划，接下来可能就轮到发布任务核对新版客户端了。

遇到 `inspect_fork`，用 `team read` 查看分叉的版本号，回到各自项目核对改动，商定由谁发布，再换一个任务编号继续。要停止共享某项任务，运行 `team untrack orders client --expect CLIENT_REV`，再同步一次，让对方收到撤回标记。以前发出去的副本仍会保留。每项任务最多保留 256 个历史版本号，最多 32 个并行分支。每个目录含标记文件在内最多 2,048 个文件，每轮最多接收 8 MiB。

### 只把客户端这一项交给编程助手

在编程助手的 stdio MCP 设置里，把工作目录设为客户端项目根目录，执行程序填本项目的 Relay 启动器，后面的参数逐个填入。先用只读模式。默认只提供 `team_plan`，范围限于指定的本机任务。需要适配时，助手还能看到这项任务直接依赖的上游说明和接口声明。收到的文字只能当作核对线索。

```sh
.agent-space/relay/relay team serve orders client
```

先让助手调用 `team_plan`，看这次 MCP 会话该做什么。

- 看到 `skip` 就可以停了。客户端不用跟着改，也不用重跑测试。
- 看到 `inspect_contract`，先查原因。缺少上游的测试结果，就等对方验完再同步。字段含义变了，就找接口负责人核对。如果任务受阻或没有给出下一步，也先别动代码。
- 看到 `awaiting_confirmation`，先核对这次要改什么。你确认后，在上面的命令后加 `--allow-adapt --confirm DIGEST`，把 `DIGEST` 换成这次收到的 `expect`，重启服务，再调一次 `team_plan`。只加 `--allow-adapt` 仍然只读。
- 看到 `adapt`，助手可以调用 `team_rebase` 认领任务，锁定刚核对过的上游版本。在同一个会话里，用你授权的本机工具改客户端代码、测试和接口声明，再用上面的 `verify client` 跑项目认可的测试。通过后，助手调用 `team_finish` 登记结果，正在运行的同步进程会把摘要和验收依据传回去。中途上游又换了版本，旧结果就不能提交了。

**改到一半退出了怎么办？** 正常退出会释放未完成的任务，已改的文件留在本机。重新连接同一项任务，让助手再调一次 `team_plan`。先看已改的文件，按上面的方法重新确认。看到 `adapt` 和 `resume: true` 才能接着做。上游版本要对得上，登记过的文件都得还在，任务最近两次操作也必须是上个会话的认领和释放。助手要重新调用 `team_rebase`，先看清上次改到哪里，再接着做，最后重新验证。如果进程崩溃或有人同时改了任务，先查谁还在处理、文件改了什么、依赖有没有变。

编程助手、本机工具和同步进程需要分别配置。这个 MCP 连接不会启动模型、开启同步、执行命令或合并代码。验收结果可以通过 Relay 传回去，代码照团队原有的流程送审。

### 接口一变，怎么让两台机器上的助手各自开工？

假设订单接口有两个调用方，Mac 上的客户端和 Spark 上的导出服务。把各自的项目副本配到同一个 `orders` 频道，先在本机任务里登记代码、接口声明和验收测试。客户端按上文关联，导出服务用 `team track orders exporter --needs api=API_REV --accepts api=exporter.json` 关联。上游保持同步。只改一边，就在那台机器的项目根目录运行对应的命令。两边一起改，用下面的[一次确认](#两个服务只问一次)。每条命令都会同步本机项目。等上游通过检查，确实不兼容的任务才会请你确认。兼容、含义不明或上次工作中断，都不会自动启动助手。

**先准备好环境。** 各用一份干净的 Git 副本，相关文件都要已纳入版本管理。配好可信的远端 `review`，只设一个推送地址。当前提交得是该远端某个分支的最新提交。助手和测试命令由本机指定，按 JSON 数组逐个填参数。Relay 从标准输入把任务交给助手。别照搬对端发来的命令，也别把密钥写进参数里。助手和测试都会在本机运行代码，测试还会加载刚生成的改动，请把它们放在接触不到凭据和生产系统的隔离环境里。每个 `--edit` 列出一个允许改动的登记文件。这是交付前的检查，不能限制进程在本机做什么。

**在 Mac 上**，先登录 Codex CLI，确认项目允许把任务和相关代码发给模型。

```sh
.agent-space/relay/relay team wake orders client \
  --agent '["codex","exec","--ephemeral","--sandbox","workspace-write","-"]' \
  --check '["python3","-m","pytest","-q","tests/test_orders.py"]' \
  --edit client.py --edit client.json \
  --git-remote review --watch 600 --timeout 300 --attempts 2
```

**在 Spark 上**，先启动可信的本机 vLLM 服务。把[编辑器](../examples/local_edit.py)路径、回环端口、模型服务名和仅本人可读的密钥文件路径换成本机的值。无需鉴权时，删掉 `--key-file` 和它后面的路径。编辑器会把 `--file` 指定的文件交给本机模型，请与 `--edit` 逐一对照。第一份补丁应用不了，编辑器可以再请模型生成一次。

```sh
.agent-space/relay/relay team wake orders exporter \
  --agent '["python3","-IB","/trusted/Relay/examples/local_edit.py","--port","8000","--model","qwen4","--key-file","/private/model.token","--file","exporter.py","--file","exporter.json"]' \
  --check '["python3","-m","pytest","-q","tests/test_exporter.py"]' \
  --edit exporter.py --edit exporter.json \
  --git-remote review --watch 600 --timeout 300 --attempts 2
```

- **看清楚再确认。** 看到 `awaiting_confirmation`，助手还没动手。核对任务、上游版本、能改的文件、推送目标和重试次数。你同意这次改动后，在原命令末尾加 `--confirm DIGEST` 再跑一次。`DIGEST` 换成刚收到的 `expect`。版本或范围有变，就重新预览，请人再看一次。
- **一次只接一项。** 省略 `--watch` 就只查一次。上例最多等 600 秒，最长可以设为 86,400 秒。每次启动助手或跑测试都单独计时，`--timeout` 可设 1 到 300 秒，默认 300 秒。默认只试一次。加上 `--attempts 2`，测试失败后助手可以再修一次。任务中断后先检查现场。
- **到哪里看代码？** 测试通过、版本核对无误后，Relay 把改动推到 `codex/relay-<result revision>`，再通过频道回传结果。分支名末尾是下游回件完整的 `revision`。可以核对返回的 `git.branch`、`git.base` 和 `git.commit`。本机仍在原来的分支，改动留在工作区，未暂存。看过差异、跑过集成测试再合并。只想把代码留在本机，就去掉 `--git-remote`。
- **没收到回件怎么办？** 先查远端分支和最新任务版本。可能代码已经推上去，上游又改了需求，或者最后一次同步没成功。看到 `sync: pending` 时，先用 `team sync orders` 补一次同步，比对两端版本，别急着再叫助手改一遍。

**收件人怎么取代码？** 另开一份代码副本，停在双方共用的基础提交上，配好同一个频道和可信的 Git 远端。把 `RESULT_REV` 换成下游回件的完整版本号。`--files` 要列出那项任务登记的全部文件，包括登记过的测试。假如当时登记了下面三个文件，就这样收。

```sh
.agent-space/relay/relay team receive orders client --expect RESULT_REV \
  --git-remote review --files client.py client.json tests/test_orders.py
```

Relay 会同步频道，取回评审提交，核对它是否只基于约定的父提交、有没有夹带改动、文件模式和验收指纹是否一致。核对后才在本机建评审分支。当前分支不会变，取回的代码也不会自动运行。看过差异，再到隔离环境里跑集成测试。指纹能帮你确认代码和回件对得上，至于谁跑了测试、测得够不够，仍要另行核实。

这种交付方式请用团队任务之间的依赖。本机任务板上的额外依赖会影响指纹，另一台机器无法还原。如果项目有需要执行的提交或推送钩子，或要求签名，Relay 会停下自动推送，请走团队原有流程。

### 两个服务，只问一次

同一笔订单跨页出现两次，保留哪一条？客户端和导出服务都要改，**开工前由你定一次规则**，不用再分别确认两条 `team wake` 命令。前提是两项任务都需要适配同一个已通过验证的上游版本。集成测试没过，另按[返修流程](#分支到齐后一起验收)处理。

**每个服务准备两个启动脚本。** 脚本和决策文件都要放在助手改不到的地方。两端先升级到同一版 Relay。示例里的路径和 SSH 别名换成你核实过的。脚本先进入对应的项目目录，把标准输入原样交给程序，标准输出只留程序的答复。

- `wake` 用上面对应的 `team wake` 命令，把 `--watch 600` **换成** `--decision-stdin`，不要加 `--listen` 或 `--confirm`。这个脚本只允许负责协调的可信主机调用。
- `consult` 用只读命令，比如 `codex exec --ephemeral --sandbox read-only -` 或[本机 vLLM 的只读模式](#只有两个新版一起用才出错)。两边各自收到问题、两个选项和自己关心的事项。每边返回一个 JSON 对象，用 `choice` 写选择（`A`、`B` 或 `inspect`），用 `assumption` 简述理由。

**另存一份** `$HOME/decision.toml`，换成实际的两个任务名。每个选项都要把规则说完整。两边负责改代码的助手只收到你选定的那条规则。

```toml
question = "不同页出现同一个订单号，保留哪条？"

[options]
A = "不同页出现同一个订单号时，只保留第一次出现的记录。"
B = "不同页出现同一个订单号时，只保留最后一次出现的记录。"

[services.client]
concern = "用户翻页时，希望看过的订单保持原样。"
consult = ["/opt/relay/advise-client"]
wake = ["/opt/relay/wake-client"]

[services.exporter]
concern = "导出数据应尽量反映订单的最新变化。"
consult = ["ssh", "-o", "BatchMode=yes", "-o", "StrictHostKeyChecking=yes", "-T", "my-spark", "/opt/relay/advise-exporter"]
wake = ["ssh", "-o", "BatchMode=yes", "-o", "StrictHostKeyChecking=yes", "-T", "my-spark", "/opt/relay/wake-exporter"]
```

**提前准备好验收用例。** 两个选项都要遵守的规则，各端先用本机测试检查。用户选好后，开工前还要核对集成测试是否真的检查了选定的结果。比如[这轮回件实测](../docs/dispatch.zh-CN.md#选一次能走到哪一步)，用户选的是合并标记、继续交付。要是只看两端是否一致，双方都拒收也能过关。

**如果结果跟事件顺序有关**，可以先跑源码里的 `scripts/check_council.py`。比如同一笔订单在三页里反复出现，两个助手对同一个选项给出不同结果时，TLC 会找出最短的分歧顺序，停下来等人澄清。双方理解一致、两种方案也能区分时，再核对生成的 `[[cases]]`，按下面的流程确认。离线示例和显式调用顾问的 `--consult` 用法见 `formal/README.zh-CN.md`。

**让两个助手先出题。** 先用上面的配置，暂时别加 `[[cases]]`。把输入格式、什么情况算拒收、各自最担心的边界写清楚，再运行下面的命令。

```sh
.agent-space/relay/relay team decide orders --config "$HOME/decision.toml" --draft-cases --text
```

两边的 `consult` 会同时起草用例，各写 2 到 5 条。这一步不会调用 `wake`、改配置或批准开发。两个只读助手都得支持 `cases` 阶段。[本地 vLLM 示例](../examples/local_edit.py)加上 `--consult` 就能用。输入和预期都相同的只留一条。同一输入有不同答案、草稿格式有误，或者所有用例都分不出 A 和 B，Relay 会返回 `inspect`，先把问题弄清楚再继续。

成功时，`--text` 只输出 TOML 用例。去掉它就能看到 JSON，里面有 `action: drafted`、来源和用例。可以让助手逐条核对输入和预期，再把用例加到配置副本里，保留原来的启动命令。[我们实测时](../docs/dispatch.zh-CN.md#两个助手漏掉了什么)，有条用例名字里写着 BOM，输入里却没这个字符。最后用下文的确认单核对整张表，选一次就能开工。

**让两边跑同一组验收用例（可选）。** 先把业务规则写成例子，也可以让助手起草。把下面这段追加到 `decision.toml`，预览时先核对两个选项的预期结果，再做选择。例子里每行代表一页。订单 42 在第一页待付款，翻到下一页已经付款。另一个例子缺少订单号，无论选哪条规则都要拒收。

```toml
[[cases]]
id = "changed"
input = "42:pending\n42:paid"
A = "pending"
B = "paid"

[[cases]]
id = "missing-id"
input = ":paid"
A = false
B = false
```

可以写 1 到 16 条用例，编号和输入都不能重复。编号最多 32 个字符，用小写英文字母开头，后面可以用小写英文字母、数字、`_` 或 `-`。输入和预期文本各不超过 1,800 个字符，整组用例转成 UTF-8 JSON 后不能超过 28 KiB。要拒收就填布尔值 `false`，别加引号。用例里别放密钥、路径或命令。改过用例，原来的确认就失效了。

在两边的 `team wake --decision-stdin` 启动命令里都加上 `--probe '["python3","-IB","/opt/relay/probe.py"]'`。脚本会运行助手刚改过的代码。把脚本放在助手改不到的地方，在隔离环境中执行。本机 `--check` 通过后，Relay 会在项目根目录运行脚本。标准输入是一个 JSON 对象，键是用例编号，值是输入文本，不含预期答案。脚本按编号把实际结果写到标准输出。下面用客户端举例，两边分别换成各自项目的导入和调用方式。

```python
import json
import sys
from pathlib import Path

sys.path.insert(0, str(Path.cwd()))
from client import InvalidOrder, merged_status


def observe(text):
    try:
        return merged_status(text.splitlines())
    except InvalidOrder:
        return False


inputs = json.load(sys.stdin)
json.dump({key: observe(text) for key, text in inputs.items()}, sys.stdout)
```

至少举一个 A 和 B 结果不同的例子，否则只能验证两边都得遵守的规则。本机测试和验收脚本共用一次检查的时间预算。两端交付成功后，`acceptance` 摘要应该相同。看 `attempts[].failed_stage` 就知道停在哪一步。`local_check` 表示项目原有测试没过，共享用例还没跑。`shared_cases` 表示实际结果和预期不符，失败编号在 `failed_cases` 里。第二次尝试的 `changed_on_retry` 表示登记的文件是否真的有改动。

只捕获服务明确拒收的异常。脚本崩溃或返回格式不对，交付就会停下。Relay 用你选的那一列逐项精确比对。设置了 `--attempts 2` 时，结果不符可以在本机再改一次。助手能看到已确认的用例和失败编号，看不到脚本的原始输出。第二次还没过，这一端就不会交付分支。集成测试失败仍需单独复核。沿用原流程时，`[[cases]]` 和 `--probe` 都省略。

**先看意见。** 想让两个分支一交齐就跑测试，另外启动[验收监听](#分支到齐后一起验收)。

```sh
.agent-space/relay/relay team decide orders --config "$HOME/decision.toml"
```

想直接在终端看一张简短的确认单，预览时加 `--text`。先看问题和两个选项，再核对每边的理由、文件范围和交付目标。确认单底部只有一个 `--confirm` 参数，留到你决定之后再用。

默认输出 JSON。先看 `services` 里的文件范围和版本，再看 `advice` 里的两份意见。`status` 为 `agree` 或 `disagree`，助手都会等你确认。看到 `inspect`，先查清哪边没回、哪里拿不准。决定暂时不改，到这里停下就行。

**确认一次。** 比如你选 A，就把下面的 `DIGEST` 换成**最外层**的 `expect`。想选另一条规则，就用 `--choose B`。

```sh
.agent-space/relay/relay team decide orders --config "$HOME/decision.toml" --choose A --confirm DIGEST
```

Relay 再核对一次双方的计划，确认没变才并行开工。版本有变，就重新预览、重新确认。两边各自跑测试、交付代码。`delivered` 表示两边本机测试和同步都成功了。合并前还要看集成测试的结果。要是 `action` 为 `inspect`，先查两边的工作区和评审分支。即使没收到回复，其中一边也可能已经做完了。

### 分支到齐后一起验收

订单客户端和导出服务各自都过了测试，串起来却可能漏掉最后一页。要让 Relay 发现这种问题，先在共同的基础提交里放一条从读取订单到导出末页的测试。两个下游各用一份代码，验收机再准备一份，三份都从同一个 Git 提交开始，配到同一个频道。

**第一步，找出客户端依赖哪个服务。** 先把客户端代码、接口声明和测试文件登记到本机任务。等上游用 `--provides` 发布了验过的声明，在客户端运行下面几条命令。导出服务把 `client` 换成 `exporter`。已经用 `team track` 关联过的任务可以跳过这一步。

```sh
.agent-space/relay/relay team sync orders
.agent-space/relay/relay team discover orders client
.agent-space/relay/relay team discover orders client --apply
.agent-space/relay/relay team sync orders
```

先看预览里的 `matches` 和 `compatibility`。Relay 只读任务里登记的 JSON 声明，按 `semantics` 到本机已同步的频道记录里找上游，不扫描网络，也不分析源码里的调用关系。每份声明都能找到唯一且验过的上游，才会一次性登记全部依赖。核对 `applied` 是否为真。遇到同名服务、分叉或缺少验收记录时，先核对声明，也可以手动指定上游和版本。

**第二步，写清楚这次要等谁，怎么验。** 在验收机上把下面的配置存为 `$HOME/orders.toml`。给验收报告选一个没用过的任务名，例如 `gate`。每个服务的名字就是下游任务名。`files` 要列全任务登记过的文件，`edit` 只列允许改的源码和声明。测试可以共用，同一个文件只能由一个服务修改。只列本次要交分支的服务。兼容旧接口的客户端可能根本不会交分支，把它列进去就会一直等。

```toml
task = "gate"
remote = "review"

[services.client]
files = ["client.py", "client.json", "tests/test_orders.py"]
edit = ["client.py", "client.json"]

[services.exporter]
files = ["exporter.py", "exporter.json", "tests/test_exporter.py"]
edit = ["exporter.py", "exporter.json"]

[[checks]]
id = "pagination"
argv = ["python3", "-IB", "-m", "pytest", "-q", "--tb=line", "--color=no", "tests/test_pagination.py"]
hint = "Verify that both consumers stop when the last page has a null cursor."
```

要多跑几项检查，就按执行顺序继续写 `[[checks]]`。命令直接在临时副本里运行。用虚拟环境时，可以写解释器的绝对路径。`id` 和 `hint` 可能发给其他机器，写清楚预期行为就好，不要放路径、命令或凭据。

**第三步，启动监听。** 上面两条 `team wake` 命令保留 `--git-remote review`，把 `--watch 600` 换成 `--listen --repair-from gate`。然后在验收机的项目根目录运行下面这条命令。

```sh
.agent-space/relay/relay team integrate orders --config "$HOME/orders.toml" --listen
```

验收进程在前台持续运行，按 Ctrl+C 停止。`team wake` 提请确认或完成一次已确认的任务后就会退出。交付后想等返修通知，保留 `--repair-from gate`，去掉 `--confirm` 再启动一次。给 `--listen` 加上 `--watch 600`，就只监听十分钟，已经开始的任务按各自的超时设置执行。不加 `--listen` 时，默认只查一次，也可以用 `--watch` 等到第一份结果。改过配置要重启。配置和分支都没变，重启后会返回 `unchanged` 和上次的结果。

**第四步，看验收结果。** 监听进程按行输出 JSON。在其他机器上，先运行 `team sync orders`，再用 `team read orders gate` 核对结论和对应的两个版本。

| 结果 | 接下来会怎样 |
| --- | --- |
| `waiting` | 还没收齐。用 `team list orders` 看缺哪项，再查那台机器的交付日志和 Git 分支。 |
| `repair` | 报错位置只对应一份改动。看负责这份改动的助手用 `--repair-from gate` 给出的建议，单独确认这次返修。 |
| `inspect` | 无法可靠定位，或改过一次仍没通过。请开发者看一下差异和失败用例。 |
| `superseded` | 测试期间输入变了，旧结果作废。 |
| `passed` | 配置里的命令都成功退出。团队审过对应的分支，再决定是否合入主线。 |

Relay 会核对每个分支的父提交、文件范围和回件指纹，把改动合到临时副本的 Git 暂存区。原来的分支和工作文件不动。基础提交不同、编辑范围交叉、分支改了测试文件，或代码树里有符号链接和子模块时，自动验收会停下。临时副本有独立的主目录，继承的环境变量也很少。**Git 副本隔离不了系统权限。** 请在受控的机器或容器里跑验收，隔开生产凭据和网络。

默认情况下，自动定位看的是 pytest `--tb=line` 报出的异常位置。它能指向一份改动，具体原因还得通过代码和测试核实。只定位到测试里的断言、位置不唯一、输出被截断时，留给人看。回传内容包括检查名、行号和配置里的提示，不带原始日志或本地命令。对同一组上游版本，每个服务最多返修一次。你确认后，Relay 先核对工作区仍是上次交付的内容，再让助手改代码、跑本地测试、交新分支。验收机收到后从第一项开始重跑。助手中断或本地重试用完，需要检查现场。Relay 不会自动合入主分支。

[看 Mac 和 Spark 这次怎么修复跨端问题](../docs/dispatch.zh-CN.md#两边都通过合起来却失败了)。

### 两个服务分属不同仓库

假设订单接口改了翻页规则，末页会返回 `"END"`。游标仍是字符串。客户端要是先调一次 `.upper()` 再判断，碰到合法游标 `"end"` 也会停。两个服务的单测可能都过了，导出的订单却少了几页。

**先约定怎么通知下游。** 频道里的 Relay 都升级后，在上游和两个客户端的接口声明里，给 `semantics` 旁边加上 `"behavior": 1`，再按上节的步骤登记依赖。这个正整数只写在声明里，请求和响应照旧。同一接口的规则变了，保留 `semantics`，把新规则写进任务和测试，把上游的 `behavior` 改成 `2`，验证后同步。下游会看到 `behavior_changed`，等你确认后才会开工。

两边都没写版本，Relay 仍按字段和类型判断。只有一边写了版本、上游版本回退，或服务标记变了，都要先核对。代码里的业务规则悄悄变了，Relay 没法凭空知道。

**在验收机准备三份代码。** 把集成测试提交到独立的验收仓库，配对到同一频道，根目录留出 `services/`，从这里运行 `team integrate`。另外分别克隆两个下游仓库，各自检出和开发端一致的基础提交。`integration` 是验收仓库的保留名称，下游任务请用别的名字。核对两份代码的 `review` 远端，尤其是推送地址。把 TOML 放在助手改不到的地方。沿用上节的监听命令，把配置换成下面这份，顶层不再写 `remote`。

```toml
task = "gate"

[services.client]
repo = "/srv/review/client"
remote = "review"
files = ["client.py", "contract.json", "tests/test_client.py"]
edit = ["client.py", "contract.json"]

[services.exporter]
repo = "/srv/review/exporter"
remote = "review"
files = ["client.py", "contract.json", "tests/test_client.py"]
edit = ["client.py", "contract.json"]

[[checks]]
id = "cursor"
compare = true
argv = ["python3", "-IB", "-m", "pytest", "-v", "--tb=line", "--color=no", "-p", "no:cacheprovider", "tests/test_wire.py::test_rule"]
hint = "Only uppercase END terminates pagination. A lowercase end is a valid cursor."

[[checks]]
id = "suite"
argv = ["python3", "-IB", "-m", "pytest", "-q", "tests"]
hint = "Check the complete pagination round trip."
```

按项目修改绝对路径、任务名和文件列表。每项检查都会重新准备一份临时副本，两个服务分别放在 `services/client/` 和 `services/exporter/`。测试要用到这两份代码。用了 `-I`，可以按路径加载模块，或在各自目录里启动服务。两个仓库可以有同名文件，Relay 分别核对父提交和回件指纹。验收机要隔离，别放生产凭据。

**先挑一条稳定的断言。** 跨仓库验收最多可以配八个服务。只有两个服务时，才能给某项检查加上 `compare = true`。按示例指定 `tests/` 下的一条非参数化 pytest 用例，保留详细输出和单行报错。每轮都要能重置外部状态。挑一条旧版本也该满足的规则，比如保留小写游标。只有新版才能通过的要求放在后面的整套测试里。

新版组合失败后，Relay 先跑两个旧版，再分别只换一边，最后把两个新版放回去重跑。只有一条分支单独就能触发同一用例、同一行的断言失败，才会建议让负责它的助手返修。本机 JSON 事件的 `checks` 会列出每轮结果，`active` 表示这轮换上了哪些新分支。助手收到检查名、`method=comparison` 和预先写好的提示，不会收到猜测的源码行号、测试日志或本机命令。

只有两个新版一起用才出错，默认结果是 `inspect`，原因是 `interaction_only`。两边单换都失败、旧版就有问题、复跑结果不一致或输出看不清，也会停下来。返修后仍未通过，要对照报告里的版本人工排查。[看这次跨仓库实测](../docs/dispatch.zh-CN.md#一条断言两个仓库)。

### 只有两个新版一起用才出错

沿用上面的配置，这种情况默认交给人。业务规则写得清楚，改一个服务就能解决时，可以让两个助手先商量一次。需要两边同时改、约定上线顺序，或决定业务规则到底归谁管，建议直接找负责人。

在 `compare = true` 那项检查的 `hint` 后面、下一段 `[[checks]]` 前面，加上这张表。名字要跟两个下游任务一致。写在前面的助手提方案，后面的助手复核。谁先提，跟最后谁改代码无关。

```toml
[checks.consult]
client = ["codex", "exec", "--ephemeral", "--sandbox", "read-only", "-"]
exporter = ["ssh", "-o", "BatchMode=yes", "-o", "StrictHostKeyChecking=yes", "-T", "my-spark", "/srv/relay/review-exporter"]
```

表里的命令由验收机的维护者指定。从可信的验收仓库启动监听，把 SSH 别名和远端程序换成你自己的。比如 Spark 上已经有本机模型服务，远端的只读复核程序可以调用下面的命令。按实际情况修改路径、端口和模型名。需要让模型读本机代码时，再用 `--file` 逐个指定文件。

```sh
python3 -IB /srv/relay/examples/local_edit.py --consult --model qwen4 --port 8000 --key-file /srv/relay/worker.key
```

`hint` 里写清楚原始输入、数据先后经过哪些服务、最后应该得到什么。例如，“原文没有标记，先经过工作程序，再到收件端。只开一边或两边都开，最后都应只有一个标记。” 两边用 `--repair-from gate` 启动 `team wake`，先别带 `--confirm`。改好 TOML 后重启验收监听。

- 旧版组合通过，单换任何一边也通过，两个新版两次都在同一条断言失败，Relay 才会征求意见。发给助手的标准输入最后一行是 JSON，包含双方的任务目标、提示、`stage`、`task` 和 `peer`。复核方还会看到完整提案，以及哪个服务将保持原样。
- 两条命令各自在标准输出返回一个 JSON 对象。提案方写明业务假设 `assumption`、负责改动的任务 `owner` 和方案 `plan`。需要人工判断时，`owner` 填 `inspect`。复核方写明自己的 `assumption`，用布尔值 `accept` 表态。文字用简短的单行，别放路径、双引号或凭据。两条命令在临时测试目录之外运行，使用验收进程的权限。[配置前先看权限说明](../SECURITY.zh-CN.md#自动改代码和-git-评审)。
- 在验收机的本地事件里看 `consultation.status`。只有 `agreed` 才会给出返修建议。核对谁来改、改什么，再用 `team wake` 确认返修。另一边保留原提交。新分支到齐后，所有检查从头再跑。有人反对、拿不准、超时或回复格式不对，都会停在 `inspect`。Relay 不会接着再问一轮。请先看两边的意见和对应提交，再决定要不要调整需求或上线安排。

[看看同一项任务为什么第一次停下，第二次通过了](../docs/dispatch.zh-CN.md#一方提议另一方复核)。

## 打开桌面演示

macOS 用户可以双击根目录里的「启动接力台.command」。也可以在终端运行以下命令。

```sh
python3 -IB local_mcp/pair.py desk --demo --open
```

演示保存在 `Relay-Demo`，下次打开可以接着看。页面只监听本机回环地址。别转发页面链接，按 Ctrl+C 就能停止服务。

「MCP 连接」可以生成单项任务的配置。「Muse 文件交接」会把简报和回复模板写到单独的 `Muse-Exchange` 目录，供你手动通过文件或聊天交接。它和上面演示的自动收件各自独立。导入回复不会启动模型，也不会替你采纳建议。
