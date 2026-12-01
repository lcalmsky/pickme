#!/usr/bin/env bash
set -uo pipefail

NOTIFIERS_DIR="${PICKME_NOTIFIERS_DIR:-$HOME/.config/pickme/notifiers}"

usage() {
  printf 'usage: %s --name <name> --dir <dir> (--url <url> --pin <pin> | --file <path>) --role <role>\n' "${0##*/}" >&2
  exit 2
}

last_line() {
  printf '%s' "$1" | grep -v '^[[:space:]]*$' | tail -n 1
}

log_skip() { printf 'skip: %s %s\n' "$1" "$2" >&2; }

name=""
dir=""
url=""
pin=""
file=""
role=""

while (( $# > 0 )); do
  case "$1" in
    --name) (( $# >= 2 )) || usage; name=$2; shift 2 ;;
    --dir) (( $# >= 2 )) || usage; dir=$2; shift 2 ;;
    --url) (( $# >= 2 )) || usage; url=$2; shift 2 ;;
    --pin) (( $# >= 2 )) || usage; pin=$2; shift 2 ;;
    --file) (( $# >= 2 )) || usage; file=$2; shift 2 ;;
    --role) (( $# >= 2 )) || usage; role=$2; shift 2 ;;
    *) usage ;;
  esac
done

[[ -n "$name" && -n "$dir" && -n "$role" ]] || usage
[[ -n "$url" || -n "$file" ]] || usage
if [[ -n "$url" ]]; then
  [[ -n "$pin" ]] || usage
fi

# 알림기는 파일명 정렬 순서대로 시도한다. 마지막 줄이 notified: 이면 거기서 멈춘다.
notifiers=()
if [[ -d "$NOTIFIERS_DIR" ]]; then
  for entry in "$NOTIFIERS_DIR"/*; do
    [[ -f "$entry" && -x "$entry" ]] && notifiers+=("$entry")
  done
fi

notifier_args=(--name "$name" --dir "$dir")
[[ -n "$url" ]] && notifier_args+=(--url "$url" --pin "$pin")
[[ -n "$file" ]] && notifier_args+=(--file "$file")
notifier_args+=(--role "$role")

if (( ${#notifiers[@]} > 0 )); then
  err_file=$(mktemp)
  for notifier in "${notifiers[@]}"; do
    : > "$err_file"
    out=$("$notifier" "${notifier_args[@]}" 2>"$err_file")
    rc=$?
    line=$(last_line "$out")
    if (( rc == 0 )) && [[ "$line" == notified:* ]]; then
      printf 'notified: %s %s\n' "$notifier" "${line#notified: }"
      rm -f "$err_file"
      exit 0
    fi
    err_text=$(cat "$err_file")
    reason=$(last_line "$out")
    [[ "$reason" == skip:* ]] || reason=$(last_line "$err_text")
    if [[ "$reason" == skip:* ]]; then
      reason=${reason#skip: }
    else
      reason=$(printf '%s' "$out" | head -n 1)
      [[ -n "$reason" ]] || reason=$(printf '%s' "$err_text" | head -n 1)
      [[ -n "$reason" ]] || reason="no output"
    fi
    log_skip "notifier:${notifier##*/}" "$reason"
  done
  rm -f "$err_file"
fi

printf 'notify: none\n'
exit 3
