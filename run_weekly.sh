#!/bin/zsh
set -euo pipefail

PROJECT_DIR="$(cd "$(dirname "$0")" && pwd)"
cd "$PROJECT_DIR"

echo "=========================================="
echo " A股行业与指数估值周报 - 自动更新任务"
echo " 运行时间: $(date '+%Y-%m-%d %H:%M:%S')"
echo "=========================================="

PYTHON_BIN="$PROJECT_DIR/.venv/bin/python"
if [ ! -x "$PYTHON_BIN" ]; then
  PYTHON_BIN="python3"
fi

"$PYTHON_BIN" fetch_data.py
"$PYTHON_BIN" generate_report.py

echo ""
echo "✅ 全部产出已更新至: $PROJECT_DIR/output/ 与 $PROJECT_DIR/docs/"
