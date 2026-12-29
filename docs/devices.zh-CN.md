# 把 SSH 主机加到项目里

[English](devices.md) · **简体中文** · [项目首页](../README.zh-CN.md)

比如你平时在 Mac 上写代码，想偶尔请 Spark 上的 Qwen 帮忙看一眼。只要两台机器之间的 SSH 已经配好，就可以给 Spark 上的复核程序起个名字。以后在这个项目里派任务，用这个名字就行。

**Spark 上用的是 Qwen4 FP8？** 从 Mac [直接安装并配对](../INSTALL.zh-CN.md#在-mac-上为-spark-配好-qwen4)就行，可以跳过下面的默认安装步骤。如果项目里已经把另一款模型叫作 `spark`，就给 Qwen4 另取一个名字，比如 `spark-q4`。

如果 Mac 上已经[装好 Relay](../INSTALL.zh-CN.md)，`spark` 是你核验过的 SSH 别名，远端也装好了下面的默认程序，就在 Mac 的项目根目录运行这条命令。

```sh
.agent-space/relay/relay device add spark
```

第一次配对成功会看到 `created: true`、`verified: true` 和一串 64 位的十六进制指纹。到这一步还没发出任何任务，也没启动模型。想确认能收到回复，可以[试发一道算术题](../INSTALL.zh-CN.md#试发一道算术题)。准备交给对方的工作另走[任务队列](dispatch.zh-CN.md)。

## 在 Spark 上安装复核程序

以下用 Spark 举例。其他能通过 SSH 登录、能运行模型的 Linux 主机也可以。先备好模型权重和装有 vLLM 的 Python 3.11 或更高版本。模型目录里要有 `config.json`。

在接收机上，把两个路径换成实际的绝对路径，进入可信的 `Relay.pyz` 所在目录，运行下面的命令。从源码安装时，把 `Relay.pyz` 换成 `install.py`。

```sh
python3 -IB Relay.pyz worker \
  --model /opt/models/Qwen3-30B-A3B-FP8 \
  --python /opt/models/.venv/bin/python
```

安装器会把启动脚本和两个 Python 模块放进当前账户的 `~/.relay-worker/`。它不会下载模型或修改 SSH 设置。第一次收到任务时才加载模型，默认空闲 90 秒后退出。想改这个时间，或已有自己的模型服务，可以看看 [SSH 复核指南](ssh.zh-CN.md)。

## 回到 Mac，确认连接并配对

先通过设备管理员或其他可信渠道核对 SSH 主机指纹，再用本机的 OpenSSH 配好别名。下面的命令能检查登录时是否还需要手动输入。若提示密钥未知或已变更，先查清原因。不要关闭主机校验，也不要把密码或私钥交给助手。

```sh
ssh -o BatchMode=yes -o StrictHostKeyChecking=yes -T spark true
```

在项目根目录依次运行以下命令。如果直接用源码，把 `.agent-space/relay/relay` 换成 `python3 -IB /absolute/path/to/relay/local_mcp/pair.py --project "$PWD"`。

```sh
.agent-space/relay/relay device add spark
.agent-space/relay/relay device list
.agent-space/relay/relay device check spark
```

| 命令 | 实际检查了什么 |
| --- | --- |
| `add spark` | 第一次只连接 `spark`，在远端查出 `~/.relay-worker/worker` 的绝对路径，检查文件并保存指纹。不会扫描局域网或搜索其他目录。 |
| `list` | 只读本机记录，列出设备名、任务超时秒数和指纹。设备离线也能列出来。 |
| `check spark` | 重新连接并核对指纹。`verified: true` 表示程序和配对时一致。GPU 是否可用、模型能不能正常回答，还要实际跑一次任务才知道。 |

再次执行 `add spark` 时，没写的参数沿用原值，包括自定义主机和路径。配置和指纹都没变会返回 `created: false`。换了主机、程序、超时或指纹，Relay 会保留原记录并报错。

### 项目里的名字可以和 SSH 别名不同

例如，平时用 `reviewer@my-spark` 登录，项目里想叫它 `bench`，而且已经有了自己的复核程序。第一次配对时可以这样写。

```sh
.agent-space/relay/relay device add bench --host reviewer@my-spark \
  --worker /opt/relay/qwen-review --timeout 350
```

`--worker` 填远端可执行文件的绝对路径。每段路径只能用英文字母、数字、点、下划线和短横线，不能单独用 `.` 或 `..`。程序需要的参数写进启动脚本。任务超时默认 460 秒，可以设为 1 至 3,600 秒。配对时每次 SSH 请求最多等 20 秒，如果任务超时更短，就按更短的时间算。

### 移除或更换设备

如果以后不用这台设备了，可以删掉项目里的配对记录。升级了程序要重新配对时，请先确认新版本来自可信来源，再删除旧记录，重新执行 `device add`。

```sh
.agent-space/relay/relay device forget spark
```

这条命令只删当前项目里的名字。远端程序、SSH 配置、已发出的简报和收到的回复都保留。

## 指纹能告诉你什么

SSH 主机密钥由 OpenSSH 管理。配对检查要求严格核对主机密钥，关闭密钥自动更新、代理转发和端口转发。Relay 另存一份程序指纹，方便你发现配对后发生的变化。

- 指纹包含 SSH 目标、程序绝对路径、远端主机名和运行账户的 UID。
- Relay 会检查启动文件，以及同目录下已有的 `warm_worker.py` 和 `qwen_worker.py`。文件名、所有者、权限和内容摘要都算在内。

检查时，Relay 把路径从标准输入传给一段固定的 Python 脚本。脚本只读文件，不会执行复核程序。它不检查模型权重、Python 解释器、第三方依赖或其他外部文件。检查和执行之间，远端账户仍有可能改动文件。只配对你信任的主机、账户和程序。

## 遇到问题时

| 现象 | 从哪里查起 |
| --- | --- |
| 连不上，或检查失败 | 先试上面的 SSH 登录命令。再确认远端有 `python3`，启动文件有执行权限。 |
| `qwen4_model_missing`、`qwen4_tokenizer_missing` 或 `qwen4_python_missing` | 核对 **Spark 上**的模型配置、模型目录里的 `tokenizer-compat` 和装有 vLLM 的 Python 解释器。 |
| `qwen4_setup_failed` | 检查 Spark 上的 Python 和 vLLM。安装目录里已有不同的程序，或两次设置的空闲时间不同，也会停下。请先核对原有配置。 |
| 目录或文件权限不合要求 | 路径中不能有符号链接。目录和脚本须归登录账户或 root 所有，所在组和其他人不能写入。带粘滞位的 root 临时目录只能用作上级目录。脚本须是只有一个硬链接的普通文件，不能有 setuid 或 setgid 位，大小在 1 字节到 2 MiB 之间。拿不准时优先装到用户主目录。 |
| `device_name_conflict` | 同名设备用了不同的参数。先核对目标，再决定另取名字还是移除旧记录。 |
| `device_changed` | 程序、模块、权限或设备身份变了。先查明原因，确认变更可信后再重新配对。 |
| `unsafe_device_store` 或 `invalid_device_store` | 检查下面的本机目录、文件权限和 Git 忽略规则。遇到不熟悉的配置，先保留原文件。 |

配对记录保存在项目的 `.agent-space/devices.json`。Relay 创建目录时使用 `0700`，创建记录时使用 `0600`，更新时先写同目录的临时文件，再原子替换。记录里有 SSH 目标和程序路径，不存口令或密钥。

旧项目报 `unsafe_device_store` 时，可以看一下 `.agent-space/.gitignore`。如果以前用的是 `umask 0002`，同组用户可能也能写这个文件。先确认它是你自己的普通文件，只有一个硬链接，内容也只有一行 `*`。确认后，在项目根目录运行 `chmod 600 .agent-space/.gitignore`，再试一次 `device list`。Relay 不会替你改已有文件的权限。

这条规则能让 Git 忽略新文件，但管不到已经提交的文件和云盘同步。请把整个 `.agent-space/` 留在本机。需要同步简报时，另建[专用交接文件夹](folder.zh-CN.md)。
