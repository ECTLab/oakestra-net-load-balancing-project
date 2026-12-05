#!/usr/bin/env bash
set -euo pipefail
repo=$(cd -- "$(dirname -- "${BASH_SOURCE[0]}")/../../.." && pwd)
export PATH="/usr/local/bin:/usr/local/go/bin:$PATH"
output="$repo/debug-guide/.runtime"
flags=(-gcflags='all=-N -l')
if [[ "${2:-debug}" == release ]]; then output="$output/release"; flags=(); fi
mkdir -p "$output"
case "${1:-}" in
  NetManager) cd "$repo/node-net-manager"; CGO_ENABLED=0 go build "${flags[@]}" -o "$output/NetManager" . ;;
  nodeengined)
    cd "$repo/go_node_engine"
    CGO_ENABLED=0 go build "${flags[@]}" -o "$output/nodeengined" ./internal/daemon
    if [[ "${2:-debug}" == release ]];then CGO_ENABLED=0 go build -o "$output/NodeEngine" .;fi
    ;;
  *) echo 'Choose NetManager or nodeengined' >&2; exit 2 ;;
esac
