#!/usr/bin/env bash
cd "$(dirname "$0")" || exit 1

PORT=8765
while python3 -c "import socket, sys; s=socket.socket(); sys.exit(0 if s.connect_ex(('127.0.0.1', $PORT))==0 else 1)" 2>/dev/null; do
  PORT=$((PORT + 1))
done

URL="http://127.0.0.1:${PORT}/index.html"
echo "已启动本地服务: ${URL}"
echo "使用期间请保持此窗口打开，按 Ctrl+C 退出"
(sleep 1 && (open "$URL" 2>/dev/null || xdg-open "$URL" 2>/dev/null)) &
python3 -m http.server "$PORT" --bind 127.0.0.1

echo ""
echo "服务已停止，按回车键关闭窗口..."
read -r

