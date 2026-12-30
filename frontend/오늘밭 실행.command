#!/bin/zsh
set -e
cd "${0:A:h}"
export PATH="$PATH:/opt/homebrew/bin:/usr/local/bin"
if curl -fsS --max-time 2 http://localhost:5186/ 2>/dev/null | grep -q '<title>오늘밭 AI'; then
  open http://localhost:5186/
  exit 0
fi
if ! command -v npm >/dev/null; then
  print 'Node.js와 npm이 필요합니다. README.md의 실행 방법을 확인하세요.'
  exit 1
fi
[[ -x node_modules/.bin/vite ]] || npm ci --no-audit --no-fund
print '오늘밭 AI를 시작합니다. 이 창에서 Control+C를 누르면 종료됩니다.'
exec npm run dev -- --open
