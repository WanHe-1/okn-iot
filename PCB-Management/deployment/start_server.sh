#!/usr/bin/env bash
# ===========================================================================
# PCB 传感器监控 · 后端启动脚本（Linux / macOS）
#
# 用法：
#   ./deployment/start_server.sh
#   PCB_BIND_HOST=0.0.0.0 PCB_PORT=8000 ./deployment/start_server.sh
#
# 环境变量文件：
#   优先加载 PCB_ENV_FILE 指定的文件；否则加载 deployment/server.env；
#   再否则加载 /etc/pcb-server/server.env（systemd 部署时可省略，由 systemd 注入）。
#   文件中出现的同名配置会覆盖当前 shell 已有的变量。
#
# 脚本会先执行数据库迁移和 collectstatic，再用 waitress 监听 0.0.0.0:8000，
# 让同一局域网中的电脑可以通过 http://<服务器 IP>:8000/ 访问 Web 页面。
# ===========================================================================
set -euo pipefail

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
PROJECT_DIR="$(cd "$SCRIPT_DIR/.." && pwd)"
BACKEND_DIR="$PROJECT_DIR/backend"
PYTHON="${PYTHON:-$BACKEND_DIR/.venv/bin/python}"
BIND_HOST="${PCB_BIND_HOST:-0.0.0.0}"
BIND_PORT="${PCB_PORT:-8000}"

load_env_file() {
  local file="$1"
  if [[ -f "$file" ]]; then
    echo "Loading environment from $file"
    set -a
    # shellcheck disable=SC1090
    . "$file"
    set +a
  fi
}

if [[ -n "${PCB_ENV_FILE:-}" ]]; then
  load_env_file "$PCB_ENV_FILE"
elif [[ -f "$SCRIPT_DIR/server.env" ]]; then
  load_env_file "$SCRIPT_DIR/server.env"
elif [[ -f /etc/pcb-server/server.env ]]; then
  load_env_file /etc/pcb-server/server.env
fi

# 正式启动默认关闭 DEBUG；需要调试时把 env 文件中的 DJANGO_DEBUG 改为 true，
# 或在不使用 env 文件时 export DJANGO_DEBUG=true。
export DJANGO_DEBUG="${DJANGO_DEBUG:-false}"

if [[ ! -x "$PYTHON" ]]; then
  echo "未找到 Python 虚拟环境：$PYTHON" >&2
  echo "请先执行：" >&2
  echo "  cd \"$BACKEND_DIR\" && python3 -m venv .venv && .venv/bin/pip install -r requirements.txt" >&2
  exit 1
fi

cd "$BACKEND_DIR"

"$PYTHON" manage.py migrate --noinput
"$PYTHON" manage.py collectstatic --noinput --verbosity 0

echo "Starting PCB Sensor Monitor on http://${BIND_HOST}:${BIND_PORT}/ (DJANGO_DEBUG=${DJANGO_DEBUG})"
exec "$PYTHON" -m waitress --listen="${BIND_HOST}:${BIND_PORT}" config.wsgi:application
