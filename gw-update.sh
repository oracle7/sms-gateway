#!/usr/bin/env bash
set -euo pipefail

# SMS & MMS Gateway v3.0 - Safe Update Script
# Usage: sudo ./gw-update.sh

if [[ "${EUID}" -ne 0 ]]; then
    echo "Error: Please run this script with sudo: sudo ./gw-update.sh" >&2
    exit 1
fi

APP_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
SERVICE_NAME="${SERVICE_NAME:-sms-gateway}"
BRANCH="${BRANCH:-v3}"

# Detect owner of APP_DIR (fallback to smsuser) so file permissions stay intact
OWNER_USER="$(stat -c '%U' "${APP_DIR}" 2>/dev/null || echo "smsuser")"
APP_USER="${SERVICE_USER:-${OWNER_USER}}"

if ! id "${APP_USER}" >/dev/null 2>&1; then
    echo "Warning: User '${APP_USER}' does not exist locally; falling back to root."
    APP_USER="root"
fi

# Locate Python virtual environment
if [[ -n "${VENV_PATH:-}" && -x "${VENV_PATH}/bin/python3" ]]; then
    RESOLVED_VENV="${VENV_PATH}"
elif [[ -x "${APP_DIR}/venv/bin/python3" ]]; then
    RESOLVED_VENV="${APP_DIR}/venv"
elif [[ -x "/root/venv/bin/python3" ]]; then
    RESOLVED_VENV="/root/venv"
else
    echo "Error: Could not find a Python virtual environment in ${APP_DIR}/venv or /root/venv." >&2
    exit 1
fi

run_as_app_user() {
    local cmd="$1"
    if [[ "${APP_USER}" == "root" ]]; then
        bash -c "cd '${APP_DIR}' && ${cmd}"
    else
        su -s /bin/bash "${APP_USER}" -c "cd '${APP_DIR}' && ${cmd}"
    fi
}

echo "=== SMS Gateway Update ==="
echo "Directory: ${APP_DIR}"
echo "Service:   ${SERVICE_NAME}"
echo "App User:  ${APP_USER}"
echo "Branch:    ${BRANCH}"
echo ""

echo "[1/5] Stopping service '${SERVICE_NAME}'..."
if ! systemctl stop "${SERVICE_NAME}"; then
    echo "Error: Failed to stop '${SERVICE_NAME}'. Aborting update." >&2
    exit 1
fi

echo "[2/5] Pulling latest code from origin/${BRANCH} as '${APP_USER}'..."
run_as_app_user "git pull --ff-only origin '${BRANCH}'"

echo "[3/5] Updating Python dependencies..."
run_as_app_user "'${RESOLVED_VENV}/bin/pip' install -r requirements.txt"

echo "[4/5] Checking .env.example for new configuration variables..."
run_as_app_user "'${RESOLVED_VENV}/bin/python3' scripts/merge_env.py --example .env.example --env .env"

echo "[5/5] Starting service '${SERVICE_NAME}'..."
systemctl start "${SERVICE_NAME}"

sleep 2
if systemctl is-active --quiet "${SERVICE_NAME}"; then
    echo "Service '${SERVICE_NAME}' is active."
    if command -v curl >/dev/null 2>&1; then
        if curl -fsS "http://127.0.0.1:8000/health/live" >/dev/null 2>&1; then
            echo "Health probe OK: http://127.0.0.1:8000/health/live"
        else
            echo "Warning: Service is active, but /health/live did not respond yet. Check logs if needed."
        fi
    fi
else
    echo "Error: Service '${SERVICE_NAME}' failed to stay active. Recent logs:" >&2
    journalctl -u "${SERVICE_NAME}" -n 30 --no-pager >&2 || true
    exit 1
fi

echo "Update complete."
