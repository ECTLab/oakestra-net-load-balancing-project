#!/usr/bin/env bash
set -euo pipefail
guide=$(cd -- "$(dirname -- "${BASH_SOURCE[0]}")/.." && pwd)
session=${OAK_LOAD_SESSION:-oak-load}
[[ "$session" =~ ^[a-zA-Z0-9_-]+$ ]] || { echo 'Invalid session name' >&2; exit 2; }
action=${1:-help}
if (( $# )); then shift; fi
case "$action" in
  start)
    command -v tmux >/dev/null
    if tmux has-session -t "=$session" 2>/dev/null; then
      echo "Session $session already exists; attach or stop it first" >&2; exit 1
    fi
    folder="$guide/.runtime/load-$(date -u +%Y%m%dT%H%M%SZ)-$$"
    mkdir -p "$folder"
    runner="$folder/run.sh"
    printf '#!/usr/bin/env bash\n' > "$runner"
    printf '%q ' python3 -u "$guide/scripts/http-load.py" "$@" --output "$folder" >> "$runner"
    printf '> %q 2>&1\nprintf "Results: %%s\\n" %q\nexec sleep infinity\n' "$folder/run.log" "$folder" >> "$runner"
    tmux new-session -d -s "$session" "bash $(printf '%q' "$runner")"
    printf 'Session: %s\nResults: %s\nAttach: bash %s/scripts/load.sh attach\n' "$session" "$folder" "$guide"
    ;;
  attach) exec tmux attach-session -t "=$session" ;;
  status) tmux list-panes -t "=$session" -F '#{session_name} #{pane_current_command}'; tmux capture-pane -pt "$session:0.0" -S -20 ;;
  stop)
    tmux send-keys -t "$session:0.0" C-c
    sleep 2
    tmux kill-session -t "=$session" 2>/dev/null || true
    ;;
  *) echo 'load.sh start --url URL [--rps 5 --seconds 60 --concurrency 4 --timeout 10]'; echo 'load.sh attach|status|stop' ;;
esac
