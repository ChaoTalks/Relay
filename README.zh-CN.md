<p align="center"><img src="assets/relay.svg" width="60" height="60" alt=""></p>

<h1 align="center">Relay · Agent Council</h1>

<p align="center"><strong>让你的 Agent 和同事的 Agent 跨服务实时协作。</strong></p>
<p align="center">
  <a href="README.md">English</a> · <strong>简体中文</strong> · <a href="PRODUCT.zh-CN.md">产品介绍</a> · <a href="#快速开始">快速开始</a> · <a href="INSTALL.zh-CN.md">安装指南</a> · <a href="#安全与隐私">安全与隐私</a>
</p>

你管结账，同事管开票。上游改了折扣规则，你的 Agent 在查两件同款商品分两行列出会不会改变总价。同事的 Agent 也在看这笔订单，算顾客只退一件时该退多少钱。

**Relay 把两边的建议、理由和待确认的验收用例放到一起。** 用哪条规则，两个服务分别能改什么，由你们决定。

**[沿用公司的 GitHub 组织和团队权限](INSTALL.zh-CN.md#github-team)，无需额外部署 Relay 服务器。** 团队共用一个私有的上下文仓库。每位工程师在自己的项目里指定同一个 HTTPS 地址，选好要共享的任务。各服务的代码权限照旧。

[![Mac 上的 Codex 和 Spark 上的 Qwen4 并行评审折扣规则。完整回放，共 75 秒。](https://github.com/ChaoTalks/Relay/blob/main/assets/council/demo-zh-CN.gif?raw=true)](https://github.com/ChaoTalks/Relay/blob/main/assets/council/demo-zh-CN.gif)

<p align="center">
  <a href="https://github.com/ChaoTalks/Relay/blob/main/assets/council/demo-zh-CN.gif"><strong>75 秒完整回放</strong></a> · <a href="https://github.com/ChaoTalks/Relay/raw/refs/heads/main/assets/council/relay-zh-CN.mp4">下载带配乐的 MP4</a> · <a href="https://github.com/ChaoTalks/Relay/blob/main/assets/council/relay-zh-CN.srt">中文字幕</a> · <a href="https://github.com/ChaoTalks/Relay/blob/main/assets/council/demo-en.gif">English video</a>
</p>

## 8 个单测都过了，怎么还差 1 美分？

演示里，我们用两个示例仓库模拟两位工程师的分工。Mac 上的 Codex 看结账，DGX Spark 上的 Qwen4 看开票。两个服务各跑了 4 个单测，全过。联测一对账，金额却对不上。

| 服务 | 两件商品，每件 1.05 美元，打九折 | 优惠 | 实付 |
| --- | --- | ---: | ---: |
| 结账 | 整单算一次 | 21 美分 | 1.89 美元 |
| 开票 | 逐行取整，每行优惠 11 美分 | 22 美分 | 1.88 美元 |

两个 Agent 都建议按整单取整。把理由放在一起看，才发现还有个问题没解决。**两件一样的商品共优惠 21 美分，只退一件时，哪件按 11 美分算，哪件按 10 美分算？**

演示停在人工确认这一步。6 条候选用例还没跑，两个服务都没改。视频根据两次实际运行重绘，后半段还展示了新会话如何找到回件、核实金额。[看看两边怎么判断，哪条理由算错了 →](PRODUCT.zh-CN.md#同一笔订单怎么差了-1-美分)

## 两个团队怎么用 Agent Council

1. **找出受影响的服务。** [登记接口约定](local_mcp/README.zh-CN.md#跨机协作)，给每个下游[开启监听](local_mcp/README.zh-CN.md#接口一变怎么让两台机器上的助手各自开工)，定期检查已验证的更新。这次字段类型没变，上游在声明里更新了业务规则版本，Relay 因而提醒两边重新核对。
2. **让两边同时审。** 每位工程师在自己的项目里选好 Agent，划定可改范围。用 `team decide` [查看两边的建议](local_mcp/README.zh-CN.md#两个服务只问一次)，一起核对边界用例。哪怕意见一致，也要等人确认后才动手。
3. **把两个分支放在一起验。** 确认后，各自跑本地测试和共享用例，通过后分别交付评审分支。配好[集成监听](local_mcp/README.zh-CN.md#分支到齐后一起验收)，分支到齐就能在隔离环境里联测。最终由团队审查、合并。

**三位工程师，各管一个仓库。** 订单团队想把付款时限从 30 分钟缩短到 15 分钟，接口字段没变。支付服务的 Agent 发现，银行可能到第 20 分钟才确认扣款成功。通知服务的 Agent 查到，催付短信也定在那时发送。两个下游都跟踪[同一版订单规则](INSTALL.zh-CN.md#github-team)。动代码之前，三个人先把这个问题说清楚。订单已过期，钱却扣了，该给顾客发什么消息？

[和同事一起评审一次变更](PRODUCT.zh-CN.md#和同事一起评审一次变更) · [连接你的助手](#连接你的助手) · [在本机试一次交接](#先在本机跑通收发)

## 使用场景

| 遇到的问题 | 团队怎么处理 |
| --- | --- |
| 同一台电脑上，几个会话一起做一个项目 | [选一个会话汇总各方结论和下一步计划](docs/coordination.zh-CN.md)。遇到分歧先让双方协商，谈不拢或需要授权时再问你。 |
| 接口看起来没变，联测只报了一条断言失败 | [每次只换一边的分支](local_mcp/README.zh-CN.md#两个服务分属不同仓库)，和另一边的旧版搭配跑，查清是哪次改动引起的。[看跨仓库实测](docs/dispatch.zh-CN.md#一条断言两个仓库)。 |
| 各自升级都没问题，两个新版一起跑却失败 | 可以交给人检查，也可以[让一边提方案，另一边复核](local_mcp/README.zh-CN.md#只有两个新版一起用才出错)。对方否决就停，双方同意也要等人确认。[看一次被否决的修复](docs/dispatch.zh-CN.md#一方提议另一方复核)。 |
| 想让同事的 Agent 帮忙核对 | 通过[共享文件夹](docs/folder.zh-CN.md#让接收方的助手读到简报)或 [SSH](#ssh-接收端) 发送选定的任务简报。回件和当时的任务版本关联，需求改了也能追溯。 |
| 临时换人或换会话 | [开启自动交接](INSTALL.zh-CN.md#自动交接)，把结论和依据留在项目里。[看三件事交错进行时，新会话怎么接手](docs/dispatch.zh-CN.md#换台机器只说继续)。 |
| 自己做项目，常在两台电脑间切换 | [笔记本上查到一半，换工作站继续](PRODUCT.zh-CN.md#一个人做项目换台电脑接着干)。新会话能看到哪些测试已经跑过，还差哪一项。 |

<details>
<summary>更多实测和交接方式</summary>

- [一处变更，两个助手同时接手](docs/dispatch.zh-CN.md#一处改动两个助手同时接手) · [两边测试都通过，连起来却失败](docs/dispatch.zh-CN.md#两边都通过合起来却失败了) · [自动重试后仍要人工介入的例子](docs/dispatch.zh-CN.md#两个助手漏掉了什么)
- [登录后自动同步进度](local_mcp/README.zh-CN.md#配对一次登录后自动同步)，也可以[只在 Git 里评审一份快照](local_mcp/README.zh-CN.md#用-git-交接)。
- [任务拆分或改写后继续处理](docs/dispatch.zh-CN.md#任务拆开或改写后怎么接着做) · [重新核对有变动的源码和测试](docs/dispatch.zh-CN.md#下次接手时relay-怎么知道该查哪些文件) · [复用助手已有的工作结论](local_mcp/README.zh-CN.md#复用一条现成的结论)

</details>

进度默认留在本机的项目里。Relay 不翻聊天记录。自动交接靠助手执行项目说明，提前关掉会话可能漏记最后一步。使用云端模型时，请先确认哪些内容可以发给模型服务商。

## 快速开始

**和同事一起试？** 先[用 GitHub 连接各自的项目](INSTALL.zh-CN.md#github-team)，再[配置服务依赖](local_mcp/README.zh-CN.md#跨机协作)，按[共同评审指南](PRODUCT.zh-CN.md#和同事一起评审一次变更)查看两边的只读建议。下方的单机自检不会启动其他 Agent。

准备一台装有 Python 3.11 或更高版本的 Mac 或 Linux 电脑，确认你能访问 [ChaoTalks/Relay](https://github.com/ChaoTalks/Relay)。

**直接让助手安装。** 在你要用 Relay 的项目里打开 Codex，发这句话就行。

> 请把 https://github.com/ChaoTalks/Relay.git 克隆到临时目录，给当前项目安装 Relay 和 Codex 技能，自检通过后用 Relay 的 `auto on` 开启本机自动交接，允许更新 `AGENTS.md`，先别开同步。

用 Claude Code 的话，把上面的 Codex、`auto on` 和 `AGENTS.md` 分别换成 Claude Code、`auto on --client claude` 和 `CLAUDE.md`。装好后新开一个会话，像平常一样提需求。提交前看一眼项目说明的改动。[查看设置或关闭自动交接](INSTALL.zh-CN.md#自动交接)

**一个人换台电脑接着做？** 能用 [SSH 直连](local_mcp/README.zh-CN.md#配对一次登录后自动同步)，就沿用它。不能直连，可以新建一个[空的私有 Git 仓库](local_mcp/README.zh-CN.md#git-context-sync)，让两台机器都能读写。走 [HTTPS](INSTALL.zh-CN.md#pair-over-https)，每台机器一条命令就能装好并配对。平时用 SSH 访问 GitHub 的话，沿用现有密钥就行。新项目可以在安装时一并授权共享后续进度。已有项目先配对，看过原来的记录再决定。两边离线时都改过进度，重连后可以[只看有分歧的地方](local_mcp/README.zh-CN.md#review-offline-edits)，在一台电脑上做一次决定。第三种选择是[共享文件夹](local_mcp/README.zh-CN.md#让两台电脑同步同一份记录)。项目代码仍放在原来的仓库里。

**想从 Mac 调用 Spark 上的 Qwen4？** 如果 [SSH 和 Qwen4 都准备好了](INSTALL.zh-CN.md#在-mac-上为-spark-配好-qwen4)，把下面两条路径换成 Spark 上的实际路径，改发这一句。

> 请把 `git@github.com:ChaoTalks/Relay.git` 克隆到临时目录，在当前项目给 Codex 装好 Relay，更新 `AGENTS.md` 开启本机自动交接，再用已核验的 SSH 主机 `spark` 上的 `/srv/Qwen4-35B-A3B-FP8` 和 `/srv/q4env/bin/python` 安装并配对 Qwen4 接收端，只试发内置测试题，别开同步。

想顺便试一次代码复核？选一个可以分享的小例子，照着[这句话](INSTALL.zh-CN.md#第一次请另一台机器复核代码)提需求。Spark 只复核一次，改代码和跑测试都留在 Mac 上。

**先在临时项目里试试。** 在终端运行 `git clone https://github.com/ChaoTalks/Relay.git && cd Relay`。已有源码就直接进入放着 `install.py` 的目录。接下来的自检可以离线运行，只用 Python 标准库，不需要 GPU 或模型账号。

```sh
P=$(mktemp -d)
python3 -IB install.py install --project "$P" --client generic
```

如果 `ok`、`checks.mcp_read` 和 `checks.local_reply` 都是 `true`，说明命令行能启动，MCP 能读到指定任务，本机也能收到回复。这次只装在临时目录里。接下来可以[装到自己的项目里](INSTALL.zh-CN.md#安装到当前项目)，或给已配对的接收端[试发一道算术题](INSTALL.zh-CN.md#试发一道算术题)。

**多个会话一起做一个项目？** 运行 `python3 -IB local_mcp/pair.py coord demo --lang zh --output demo.html`，打开生成的离线看板。按[会话协作指南](docs/coordination.zh-CN.md)指定一个会话汇总结果，其他会话先协商，遇到分歧或需要授权再问你。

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
| 在两台电脑上轮流做同一件事 | [SSH 直连](local_mcp/README.zh-CN.md#配对一次登录后自动同步)、[Git](local_mcp/README.zh-CN.md#git-context-sync) 或[共享文件夹](local_mcp/README.zh-CN.md#让两台电脑同步同一份记录) | 同步指定的一份进度记录 |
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

通过队列派发的任务，可以[一起查看本地模型和 Codex 的用量](docs/dispatch.zh-CN.md#一起看本地模型和-codex-的用量)。报表会分开列出命中缓存的输入和实际新增的用量。同一份回件导出多次，合并时默认只算一次。

[设备配对](docs/devices.zh-CN.md) · [连续复核](docs/ssh.zh-CN.md#连续复核时让模型保持加载) · [结构化测试用例](docs/ssh.zh-CN.md#生成数字测试用例) · [任务派发与成本报告](docs/dispatch.zh-CN.md)

## 安全与隐私

- `.agent-space/` 包含明文历史，请保存在本机私有目录。共享时单独建仓库或文件夹。即使删除本机记录，Git 历史里仍有明文。用共享文件夹时，能读目录的人能看简报，有写权限的人可以代为回复。
- 发送前逐项检查文字。客户端可能将内容交给云端模型。MCP 授权只约束这条连接，客户端已有的文件和终端权限仍然有效。
- 回件仅供核查。请勿执行其中的命令。运行 `python3 -IB local_mcp/pair.py --project "$P" revoke sample-review` 可停止接收新回件，撤销无法收回已送达的副本。
- 桌面页面和 [HTTP 调试服务](docs/connector.zh-CN.md)都只应在本机访问。权限怎么收回、发现安全问题怎么报告，请看[安全说明](SECURITY.zh-CN.md)。

## 参与贡献

欢迎报问题、补测试，或者帮忙把文档写得更好懂。复现问题时请用虚构数据。[贡献指南](CONTRIBUTING.zh-CN.md)里有测试和打包命令，最近改了什么可以看[更新记录](CHANGELOG.zh-CN.md)。

## 许可证

[MIT](LICENSE) © Relay contributors.
