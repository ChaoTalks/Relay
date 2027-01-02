# 安装 Relay

[English](INSTALL.md) · **简体中文** · [产品介绍](PRODUCT.zh-CN.md) · [项目首页](README.zh-CN.md)

Relay 支持 macOS 和 Linux，需要 Python 3.11 或更高版本。拿到源码后，安装和自检都能离线完成。你只需要项目目录的写入权限，无需管理员权限或模型账号。安装器不会修改全局配置。

克隆前，先确认你的 GitHub 账号有权访问 [ChaoTalks/Relay](https://github.com/ChaoTalks/Relay)。如果平时用 SSH，把下文的 HTTPS 地址换成 `git@github.com:ChaoTalks/Relay.git` 即可。不要把访问令牌发给助手。

## 用单文件安装包试用会话协作

从 [GitHub 发行页](https://github.com/ChaoTalks/Relay/releases/latest) 下载 `Relay.pyz` 和 `SHA256SUMS`，核对安装包的 SHA-256。在要使用 Relay 的项目里执行下面两条命令，替换安装包的路径。已装过旧版的项目请先看[升级步骤](#更换客户端或卸载)。

```sh
python3 -IB /path/to/Relay.pyz install --project . --client codex
.agent-space/relay/relay coord demo --lang zh --output demo.html
```

打开 `demo.html` 预览模拟结果。按[会话协作指南](docs/coordination.zh-CN.md)连接真实会话。主动投递还需要宿主提供定时检查和消息功能。

## 让编程助手安装

在你要用 Relay 的项目里打开能运行本机命令的助手，发这句话。

> 请把 https://github.com/ChaoTalks/Relay.git 克隆到临时目录，给当前项目安装 Relay 和 Codex 技能，自检通过后用 Relay 的 `auto on` 开启本机自动交接，允许更新 `AGENTS.md`，先别开同步。

用 Claude Code 的话，把上面的 Codex、`auto on` 和 `AGENTS.md` 分别换成 Claude Code、`auto on --client claude` 和 `CLAUDE.md`。如果已下载源码，直接告诉助手 `install.py` 的位置，跳过克隆。[自动交接](#自动交接)由你选择，只装技能不会开启它。

多人协作，先[把各自的项目接进同一个频道](#github-team)。只想同步个人进度，可以直接[用 HTTPS 配对](#pair-over-https)。想从 Mac 通过 SSH 安装远端工作程序，先看看 [Spark 上要准备什么](#在-mac-上为-spark-配好-qwen4)，然后把[首页里给 Mac 和 Spark 配对的那句话](README.zh-CN.md#快速开始)发给 Codex。

<a id="github-team"></a>
## 用现有 GitHub 组织跨仓库协作

三位工程师分别维护订单、支付和通知服务，想一起评估把付款时限缩短到 15 分钟的影响。**公司已经用 GitHub 管理团队和仓库权限，就能沿用这套设置。** 在组织里建一个私有上下文仓库，每个人都明确指定它的地址。无需额外部署 Relay 服务器，电脑之间也不用 SSH 互连。

**管理员只需准备一次**

1. 新建一个空的私有仓库，比如 `ORG/orders-context`。别勾选 README、许可证和忽略文件。这个仓库只留给 Relay 的 `relay-memory` 分支。三个服务的代码仍在原仓库，权限各自管理。
2. 给协作团队授予[写入权限（Write）](https://docs.github.com/zh/organizations/managing-user-access-to-your-organizations-repositories/managing-repository-roles/repository-roles-for-an-organization)。核对[组织的基础权限](https://docs.github.com/zh/organizations/managing-user-access-to-your-organizations-repositories/managing-repository-roles/setting-base-permissions-for-an-organization)和实际可读名单。如果基础权限是 `Read`，即使只有一个团队能推送，**组织里的所有成员也都能读到明文历史**。在同一组织里另建私有仓库也会继承这项权限。可读范围太大时，先请管理员提供符合要求的仓库，再共享。
3. 同属一个组织，未必都能推送。确认仓库规则允许首次创建 `relay-memory` 分支，后续每个发布任务的人都能直接推送。每台电脑上的 Git 都要能通过 HTTPS 访问仓库，后台同步时不能等人登录。公司启用了单点登录的话，先完成相应授权。别把令牌写进网址或发给助手。

**只有一个账号，想先试一下？** 在两台电脑上分别登录 GitHub，确认 Git 能通过 HTTPS 读写仓库。消息能来能回，说明两台机器都能同步。要验证团队权限，还需要让有写权限的同事试一次，再确认授权范围外的账号读不到。

**每个人在自己的项目里配对**

用同一版本的 Relay，在各自服务的根目录运行下面的命令。把路径换成可信的 Relay 源码目录，把 `ORG` 换成组织名。装过就跳过安装。安装器的 `--git-context` 留给[个人进度](#pair-over-https)用。

```sh
python3 -IB /path/to/Relay/install.py install --project . --client codex
```

订单服务 `orders-api` 负责初始化频道，只运行一次。

```sh
.agent-space/relay/relay memory pair orders --git https://github.com/ORG/orders-context.git --init
```

支付服务 `payments` 和通知服务 `notifications` 各自加入，去掉 `--init`。

```sh
.agent-space/relay/relay memory pair orders --git https://github.com/ORG/orders-context.git
```

先核对三边返回的 `channel` 是否相同。配对本身不会发出笔记。每个项目另开一个终端，运行下面这条命令，保持轮询同步。

```sh
.agent-space/relay/relay team sync orders --watch
```

**确认消息能来能回**

假设三个项目已经各建了一项[本机任务](local_mcp/README.zh-CN.md#两个助手同时工作时)，每个任务编号只由一方发布。开启共享前先核对内容，之后更新的任务描述、通过校验的回件和检查摘要也会同步。下表里的命令都要加上 `.agent-space/relay/relay` 前缀。

| 项目 | 操作 |
| --- | --- |
| 订单 `orders-api` | 用 `team track orders api` 共享现行的 30 分钟付款规则。 |
| 两个下游 | 运行 `team list orders`，把下文的 `API_REV` 换成任务 `api` 的完整 `revision`。运行 `team read orders api --expect API_REV`，对照实际接口约定核实。状态为 `ready` 或 `reported_done` 时再继续。 |
| 支付 `payments` | 运行 `team track orders payment --needs api=API_REV`。 |
| 通知 `notifications` | 运行 `team track orders reminder --needs api=API_REV`。 |

成功加入只能证明读得到。回到订单项目，运行 `team list orders`，确认两个下游的任务版本都传了回来。接着，订单 Agent 把缩短到 15 分钟的提议写进原任务。同步后，两个下游各自运行 `team plan orders`。支付端的 `payment` 和通知端的 `reminder` 应该都显示 `adapt`，`inputs` 里的 `api` 版本号也应该相同。这样，两边核查第 20 分钟的扣款和催付短信时，依据的就是同一版提议。

同步不会启动模型、推送服务代码或批准改动。先[一起核对规则](PRODUCT.zh-CN.md#和同事一起评审一次变更)，即使两边 Agent 意见一致，跨服务修改也要等人确认。

<a id="pair-over-https"></a>
## 用 HTTPS 配对

每台电脑各跑一条命令，就能完成安装、自检和个人进度配对。Git 负责传进度。如果 Mac 上的助手没有在 Spark 上执行命令的入口，就把对应的那一句交给 Spark 上的本地助手。Qwen4 需要能调用命令行的宿主程序。多人协作请用[团队频道](#github-team)。

先给这份进度单独建个**空的私有仓库**，不要勾选 README、许可证和忽略文件。核对一下成员名单，能读仓库的人也能看到明文历史。两边都要能通过 HTTPS 读写仓库，后台运行时不能弹窗等人登录。只在浏览器里登录 GitHub 可能还不够。别把令牌写进网址或发给助手。

**交给助手来装**，先换好仓库地址。新项目想直接授权共享，用 A。已有项目用 B，哪怕刚换了一台新电脑。拿不准也用 B。

**A · 新项目**

> 这是没有旧进度的新项目，请用可信的 Relay 源码给 Codex 安装并自检，作为第一台设备通过 HTTPS 把 `relay-current` 配到我已核对过的空私有仓库 `https://github.com/ORG/personal-context.git`，核对目的地后允许更新 `AGENTS.md` 并开启后续进度的自动共享，告诉我频道标识，先别启动同步。

**B · 已有项目**

> 保留项目里的已有进度，没装过 Relay 就用可信的源码给 Codex 安装，自检后作为第一台设备通过 HTTPS 把 `relay-current` 配到我的空私有仓库 `https://github.com/ORG/personal-context.git`，告诉我频道标识，先别改共享和同步设置。

**第二台电脑**即使刚克隆项目，也用下面这句话。

> 如果还没装 Relay，请用可信源码安装并自检，通过 HTTPS 把 `relay-current` 加入我的私有仓库 `https://github.com/ORG/personal-context.git` 已有的频道，不要再初始化，先告诉我频道标识，别改共享设置。

遇到版本差异，先别为了重试配对而卸载旧版。

手动安装时，在可信的 Relay 源码目录里执行。换成自己的项目路径和仓库地址，每台机器只跑对应的那条。

```sh
# 第一台，只初始化一次
python3 -IB install.py install --project /path/to/project --git-context https://github.com/ORG/personal-context.git --init-context

# 第二台，加入已有频道
python3 -IB install.py install --project /path/to/project --git-context https://github.com/ORG/personal-context.git
```

两边都要看到 `ok` 为真，`pairing.channel` 一致。第二台能加入，只能说明能读。再从第二台回传一次进度，才能确认它也能写。遇到 `git_https_auth_required`，在报错的机器上给 Git 配好 HTTPS 登录，重跑原命令就行，已安装的文件可以保留。第二台报 `git_sync_not_initialized` 时，先核对网址，等第一台初始化完。如果已有配对指向其他仓库，先别动它。

**配好以后，助手还会做什么？**

- 选 A 并明确授权后，助手执行 `.agent-space/relay/relay auto on --shared --if-empty`。Relay 会在开启共享前检查本机的交接记录。发现旧进度、遗忘标记或未解决的冲突，就停下来，改走 B。这一步只查本机的进度，不会判断项目新旧，也不检查远端有没有旧记录。
- 选 B，配对会保留旧进度。如果之前开了本机自动交接，第一次配对后它会暂停，`auto status` 会显示 `channel_changed`。用 `continue` 在本机查看旧进度。核对频道，确认这份记录和后续更新都可以共享，再执行 `.agent-space/relay/relay auto on --shared`。
- [启动同步监听](local_mcp/README.zh-CN.md#git-context-sync)要另外授权。如果监听已经在运行，开启共享后就可能马上发出进度。两边离线时都改了记录，可以[在一台电脑上核对后做一次决定](local_mcp/README.zh-CN.md#review-offline-edits)。

## 安装到当前项目

1. 在存放源码的目录运行 `git clone https://github.com/ChaoTalks/Relay.git`。已有可信的源码或自己打包的 `Relay.pyz` 就跳过这一步。
2. 进入**要用 Relay 的项目根目录**。下面的 `--project .` 指这个项目。把示例路径换成安装文件的实际路径，选一个会长期保留的 Python 环境，项目里的启动命令会记住解释器路径。
3. 按下表选好 `--client`，再运行对应的安装命令。

| `--client` | 安装内容 |
| --- | --- |
| `codex` | 命令行工具和 [Codex 技能](https://developers.openai.com/codex/skills/)，技能位于 `.agents/skills/relay/` |
| `claude` | 命令行工具和 [Claude Code 技能](https://code.claude.com/docs/en/skills)，技能位于 `.claude/skills/relay/` |
| `both` | 命令行工具和以上两种项目技能 |
| `generic` | 只安装命令行工具，适合其他能运行本机命令的助手 |

**从源码安装**

```sh
python3 -IB "/path/to/Relay/install.py" install --project . --client codex
```

**已有可信的单文件安装包时，也可以用它安装**

```sh
python3 -IB "/path/to/Relay.pyz" install --project . --client codex
```

安装后，程序放在 `.agent-space/relay/`。项目技能文件可能会出现在 `git status` 里，里面没有你的设备信息。安装器会保留已有配置和其他技能。

## 确认安装结果

即使命令正常退出，也要看一眼返回的 JSON。`ok`、`checks.mcp_read` 和 `checks.local_reply` 都是 `true`，说明安装器能启动命令行工具，也能在临时工作区通过 MCP 读任务、收回复。本机自检不会改动你的项目任务。以后想再查一次，在项目根目录运行下面两条命令。

```sh
python3 -IB .agent-space/relay/install.py doctor --project .
.agent-space/relay/relay --help
```

命令行可以马上用。`skills` 列出了这次装好的技能，有些客户端要新开一次会话才能发现它们。

**命令能用，技能没装上。** 如果返回 `skill_permission_required: true`，说明助手还不能往项目的技能目录写文件。通过客户端正常的授权流程允许写入，再跑一次原来的安装命令就能补上。不要手动覆盖同名文件。

**原来能用，现在打不开了。** 如果最近移动或删除过虚拟环境，先试试第二条命令。早期版本的 `doctor` 可能查不出这类问题。可以恢复原来的 Python 环境，或者用可用的 Python [卸载旧版](#更换客户端或卸载)，再重新安装。

默认只在本机安装，不连接其他设备，也不发任务。想同步进度，可以通过 HTTPS 配对[专用的私有 Git 仓库](local_mcp/README.zh-CN.md#git-context-sync)，也可以用现有的 GitHub SSH 密钥。要请另一台电脑上的模型复核，可以用[共享文件夹](docs/folder.zh-CN.md)或按下文配置 SSH 接收端。无论选哪种方式，`.agent-space/` 都要留在本机。发送前先检查简报，收到回复后自己核对。详见[安全说明](SECURITY.zh-CN.md)。

## 自动交接

每台电脑上，给你常用的助手各开一次就行。比如用 Codex，在项目根目录运行下面两行，先开启，再看看设置。

```sh
.agent-space/relay/relay auto on
.agent-space/relay/relay auto status
```

用 Claude Code 就运行 `.agent-space/relay/relay auto on --client claude`。查看和关闭时，也要在 `auto status` 和 `auto off` 后面加上 `--client claude`。省略这个参数，操作的都是 Codex。

Relay 会在 `AGENTS.md`（Codex）或 `CLAUDE.md`（Claude Code）末尾加一小段说明，保留原来的内容。**提交代码前，记得看一眼 Git 里的改动。** 这段说明可能会跟着仓库走，开关只在本机的这个项目里生效。

新开一个会话，像往常一样提需求就行。新版项目说明让助手做两件事。

1. 用 `auto read --facts --compact` 看进度。普通记录只看上次的发现和依据，再对照代码核实。有本机关联的复核任务时，先看每一项到了哪一步。接下来做什么、怎么回答，都看你这次的要求。
2. 有了明确结论或决定，就在回复前用 `auto save` 记一次，核对返回的版本号。只看了代码、没改文件也算。私密工作、无关问题或你说过不要记的内容都跳过。仅限本轮的要求、凭据和聊天原文也不写进记录。

如果读完以后又有人改过、两边的版本有冲突、检查发现依据过期，或你已让 Relay 忘掉这份记录，Relay 都会拦下这次保存。`--facts` 只影响这次读取。本机仍保留完整记录，获准同步时也会传送全部字段。

自动交接靠助手照着项目说明做。Relay 不翻聊天历史，也不监听退出，所以不能保证每轮都存下来，尤其是中途关掉窗口时。用云端助手，模型服务商也可能收到简报。想自己决定什么时候交接，装好项目技能后，直接说“先记到这儿”或“接着上次做”也行。

**想把 Relay 接进自己的应用？** 如果应用已经拿到了展示给用户的结论，征得明确同意后，可以[直接保存这条结论](local_mcp/README.zh-CN.md#复用一条现成的结论)。只加项目说明无法自动取得这段文字。普通对话和已有 Relay 任务照原来的方式交接。

**想换电脑？** 给 `relay-current` 选一种同步方式。可以用[私有 Git 仓库](local_mcp/README.zh-CN.md#git-context-sync)、[SSH 直连](local_mcp/README.zh-CN.md#配对一次登录后自动同步) 或[共享文件夹](local_mcp/README.zh-CN.md#让两台电脑同步同一份记录)。项目代码另外带过去。如果这份记录已有同步通道，确认当前简报和今后的更新都可以发给对方，再运行 `.agent-space/relay/relay auto on --shared`。用 Claude Code 的话，末尾加上 `--client claude`。这一步只允许助手自动更新共享记录，不会启动同步。要是后台已经在同步，新版本可能马上就会发出去。

只配对不会发出本机自动保存的进度。看到 `memory_automatic_local_only` 时，先检查内容。需要共享时，先配对，再按上面的步骤授权。

不用了，运行下面这行就能关闭 Codex 的自动交接。保存的进度还在，跨机同步要另外关。

```sh
.agent-space/relay/relay auto off
```

## 在 Mac 上为 Spark 配好 Qwen4

在 **Mac 上**跑一次安装命令就行。两台机器的 `python3` 都要是 3.11 或更高版本。先[核对 SSH 主机密钥，确认不用手动输密码就能登录](docs/devices.zh-CN.md#回到-mac确认连接并配对)。如果平常用 `USER@HOST` 登录，没有设 `spark` 这个别名，在命令末尾加上 `--host USER@HOST`。`spark` 仍然是项目里给这台设备起的名字。

Spark 上要有 Qwen4 FP8 权重，权重目录里要有 `config.json` 和 `tokenizer-compat/`，还要有可信的 Python 3.11+ 环境，里面装好了兼容的 vLLM。Relay 不会下载模型或依赖。下方的安装脚本在 Mac 上，`--model` 和 `--python` 两个参数都填 **Spark 上的绝对路径**。

在 Mac 的项目根目录运行下面这条命令。它会加载模型，试发一道 9 加 8。只想装好并配对，先不跑推理，就去掉 `--test-handoff`。

```sh
python3 -IB /path/to/Relay/install.py install --project . --client codex \
  --pair spark --setup-qwen4 --model /srv/Qwen4-35B-A3B-FP8 \
  --python /srv/q4env/bin/python --test-handoff
```

`--setup-qwen4` 只通过 SSH 发送安装器、两个接收脚本和安装参数。新程序装在 Spark 的 `~/.relay-worker-qwen4/`，和默认接收端分开。已有的安装内容如果不一致，Relay 会停下来，不会覆盖。它也不会改 SSH 配置、开启进度同步或发送项目内容。接收端默认空闲 90 秒后退出，安装时可用 `--idle-seconds` 改成 1 到 600 秒。

用这条命令新装的 Qwen4 接收端会把 vLLM 提供的缓存命中数带回 Mac。前缀缓存本身仍默认关闭。如果在 Spark 上单独运行 `worker` 安装接收端，先升级发件端，再加 `--cache-usage`。[查看两端的用量](docs/dispatch.zh-CN.md#一起看本地模型和-codex-的用量)。

看到 `pairing.verified: true` 就配对好了。试发过题目的话，再[检查回件](#试发一道算术题)。如果允许 Codex 更新 `AGENTS.md`，可以用 `.agent-space/relay/relay auto on` 开启[本机自动交接](#自动交接)，再用 `.agent-space/relay/relay auto status` 查看设置。新开一个会话就能用。[发真实任务](docs/dispatch.zh-CN.md)需要另外授权。

更想自己在 Spark 上装？给下面的 `worker` 命令加上 `--qwen4`。回到 Mac [指定接收程序配对](docs/devices.zh-CN.md#项目里的名字可以和-ssh-别名不同)时，填 `~/.relay-worker-qwen4/worker` 的完整路径，记得把 `~` 换成 Spark 上该用户的主目录。

## 第一次请另一台机器复核代码

找一个带分页循环的示例项目，把什么时候该停止翻页写进项目说明。先确认能从 GitHub 拉取源码，再按[上面的说明](#在-mac-上为-spark-配好-qwen4)检查 SSH 和模型环境。在 Mac 上打开示例项目，把主机名和两条路径换成自己的，给 Codex 发这一句。

> 请把 `git@github.com:ChaoTalks/Relay.git` 克隆到临时目录，给当前项目的 Codex 和已核验的 SSH 主机 `spark` 上的 Qwen4 安装并配对 Relay，Spark 用独立临时目录和现有的 `/srv/Qwen4-35B-A3B-FP8`、`/srv/q4env/bin/python`，保留已有安装和配置，开启本机自动交接但不开同步，只通过 Relay 把这个示例的分页规则和实现摘要发给 Qwen4 复核一次，收到后请你在 Mac 上核实、修复并补测试。

这句话只同意发这份摘要。换成公司项目，先确认哪些内容可以发出去。临时目录适合试用，长期使用请把接收端装在固定位置。只换设备名不会改变 Spark 上的安装位置。

**想保留原有接收端？** 试用时先别用 `--setup-qwen4`。在 Spark 上用 `trial=$(mktemp -d /tmp/relay.XXXXXXXX)` 建一个私有目录。只把源码里的 `install.py`、`examples/qwen_worker.py` 和 `examples/warm_worker.py` 复制进去，保留 `examples` 子目录。换好模型和 Python 路径后，运行 `HOME="$trial" python3 -IB "$trial/install.py" worker --qwen4 --model /srv/Qwen4-35B-A3B-FP8 --python /srv/q4env/bin/python`。回到 Mac，用 `.agent-space/relay/relay device add trial --host spark --worker REMOTE_PATH` 配对。把 `REMOTE_PATH` 换成 Spark 上 `$trial/.relay-worker-qwen4/worker` 展开后的绝对路径，`trial` 这个设备名也要挑个没用过的。

- **技能装好了没？** 运行 `python3 -IB .agent-space/relay/install.py doctor --project .`，看 `skills` 里有没有 `codex`。如果没有，回头看**安装时**有没有返回 `skill_permission_required: true`。有的话，在客户端允许写入技能目录，再单独跑一次本机安装。如果原本打算安装时一起配对，遇到这个提示时安装器还没连上 Spark。用 `.agent-space/relay/relay device list` 查一下，缺哪台就补配哪台。
- **Qwen4 回了什么？** 先用 `.agent-space/relay/relay queue list --compact` 找到原任务编号，再把编号填到 `.agent-space/relay/relay queue receipt TASK` 里。配对时核对指纹不会加载模型。如果不确定上一次有没有发出去，先[查队列](docs/dispatch.zh-CN.md)，别急着重发。
- **问题修好了吗？** 用同一条回归测试先复现问题，再验证修复。Codex 记下验收结果后，用 `.agent-space/relay/relay auto read --facts --compact` 查看 `local_work`，对应任务应该显示 `phase: completed`。原来的回件还会留在队列里，看到 `review` 不用再做一遍。

## 可选的 SSH 接收端

只在本机切换助手的话，可以跳过这一节。要让另一台机器上的模型帮忙复核，先在**跑模型的机器上**准备好离线权重和装有 vLLM 的 Python 3.11+ 环境。下面两个参数都用绝对路径。

```sh
python3 -IB "/path/to/Relay/install.py" worker \
  --model "/absolute/path/to/model" \
  --python "/absolute/path/to/venv/bin/python"
```

程序安装在当前用户的 `~/.relay-worker/`，首次执行复核任务时才会加载模型。安装器不下载模型，也不修改 SSH 配置。要[生成数字回归用例](docs/ssh.zh-CN.md#生成数字测试用例)，先确认接收机支持约束解码，再加 `--regression-json` 安装到独立的 `~/.relay-worker-json/` 目录，并使用单独的设备名。普通文字复核使用默认程序。

回到**发任务的机器**，先核对 SSH 主机密钥，确认不用手动输密码就能登录。把 `spark` 换成这台主机的 SSH 别名，在项目根目录运行以下命令。

```sh
.agent-space/relay/relay device add spark
.agent-space/relay/relay device check spark
```

检查通过，说明接收程序与配对时保存的指纹一致。想知道模型能不能正常回答，可以先试试下面的算术题。准备交接项目时，再看[设备配对](docs/devices.zh-CN.md)和[任务派发](docs/dispatch.zh-CN.md)。助手可以从你选的工作中整理简报，确认可以发给这台设备后再入队。

## 试发一道算术题

如果对方已经装好默认接收程序，你也核对过 SSH 主机密钥，安装时就可以让助手顺便试一次。

> 用我提供的 Relay 源码在当前项目装好 Relay 和 Codex 技能，配对我核对过的 SSH 主机 `spark`，只发一次内置的 9 加 8，别发项目内容。

在项目根目录，把示例路径换成实际路径后运行 `python3 -IB "/path/to/Relay/install.py" install --project . --client codex --pair spark --test-handoff`。本机已经装好 Relay 的话，用 `.agent-space/relay/relay device add spark --test-handoff` 就行。

- **只配对**就去掉 `--test-handoff`。Relay 会通过 SSH 核对接收程序的信息，已有的指纹也会重新检查。配对不启动模型。如果 `spark` 只是你在项目里起的名字，加上 `--host HOST` 指定核验过的 SSH 地址。这两条命令都不会帮你配 SSH 或安装远端程序。
- **想让模型答题**，就明确告诉助手可以加上 `--test-handoff`。这次只发固定的算术题简报，不含项目内容。之后要发项目任务，仍须征得你的同意。

安装时配对，结果看 `pairing.verified`。单独跑 `device add`，看 `verified`。如果安装器提示 `skill_permission_required`，它还没连 SSH。先在客户端里允许写入项目技能，再执行原来的安装命令。

`handoff.review` 里有回件编号，就说明已经收到回复。只有原样答出 `17`，`handoff.answer_matches` 才是 `true`。比如示例里的 Qwen 会按要求解释依据，哪怕算对了，也会留给你复核（`handoff.status` 为 `review`）。看到安装器返回 `ok`，只能说明这几步都走完了。

在同一个项目里，设备名和绑定的接收程序没变时，再试也只会看到原来的任务（`handoff.reused: true`）。如果结果里有 `handoff.dispatched`，就能看出这次是否发出了题目。遇到报错或暂时没收到回复，别自动重发。先在本机用 `.agent-space/relay/relay queue list` 看进度，拿到回件编号后，再用 `.agent-space/relay/relay read REVIEW_ID` 查看回复。把 `REVIEW_ID` 换成实际编号。

换个会话，直接告诉助手“帮我查一下上次发给 spark 的测试题和原答，只看本地记录”。也可以自己运行 `.agent-space/relay/relay queue receipt --test-device spark`。查看[其他任务的回件](docs/dispatch.zh-CN.md)时，用原任务编号。

## 更换客户端或卸载

重新执行相同的安装命令时，安装器会先检查文件是否完整。如果原来只装了 `generic`，用同一份安装包就能补装技能。想换客户端组合或升级程序，请先卸载，再装新版。装好后，给常用的助手重新开启自动交接。记录已经配对的话，先核对接收方，再决定是否允许自动更新。

**程序已经是新版，项目说明还是旧的？** 看看 `AGENTS.md` 或 `CLAUDE.md` 里的 `auto read` 有没有带 `--facts`。如果是 Relay 在本机加的原文，再跑一次 [`auto on`](#自动交接) 就能更新。随仓库复制来的段落会原样保留。有人改过这段说明时，先核对改动。即使需要手动清理这段文字，`auto off` 也能撤销自动交接授权。

卸载前，先给开启过的助手逐一[关掉自动交接](#自动交接)。想顺便取消配对，再运行 `.agent-space/relay/relay device forget spark`。然后在项目根目录卸载 Relay。

```sh
python3 -IB .agent-space/relay/install.py uninstall --project .
```

卸载只会移除当前项目里的 Relay 程序和技能。任务、回件、配对记录、其他文件和远端的接收程序都会保留。如果有人改过安装清单里的文件，卸载会中止，方便你先看一下改了什么。
