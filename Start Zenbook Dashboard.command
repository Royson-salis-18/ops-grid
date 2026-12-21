#!/bin/bash
set -u

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
if [ -f "$SCRIPT_DIR/.env" ]; then
  # shellcheck disable=SC1091
  source "$SCRIPT_DIR/.env"
fi

ZENBOOK_USER="${ZENBOOK_USER:-user}"
ZENBOOK_HOST="${ZENBOOK_HOST:-192.168.1.10}"
ZENBOOK="${ZENBOOK_USER}@${ZENBOOK_HOST}"
ZENBOOK_PASS="${ZENBOOK_PASS:-}"
ZENBOOK_DIR="${ZENBOOK_DIR:-/home/${ZENBOOK_USER}/dashboard}"
ZENBOOK_PORT="${ZENBOOK_PORT:-8000}"
MAC_PORT="${MAC_PORT:-8001}"

MAC_IP=$(ipconfig getifaddr en0 2>/dev/null || ipconfig getifaddr en1 2>/dev/null || echo "127.0.0.1")
DASHBOARD_URL="http://${ZENBOOK_HOST}:${ZENBOOK_PORT}/"
MAC_STATS_URL="http://${MAC_IP}:${MAC_PORT}/stats.json"
ZENBOOK_STATS_URL="http://${ZENBOOK_HOST}:${ZENBOOK_PORT}/stats.json"
MAC_STATS_DIR="$SCRIPT_DIR"

pause_on_error() {
  echo
  echo "Error: $1"
  if [ -t 0 ]; then
    echo "Press Return to continue..."
    read -r _
  fi
}

run_zenbook_ssh() {
  local remote_cmd="$1"
  if [ -z "$ZENBOOK_PASS" ]; then
    ssh -o ConnectTimeout=6 -o StrictHostKeyChecking=accept-new "$ZENBOOK" "$remote_cmd"
    return $?
  fi
  SSHPASS="$ZENBOOK_PASS" /usr/bin/expect -f - "$ZENBOOK" "$remote_cmd" <<'EOF'
set timeout 30
set host [lindex $argv 0]
set cmd [lindex $argv 1]
set pass $env(SSHPASS)
log_user 1
spawn ssh -o ConnectTimeout=6 -o StrictHostKeyChecking=accept-new $host $cmd
expect {
  -re "(?i)yes/no" {
    send "yes\r"
    exp_continue
  }
  -re "(?i)(password|passphrase).*:" {
    send "$pass\r"
    exp_continue
  }
  timeout {
    puts stderr "SSH timed out."
    exit 1
  }
  eof
}
lassign [wait] pid spawnid os_error value
exit $value
EOF
}

start_mac_stats() {
  if curl -fsS --max-time 2 "$MAC_STATS_URL" >/dev/null 2>&1; then
    echo "Mac mini telemetry is already running on ${MAC_IP}:${MAC_PORT}."
    return 0
  fi
  if [ ! -f "$MAC_STATS_DIR/mac_stats.py" ]; then
    pause_on_error "mac_stats.py is missing in $MAC_STATS_DIR."
    return 1
  fi
  echo "Starting Mac mini telemetry..."
  (cd "$MAC_STATS_DIR" && nohup nice -n 15 python3 mac_stats.py >> mac-stats.log 2>&1 </dev/null &)
  for _ in {1..8}; do
    sleep 1
    if curl -fsS --max-time 2 "$MAC_STATS_URL" >/dev/null 2>&1; then
      echo "Mac mini telemetry is UP (${MAC_IP}:${MAC_PORT})."
      return 0
    fi
  done
  pause_on_error "Mac telemetry did not start on ${MAC_IP}:${MAC_PORT}; see mac-stats.log."
  return 1
}

start_productivity() {
  echo
  start_zenbook_server || return 1
  echo "Switching Zenbook display to Productivity App..."
  curl -fsS --max-time 3 "http://${ZENBOOK_HOST}:${ZENBOOK_PORT}/kiosk/go?url=/assets/productivity.html" >/dev/null 2>&1 || true
  echo "Productivity App active on Zenbook at http://${ZENBOOK_HOST}:${ZENBOOK_PORT}/assets/productivity.html"
}

start_zenbook_server() {
  echo "Connecting to Zenbook ($ZENBOOK)..."
  run_zenbook_ssh "
    if curl -fsS --max-time 2 http://127.0.0.1:${ZENBOOK_PORT}/stats.json >/dev/null 2>&1; then
      echo 'Zenbook dashboard server is already running.'
    elif ss -ltn | grep -q ':${ZENBOOK_PORT} '; then
      echo 'Port ${ZENBOOK_PORT} is occupied by a server that is not providing stats.json.'
      exit 2
    else
      nohup python3 ${ZENBOOK_DIR}/server.py >> ${ZENBOOK_DIR}/server.log 2>&1 </dev/null &
      started=0
      for i in 1 2 3 4 5 6 7 8; do
        sleep 1
        if curl -fsS --max-time 2 http://127.0.0.1:${ZENBOOK_PORT}/stats.json >/dev/null 2>&1; then
          started=1
          break
        fi
      done
      if [ \"\$started\" -ne 1 ]; then
        echo 'Zenbook server did not start; check server.log.'
        exit 3
      fi
    fi
  "
  local rc=$?
  if [ "$rc" -ne 0 ]; then
    pause_on_error "SSH or the Zenbook dashboard server failed (exit $rc)."
    return 1
  fi
  echo "Zenbook dashboard server is UP (${ZENBOOK_HOST}:${ZENBOOK_PORT})."
  return 0
}

start_zenbook_dashboard() {
  start_zenbook_server || return 1
  curl -fsS --max-time 3 "http://${ZENBOOK_HOST}:${ZENBOOK_PORT}/kiosk/go?url=/" >/dev/null 2>&1 || true
  echo "Zenbook display set to $DASHBOARD_URL"
  return 0
}

verify_link() {
  if ! curl -fsS --max-time 2 "$MAC_STATS_URL" >/dev/null 2>&1; then
    pause_on_error "Mac mini telemetry unreachable at $MAC_STATS_URL"
    return 1
  fi
  if ! curl -fsS --max-time 2 "$ZENBOOK_STATS_URL" >/dev/null 2>&1; then
    pause_on_error "Zenbook telemetry unreachable at $ZENBOOK_STATS_URL"
    return 1
  fi
  echo "Both nodes linked and responding. (Not opening in Mac browser.)"
  return 0
}

start_all() {
  echo
  start_mac_stats || return 1
  start_zenbook_dashboard || return 1
  verify_link || return 1
  echo "Dashboard is active on Zenbook at $DASHBOARD_URL"
}

stop_all() {
  echo
  echo "Stopping Mac mini telemetry..."
  if pkill -f "[m]ac_stats.py" 2>/dev/null; then
    echo "Mac mini telemetry stopped."
  else
    echo "Mac mini telemetry was not running."
  fi

  echo "Switching Zenbook to screensaver and stopping server..."
  curl -fsS --max-time 3 "http://${ZENBOOK_HOST}:${ZENBOOK_PORT}/kiosk/go?url=/assets/screensaver.html" >/dev/null 2>&1 || true
  sleep 3
  if run_zenbook_ssh "
    if pkill -f '${ZENBOOK_DIR}/[s]erver.py' 2>/dev/null; then
      echo 'Zenbook dashboard server stopped.'
    else
      echo 'Zenbook dashboard server was not running.'
    fi
  "; then
    :
  else
    pause_on_error "Could not stop Zenbook dashboard server over SSH."
    return 1
  fi
}

is_awake() {
  run_zenbook_ssh "
    if [ -f ${ZENBOOK_DIR}/awake.pid ]; then
      pid=\$(cat ${ZENBOOK_DIR}/awake.pid 2>/dev/null || true)
      if [ -n \"\$pid\" ] && kill -0 \"\$pid\" 2>/dev/null; then
        exit 0
      fi
      rm -f ${ZENBOOK_DIR}/awake.pid
    fi
    exit 1
  " >/dev/null 2>&1
}

awake_on() {
  run_zenbook_ssh "
    auth_file=\$(ls -t /tmp/serverauth.* 2>/dev/null | head -n 1 || true)
    if [ -n \"\$auth_file\" ] && [ -e /tmp/.X11-unix/X0 ]; then
      DISPLAY=:0 XAUTHORITY=\"\$auth_file\" xset s off -dpms
    fi
    if [ -f ${ZENBOOK_DIR}/awake.pid ]; then
      pid=\$(cat ${ZENBOOK_DIR}/awake.pid 2>/dev/null || true)
      if [ -n \"\$pid\" ] && kill -0 \"\$pid\" 2>/dev/null; then
        echo 'Zenbook Keep Awake is already ON.'
        exit 0
      fi
    fi
    nohup systemd-inhibit --what=idle --who='Ops Grid' --why='Keep Zenbook awake' sleep infinity >/dev/null 2>&1 </dev/null &
    echo \$! > ${ZENBOOK_DIR}/awake.pid
    echo 'Zenbook Keep Awake is ON (display & sleep inhibited).'
  "
}

awake_off() {
  run_zenbook_ssh "
    if [ -f ${ZENBOOK_DIR}/awake.pid ]; then
      pid=\$(cat ${ZENBOOK_DIR}/awake.pid 2>/dev/null || true)
      [ -n \"\$pid\" ] && kill \"\$pid\" 2>/dev/null || true
      rm -f ${ZENBOOK_DIR}/awake.pid
    fi
    auth_file=\$(ls -t /tmp/serverauth.* 2>/dev/null | head -n 1 || true)
    if [ -n \"\$auth_file\" ] && [ -e /tmp/.X11-unix/X0 ]; then
      DISPLAY=:0 XAUTHORITY=\"\$auth_file\" xset s 600 +dpms
    fi
    echo 'Zenbook Keep Awake is OFF (normal sleep/DPMS restored).'
  "
}

awake_toggle() {
  if is_awake; then
    awake_off
  else
    awake_on
  fi
}

open_ssh() {
  if [ -z "$ZENBOOK_PASS" ]; then
    exec ssh -o StrictHostKeyChecking=accept-new "$ZENBOOK"
  fi
  SSHPASS="$ZENBOOK_PASS" /usr/bin/expect -f - "$ZENBOOK" <<'EOF'
set timeout 30
set host [lindex $argv 0]
set pass $env(SSHPASS)
spawn ssh -o StrictHostKeyChecking=accept-new $host
expect {
  -re "(?i)yes/no" { send "yes\r"; exp_continue }
  -re "(?i)(password|passphrase).*:" { send "$pass\r" }
}
interact
EOF
}

case "${1:-}" in
  --start)
    start_all
    exit $?
    ;;
  --stop)
    stop_all
    exit $?
    ;;
  --productivity)
    start_productivity
    exit $?
    ;;
  --awake-on)
    awake_on
    exit $?
    ;;
  --awake-off)
    awake_off
    exit $?
    ;;
  --awake-toggle)
    awake_toggle
    exit $?
    ;;
  --awake-status)
    if is_awake; then echo "ON"; else echo "OFF"; fi
    exit 0
    ;;
  --ssh)
    open_ssh
    exit $?
    ;;
esac

while true; do
  echo
  echo "Ops Grid // Zenbook + Mac mini"
  echo "1) Start dashboard (Mac mini + Zenbook, Zenbook display only)"
  echo "2) Productivity App (Zenbook display)"
  echo "3) Stop & Screensaver"
  echo "4) Toggle Zenbook Keep Awake"
  echo "5) Open SSH session to Zenbook"
  echo "6) Quit"
  read -r -p "Choose [1-6]: " choice
  case "$choice" in
    1) start_all ;;
    2) start_productivity ;;
    3) stop_all ;;
    4) awake_toggle ;;
    5) open_ssh ;;
    6|q|Q)
      echo "Bye."
      exit 0
      ;;
    *) echo "Invalid choice. Enter 1-6." ;;
  esac
done
