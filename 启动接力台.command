#!/bin/zsh
set -eu
cd -- "${0:A:h}"
for runtime in python3 /opt/homebrew/bin/python3 /usr/local/bin/python3; do
  if command -v "$runtime" >/dev/null && "$runtime" -I -B -c 'import sys; sys.exit(sys.version_info < (3, 11))' 2>/dev/null; then
    exec "$runtime" -I -B local_mcp/pair.py desk --demo --open
  fi
done
print -u2 '需要 Python 3.11 或更高版本。安装后重新打开本文件即可。'
exit 1
