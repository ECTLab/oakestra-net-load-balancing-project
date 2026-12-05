#!/usr/bin/env bash
set -euo pipefail
repo=$(cd -- "$(dirname -- "${BASH_SOURCE[0]}")/../../.." && pwd)
export PATH="/usr/local/bin:/usr/local/go/bin:$PATH"
export GOMAXPROCS=${GOMAXPROCS:-2}
mkdir -p "$repo/debug-guide/.runtime"
role=$(PYTHONPATH="$repo/debug-guide/helpers/linux" python3 -c 'import socket;from lab_config import load_servers;print(next(h["role"] for h in load_servers() if h["hostname"].lower()==socket.gethostname().lower()))')
if [[ "$role" == loadgen ]];then echo "Load-generator editor uses system Python; no Go tools required";exit 0;fi
if [[ -d "$repo/go_node_engine" ]]; then
  mods=(go_node_engine scheduler)
  if [[ -f "$repo/csi/hostpath/go.mod" ]];then mods+=(csi/hostpath);fi
else
  mods=(node-net-manager)
fi
work="$repo/debug-guide/.runtime/go.work"
printf 'go 1.26.0\n\nuse (\n' > "$work"
for module in "${mods[@]}";do printf '  %s\n' "$repo/$module" >> "$work";done
printf ')\n' >> "$work"
if ! command -v gopls >/dev/null;then GOBIN=/usr/local/bin go install golang.org/x/tools/gopls@latest;fi
echo 'Go language server and module workspace ready'

# Python services run in containers. These isolated host environments are only
# for VS Code completion, imports and tests, never for production startup.
if [[ "$role" != root && "$role" != cluster ]];then exit 0;fi
tools="$HOME/.cache/oakestra-debug/bin"
mkdir -p "$tools"
uv="$tools/uv"
if [[ ! -x "$uv" ]];then
  image=oakdev/system_manager:debug
  if [[ "$role" == cluster ]];then image=oakdev/cluster_manager:debug;fi
  temporary=$(docker create --label oak.editor.bootstrap=true "$image")
  trap 'docker rm -v "$temporary" >/dev/null 2>&1 || true' EXIT
  docker cp "$temporary:/opt/oak-debugpy/bin/uv" "$uv"
  chmod 755 "$uv"
  docker rm -v "$temporary" >/dev/null
  trap - EXIT
fi
"$uv" python install 3.10
if [[ -f "$repo/uv.lock" ]];then
  cd "$repo"
  "$uv" sync --frozen --all-packages --python 3.10
  for dir in resource-abstractor root_orchestrator/jwt-generator addons_engine/addons-manager addons_engine/addons-monitor addons_marketplace/marketplace-manager;do
    "$uv" venv --python 3.10 "$repo/$dir/.venv"
    "$uv" pip install --python "$repo/$dir/.venv/bin/python" -r "$repo/$dir/requirements.txt"
  done
else
  venv="$repo/debug-guide/.runtime/editor-venv"
  "$uv" venv --python 3.10 "$venv"
  "$uv" pip install --python "$venv/bin/python" -r "$repo/root-service-manager/service-manager/requirements.txt" -r "$repo/cluster-service-manager/service-manager/requirements.txt"
fi
echo 'Python editor environments ready; runtime container dependencies are unchanged'
