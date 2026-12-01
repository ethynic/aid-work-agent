#!/bin/bash
# Activate a locally signed acceptance index using agent2's current API trust.
set -euo pipefail

stage=${1:-}
root=/var/lib/aid-runtime-releases
api=aid-agent-api2
if [[ ! "$stage" =~ ^/var/tmp/aid-agent2-release-[A-Za-z0-9]{8}$ ]] || [ ! -f "$stage/upload/index.json" ]; then
    echo '错误：agent2 发布暂存目录无效。' >&2
    exit 1
fi
if ! container=$(docker inspect --format '{{.Id}}' "$api") \
   || [ "$(docker inspect --format '{{.State.Running}}' "$container")" != true ] \
   || ! docker inspect --format '{{range .Mounts}}{{.Type}} {{.Source}} {{.Destination}} {{.RW}}{{println}}{{end}}' "$container" \
       | grep -Fx "bind $root /app/runtime-releases false" >/dev/null; then
    echo '错误：agent2 API 的 Runtime 制品只读挂载不可用。请先恢复挂载，再运行发布命令。' >&2
    exit 1
fi
image=$(docker inspect --format '{{.Image}}' "$container")

# Trust comes from the running API. Pass only the public key via stdin, never via logs or a staged file.
docker exec "$container" python -c '
import os, sys
key = os.environ.get("RUNTIME_RELEASES_ACCEPTANCE_PUBLIC_KEY")
if (os.environ.get("RUNTIME_RELEASES_ROOT") != "/app/runtime-releases" or not key
        or key == os.environ.get("RUNTIME_RELEASES_PRODUCTION_PUBLIC_KEY")):
    sys.exit("agent2 acceptance release trust is unavailable")
sys.stdout.write(key)
' | docker run --rm -i --pull=never --network none --user 0:0 --entrypoint python -w /app \
    --mount "type=bind,source=$root,target=/publication" \
    --mount "type=bind,source=$stage/upload,target=/upload,readonly" \
    --mount "type=bind,source=$stage/publish-runtime-release.py,target=/app/clients/agent-desktop/scripts/publish-runtime-release.py,readonly" \
    --mount "type=bind,source=/var/www/agent2/src,target=/app/src,readonly" \
    "$image" /app/clients/agent-desktop/scripts/publish-runtime-release.py promote-agent2 \
    --root /publication --upload /upload
