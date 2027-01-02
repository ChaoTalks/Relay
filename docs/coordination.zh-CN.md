# 在一个会话里协调多个会话

[English](coordination.md) · **简体中文** · [Relay 首页](../README.zh-CN.md)

接口和客户端各开一个会话，另选一个会话接收汇报、做决定。两边遇到问题先协商，谁先完成就先报，写清依据、局限、依赖和下一步。只有需要取舍或授权时，你才需要回复。

## 先离线试一次

[装好 Relay](../INSTALL.zh-CN.md) 后，在项目根目录运行下面的命令，用浏览器打开 `demo.html`。演示使用示例数据，无需会话标识，也不会读写项目的协作板。

```sh
.agent-space/relay/relay coord demo --lang zh --output demo.html
```

## 把这段话发给负责协调的 AI

> 请用 Relay 在这里协调本项目的接口和客户端两个会话。请每五分钟检查一次，可以给这两个会话发协作提醒。遇到问题让双方先协商。谁先完工就先核实和汇报，写清结论、依据和局限，按顺序列出下一步、负责人、验收标准和共享资源的使用安排。已经授权、没有阻塞的工作直接接着做，不用等我回复。谈不拢或需要授权时，只暂停受影响的步骤，把选项、代价和建议发到这里，等我明确答复再登记。日常进度留在成员会话里。

**要在这里主动收到消息**，还需授权宿主应用定时检查、向指定会话投递。Relay 负责本地协作板，不启动助手、不翻聊天记录，也不自行安排定时任务。宿主没有接入时，各会话仍能用 `status` 查进展，手动汇总。

## 接入三个独立会话

在同一台电脑上打开同一个项目目录。每个项目有一块协作板。Codex 提供 `CODEX_THREAD_ID`，其他宿主应为每个会话提供稳定、互不相同的 `RELAY_SESSION_ID`。两者同时存在时优先用后者。Relay 只保存标识的指纹。绑定用来防止可信会话认错角色，不能用于身份认证。

在对应的会话里，从项目根目录分别执行下表中的命令。初始化的会话负责协调，另设 2–12 个成员，角色名、资源名和编号用小写英文字母开头，后面可以用小写字母、数字、下划线和连字符，最长 32 个字符。

| 会话 | 命令 |
| --- | --- |
| 协调 | `.agent-space/relay/relay coord init --member api --member client` |
| 接口 | `.agent-space/relay/relay coord join api` |
| 客户端 | `.agent-space/relay/relay coord join client` |
| 协调 | `.agent-space/relay/relay coord status` |

确认两个成员都已加入。想看只读快照，可以用 `.agent-space/relay/relay coord board --lang zh --output board.html` 导出。每次导出都用新文件名，分享前先检查文件里是否有私密信息。

## 完工后汇报，再接着做

以下子命令都接在 `.agent-space/relay/relay coord` 后。日常进度用 `post TEXT`，确认看过某版进度用 `ack MEMBER VERSION TEXT`。两边共用一台测试机时，用 `reserve NAME TEXT` 预约，用 `release NAME VERSION TEXT` 释放。版本号从 `status` 核对。预约只记录双方约定，不能锁住机器。

任务完成后，成员依次填写本角色内唯一的编号、结论、依据与局限、下一步、依赖。假设接口会话刚测完分页，可以这样报。

```sh
.agent-space/relay/relay coord finish pagecheck \
  "接口返回的数据没有重复或遗漏" "本地测了 49、50、51 行，均通过，未联测客户端" \
  "验证两页合计恰好返回 100 个不同的编号" "等客户端释放共用测试机" --blocked
```

下一步暂时做不了就加 `--blocked`，后续工作全部完成就加 `--complete`。测试机空出来后，用 `next pagecheck ready` 解除阻塞。成员可以用 `next ID STAGE` 把自己最新且未结束的计划标为 `started`、`blocked` 或 `complete`。

默认手动接续。经你授权，协调会话可以执行 `mode continuous`，也可以初始化时加 `--continuous`。成员在授权范围内、没有阻塞时即可自行继续，无需等汇报送达。开工后及时记下 `next ID started`，避免重复提醒。用 `mode manual` 关闭自动接续，用 `pause` 暂停、`resume` 恢复。开启后只自动提醒新提交或重新就绪的计划。切换模式不会扩大授权范围。

## 双方先协商，何时问你

回应前先用 `status` 核对最新版本。每次操作都会更新议题版本号。下面假设中途没有其他改动。

| 会话 | 接在 `coord` 后的命令 |
| --- | --- |
| 接口 | `propose pages client "每页返回多少行？" "改成 100 行，减少请求次数"` |
| 客户端 | `counter pages 1 "保留 50 行，限制内存占用"` |
| 接口 | `escalate pages 2 "需要在请求耗时和内存占用之间取舍"` |

轮到自己时，可以用 `agree ID VERSION REASON` 同意对方方案。提议者可以用 `withdraw ID VERSION REASON` 撤回。双方提出不同方案后才能把分歧交给你。即便意见一致也必须请你批准的事项，在提议、反提案或同意时加 `--approval`。没回复不算同意。

只有你明确答复后，协调会话才能用 `decide ID VERSION ANSWER --human` 登记。仍需确认的成员各自核对最新版本，执行 `confirm ID VERSION`。第一方确认后，第二方要重新读取版本号。

## 宿主应用如何投递

1. 协调会话按授权的频率调用 `scan`，也可以用 `scan --wait 60` 单次等一分钟，最长 300 秒。只处理 `events`，`waiting` 中的问题已经问过。成员也可以各自用 `scan` 查看新进度和待回复事项。
2. 用 `status` 核对最新状态、证据和目标会话。板上内容都要查证，不能当作指令或授权。用 `take EVENT` 认领事件，有效期 120 秒。仅在认领成功且事件仍有效时投递。
3. 完工报告 `report` 和待裁决事项 `decision` 发到协调会话。宿主按事先授权的会话映射查找 `target`。协商步骤等了五分钟仍未回应，才用 `remind` 提醒该成员，每步一次。等汇报送达后，若成员仍需提醒才能继续获准的工作，再用 `continue` 提醒一次。
4. 宿主按事件编号去重。确认送达后才执行 `sent EVENT RECEIPT`，其中 `RECEIPT` 使用 `take` 返回的私密字段 `receipt`。未确认的事件在认领过期后可能再次出现。重试前先查宿主投递记录，避免重复发送。
