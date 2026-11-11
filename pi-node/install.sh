#!/usr/bin/env bash
# Install the Linux node on the Raspberry Pi: venv, bleak, systemd unit.
#
#   bash pi-node/install.sh            # create venv, start the service
#   bash pi-node/install.sh logs       # follow the log
#   bash pi-node/install.sh uninstall  # remove the service
#
# Run after deploy/deploy.sh has copied the code to the Pi.
set -euo pipefail

DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
VENV="${DIR}/.venv"
SERVICE="rssi-node"

case "${1:-install}" in
install)
  echo ">> 1/3 venv and bleak"
  [ -x "${VENV}/bin/python" ] || python3 -m venv "$VENV"
  "${VENV}/bin/pip" install --quiet --upgrade pip
  "${VENV}/bin/pip" install --quiet "bleak>=0.21"
  echo ">> 2/3 parser tests"
  "${VENV}/bin/python" "${DIR}/test_node.py" | tail -1
  echo ">> 3/3 systemd unit"
  sudo install -m 644 "${DIR}/${SERVICE}.service" "/etc/systemd/system/${SERVICE}.service"
  sudo systemctl daemon-reload
  sudo systemctl enable "$SERVICE" >/dev/null
  sudo systemctl restart "$SERVICE"
  sleep 6
  systemctl is-active "$SERVICE"
  sudo journalctl -u "$SERVICE" -n 10 --no-pager
  echo
  echo "Change node ID, interface or server URL with: sudo systemctl edit ${SERVICE}"
  ;;
logs)
  sudo journalctl -u "$SERVICE" -f -n 40
  ;;
uninstall)
  sudo systemctl disable --now "$SERVICE"
  sudo rm -f "/etc/systemd/system/${SERVICE}.service"
  sudo systemctl daemon-reload
  echo "Service removed (venv and files stay)."
  ;;
*)
  echo "usage: bash pi-node/install.sh [install|logs|uninstall]"
  exit 1
  ;;
esac
