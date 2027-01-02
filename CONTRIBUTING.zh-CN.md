# 参与 Relay 开发

[English](CONTRIBUTING.md) · **简体中文** · [Relay 首页](README.zh-CN.md)

欢迎提问题、补测试，或者把文档里没讲清楚的地方改明白。发现安全漏洞请先看[怎么私下报告](SECURITY.zh-CN.md#报告安全问题)。

## 在本机跑测试

在 macOS 或 Linux 上准备 Python 3.11 或更高版本。进入 Relay 源码里有 `pyproject.toml` 的目录。Relay 运行时只用标准库，开发时还需要 pytest 和 Ruff。

```sh
python3 -m venv .venv
. .venv/bin/activate
python -m pip install -e '.[dev]'
python -B -m pytest -q -rs -p no:cacheprovider
ruff check --no-cache install.py local_mcp scripts tests examples
relay-space --help
```

如果环境里已经有 pytest 和 Ruff，可以直接跑测试。没安装 `relay-space` 也可以用 `python3 -IB local_mcp/pair.py --help` 查看命令。

测试会建临时工作区。有几项需要在本机监听端口或创建 Unix 套接字。遇到跳过的用例，请在提交说明中列出来，发版前换到允许这些操作的环境再跑一次。

改动派发、同步或 Agent Council 时，可以按源码里的 `formal/README.zh-CN.md` 离线跑一遍 TLA+ 检查。平时用 Relay 或跑 pytest 都不用装 Java。

## 提交改动前

1. 说清楚原来哪里不好用。最好给一个别人照着就能复现的例子。
2. 新增的连接方式默认关闭。检查任务权限、撤销和版本核对是否照常生效，回复仍要跟原任务分开存。测试请用虚构数据和模拟服务，别依赖个人云盘或真实模型账号。
3. 除了正常流程，也测一下出错时会怎样。改到交接逻辑时，尤其要试试简报已过期、重复回信和越权写入。
4. 同步修改中英文指南和[更新记录](CHANGELOG.zh-CN.md)。英文用 `.md`，简体中文用 `.zh-CN.md`。除了语言切换入口，链接都指向同一种语言。新增文件要登记在 `scripts/package_relay.py`，安装到项目里的文件还要登记在 `install.py`。别忘了检查旧版安装能否继续自检。
5. 在 Pull Request 里写明跑过哪些命令、结果如何、还有哪些情况没验证。只提交你有权按 [MIT 许可证](LICENSE)分享的内容。

## 提交邮箱和 CI

第一次提交前，在本机分别运行 `git var GIT_AUTHOR_IDENT` 和 `git var GIT_COMMITTER_IDENT`，看看 Git 会写入哪个邮箱。想隐藏个人邮箱，可以从 [GitHub 邮箱设置](https://github.com/settings/emails)复制自己的 noreply 地址，把它填进 `git config --local user.email "YOUR_NOREPLY_ADDRESS"`。别把检查结果贴到公开讨论里。

如果你在这次清理提交历史前就克隆了 Relay，请把旧副本留在私有目录，另找一个目录重新克隆，只把需要保留的改动核对后移过去。直接合并旧分支会把清理过的记录带回来。

工作流里的 Action 要用官方仓库的完整提交编号，旁边注释对应的版本号。保留只读权限，检出代码后不要保存凭据。

## 私有仓库转为公开之前

- 查一下早期 Actions 运行记录和日志里还有没有指向旧提交的链接。[仓库转为公开时，GitHub 也会公开这些记录](https://docs.github.com/en/repositories/managing-your-repositorys-settings-and-features/managing-repository-settings/setting-repository-visibility)。如果这些内容必须保密，先征得仓库所有者同意，再用新仓库发布清理过的版本。
- 确认准备发布的提交在各个测试环境下都通过了。仓库一旦支持，就核实分支保护、密钥扫描、推送保护和私密漏洞报告是否生效。

- 扫描所有分支和标签的完整历史，解开每个发行包也查一遍。留意密钥和个人信息，别把原文写进报告或日志。旧提交里也有作者和提交者的邮箱，请先确认本人同意公开。
- 核对谁能批准合并、合并前必须通过哪些 CI 检查。还要检查外部 Pull Request 触发的工作流有哪些权限、能读取哪些密钥。

## 检查发行包

下面的命令会在临时目录里生成离线安装包、运行包和源码包，再解开源码包单独跑一遍测试。

```sh
out=$(mktemp -d)
python3 -IB scripts/package_relay.py --installer --output "$out/Relay.pyz"
python3 -IB scripts/package_relay.py --output "$out/Relay.zip"
python3 -IB scripts/package_relay.py --source --output "$out/Relay-source.zip"
python3 -m zipfile -l "$out/Relay-source.zip"
python3 -m zipfile -e "$out/Relay-source.zip" "$out"
(cd "$out/Relay" && python -B -m pytest -q -rs -p no:cacheprovider)
```

打版本标签前，在 Linux 和 macOS 上都试一次。解开运行包，确认桌面页面能打开。再用离线安装包找个空项目，试试安装和卸载。

三个包都要检查文件名、文件内容和 MIT 许可证。打包脚本会拦截一些常见的凭据格式，私人信息还得自己再看一遍。发版时给实际测过的文件附上校验值。
