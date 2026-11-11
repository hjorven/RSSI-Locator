#!/usr/bin/env bash
# Deploy to the Raspberry Pi: rsync, venv, tests, systemd.
#
#   bash deploy/deploy.sh            # copy code, install deps, run tests, restart
#   bash deploy/deploy.sh status     # service state and health check
#   bash deploy/deploy.sh logs       # follow the server log
#   bash deploy/deploy.sh uninstall  # remove the service
#
# The Pi's address comes from deploy/deploy.local.sh (not in git, see the
# .example next to it) or from the environment for a single run:
#   PI_HOST=192.168.1.20 bash deploy/deploy.sh
set -euo pipefail

ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"

# Values from the environment win over deploy.local.sh.
_env_host="${PI_HOST:-}"
_env_user="${PI_USER:-}"
_env_port="${PI_PORT:-}"
if [ -f "${ROOT}/deploy/deploy.local.sh" ]; then
  # shellcheck source=/dev/null
  . "${ROOT}/deploy/deploy.local.sh"
fi
PI_HOST="${_env_host:-${PI_HOST:-192.168.1.20}}"
PI_USER="${_env_user:-${PI_USER:-pi}}"
PORT="${_env_port:-${PI_PORT:-8099}}"

REMOTE_DIR="${REMOTE_DIR:-/home/${PI_USER}/rssi-locator}"
SERVICE="rssi-locator"
SSH=(ssh -o ConnectTimeout=8 "${PI_USER}@${PI_HOST}")

case "${1:-deploy}" in

deploy)
  echo ">> 1/4 tests on this machine"
  py=python3
  [ -x "${ROOT}/server/.venv/bin/python" ] && py="${ROOT}/server/.venv/bin/python"
  "$py" "${ROOT}/server/tests/run.py" | tail -1
  "$py" "${ROOT}/pi-node/test_node.py" | tail -1

  echo ">> 2/4 copy to ${PI_USER}@${PI_HOST}:${REMOTE_DIR}"
  "${SSH[@]}" "mkdir -p '${REMOTE_DIR}'"
  # settings.json holds the calibration of this installation. It is not in
  # git, so --delete would remove it without the exclude.
  rsync -az --delete \
    --exclude '.git/' --exclude '.github/' --exclude '.venv/' --exclude '__pycache__/' \
    --exclude '.pytest_cache/' --exclude 'firmware/' --exclude 'deploy/deploy.local.sh' \
    --exclude 'server/settings.json' \
    "${ROOT}/" "${PI_USER}@${PI_HOST}:${REMOTE_DIR}/"

  echo ">> 3/4 venv, dependencies and tests on the Pi"
  "${SSH[@]}" bash -s -- "$REMOTE_DIR" <<'REMOTE'
set -euo pipefail
dir="$1"
[ -x "$dir/server/.venv/bin/python" ] || python3 -m venv "$dir/server/.venv"
"$dir/server/.venv/bin/pip" install --quiet --upgrade pip
"$dir/server/.venv/bin/pip" install --quiet -r "$dir/server/requirements.txt"
"$dir/server/.venv/bin/python" "$dir/server/tests/run.py" | tail -1
REMOTE

  echo ">> 4/4 systemd unit and restart"
  sed "s#/home/pi/rssi-locator#${REMOTE_DIR}#g; s#^User=pi#User=${PI_USER}#; s#^Group=pi#Group=${PI_USER}#" \
    "${ROOT}/deploy/${SERVICE}.service" |
    "${SSH[@]}" "sudo install -m 644 /dev/stdin /etc/systemd/system/${SERVICE}.service && \
      sudo systemctl daemon-reload && sudo systemctl enable ${SERVICE} >/dev/null && \
      sudo systemctl restart ${SERVICE}"

  echo ">> health check"
  for _ in $(seq 1 30); do
    if curl -fsS --max-time 3 "http://${PI_HOST}:${PORT}/healthz" 2>/dev/null; then
      echo
      echo "Done: http://${PI_HOST}:${PORT}/"
      exit 0
    fi
    sleep 1
  done
  echo "ERROR: server does not answer on port ${PORT}"
  "${SSH[@]}" "sudo journalctl -u ${SERVICE} -n 20 --no-pager"
  exit 1
  ;;

status)
  "${SSH[@]}" "systemctl status ${SERVICE} --no-pager -l | head -12; systemctl is-active rssi-node || true"
  echo
  curl -sS --max-time 5 "http://${PI_HOST}:${PORT}/healthz"
  echo
  ;;

logs)
  "${SSH[@]}" "sudo journalctl -u ${SERVICE} -f -n 40"
  ;;

uninstall)
  "${SSH[@]}" "sudo systemctl disable --now ${SERVICE}; sudo rm -f /etc/systemd/system/${SERVICE}.service; sudo systemctl daemon-reload"
  echo "Service removed (files in ${REMOTE_DIR} stay)."
  ;;

*)
  echo "usage: bash deploy/deploy.sh [deploy|status|logs|uninstall]"
  exit 1
  ;;
esac
