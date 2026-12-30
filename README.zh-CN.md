<p align="center">
  <img src="assets/relay.svg" width="72" height="72" alt="">
</p>

<h1 align="center">Relay 接力台</h1>

<p align="center"><strong>换个 AI 助手接着做，不用再讲一遍上下文。</strong></p>
<p align="center">
  <a href="README.md">English</a> · <strong>简体中文</strong>
</p>
<p align="center">
  <kbd>Python 3.11+</kbd> &nbsp; <kbd>macOS · Linux</kbd> &nbsp; <kbd>MCP</kbd> &nbsp; <a href="LICENSE"><kbd>MIT</kbd></a>
</p>
<p align="center">
  <a href="#使用场景">使用场景</a> · <a href="#快速开始">快速开始</a> · <a href="PRODUCT.zh-CN.md">产品介绍</a> · <a href="INSTALL.zh-CN.md">安装指南</a> · <a href="#连接你的助手">连接助手</a> · <a href="#安全与隐私">安全与隐私</a>
</p>

今天用 Codex 修了分页导出。明天换 Claude Code 打开同一个项目，直接问一句。

> 要是最后一页刚好填满呢？

给两个助手都[开启自动交接](INSTALL.zh-CN.md#自动交接)后，Claude Code 就能看到上次的进度。每页 50 条，49 条和 51 条都测过了，是否还有下一页得看游标。它可以直接去查 100 条的情况。

进度默认存在本机，不用每次都提醒助手保存和读取。新会话能看到上次的发现和依据，也能查到关联的回件，再按你这次的要求核对代码。用云端助手时，模型服务商也可能收到这份记录。

[看完整示例，给分页导出补一条回归测试 →](PRODUCT.zh-CN.md)

## 使用场景

- **两个服务得按同一条规则办事。** 回件开头有两个相同的标记，是留一个，还是退回？[看两边的理由，选一次就够了](local_mcp/README.zh-CN.md#两个服务只问一次)。哪怕助手想法一致，也要等你确认。可以让两个助手先各出几道题，合成一份验收单。双方交分支前都要过这组测试。[看一次自动修正没过的实测](docs/dispatch.zh-CN.md#两个助手漏掉了什么)。
- **单独升级都没事，一起上线却出错。** 可以让[一方提方案，另一方复核](local_mcp/README.zh-CN.md#只有两个新版一起用才出错)。有一方不同意，Relay 就停下来。双方同意，也要等你确认后再改。[看一次否决和一次自动修复](docs/dispatch.zh-CN.md#一方提议另一方复核)。
- **接口字段没变，哪边把业务规则改坏了？** 两个团队各用一个 Git 仓库，集成测试只报了一条断言失败。Relay 可以[每次只换一边的分支，重跑同一条用例](local_mcp/README.zh-CN.md#两个服务分属不同仓库)。定位到一条分支后，你可以只让负责它的助手返修。[看这次为什么只叫回了 Spark 上的 Qwen4](docs/dispatch.zh-CN.md#一条断言两个仓库)。
- **两个服务各自都测过了，连起来却报错。** 让 Relay [等分支到齐，在临时副本里一起验收](local_mcp/README.zh-CN.md#分支到齐后一起验收)。报错位置能对应到一份改动时，你可以只让负责它的助手回来修。新分支一到，整套检查从头再跑。[看 Codex 和 Qwen4 怎么处理外观相同、字节不同的文本](docs/dispatch.zh-CN.md#两边都通过合起来却失败了)。
- **订单接口改了，导出服务也要跟着改吗？** 接口多返回一个 `total` 字段，导出服务可以忽略。可要是末页的游标从空字符串变成了 `null`，原来的翻页逻辑就可能出错。[关联两项任务，写明接口约定](local_mcp/README.zh-CN.md#跨机协作)后，给下游服务各自[开好监听](local_mcp/README.zh-CN.md#接口一变怎么让两台机器上的助手各自开工)。Relay 会找出不兼容的字段，等你确认后才唤醒受影响的助手。改动通过本机测试后，每个服务交一条独立的 Git 分支，团队看过再合并。[看 Codex 和 Qwen4 怎样同时接手](docs/dispatch.zh-CN.md#一处改动两个助手同时接手)。
- **两台机器上的助手一起干活。** 工作站上的本地模型在补测试，笔记本上的助手随时能查到它刚写下的进展。用[共享目录或 SSH](local_mcp/README.zh-CN.md#让两台电脑同步同一份记录)传进度，代码另行同步。几件事同时做，就各记一份。团队要求先审核再交接，也可以[随代码走 Git 评审](local_mcp/README.zh-CN.md#用-git-交接)。
- **把任务交给同事的助手。** 你写接口，同事做前端。想知道最后一页刚好填满时，页面上还会不会显示“下一页”？把问题和游标规则发到[共享文件夹](docs/folder.zh-CN.md#让接收方的助手读到简报)。同事打开助手，让它查一下前端代码再回复。你这边启动收件后，Relay 会把答复作为一条新任务放进收件箱。
- **请 Spark 上的 Qwen 帮忙找漏测的情况。** 在 Mac 上让 Codex 把每页条数和游标处理分开问。后来你改了第一题，[第二题的答复还在](docs/dispatch.zh-CN.md#任务拆开或改写后怎么接着做)。在同一个项目里新开会话，说声 **“继续”**，Codex 就能逐条核对代码。
- **手里有三件事，换个会话也能接着做。** 一件在等答复，一件已经验过，还有一件刚改了需求。新会话里说“继续”，助手就能挑出该做的那件。改 Python 代码时，Relay 还能[找出这次一起改过的源码和测试](docs/dispatch.zh-CN.md#下次接手时relay-怎么知道该查哪些文件)。其中一个文件后来变了，助手就知道要再查一遍。
- **明天换笔记本接着做。** 给[这份进度记录设好同步](local_mcp/README.zh-CN.md#配对一次登录后自动同步)，再单独允许助手自动更新它。代码用 Git 切到同一版。哪怕今天只排查了问题，一行代码也没改，明天的助手也能知道哪些情况已经查过了。

[只说“继续”，Qwen4 能接对 Codex 做了一半的工作吗？看三项实际改动和新会话的验收结果 →](docs/dispatch.zh-CN.md#换台机器只说继续)

Relay 不翻聊天记录。自动交接靠助手照着项目说明做，中途关掉窗口，这轮进度可能还没写下来。装了项目技能，也可以说 **“先记到这儿”** 或 **“接着上次做”**。

如果你在开发助手应用，手里已经有一条给用户看的结论，征得同意后就能[直接交给 Relay 保存](local_mcp/README.zh-CN.md#复用一条现成的结论)，不用再请模型总结一遍。

## 快速开始

准备一台装有 Python 3.11 或更高版本的 Mac 或 Linux 电脑，确认你能访问 [ChaoTalks/Relay](https://github.com/ChaoTalks/Relay)。

**直接让助手安装。** 在你要用 Relay 的项目里打开 Codex，发这句话就行。

> 请把 https://github.com/ChaoTalks/Relay.git 克隆到临时目录，给当前项目安装 Relay 和 Codex 技能，自检通过后用 Relay 的 `auto on` 开启本机自动交接，允许更新 `AGENTS.md`，先别开同步。

用 Claude Code 的话，把上面的 Codex、`auto on` 和 `AGENTS.md` 分别换成 Claude Code、`auto on --client claude` 和 `CLAUDE.md`。装好后新开一个会话，像平常一样提需求。提交前看一眼项目说明的改动。[查看设置或关闭自动交接](INSTALL.zh-CN.md#自动交接)

**想把 Mac 和 Spark 一起配好？** 如果 [SSH 和 Qwen4 都准备好了](INSTALL.zh-CN.md#在-mac-上为-spark-配好-qwen4)，把下面两条路径换成 Spark 上的实际路径，改发这一句。

> 请把 `git@github.com:ChaoTalks/Relay.git` 克隆到临时目录，在当前项目给 Codex 装好 Relay，更新 `AGENTS.md` 开启本机自动交接，再用已核验的 SSH 主机 `spark` 上的 `/srv/Qwen4-35B-A3B-FP8` 和 `/srv/q4env/bin/python` 安装并配对 Qwen4 接收端，只试发内置测试题，别开同步。

想顺便试一次代码复核？选一个可以分享的小例子，照着[这句话](INSTALL.zh-CN.md#第一次请另一台机器复核代码)提需求。Spark 只复核一次，改代码和跑测试都留在 Mac 上。

**先在临时项目里试试。** 在终端运行 `git clone https://github.com/ChaoTalks/Relay.git && cd Relay`。已有源码就直接进入放着 `install.py` 的目录。接下来的自检可以离线运行，只用 Python 标准库，不需要 GPU 或模型账号。

```sh
P=$(mktemp -d)
python3 -IB install.py install --project "$P" --client generic
```

如果 `ok`、`checks.mcp_read` 和 `checks.local_reply` 都是 `true`，说明命令行能启动，MCP 能读到指定任务，本机也能收到回复。这次只装在临时目录里。接下来可以[装到自己的项目里](INSTALL.zh-CN.md#安装到当前项目)，或给已配对的接收端[试发一道算术题](INSTALL.zh-CN.md#试发一道算术题)。

想先看看桌面界面，可运行 `python3 -IB local_mcp/pair.py desk --demo --open`。演示使用独立工作区，请勿分享页面地址。按 Ctrl+C 停止服务。

## 先在本机跑通收发

在 Relay 目录里打开一个终端，按顺序跑完下面三步。示例另建一个临时项目，回复内容也提前写好了，方便你看清一条建议怎么回到收件箱里。

### 1. 创建并检查简报

```sh
P=$(mktemp -d)
python3 -IB local_mcp/pair.py --project "$P" create <<'JSON'
{
  "task": "sample-review",
  "goal": "检查分页导出是否会漏行或重复写入。",
  "context": "每页最多 50 条，响应里没有下一页游标时结束。",
  "evidence": "49 条和 51 条记录的用例都返回了预期的编号。",
  "constraints": "只用虚构的编号，不改接口。",
  "next_step": "找一个漏测的边界，说明预期结果。"
}
JSON
python3 -IB local_mcp/pair.py --project "$P" read sample-review
```

### 2. 发出简报并模拟回复

发出简报后，另一边只要知道文件夹在哪儿、交接编号是什么，就能读简报、回建议。最后一行回到发件方收取回复。

```sh
BOX=$(mktemp -d)
ID=$(python3 -IB local_mcp/pair.py --project "$P" folder --folder "$BOX" --task sample-review |
  python3 -c 'import json,sys; print(json.load(sys.stdin)["id"])')
python3 -IB local_mcp/pair.py folder --folder "$BOX" --read "$ID"
printf '%s\n' '试试刚好两页都填满的情况。应只请求两次，导出 100 个不同的编号。' |
  python3 -IB local_mcp/pair.py folder --folder "$BOX" --reply "$ID"
python3 -IB local_mcp/pair.py --project "$P" folder --folder "$BOX" --task sample-review
```

### 3. 查看回件并复核

上一步最后一条命令应返回 `"status": "answered"`。收件箱里会出现一项新的 `relay-…` 待办，原任务 `sample-review` 仍是第 1 版。

```sh
python3 -IB local_mcp/pair.py --project "$P" inbox --agent codex
R=$(python3 -IB local_mcp/pair.py --project "$P" exchange-status sample-review |
  python3 -c 'import json,sys; print(json.load(sys.stdin).get("review") or "")')
if [ -n "$R" ]; then
  python3 -IB local_mcp/pair.py --project "$P" read "$R"
else
  python3 -IB local_mcp/pair.py --project "$P" exchange-status sample-review
fi
```

<details>
<summary>可选 · 请 Codex 独立核对回件</summary>

如果已安装并登录 Codex CLI，可以开一次临时只读会话。原任务和回复都会发给你配置的模型，可能消耗额度。确定要交给它看，再运行下面这行。

```sh
[ -n "$R" ] && python3 -IB local_mcp/pair.py --project "$P" codex --task "$R"
```

</details>

## 连接你的助手

| 你的工作环境 | 连接方式 | 接收方能拿到什么 |
| --- | --- | --- |
| 上下游服务各在一个项目里 | [单项任务 MCP](local_mcp/README.zh-CN.md#只把客户端这一项交给编程助手) | 查看指定下游任务的兼容性。你确认后，加上 `--allow-adapt --confirm DIGEST`，助手就能认领任务，验完登记结果。 |
| 同一台电脑上用多个助手 | [本机 MCP](#本机-mcp) | 默认只读指定任务 |
| 在两台电脑上轮流做同一件事 | [同步工作进度](local_mcp/README.zh-CN.md#让两台电脑同步同一份记录) | 通过共享文件夹或 SSH 接收指定记录的更新 |
| 两台电脑能同步文件 | [共享文件夹](#共享文件夹) | 一版简报，另行授权后可以回复 |
| 已经部署模型的可信主机 | [SSH 接收端](#ssh-接收端) | 预先指定的程序从标准输入读入简报 |

[手动带走一份记录](local_mcp/README.zh-CN.md#把任务进度带到另一台电脑) · [找回以前的记录](local_mcp/README.zh-CN.md#忘了记录名怎么找回进度) · [只读一段或核对文件](local_mcp/README.zh-CN.md#只读需要的那一段核对文件有没有变)

### 本机 MCP

先做第 1 步，再给支持模型上下文协议（MCP）的助手生成只读配置。下面是 Claude Code 用的 JSON 示例。要给 Codex 生成 TOML，把 `--format json` 换成 `--format codex`。

```sh
python3 -IB local_mcp/pair.py --project "$P" connect --agent claude --task sample-review --format json --smoke
```

命令会先在本机试读一次摘要。把输出的配置加到客户端，连接才算配好。如果已经做完第 3 步，想让它连回复一起看，确认 `R` 里有回件编号，再在命令末尾加上 `--task "$R"`。详见[本机工作区指南](local_mcp/README.zh-CN.md)。

### 共享文件夹

**如果刚才已经模拟过回复，请重新做第 1 步。** 每次交接只收一份回复，后来发来的不同意见没法覆盖第一份。

找一个两台电脑都能同步的专用目录，比如 iCloud 云盘里的一个私有文件夹，放在项目目录之外。在发件机上把 `BOX` 换成实际的绝对路径。第一条 Python 命令会发出简报并打印编号 `id`，下一条最多等十分钟。

```sh
BOX="/absolute/path/to/Relay-reviews"
python3 -IB local_mcp/pair.py --project "$P" folder --folder "$BOX" --task sample-review
python3 -IB local_mcp/pair.py --project "$P" folder --folder "$BOX" --task sample-review --watch 600
```

在接收机上，把这条命令配成客户端的 stdio MCP 服务。路径用接收机自己的绝对路径，`OFFER_ID` 填刚才看到的交接编号。

```sh
python3 -IB /path/to/Relay/local_mcp/pair.py peer --folder /path/to/Relay-reviews --id OFFER_ID --allow-reply
```

文件同步不会自动唤醒助手。打开接收端的助手，请它依次调用 `relay_list`、`relay_read` 和 `relay_reply`。只想让它看，就去掉 `--allow-reply`。把 `--id OFFER_ID` 换成 `--inbox` 后，它能访问**这个文件夹里现在和以后所有的交接**。

想知道这次多了哪些任务，可以加 `--changes`，再调用 `relay_changes`。想只读两版简报之间的差异，需要同时使用 `--inbox --changes`。客户端要有权读这两个编号，在同一会话里读过旧版，再调用 `relay_read_delta`，还原并校验新版文字。文件夹里仍然保留每一版的完整简报。

发件机显示 `answered` 后，按第 3 步查看回复。等到超时也没收到，先用 `exchange-status sample-review` 看看交接是不是还处于 `open` 状态。等文件同步完，再运行收件命令。[双机配置与故障排查](docs/folder.zh-CN.md)

### SSH 接收端

也可以直接调用远端的复核程序。先重新做第 1 步，核对 SSH 主机并装好程序。把 `my-spark` 换成 SSH 别名，`/opt/relay/qwen-review` 换成远端程序的绝对路径。[安装器](INSTALL.zh-CN.md#可选的-ssh-接收端)默认把它放在 `~/.relay-worker/worker`。直接调用时不核对已配对的程序指纹，需要这项检查时请走[任务队列](docs/dispatch.zh-CN.md)。[Qwen 示例代码](examples/qwen_worker.py)

```sh
python3 -IB local_mcp/pair.py --project "$P" ssh --host my-spark \
  --worker /opt/relay/qwen-review --task sample-review --timeout 350
```

收到回复后按第 3 步查看。第一次发送时加上 `--codex`，有新回复就会启动 Codex 复核。如果想让现有的助手接手，改用 `--mcp-config`。它只生成对应这一版简报的配置，助手可以先用 `relay_preview` 看内容，再用 `relay_review` 发出。两个选项不能一起用。

攒了几项任务，交给远端一定更快吗？把模型加载、推理和本机复核各要多久填给 `queue plan`，先看估算结果。每项任务都得重新加载模型的话，加上 `--load-per-job`。确定要派发时才加 `--execute`。连续复核也可以让模型多留一会儿，默认空闲 90 秒后退出。

[设备配对](docs/devices.zh-CN.md) · [连续复核](docs/ssh.zh-CN.md#连续复核时让模型保持加载) · [结构化测试用例](docs/ssh.zh-CN.md#生成数字测试用例) · [任务派发与成本报告](docs/dispatch.zh-CN.md)

## 安全与隐私

- `.agent-space/` 包含明文历史，请保存在本机私有目录。只同步专用交接文件夹。能读该目录的人能看简报，有写权限的人可以代为回复。
- 发送前逐项检查文字。客户端可能将内容交给云端模型。MCP 授权只约束这条连接，客户端已有的文件和终端权限仍然有效。
- 回件仅供核查。请勿执行其中的命令。运行 `python3 -IB local_mcp/pair.py --project "$P" revoke sample-review` 可停止接收新回件，撤销无法收回已送达的副本。
- 桌面页面和 [HTTP 调试服务](docs/connector.zh-CN.md)都只应在本机访问。权限怎么收回、发现安全问题怎么报告，请看[安全说明](SECURITY.zh-CN.md)。

## 参与贡献

欢迎报问题、补测试，或者帮忙把文档写得更好懂。复现问题时请用虚构数据。[贡献指南](CONTRIBUTING.zh-CN.md)里有测试和打包命令，最近改了什么可以看[更新记录](CHANGELOG.zh-CN.md)。

## 许可证

[MIT](LICENSE) © Relay contributors.
