#!/usr/bin/env bash
cd "$(dirname "$0")"
PORT=8765
URL="http://127.0.0.1:${PORT}/index.html"
echo "已启动本地服务: ${URL}（使用期间请保持此窗口打开，按 Ctrl+C 退出）"
(sleep 1 && (open "$URL" 2>/dev/null || xdg-open "$URL" 2>/dev/null)) &
python3 -m http.server "$PORT" --bind 127.0.0.1

