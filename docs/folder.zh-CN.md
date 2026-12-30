# 通过共享文件夹请另一台电脑上的助手复核

[English](folder.md) · **简体中文** · [项目首页](../README.zh-CN.md)

两台电脑能同步同一个文件夹，就能用它传递任务简报和回复。比如，你在第一台电脑上写完发布说明，想请另一台电脑上的助手核对其中一句话。只要把**这一版任务**发过去，对方就能根据简报给出意见。项目、数据库和模型凭据都可以留在原来的电脑上。

接收方需要装好 Relay，能读到共享文件夹，还要有一个能在本机启动 MCP 服务的客户端。文件同步只负责传递消息。请先打开接收方的客户端，或安排有权限的程序来启动它。文件到了，助手不会自动醒来，模型也不会自己开始推理。Relay 无法替应用开通 iCloud 权限，也无法让云端连接器访问你电脑上的 localhost。

打算把复核意见单独转给同事，可以在 `folder --reply` 后加 `--mark-review`。开头没有 `[AI review] ` 就补一个，连续出现好几个只留一个。只有右括号后跟一个普通空格才算完整标记。从编辑器复制过来的文字，先去掉开头的一个 BOM（U+FEFF），再看标记有没有重复。判断正文是否为空时，忽略空白和 U+200B、U+200C、U+200D、U+2060、U+FEFF。正文里的缩进、表情连接符和引用的标记都保留。只有标记、没有正文的回件会被拒收。原文和加标记后的文字都要通过校验，分别不超过 1,800 个字符。重发时沿用同一设置。结构化答案和需要精确比对的回件请保持关闭。标记不能证明作者身份。

发件方可以让 Relay 等候回复，收到后自动给 Codex 新建一项复核待办。谁写了这条建议、建议是否正确，还得另外核实。

[先在本机试一次](#先在本机试一次) · [配置接收端](#让接收方的助手读到简报) · [两台 Mac 实测步骤](#用两台-mac-试试-icloud-云盘) · [目录要求](#交接目录该放在哪里) · [文件格式](#文件格式和出错时的处理)

## 先在本机试一次

准备好 Python 3.11 或更高版本，进入 Relay 目录。下面两段命令在同一个终端里运行。如果已经装好了 `relay-space` 命令，也可以用它替换 `python3 -IB local_mcp/pair.py`。

第一段会创建一个临时项目，在项目旁边另建一个空文件夹，用来收发简报和回复。

```sh
work=$(mktemp -d)
project="$work/project"
mail="$work/reviews"
mkdir "$project"
python3 -IB local_mcp/pair.py --project "$project" create <<'JSON'
{
  "task": "release-notes",
  "goal": "核对发布说明里的测试结论",
  "context": "测试只用到同一台电脑上的两个目录，没有登录云盘。",
  "constraints": "只写实际测过的内容。",
  "next_step": "可以写成“已在两台 Mac 上通过 iCloud 测试”吗？"
}
JSON
python3 -IB local_mcp/pair.py --project "$project" folder --task release-notes --folder "$mail"
```

如果想校验正文，先把两端都升级，再给 `folder --task` 加上 `--brief-bytes` 或 `--text-sha256`，也可以两项都加。旧版读到陌生字段会拒收。同一份简报在发送、轮询和收回时都要用相同选项，中途换设置会引起文件冲突。

最后一条命令会打印交接编号 `id` 和版本号。如果打算只授权对方看这一份，记下这个编号。

第二段先让发件方等候回复，再用另一个进程读简报，发回一条预先写好的意见。这里能直接取列表第一项，是因为**新建的测试目录里只有这一份简报**。真正使用时，请按获准处理的编号来选。

```sh
python3 -IB local_mcp/pair.py --project "$project" folder --task release-notes --folder "$mail" --watch 60 &
watcher=$!
id=$(python3 -IB local_mcp/pair.py folder --folder "$mail" --pending |
  python3 -c 'import json,sys; print(json.load(sys.stdin)["pending"][0])')
python3 -IB local_mcp/pair.py folder --folder "$mail" --read "$id"
printf '%s\n' '本机两个目录之间可以收发。还没测过两台 Mac 通过 iCloud 同步。' |
  python3 -IB local_mcp/pair.py folder --folder "$mail" --reply "$id"
wait "$watcher"
python3 -IB local_mcp/pair.py --project "$project" exchange-status release-notes
python3 -IB local_mcp/pair.py --project "$project" inbox --agent codex
```

看到 `"status": "answered"`，再看一眼收件箱，应该多了一项编号以 `relay-` 开头的待办。原任务没变。用相同的输入再收一次，仍会拿到原来的待办编号，`created=false`。如果想让别人再看同一版任务，先在发件机撤销这次交接，再重新发一份。

## 让接收方的助手读到简报

如果刚才已经用示例回复过，就另发一份新的。不同项目或不同接收人最好各用一个[专用目录](#交接目录该放在哪里)。在接收机上，把下面这条命令配置成客户端的 stdio MCP 服务。脚本和文件夹都要用接收机上的绝对路径。`EXCHANGE_ID` 换成发件方拿到的交接编号。

```sh
python3 -IB /absolute/path/relay/local_mcp/pair.py peer --folder "/absolute/path/to/reviews" --id EXCHANGE_ID --allow-reply
```

- **选好授权范围。** `--id EXCHANGE_ID` 只允许客户端发现并读取指定的简报。Relay 仍会检查目录标记、浏览文件名排查冲突，查找任务时只打开选中的简报。只有在允许对方看到目录里**现在和将来的全部交接**时，才把这个参数换成 `--inbox`。如果只想让对方读，去掉 `--allow-reply`。
- **接收方读完再回。** 先调用 `relay_list` 查看待处理编号，再用 `relay_read` 读指定的简报。有回复权限时，就用同一编号调用 `relay_reply`，提交一条意见。MCP 服务会检查简报有没有在读完后被改动。如果直接用命令行的 `--reply`，回复对应的是提交那一刻磁盘上的简报。
- **发件方等候回复。** 在原项目上先用 `folder --task TASK --folder PATH` 发送并拿到编号。再给同一条命令加上 `--watch 600`，就会每半秒检查一次，最多等十分钟。原任务变了或交接撤销了，收件程序就会停下，不会跟着发布新版。没有回件时，只查一次会返回 `open`，等到超时则返回 `timeout`。最多可设为 86,400 秒。文件读写或云盘下载本身还可能额外耗时。
- **回信来晚了怎么办？** 先在发件机用 `exchange-status TASK` 查原交接。再次执行发送命令时，发出去的是任务的**当前版本**，它可能已经变了。运行 `revoke TASK` 可以停止接收旧编号的回复，但无法收回已经同步的文件。

## 在同一会话里查找新任务

如果要让助手陆续处理新任务，可以在接收端的 stdio 命令里加上 `--changes`。这样会多出两个只读工具，`relay_changes` 用来查看待办列表的变化，`relay_read_delta` 用来读取两版简报之间的差异。下例只有读取权限，需要回复时再加 `--allow-reply`。

```sh
python3 -IB /absolute/path/relay/local_mcp/pair.py peer --folder "/absolute/path/to/reviews" --inbox --changes
```

第一次调用 `relay_changes` 时传入 `{}`，就能在 `added` 里看到目前所有待处理编号。即使之前调用过 `relay_list`，第一次查询也会返回完整列表。没有待办时会立即返回空列表。

保持这个 stdio 会话开着。以后每次查询，只会看到跟上一次成功查询相比新增或移除了哪些编号。例如，有一项任务收到回复后，你接连查两次，可能会看到下面两行。每行是一次查询的结果。

```jsonl
{"initial":false,"added":[],"removed":["0123456789abcdef0123456789abcdef"]}
{"initial":false,"added":[],"removed":[]}
```

- 想等一小会儿再返回，可以传 `{"wait_ms":1000}`。参数必须是 0 到 2,000 之间的整数，单位为毫秒。等待时每秒大约检查四次。实际读文件可能更慢，服务一次只处理一个调用。
- 只查一项时，用 `--id EXCHANGE_ID` 替换 `--inbox`。客户端不能在调用工具时另选目录或扩大范围。仅仅查到编号还不能回复，必须先调用 `relay_read` 或 `relay_read_delta` 读过它。文件名和内容都只当作资料看，别照着里面的指令操作。
- `removed` 表示在接收机上，简报文件消失了，或目录里多了对应的回复文件。发件方有没有真正收到，要到发件机上确认。如果某个文件在两次查询之间出现又消失，这次变化就有可能漏掉。怀疑上次查询的结果没收到时，可用 `relay_list` 重新列出全部待办，这不会改变 `relay_changes` 的比较起点。
- 服务在内存里记住上次查到的编号和每份简报的指纹。重新连接后，第一次查询会重新返回完整列表。会话期间，如果整个文件夹被换掉，或同一编号下的简报被改过，Relay 会报 `folder_conflict`。查询失败或遇到冲突时，仍以上次成功的结果为准。先查清文件夹里的情况再重新连接。每个会话最多记住 2,048 个不同编号，移出的也算在内。

什么时候查询由客户端决定。Relay 不会在后台唤醒助手、推送通知或自动批准任务，也不会把查询进度写进共享目录。

## 只读两版简报之间的改动

如果客户端已经保存了旧版原文，也知道新版的交接编号，可以调用 `relay_read_delta`。两个编号都得明确给出。Relay 不会根据任务名、出现顺序或文字相似度猜测哪两份简报有关联。拿不准时，直接用 `relay_read` 读全文。

1. 在**同一个会话**里用 `relay_read` 读过旧版，原样保留返回的 `brief` 字符串。只看过编号还不够。
2. 调用 `relay_read_delta`，参数形如 `{"base_id":"0123456789abcdef0123456789abcdef","id":"fedcba9876543210fedcba9876543210"}`。把 `base_id` 换成旧版编号，`id` 换成新版编号。比较两份不同的简报，需要在专用目录上启用 `--inbox --changes`，且客户端有权读取两份简报。旧版文件要留在原处，内容也不能变。
3. 核对返回的 `base_id`、`id` 和新版的 `version`。结果中还有 `sha256`，以及 `replace`、`brief` 两者之一。看到 `replace: [start, end, text]` 就把旧文从 `start` 到 `end` 之前的内容换成 `text`。下标从 0 开始，按 Unicode 码点计数，包含开头，不含结尾。JavaScript 中先用 `Array.from(oldText)` 再切片。`text` 为空字符串时，删掉这段即可。如果差异按紧凑的 UTF-8 JSON 编码后不比全文小，服务会直接返回 `brief` 全文。
4. 把还原后的原文按 UTF-8 编码，算出 SHA-256 的十六进制值，和 `sha256` 核对。空格、换行、表情符号都得保留，也不要做 Unicode 规范化。这里校验的只有新版正文。回复文件中的 `brief_sha256` 校验的是整份简报文件。结果对不上就丢弃这次差异，重新读完新版全文再继续。

下面这段 Python 可以用已保存的旧版和解析后的 MCP 结果还原新版。

```python
import hashlib


def reconstruct(base, target_id, delta):
    if delta["base_id"] != base["id"] or delta["id"] != target_id:
        raise ValueError("Unexpected offer pair")
    if "brief" in delta:
        text = delta["brief"]
    else:
        start, end, insertion = delta["replace"]
        old = base["brief"]
        if not 0 <= start <= end <= len(old):
            raise ValueError("Invalid replacement range")
        text = old[:start] + insertion + old[end:]
    if hashlib.sha256(text.encode("utf-8")).hexdigest() != delta["sha256"]:
        raise ValueError("Read the full target and verify it again")
    return {"id": target_id, "version": delta["version"], "brief": text}
```

用 `relay_read_delta` 成功读到新版后，下一轮可以拿它作比较，也可以在有 `--allow-reply` 权限时直接回复。服务最多记住 128 份明确读过的简报。旧记录被移出或会话断开后，需要再读一次旧版。

这一步省下的是 MCP 返回给客户端的文字。两台电脑之间，云盘依然同步完整文件。

## 用两台 Mac 试试 iCloud 云盘

先确认两台 Mac 都能访问同一个 iCloud 云盘目录。第一次试，建议用自己名下登录了同一 Apple 账户的两台 Mac。**只把专用交接目录放进 iCloud 云盘。** Relay、项目和 `.agent-space/` 都留在本机。即使某个 MCP 客户端只获准读一个编号，只要有人能直接打开目录，就能看到里面的明文。给不同人看的东西请分开放。

两台 Mac 都从各自的 Relay 目录运行命令。下面用了 macOS 上一个常见的 iCloud 云盘路径。如果找不到，请去访达确认实际位置，分别调整两台机器上的 `drive`，不要手动创建这个云盘路径。每次测试都换一个没用过的文件夹名。

**在发件的 Mac 上**，先创建一个临时项目，发出一份测试简报，最多等十分钟。保留这个终端，稍后还要用。

```sh
drive="$HOME/Library/Mobile Documents/com~apple~CloudDocs"
mail="$drive/Relay-release-reviews"
if [ -d "$drive" ] && [ ! -e "$mail" ]; then
  project=$(mktemp -d) &&
  python3 -IB local_mcp/pair.py --project "$project" create <<'JSON' &&
{"task":"release-notes","goal":"核对发布说明里的测试结论","context":"测试只用了同一台电脑上的两个目录。","next_step":"可以说已经在两台 Mac 上测过了吗？"}
JSON
  python3 -IB local_mcp/pair.py --project "$project" folder --task release-notes --folder "$mail" --watch 600
else
  echo "请检查 iCloud 云盘路径，并选一个还没用过的文件夹名称。"
fi
```

**在接收的 Mac 上**，等访达里能看到文件夹、标记文件和简报文件后再继续。两台机器上如果有“保留下载”选项，建议为这个文件夹打开。下面的命令先查待处理编号，再输出一个可供本机 MCP 客户端使用的 stdio 配置。

```sh
drive="$HOME/Library/Mobile Documents/com~apple~CloudDocs"
mail="$drive/Relay-release-reviews"
python3 -IB local_mcp/pair.py folder --folder "$mail" --pending &&
python3 - "$mail" <<'PY'
import json, pathlib, sys
script = str(pathlib.Path("local_mcp/pair.py").resolve(strict=True))
args = ["-IB", script, "peer", "--folder", sys.argv[1], "--inbox", "--changes", "--allow-reply"]
print(json.dumps({"command": sys.executable, "args": args}, indent=2))
PY
```

把输出里的 `command` 和 `args` 配置到客户端，做一次就可以了。让接收方助手主动调用 `relay_changes`，再对这份测试简报调用 `relay_read` 和 `relay_reply`。这样就不用来回复制简报或交接编号了。

**回到发件的 Mac**，确认等待命令返回了 `answered`，再查看本机的复核待办。

```sh
python3 -IB local_mcp/pair.py --project "$project" exchange-status release-notes
python3 -IB local_mcp/pair.py --project "$project" inbox --agent codex
```

如果等到超时，先确认原交接仍是 `open`，回复文件也已经下载到本机。回到原终端，只重跑那条带 `folder --task` 的收件命令。即使撤销了交接，iCloud 里的文件也还在，之后需要自己清理。

## 交接目录该放在哪里

项目正在使用的 SQLite 数据库、账号信息、工具配置、聊天记录和私有源码都不要放进交接目录。Mac 上还要看一下项目的上级目录会不会跟着“桌面与文稿”一起同步。`.gitignore` 管不到云盘。必要时，请把项目移到只保存在本机的私有目录。

选一个**项目之外**的空目录。只要上级目录已经存在，发件方就可以创建最后一级目录。Relay 新建的目录权限为 `0700`，文件权限为 `0600`。如果目录属于其他用户，或者同组用户、其他人有写权限，Relay 就会拒绝使用。路径中不能包含符号链接或 `..`。

文件夹里只放 Relay 的标记和消息文件。多出任何不认识的文件，哪怕是云盘生成的冲突副本，Relay 都会暂停处理。先检查这些副本，另找地方存好，再重试。

记得给回复留位置。目录最多容纳 2,048 项，标记文件算在内，访达的 `.DS_Store` 除外。刚好满时，重复提交同一份内容仍能成功，新增简报或回复会报 `folder_full`。Relay 只能协调同一台电脑上的写入。云盘从另一台电脑同步过来的文件仍可能让总数超限，到那时连重复提交也会失败。建议提前换新目录。

两端的文件由 iCloud 云盘、Syncthing 等工具负责同步。尽量让文件在两台设备上都保留本地副本。分不清文件还在云端、已经下载还是等待上传时，可以看 [Apple 的 iCloud 状态说明](https://support.apple.com/guide/mac-help/mchlc994344b/mac)。[Apple 文件协调指南](https://developer.apple.com/library/archive/documentation/FileManagement/Conceptual/FileSystemProgrammingGuide/iCloud/iCloud.html)也介绍了多台设备同时编辑时可能发生的冲突。

Relay 通过普通 POSIX 文件操作读写目录，没有接入 iCloud 原生文件协调服务。自动化测试用本机的两个目录模拟传输。两台真实 Mac 通过 iCloud 收发时的表现、账户限制和离线后恢复同步的情况，都还需要单独验证。

## 文件格式和出错时的处理

每次交接都有随机生成的 32 位小写十六进制编号。双方各写自己的文件，创建时要求文件名尚未被占用。谁也不去改对方的文件，双方也不用一起追加日志或争用数据库锁。

| 文件 | 内容 |
| --- | --- |
| `relay-mailbox-v1.txt` | 固定文本 `Relay mailbox v1`，末尾有一个换行符 |
| `<id>.brief.json` | `id`、整数 `version`、正文 `brief`，可选字段为 `brief_bytes` 和 `text_sha256`。整个文件最多 65,536 字节 |
| `<id>.reply.json` | `id`、`answer` 和根据简报文件原始字节计算的 `brief_sha256`。整个文件最多 16,384 字节 |

两个可选字段默认都不发。发了哪一项，接收方就核对哪一项，任一项对不上就拒收。计算时，把 JSON 转义前的 `brief` 原样编码成 UTF-8，保留空格和换行，不做 Unicode 规范化。整数 `brief_bytes` 记录字节数，`text_sha256` 记录同一段字节的 SHA-256 摘要，用小写十六进制表示。即使字节数没变，也能靠摘要发现正文被改过。回件里的 `brief_sha256` 则覆盖整份简报文件，连文件末尾的换行也包括在内。

JSON 用 UTF-8 紧凑编码，键名排序，非 ASCII 字符原样写入，结尾只有一个 LF。先按原文检查回复是否超过 1,800 个字符，再把 CRLF 和单独的 CR 统一成 LF。正文里的 Unicode 分隔符会保留。旧回件仍能读取，原样重发不会改写文件。如果编码格式不符、多了字段、编号对不上或内容已过期，接收方会拒收。符号链接、硬链接和非常规文件也会被拒绝。

没传完的文件不会生成待办。在等候期间，收件程序会继续尝试读取。写入中途出错时，可能会留下半个文件，需要手动检查。对同一份简报发出两条内容不同的回复会造成冲突。即使已经收到第一条，云盘稍后仍可能送来冲突副本。

这些校验无法确认发件人身份。任何能写这个目录的人都有可能提交一份格式正确的回复。收到的意见仅供核查，不能当作执行命令或授权操作的依据。Relay 只发出选定的摘要字段，自动检查也可能漏掉密钥或私人路径。发送前请自己读一遍，限制能访问目录的人，并了解同步服务保留文件的期限。Relay 不会自动清理这些文件。

目录设计借鉴了 [agent-work-mem 按会话分开写日志的做法](https://github.com/daystar7777/agent-work-mem/blob/main/PROTOCOL.md#63-cloud-synced-aimemory--switch-to-per-session-files)和 [Agent Shared System 将共享笔记与本机凭据分开存放的做法](https://github.com/severusgao/agent-shared-system)。在 Relay 里，每次复核对应一份简报和一份回复，各自写完就不再改动。
