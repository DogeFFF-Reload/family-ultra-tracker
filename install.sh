#!/usr/bin/env bash
# Install Family Ultra Tracker on macOS / Linux.
#   ./install.sh                                   # 粘贴车主发来的邀请码即可
#   ./install.sh --invite FUT1.xxxx                # 同上
#   FUT_INVITE=FUT1.xxxx ./install.sh              # 一行安装命令用的方式
#   ./install.sh --member 张三 --endpoint https://script.google.com/macros/s/XXX/exec   # 旧方式：再输入密钥
#   ./install.sh ... --no-quota                    # 本机不读取官方额度
set -euo pipefail

INVITE="${FUT_INVITE:-}" MEMBER="" ENDPOINT="" EXTRA=()
while [ $# -gt 0 ]; do
  case "$1" in
    --invite) INVITE="$2"; shift 2 ;;
    --member) MEMBER="$2"; shift 2 ;;
    --endpoint) ENDPOINT="$2"; shift 2 ;;
    --owner|--no-schedule|--no-quota|--no-statusline) EXTRA+=("$1"); shift ;;
    --device|--harness-dir) EXTRA+=("$1" "$2"); shift 2 ;;
    *) echo "未知参数：$1" >&2; exit 1 ;;
  esac
done
[ -z "${FUT_NO_SCHEDULE:-}" ] || EXTRA+=("--no-schedule")

# prompts must read the keyboard even when this script itself arrives through a pipe
TTY=/dev/tty
ask() { local __v; read -r -p "$1" __v <"$TTY"; printf '%s' "$__v"; }

find_python() {
  for c in python3 python; do
    if command -v "$c" >/dev/null 2>&1 && "$c" -c 'import sys; sys.exit(0 if sys.version_info >= (3, 8) else 1)' >/dev/null 2>&1; then
      "$c" -c 'import sys; print(sys.executable)'
      return 0
    fi
  done
  return 1
}

PYTHON="$(find_python || true)"
if [ -z "$PYTHON" ] && [ "$(uname -s)" = "Darwin" ] && [ -z "${FUT_NO_PYTHON_INSTALL:-}" ]; then
  echo "没有找到 Python。正在请求安装苹果的“命令行开发者工具”（自带 Python）。"
  echo "如果弹出窗口，请点“安装”并同意协议；装好后这里会自动继续（一般 5-15 分钟）。"
  xcode-select --install >/dev/null 2>&1 || true
  for _ in $(seq 1 180); do
    sleep 10
    PYTHON="$(find_python || true)"
    [ -n "$PYTHON" ] && break
  done
fi
if [ -z "$PYTHON" ]; then
  echo "没有找到 Python 3.8+。macOS 请运行 xcode-select --install；Linux 请用系统的包管理器安装 python3。装好后重新运行。" >&2
  exit 1
fi
echo "使用 Python：$PYTHON"

HERE="$(cd "$(dirname "$0")" && pwd)"
FUT="$HERE/plugin/scripts/fut.py"
if [ -z "$INVITE" ] && [ -z "$MEMBER" ] && [ -z "$ENDPOINT" ]; then
  INVITE="$(ask '请粘贴车主发给你的邀请码（FUT1. 开头），然后按回车：')"
fi

set +e
echo "正在安装插件并自检……"
if [ -n "$INVITE" ]; then
  printf '%s\n' "$INVITE" | PYTHONIOENCODING=utf-8 "$PYTHON" "$FUT" install --invite-stdin --pretty ${EXTRA[@]+"${EXTRA[@]}"}
  CODE=$?
else
  [ -n "$MEMBER" ] || MEMBER="$(ask '成员名（和车主表格里的名字一模一样）：')"
  [ -n "$ENDPOINT" ] || ENDPOINT="$(ask '接口地址（https://script.google.com/macros/s/.../exec）：')"
  read -r -s -p "密钥（输入时不显示）：" KEY <"$TTY"; echo
  if [ -z "$MEMBER" ] || [ -z "$ENDPOINT" ] || [ -z "$KEY" ]; then
    echo "成员名、接口地址、密钥都不能为空" >&2; exit 1
  fi
  printf '%s\n' "$KEY" | PYTHONIOENCODING=utf-8 "$PYTHON" "$FUT" install \
    --member "$MEMBER" --endpoint "$ENDPOINT" --key-stdin --pretty ${EXTRA[@]+"${EXTRA[@]}"}
  CODE=$?
  unset KEY
fi
set -e
unset INVITE
echo
if [ $CODE -eq 0 ]; then
  echo "安装完成！请重新打开 Antigravity，用它聊一句，几分钟后车主的表格里就能看到你的数据。"
else
  echo "安装没有完成，请把上面的内容截图发给车主。"
fi
exit $CODE
