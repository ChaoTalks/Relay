# 更新记录

[English](CHANGELOG.md) · **简体中文** · [Relay 首页](README.zh-CN.md)

## 尚未发布

- 新增 Codex 和 Qwen4 跨服务盲测与离线回放。12 道题里，形式化检查给出了 2 条正确反例，也误报了全部 6 道兼容题。默认流程和人工确认规则不变。详见 Git 仓库里的 `benchmarks/council/README.zh-CN.md`。
- Agent Council 可以在开工前用 TLA+ 检查两位顾问对规则的理解。两边说法不一时，列出最短的分歧场景。说法一致后，起草共享验收用例，仍由人确认。用法见源码里的 `formal/README.zh-CN.md`。
- 开发者可以用 TLA+ 离线检查派发、同步和 Agent Council 的协作规则，再用 Relay 代码回放关键场景。用法见源码里的 `formal/README.zh-CN.md`。
- [换个会话，仍能核对用量和验收依据](docs/dispatch.zh-CN.md#换个会话查上次用了多少-token)。`queue receipt --usage --evidence` 可按工单版本和回件编号在本机查询，省去简报和回件正文。
- 合并同一项目的多份记录时，`queue report` 默认去重。用量或编号对不上就停止统计。需要按旧版逐行统计时，加 `--no-deduplicate`。
- 用 `queue usage` 和 `queue report --inference` [一起看本地模型和 Codex 的用量](docs/dispatch.zh-CN.md#一起看本地模型和-codex-的用量)，分清命中缓存的输入、未命中的输入和输出。示例接收器可加 `--cache-usage` 上报命中量，常驻接收器可单独开启前缀缓存。
- 接收机可以[单独检查工作目录](docs/ssh.zh-CN.md#连续复核时让模型保持加载)，不用加载模型。嵌入服务的接收器还可以记录剩余次数和退出原因。

## 0.7.0

- 两台机器不用直连，也能通过[空的私有 Git 仓库](local_mcp/README.zh-CN.md#git-context-sync)同步团队任务或个人的 `relay-current` 进度。可以用 HTTPS，也可以沿用 GitHub SSH 密钥。原有的 SSH 直连和共享文件夹配对继续有效。
- 补充[订单、支付和通知三个仓库的协作示例](INSTALL.zh-CN.md#github-team)，说明如何核对组织成员继承的读取权限，以及两个下游跟踪的是否为同一版提议。
- 新增 `--git-context`，可以[安装时直接用 HTTPS 配对](INSTALL.zh-CN.md#pair-over-https)。两边离线时都改了进度，可以只看有差异的字段，在一台电脑上选一次。运行中的助手可以等到决定同步过来再继续。
- 新项目用 `auto on --shared --if-empty` 防止误发旧进度。已有项目先配对再确认。决定同时采纳两版意见时，用 `memory resolve --reviewed-brief` 一次写入完整规则。
- 已配对的 Git 同步进程如果启动失败，状态会显示 `blocked`，不再沿用上次成功的结果。

- 更新[首页](README.zh-CN.md)和[产品介绍](PRODUCT.zh-CN.md)，用 Agent Council 演示两个服务如何并行评审、核对逻辑冲突，并在改代码前等人确认。
- 补上[第一次跨机复核](INSTALL.zh-CN.md#第一次请另一台机器复核代码)的完整示例，说明技能没装上时怎么补装、去哪儿看回件和验收结果。CI 用到的两个 GitHub Action 都固定到具体提交。

- `team decide --draft-cases` 可以让两边的助手先起草验收用例。回执会区分项目测试和共享用例在哪一步失败，交付时还会核对 Git 分支和基础版本。
- 开启 `--mark-review` 时，先去掉开头的一个 BOM。只含空白或指定零宽字符的回件会被拒收，正文内部字符保持原样。
- 两个服务可以共用一组验收用例。在决策文件里加 `[[cases]]`，两端配好 `--probe`。交分支前，Relay 按选中的结果逐项比对，没过的用例可交给原助手再修一次。
- 用 `team decide` [给两个服务选定同一条规则](local_mcp/README.zh-CN.md#两个服务只问一次)。先看双方意见，确认后再并行开发。哪怕双方意见一致，也要等你确认。
- **两端都要升级，旧的监听进程要重启。** `team wake` 在改代码和返修前都会停下来等你确认，加了 `--listen` 也一样。核对后，用 `--confirm DIGEST` 确认这一次改动。
- 两个服务单独升级都通过、一起升级才出错时，可以让[一方提方案，另一方复核](local_mcp/README.zh-CN.md#只有两个新版一起用才出错)。默认仍交给人。vLLM 示例程序新增只读的 `--consult` 模式。
- Qwen 单次复核程序和 `folder --reply` 都可以用 `--mark-review` 给纯文本回件加标记。两端都会合并开头连续重复的标记，保留正文，拒收只有标记的回件。原文和处理后的回件都要通过长度检查。

- [把不同 Git 仓库的分支放在一起验收](local_mcp/README.zh-CN.md#两个服务分属不同仓库)。上游用 `behavior` 标记业务规则变化。两个下游一起改动时，给单条断言开 `compare = true`，就能逐个替换分支排查。
- 新的纯文本回件和预期答案把 CRLF 和单独的 CR 统一成 LF，保留正文里的 Unicode 分隔符。旧回件原样重发仍能识别。

- 用 `team discover` 根据接口声明查找上游。加上 `--listen` 持续等回件，用 `team integrate` [把分支放在一起验收](local_mcp/README.zh-CN.md#分支到齐后一起验收)。需要助手返修时，用 `--repair-from` 指定验收任务。
- 升级接收端后，通过 SSH 或共享目录发送简报可以加 `--text-sha256`，检查原始 UTF-8 正文有没有被改过。
- 上游接口改了，用 [`team wake`](local_mcp/README.zh-CN.md#接口一变怎么让两台机器上的助手各自开工) 让受影响的助手接手。测试通过后可把代码送到 Git 评审分支。收件人用 `team receive` 核对改动和验收指纹，当前分支不动。
- 直接通过 SSH 或共享目录发简报，可以用 `--brief-bytes` 带上原文字节数。先升级接收端，默认发件格式不变。

- 改了共用函数，可以用 `discover --all-matches` 找出所有同名或直接导入的测试文件。SSH 接收端现在还能核对回件中的任务版本，示例程序加 `--echo-version` 就会带上这个字段。
- 给 `team track` 加上 `--provides` 或 `--accepts`，让 Relay [先检查接口是否兼容](local_mcp/README.zh-CN.md#先看看客户端要不要改)。两端都升级后再共享声明。上游新版通过检查且保持兼容时，下游可以照旧用。
- 用 `team serve NAME TASK` [把一项下游任务交给编程助手](local_mcp/README.zh-CN.md#只把客户端这一项交给编程助手)。兼容的改动可以跳过，拿不准的先核对。你确认后，加上 `--allow-adapt --confirm DIGEST`，助手还能认领任务、接续符合条件的中断工作，重新验证后登记结果。
- 两端都支持时，团队任务会通过 SSH 分批收发。配对和通道校验照常进行。
- [跨机协作](local_mcp/README.zh-CN.md#跨机协作)可以通过共享目录或 SSH 同步选中的任务、回件和验收摘要。上游换了版本，受影响的回件会暂时搁置。已经复核过的回件，只要版本和本机文件没变，就不用再看一遍。
- 想简短看一眼队列，用 `queue list --compact`。想把回件和原任务的版本对起来，用 `queue report --targets`。排查笔记同步问题时，可以用 `memory service NAME status --advice`。不加选项时，原来的输出保持不变。
- 新会话用 `auto read --facts --compact` 少读一遍重复信息。按原来的设置再开启一次自动交接，就能更新本机由 Relay 写入、未经修改的说明。旧的读取方式照常可用。
- `queue list --pending` 只列还在处理的工单和回件。`memory conflicts NAME --compact` 只列冲突版本，不展开正文。查看配对状态时，Relay 不再顺手创建工作区或数据库。

- 助手可以让 Relay [自动找出这次改过的源码和测试](docs/dispatch.zh-CN.md#下次接手时relay-怎么知道该查哪些文件)。目前支持 Python，几项改动混在一起时仍由助手列出验过的文件。
- `memory list --compact` 只显示名称和版本，搜索范围不变。`queue report --rejections` 可以按原因统计被拒的回件。查回件时用错编号，命令行也会提示该用哪个。
- MCP 从标准输入读到重复字段、无效的 UTF-8 或 JSON 不支持的数字时，会跳过这次工具调用并报错，下一行照常处理。
- [连续换几次会话](docs/dispatch.zh-CN.md#连续换几次会话)，助手能看出哪一项在等回件，哪一项还要复核，哪一项已经验过。验过的文件有改动，下次接手时会再提醒。
- 请 Qwen4 复核时，Relay 会请它用一两句话说清结论和依据。回件没通过校验，派发结果里能看到原因类别。安全规则不变，被拒的正文不落盘。
- 修复了 Python 包入口漏选测试、记忆检索在九成分数线附近误判的问题。给 `serve` 或 `inbox` 传入无效的助手名，会在打开项目前报错。
- [任务拆开或改写后也能接着做](docs/dispatch.zh-CN.md#任务拆开或改写后怎么接着做)。新会话在发件机上能查到每一题对应的答复。原来的答复晚到了也能认出来，记录重试不会再发一遍。
- 用 `read TASK --before VERSION` 翻看旧记录。`create` 遇到损坏的 JSON 或重复字段会在打开工作区前报错。`check` 也会拦下空的或格式错误的 `--expect` 摘要。
- 用 `--pair spark --setup-qwen4` 从 [Mac 给 Spark 安装并配对 Qwen4](INSTALL.zh-CN.md#在-mac-上为-spark-配好-qwen4)。原来的接收程序保留。只有试发题目或发送获准的任务时，才会调用模型。
- 助手在本机自动保存已入队的任务后，新会话可以[查到对应的回复](docs/dispatch.zh-CN.md)，不用再问你任务编号，也不用翻别的任务。

- Relay 有了[独立仓库](https://github.com/ChaoTalks/Relay)。按[安装指南](INSTALL.zh-CN.md)从源码安装后，可以一次检查命令行、MCP 读取和本机收发。
- 应用已有给用户看的工作结论时，经明确授权可用 `auto save --expect PIN --conclusion` [直接保存](local_mcp/README.zh-CN.md#复用一条现成的结论)。可以新建记录，也可以更新相同结论格式的记录。
- 用 `auto on` 给 Codex 或 Claude Code [开启自动交接](INSTALL.zh-CN.md#自动交接)。助手按项目说明查看进度，有了实质进展就在回复前记下来。`auto status` 查看设置，`auto off` 关闭，已有记录会保留。自动更新正在同步的记录需要单独同意。
- 按新版项目说明，助手只做代码审查时也会记录核实过的结论，并检查保存后的版本号。`auto read --facts` 只取进度和依据。`auto read`、`continue` 和同步仍用完整记录。
- 装好项目技能后，也可以说“先记到这儿”和“接着上次做”。助手用 `pause` 保存项目里的 `relay-current`，用 `continue` 在本机读取这份进度。
- 查到记录后，可以[只读需要的字段](local_mcp/README.zh-CN.md#只读需要的那一段核对文件有没有变)（`lazy`），核对相关文件有没有变（`validity`），也可以在几份记录太相似时暂停读取（`gate`）。三个选项默认都关闭。
- 忘了记录名，可以用 `memory recall` [按任务或关键词找回进度](local_mcp/README.zh-CN.md#忘了记录名怎么找回进度)。在本机项目里用 `memory intelligence on` 开启后，默认只列候选，不显示正文。
- [共享目录指南](local_mcp/README.zh-CN.md#让两台电脑同步同一份记录)补充了 Syncthing 的用法。用 `memory service NAME status` 可以查看上次同步的状态和报告时间。
- 用 `memory pair` 给一份记录[配对一次](local_mcp/README.zh-CN.md#配对一次登录后自动同步)，以后运行 `memory sync NAME --paired` 就能继续同步。装好 Relay 的项目也可以用 `memory service NAME enable` 开启登录后自动同步。
- 再次保存前，用 `memory compare NAME --task TASK` 查看哪些字段变了，结果不显示正文。
- 可以通过共享文件夹或 SSH [同步指定的工作记录](local_mcp/README.zh-CN.md#让两台电脑同步同一份记录)。加上 `--watch`，两边就能陆续收到保存的新进展。如果两台电脑离线时都改过，先比较两版再决定保留哪一版。
- 用 `memory` [保存、查找和带走任务进度](local_mcp/README.zh-CN.md#把任务进度带到另一台电脑)。导入不会改动已有任务。两台电脑从同一版各自往下改时，Relay 会保留本机的内容，提示你先核对差异。
- 用 `discover` 给改动的文件或已有任务[找现成的 pytest 测试](local_mcp/README.zh-CN.md#找到项目里已有的-pytest-测试)。默认只列出候选，加 `--run` 才执行，结果不会写成 `verify` 的通过记录。
- 任务编号以短横线开头时，也能从桌面概览接着做。MCP 连接自检会拒绝把布尔值、浮点数当作请求编号的回复，也会检查回复顺序。
- 直接走 SSH 和用已配对的设备派发任务时，主机名、程序路径的长度限制一致。只有接收端明确确认刚做过一次推理，才会省去下一项任务的加载预算。
- 普通交接和增量交接共用一套共享目录回件逻辑。导入文件和直接提交回复也会检查同样的正文内容，各自处理空白的方式保持不变。
- 可以用 `queue cases` [在本机选测试用例](docs/dispatch.zh-CN.md#核对数字测试用例)，也可以用 `queue rows --resolve` 核对某一份回件里的预期值。两条命令都从标准输入读取本机的对照表，不改队列。
- 忘记设备或换绑后，`queue list` 会把原来那台设备的回件标为失效，超时后才收到的也一样。
- 用 `work_read` 翻页时，即使 `before` 超过了当前版本号，历史记录里也不会重复显示当前版本。
- 写入简报或回复前，Relay 会先检查[共享目录的文件总数](docs/folder.zh-CN.md#交接目录该放在哪里)。多进程写入时，目录锁只在同一台电脑上生效。
- 待复核项缺少回件编号，或派给了错误的复核方，`queue report` 会报错。加上 `--from-plan` 还能核对每项任务预留的复核时间，多项任务共用同一份回件也会逐项计算。
- 超时后才收到的回件，可以直接用 `queue receipt` 或 `queue rows` 查，不用先刷新队列。设备重新配对后，旧绑定下的数字用例也不会再显示。

- 换个会话也能用 `queue receipt TASK` 把简报和原答一起调出来。查安装时的试题，用 `queue receipt --test-device NAME`。两条命令都只读本机记录。

- 安装时可以用 `--pair NAME` [配对已核验的 SSH 主机](INSTALL.zh-CN.md#试发一道算术题)。加上 `--test-handoff` 可以试发一道算术题。同一项目、同一设备绑定下，再运行一次只查原来的任务，不会重发。

- 直接从源码创建工作区时，即使用的是 `umask 0002`，新建的 `.gitignore` 也只有本人能读写，后续配对不会再因为这个文件的权限报错。
- 所有使用指南都有中英文两版，离线安装包里也能读到。包括[本机 MCP](local_mcp/README.zh-CN.md)、[共享文件夹](docs/folder.zh-CN.md)、[HTTP 桥接](docs/connector.zh-CN.md)、[SSH](docs/ssh.zh-CN.md)、[设备配对](docs/devices.zh-CN.md)和[任务派发](docs/dispatch.zh-CN.md)。
- `doctor` 会先试着启动项目里的 `relay` 命令，再检查 MCP 和收发流程。安装时用的 Python 环境如果已经被删掉，自检也能发现了。
- 接收端每次都要重新加载模型时，用 `queue plan --load-per-job`。预估和实际派发都会把每次加载的时间算进去。
- 把 `queue plan --execute` 的完整输出交给 `queue report --from-plan`，可以分别看到派发耗时、预留的复核时间、超时量和未完成的任务数。加 `--inference` 还能看 token 用量。
- 单次运行的 Qwen 示例会把每次生成标为新推理和冷启动，便于统计。
- 接收端返回的用量数据有效时，即使答复正文没通过导入检查，队列也会保留用量。被拒绝的正文不会写进工作区。
- 耗时和 token 计数只接受 0 到 2,147,483,647 之间的整数。离线报告遇到无效字段时，只跳过那一项。
- 想等几项任务凑成一批，可以用 `queue window` 算算还能等多久，既赶得上截止时间，算上复核也比本机快。它只用你填的数字做估算，不会发送任务。
- `queue report --inference` 会统计新推理的输入和输出 token，以及模型已加载时的往返耗时 P50、P95。重复取回已有结果不计入这些数字。
- `queue plan --explain` 会列出截止前能做多少项，以及每项留多少复核时间还能省时。加这个选项不影响派发决定。
- 用 `worker --regression-json` 单独安装生成数字测试用例的 Qwen 接收端。它用约束解码生成紧凑的整数表格，原来的文字复核程序照常使用。
- `queue rows TASK --widths 3,3,4,4` 可以检查指定版本回件的格式和各行列数，不会改动任务。用例有没有覆盖到边界、预期值对不对，还得单独验证。

## 0.6.0（预览版）

- `queue plan` 把模型启动和复核都算进来，比较本机处理和交给远端各要多久。加 `--execute` 后，只有已获准发送、符合条件且预计能省时的批次才会发出。
- `queue report` 会列出还需要独立复核的回件。

## 0.5.0（预览版）

- 可从单个离线安装包或源码安装。Codex 和 Claude Code 有项目技能，其他客户端可以用命令行。
- 安装时会试读指定范围内的 MCP 任务，并收发一条回复。重复安装和卸载前会检查文件有没有被改过。
- 已经信任的 SSH 主机可以按名称配对。发送前会核对接收程序。可选的接收端安装器沿用本机已有的模型权重和 vLLM 环境。
- 任务按批准的版本入队，可以限制一次处理多少项、等多久。私密任务留在本机，有冲突的回复交给你复核。

## 0.4.0（预览版）

### 新增功能

- `peer --changes` 可以在同一会话里查到新增和移出的交接编号。读过旧版简报后，客户端可以指定两个版本，只取差异并校验结果。
- 连续复核时，Qwen 可以短时保留已加载的模型，空闲后自动退出。进程通过本机 Unix 套接字通信，同一会话可取回之前的结果，新交接编号会触发独立推理。
- 通过本机 HTTP 桥接或专用共享文件夹复核一个任务版本。两种方式默认只读。
- 接收方可通过 MCP 读取简报，获得授权后回复。发件方可以限时等候，把回件直接收进 Codex 的待办列表。
- 已经配置好的远程主机可以用 [SSH 交接](docs/ssh.zh-CN.md)。
- 发件方可查询或撤销交接。重复提交相同回复会返回原记录，内容不同的第二份回复无法覆盖第一份。
- 可以运行 `relay-space`，也可以直接从源码启动。运行包和源码包都带有桌面页面、指南和 MIT 许可证。

### 使用时要注意

- 导入的回复只是建议，不会自动批准或改写原任务。
- 文件多久能到取决于同步服务，接收端还要有正在运行的客户端。Relay 不能唤醒已挂起的助手。本机协议检查通过，也不能说明某个云端连接器已经能用。
