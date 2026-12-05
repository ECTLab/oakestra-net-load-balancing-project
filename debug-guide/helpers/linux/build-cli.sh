#!/usr/bin/env bash
set -euo pipefail
repo=$(cd -- "$(dirname -- "${BASH_SOURCE[0]}")/../../.." && pwd)
export PATH="/usr/local/bin:/usr/local/go/bin:$PATH"
name=${1:?Choose NodeEngine or NetManager}
if [[ -d "$repo/go_node_engine" && "$name" == NodeEngine ]];then
  module=go_node_engine
elif [[ -d "$repo/node-net-manager" && "$name" == NetManager ]];then
  module=node-net-manager
else
  echo 'CLI does not belong to this project' >&2;exit 2
fi
mkdir -p "$repo/debug-guide/.runtime"
cd "$repo/$module"
go build -gcflags="all=-N -l" -o "$repo/debug-guide/.runtime/$name-cli" .
