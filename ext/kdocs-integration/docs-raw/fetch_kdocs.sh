#!/usr/bin/env bash
set -u
BASE="https://developer.kdocs.cn"
OUT="C:/Users/Ric/WorkBuddy/2026-11-30-16-25-34/kdocs-integration/docs-official-kdocs"
RAW="C:/Users/Ric/WorkBuddy/2026-11-30-16-25-34/kdocs-integration/docs-raw"
PY="C:/Users/Ric/.workbuddy/binaries/python/versions/3.13.12/python.exe"
mkdir -p "$OUT"

PAGES=(
"01-web-authorization|/common/authorization/web.html"
"02-create-application|/isp/access/create_application.html"
"03-api-description|/server/guide/api.html"
"04-api-overview|/server/guide/api-overview.html"
"05-permission-scope|/server/guide/permission.html"
"06-error-code|/server/guide/error.html"
"07-example-personal-files|/server/example/personal-files.html"
)

ok=0; fail=0
for entry in "${PAGES[@]}"; do
  name="${entry%%|*}"; path="${entry#*|}"
  url="$BASE$path"
  code=$(curl -s -L -w "%{http_code}" -o "$RAW/k_$name.html" "$url")
  if [ "$code" != "200" ]; then echo "FAIL($code) $name $url"; fail=$((fail+1)); continue; fi
  "$PY" "$RAW/html2md.py" "$RAW/k_$name.html" "$OUT/$name.md" && echo "OK $name" && ok=$((ok+1)) || { echo "CONV_FAIL $name"; fail=$((fail+1)); }
done
echo "DONE ok=$ok fail=$fail"
