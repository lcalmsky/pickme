#!/usr/bin/env bash
set -uo pipefail

here=$(cd "$(dirname "$0")" && pwd)
NOTIFY="$here/notify.sh"

tmp=$(mktemp -d)
tmp=$(cd "$tmp" && pwd)
trap 'rm -rf "$tmp"' EXIT

export CALL_LOG="$tmp/calls.log"
export PICKME_NOTIFIERS_DIR="$tmp/notifiers"

mkdir -p "$PICKME_NOTIFIERS_DIR"

cat > "$PICKME_NOTIFIERS_DIR/10-first.sh" <<'SH'
#!/usr/bin/env bash
printf 'first %s\n' "$*" >> "$CALL_LOG"
[[ -n "${FIRST_OUT:-}" ]] && printf '%s\n' "$FIRST_OUT"
[[ -n "${FIRST_ERR:-}" ]] && printf '%s\n' "$FIRST_ERR" >&2
exit "${FIRST_RC:-0}"
SH

cat > "$PICKME_NOTIFIERS_DIR/20-second.sh" <<'SH'
#!/usr/bin/env bash
printf 'second %s\n' "$*" >> "$CALL_LOG"
[[ -n "${SECOND_OUT:-}" ]] && printf '%s\n' "$SECOND_OUT"
exit "${SECOND_RC:-0}"
SH

chmod +x "$PICKME_NOTIFIERS_DIR"/*.sh

NAME=demo-signup-revamp
STATE="$tmp/state"
URL="https://artifact.example/page/1"
PIN=1234
OUT="$tmp/out"; ERR="$tmp/err"; RC=0
pass=0; fail=0; CASE_STATUS=0; CASE_DESC=""

reset_stub_env() {
  unset FIRST_OUT FIRST_ERR FIRST_RC SECOND_OUT SECOND_RC
  export PICKME_NOTIFIERS_DIR="$tmp/notifiers"
  export FIRST_OUT='notified: slack-dm C123 1.0'
  export FIRST_RC=0
  export SECOND_OUT='notified: second-where 2.0'
  export SECOND_RC=0
}

run() {
  : > "$CALL_LOG"
  ( exec "$NOTIFY" --name "$NAME" --dir "$STATE" --url "$URL" --pin "$PIN" --role requester "$@" ) >"$OUT" 2>"$ERR"
  RC=$?
}

start_case() { CASE_STATUS=0; CASE_DESC=$1; reset_stub_env; }
end_case() {
  if (( CASE_STATUS == 0 )); then
    printf 'PASS %s\n' "$CASE_DESC"
    pass=$(( pass + 1 ))
  else
    printf 'FAIL %s\n' "$CASE_DESC"
    fail=$(( fail + 1 ))
  fi
}

expect_exit() {
  if [[ "$RC" == "$1" ]]; then return 0; fi
  printf '    exit: got %s want %s\n' "$RC" "$1"
  CASE_STATUS=1
}

expect_stdout() {
  if grep -qxF -- "$1" "$OUT"; then return 0; fi
  printf '    stdout missing line: %s\n' "$1"
  CASE_STATUS=1
}

expect_stderr_contains() {
  if grep -qF -- "$1" "$ERR"; then return 0; fi
  printf '    stderr missing text: %s\n' "$1"
  CASE_STATUS=1
}

expect_call() {
  if grep -q -- "$1" "$CALL_LOG"; then return 0; fi
  printf '    expected call matching: %s\n' "$1"
  CASE_STATUS=1
}

expect_no_call() {
  if grep -q -- "$1" "$CALL_LOG"; then
    printf '    unexpected call matching: %s\n' "$1"
    CASE_STATUS=1
  fi
}

start_case "1: the first notifier delivers and the rest are skipped"
run
expect_exit 0
expect_stdout "notified: $PICKME_NOTIFIERS_DIR/10-first.sh slack-dm C123 1.0"
expect_call '^first '
expect_no_call '^second '
end_case

start_case "2: the notifier receives every argument"
run
expect_call "^first --name $NAME --dir $STATE --url $URL --pin $PIN --role requester$"
end_case

start_case "3: a skip falls through to the next notifier"
export FIRST_RC=1
export FIRST_OUT='skip: no slack token'
run
expect_exit 0
expect_stdout "notified: $PICKME_NOTIFIERS_DIR/20-second.sh second-where 2.0"
expect_stderr_contains 'skip: notifier:10-first.sh no slack token'
expect_call '^second '
end_case

start_case "4: a non-zero exit without a skip line falls through with its first line"
export FIRST_RC=1
export FIRST_OUT='boom happened'
run
expect_exit 0
expect_stderr_contains 'skip: notifier:10-first.sh boom happened'
end_case

start_case "5: a notified line with a non-zero exit is not a success"
export FIRST_RC=1
run
expect_exit 0
expect_stdout "notified: $PICKME_NOTIFIERS_DIR/20-second.sh second-where 2.0"
expect_stderr_contains 'skip: notifier:10-first.sh notified: slack-dm C123 1.0'
end_case

start_case "6: no notifier directory ends with notify: none"
export PICKME_NOTIFIERS_DIR="$tmp/no-such-notifiers"
run
expect_exit 3
expect_stdout 'notify: none'
end_case

start_case "7: an empty notifier directory ends with notify: none"
export PICKME_NOTIFIERS_DIR="$tmp/empty-notifiers"
mkdir -p "$PICKME_NOTIFIERS_DIR"
run
expect_exit 3
expect_stdout 'notify: none'
end_case

start_case "8: every notifier skipping ends with notify: none"
export FIRST_RC=1
export SECOND_RC=1
export SECOND_OUT='skip: not configured'
run
expect_exit 3
expect_stdout 'notify: none'
expect_stderr_contains 'skip: notifier:10-first.sh notified: slack-dm C123 1.0'
expect_stderr_contains 'skip: notifier:20-second.sh not configured'
end_case

start_case "9: a missing required argument exits two"
( exec "$NOTIFY" --name "$NAME" --dir "$STATE" --url "$URL" --pin "$PIN" ) >"$OUT" 2>"$ERR"
RC=$?
expect_exit 2
end_case

start_case "10: --file is passed to the notifier and needs no pin"
FILE="$STATE/page-requester-remote.html"
: > "$CALL_LOG"
( exec "$NOTIFY" --name "$NAME" --dir "$STATE" --file "$FILE" --role requester ) >"$OUT" 2>"$ERR"
RC=$?
expect_exit 0
expect_stdout "notified: $PICKME_NOTIFIERS_DIR/10-first.sh slack-dm C123 1.0"
expect_call "^first --name $NAME --dir $STATE --file $FILE --role requester$"
end_case

start_case "11: neither --url nor --file is a usage error"
( exec "$NOTIFY" --name "$NAME" --dir "$STATE" --role requester ) >"$OUT" 2>"$ERR"
RC=$?
expect_exit 2
expect_stderr_contains 'usage:'
end_case

printf '\n%s passed, %s failed\n' "$pass" "$fail"
(( fail == 0 ))
