#!/usr/bin/env bash
set -euo pipefail
repo=$(cd -- "$(dirname -- "${BASH_SOURCE[0]}")/../../.." && pwd)
mode=${1:-debug}
[[ "$mode" == debug || "$mode" == release ]] || { echo 'Choose debug or release' >&2; exit 2; }
mkdir -p "$repo/debug-guide/.runtime"
export GOWORK=off
cd "$repo/debug-guide/examples/go-demo"
flags=()
if [[ "$mode" == debug ]]; then flags+=('-gcflags=all=-N -l'); fi
/usr/local/bin/go build "${flags[@]}" -o "$repo/debug-guide/.runtime/go-demo-$mode" .
