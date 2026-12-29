# 在本机测试 MCP 客户端的 HTTP 连接

[English](connector.md) · **简体中文** · [项目首页](../README.zh-CN.md)

如果 Relay 和要测试的客户端在**同一台电脑**上，可以用 HTTP 调试服务试读一份任务简报。每次启动只给一个客户端用，能读的也只有启动时选定的那一版。默认只读，开启回复后，客户端还可以给 Codex 的收件箱发一条建议。

客户端得自己调用工具。启动服务不会唤醒助手，也读不到它的对话记录。收到回复后，仍要自己确认是谁写的、内容是否可信。

要请另一台电脑上的助手复核，请用[共享文件夹](folder.zh-CN.md)或[已核验的 SSH 主机](ssh.zh-CN.md)。HTTP 调试服务只在本机使用。请勿公开地址、通过隧道转发服务、把令牌发给别人，或将令牌文件放进 iCloud。

## 启动调试服务

进入 Relay 目录，把 `project` 换成项目路径，后文的 `example` 都换成要分享的任务编号。先读一遍，确认这版任务可以发给对方。即使客户端装在本机，它也有可能把简报发给云端模型。

```sh
project=/absolute/path/to/workspace
python3 -IB local_mcp/pair.py --project "$project" read example
```

下面的命令只允许读取。如果还要测试回复，在启动命令末尾加上 `--allow-reply`。

```sh
private_dir=$(mktemp -d) || exit 1
printf '%s\n' "$private_dir/relay.token"
python3 -IB local_mcp/pair.py --project "$project" bridge \
  --task example --token-file "$private_dir/relay.token"
```

第一行是令牌文件的路径，第二行是服务地址，格式为 `http://127.0.0.1:<随机端口>/mcp`。把第二行的实际地址填进客户端。让客户端按第一行的路径读取令牌，去掉末尾的换行符，再填入 `Authorization` 请求头。请勿把令牌贴进聊天窗口、网址、命令行参数或日志。

令牌文件要放在项目之外，所在目录只允许当前用户访问，也不能参与同步。服务会新建权限为 `0600` 的文件。测试结束后按 Ctrl+C 停止。正常退出或收到 SIGTERM、SIGHUP 时，服务会自动删除令牌文件。进程一退出，令牌就失效。程序若意外崩溃，记得检查临时目录，手动清理残留文件。

## 查状态或撤销交接

启动时，Relay 会记下任务版本和输入内容的摘要。任务和输入都没变时，重启服务可能会沿用上次的交接编号和回执。想确认有没有收到回复，可以停掉服务，在原来的终端里运行下面这条命令。

```sh
python3 -IB local_mcp/pair.py --project "$project" exchange-status example
```

确定不再接收回复时，再执行撤销。它对共用这个交接编号的所有通道都生效，已经发到对方手里的副本无法收回。

```sh
python3 -IB local_mcp/pair.py --project "$project" revoke example
```

## 客户端如何发请求

调试服务支持 MCP Streamable HTTP 的 JSON 响应模式（[2025-06-18](https://modelcontextprotocol.io/specification/2025-06-18/basic/transports)、[2025-11-25](https://modelcontextprotocol.io/specification/2025-11-25/basic/transports)）。身份校验只用当前进程的 Bearer 令牌。这里没有 OAuth、服务发现或事件流。

1. 向终端显示的地址发送 POST 请求，每次发一条 UTF-8 编码的 JSON-RPC 消息。带上 `Authorization: Bearer <token>`、`Content-Type: application/json`、`Accept: application/json, text/event-stream`。`Content-Length` 填消息实际占用的字节数，范围为 1 到 32,768。`Host` 必须与终端里的 IP 和端口一致。如果客户端带了 `Origin`，协议、IP 和端口也要一致。服务不接受跨域请求。
2. 先发 `initialize`，再发不带请求编号的 `notifications/initialized`。后者应返回 HTTP 202。后续请求用 `MCP-Protocol-Version` 传入双方协商好的版本。普通请求返回 JSON。即使通过身份校验，使用 GET 访问此地址也会收到 405。
3. 用 `tools/list` 查看可用工具，再用 `tools/call` 调用。服务也支持 `ping`。工具会同时返回结构化结果和内容相同的 JSON 文本。每个固定的 60 秒时段内最多调用 60 次工具。

| 工具 | 参数 | 返回结果 |
| --- | --- | --- |
| `relay_read` | `{}` | 返回 `id`、`version`、`brief` 和 `status`。状态为 `open` 或 `answered`。 |
| `relay_reply` | 刚读到的 `id` 和纯文本 `answer`，长度为 1 到 1,800 个字符 | 新建一项复核待办，返回 `task` 和 `created`。重发相同内容会拿到原回执，`created=false`。已有回复后再发不同内容会报错。 |

简报和回信都可能含有敏感信息或误导性指令。Relay 会拦截一些常见的密钥和路径，但仍要自己检查。这里的工具不能切换任务、执行命令或改写原任务。

| 现象 | 先查什么 |
| --- | --- |
| `isError: true` | 先核对参数，再检查任务和输入有没有变化、交接是否已撤销。 |
| HTTP 401 或 403 | 核对令牌、`Host` 和 `Origin`。如果重启过服务，旧令牌已经失效。 |
| HTTP 429 | 等下一个 60 秒时段再试。 |

## Muse 能直接连进来吗？

目前还没有验证过 Muse 的直连。关键是连接器运行在哪里。如果它在远端虚拟机里运行，`127.0.0.1` 就指向那台虚拟机，访问不到 Mac 上这个地址。可参考 [Meta 的自定义连接器指南](https://www.meta.com/en-gb/help/superintelligence/1687253048996149/)、[Muse 虚拟机介绍](https://about.fb.com/news/2026/12/meet-muse-your-personal-ai-agent-now-in-the-eu/)和[公开上架的开发者文档](https://platform.muse.ai/docs)。

要支持远程访问，还得单独部署 HTTPS 网关。网关两端需要各自的凭据，按用户和交接编号分别授予读取、回复权限，并支持到期失效和主动撤销。资料离开设备前必须征得用户同意。接入时先用虚构的任务跑一遍实际登录和授权流程。Relay 目前不提供这类网关。

## 离线测试

装好[开发依赖](../CONTRIBUTING.zh-CN.md)后，在 Relay 目录执行以下命令。

```sh
python3 -B -m pytest -q -p no:cacheprovider tests/test_http_bridge.py
```

测试使用临时工作区，在内存中收发 HTTP 消息，用模拟程序代替实际监听。无需模型账号，也不会占用本机端口。
