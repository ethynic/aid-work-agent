#!/usr/bin/env bash
set -u
BASE="https://365.kdocs.cn/3rd/open/documents/app-integration-dev"
OUT="C:/Users/Ric/WorkBuddy/2026-11-30-16-25-34/kdocs-integration/docs-official"
RAW="C:/Users/Ric/WorkBuddy/2026-11-30-16-25-34/kdocs-integration/docs-raw"
EXTRACT="$(cat "$RAW/extract.js")"
PY="C:/Users/Ric/.workbuddy/binaries/python/versions/3.13.12/python.exe"
mkdir -p "$OUT"

PAGES=(
"01-become-developer|guide/developer"
"02-self-app-summary|guide/self-app/summary"
"10-wps365-introduce|wps365/server/introduce"
"11-api-call-flow|wps365/server/api-description/flow"
"12-errorcode|wps365/server/api-description/errorcode"
"13-noun-description|wps365/server/api-description/noun-description"
"14-signature-wps-3|wps365/server/api-description/signature-description-wps-3"
"20-authz-summary|wps365/server/certification-authorization/summary"
"21-user-authz-flow|wps365/server/certification-authorization/user-authorization/flow"
"22-user-info|wps365/server/certification-authorization/user-authorization/user-info"
"23-self-app-authz-flow|wps365/server/certification-authorization/app-authorization/self-authorization-flow"
"24-get-user-access-token|wps365/server/certification-authorization/get-token/get-user-access-token"
"25-refresh-user-access-token|wps365/server/certification-authorization/get-token/refresh-user-access-token"
"26-selfapp-tenant-access-token|wps365/server/certification-authorization/get-token/selfapp-tenant-access-token"
"30-yundoc-introduce|wps365/server/yundoc/introduce"
"31-drive-authorized-list|wps365/server/yundoc/drive/get_authorized_drives"
"32-drive-list|wps365/server/yundoc/drive/list_drives"
"33-file-list|wps365/server/yundoc/file/list_file"
"34-file-info|wps365/server/yundoc/file/get_file"
"35-file-batch-info|wps365/server/yundoc/file/batch_get_file"
"36-file-download|wps365/server/yundoc/file/download"
"37-file-content-extract|wps365/server/yundoc/file/get_file_content"
"38-file-search|wps365/server/yundoc/file/search_files"
"39-file-path|wps365/server/yundoc/file/get_file_path"
"40-file-version-list|wps365/server/yundoc/file-version/list_versions"
"41-file-version-get|wps365/server/yundoc/file-version/get_version"
"42-doclib-list|wps365/server/yundoc/teams-doclib/list_doclibs"
"43-doclib-get|wps365/server/yundoc/teams-doclib/get_doclib"
"44-file-download-directly|wps365/server/yundoc/file/get_file_directly"
)

ok=0; fail=0
for entry in "${PAGES[@]}"; do
  name="${entry%%|*}"; slug="${entry#*|}"
  url="$BASE/$slug"
  agent-browser open "$url" >/dev/null 2>&1
  agent-browser wait --load networkidle >/dev/null 2>&1
  agent-browser eval "$EXTRACT" > "$RAW/$name.raw" 2>&1
  "$PY" -c "
import json,sys
p=sys.argv[1]
s=open(p,encoding='utf-8').read().strip()
try:
    s=json.loads(s)
except Exception:
    pass
out=sys.argv[2]
if s.startswith('NO_CONTENT'):
    print('EMPTY $name'); sys.exit(2)
open(out,'w',encoding='utf-8').write(s)
print('OK $name')
" "$RAW/$name.raw" "$OUT/$name.md"
  rc=$?
  if [ $rc -eq 0 ]; then ok=$((ok+1)); else fail=$((fail+1)); fi
done
echo "DONE ok=$ok fail=$fail"
