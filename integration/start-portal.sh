#!/usr/bin/env bash
set -euo pipefail
cd "$(dirname "$0")/.."
umask 077
export CHMOD_STATE_DIR="$HOME/.local/share/chmod777-portal"
mkdir -p "$CHMOD_STATE_DIR"
VENV="$CHMOD_STATE_DIR/venv"
if ! command -v pg_config >/dev/null || ! test -x "$(pg_config --bindir)/initdb" || ! command -v openssl >/dev/null; then
  sudo apt-get update
  sudo apt-get install -y postgresql python3-venv openssl
fi
packages=()
command -v podman >/dev/null || packages+=(podman uidmap slirp4netns fuse-overlayfs crun dbus-user-session)
command -v swtpm >/dev/null || packages+=(swtpm)
command -v cloud-localds >/dev/null || packages+=(cloud-image-utils)
command -v xorriso >/dev/null || packages+=(xorriso)
if ! test -f /usr/share/OVMF/OVMF_CODE_4M.ms.fd && ! test -f /usr/share/OVMF/OVMF_CODE.ms.fd; then packages+=(ovmf); fi
if ! command -v trivy >/dev/null && apt-cache show trivy >/dev/null 2>&1; then packages+=(trivy); fi
if (("${#packages[@]}")); then
  sudo apt-get update
  sudo apt-get install -y "${packages[@]}"
fi
# Trivy is required for image admission. Ask before adding its signed vendor APT source.
if ! command -v trivy >/dev/null; then
  read -r -p "Install Trivy from its official signed APT repository for image scans? [Y/n] " answer
  if [[ "${answer,,}" != n && "${answer,,}" != no ]]; then
    install_scanner() {
      local temp
      temp="$(mktemp -d)"
      sudo apt-get install -y wget gnupg ca-certificates &&
      wget --https-only -qO "$temp/key" https://aquasecurity.github.io/trivy-repo/deb/public.key &&
      gpg --batch --dearmor --output "$temp/keyring" "$temp/key" &&
      sudo install -m 0644 "$temp/keyring" /usr/share/keyrings/chmod777-trivy.gpg &&
      printf '%s\n' 'deb [signed-by=/usr/share/keyrings/chmod777-trivy.gpg] https://aquasecurity.github.io/trivy-repo/deb generic main' | sudo tee /etc/apt/sources.list.d/chmod777-trivy.list >/dev/null &&
      sudo apt-get update && sudo apt-get install -y trivy
      local result=$?
      rm -rf "$temp"
      return "$result"
    }
    install_scanner || echo "Trivy install failed; unscanned images cannot start."
  fi
fi
if ! test -x "$VENV/bin/python"; then python3 -m venv "$VENV"; fi
PY="$VENV/bin/python"
if ! "$PY" -c 'import fastapi,sqlalchemy,psycopg,aiohttp,alembic,uvicorn,argon2,email_validator,asyncssh,websockets' 2>/dev/null; then
  "$PY" -m pip install -r backend/requirements.txt 'aiohttp>=3.11,<4' 'asyncssh>=2.20,<3' 'websockets==16.0'
fi
PG="$(pg_config --bindir)"
DATA="$CHMOD_STATE_DIR/postgres"
mkdir -p "$CHMOD_STATE_DIR/pgsocket"
if ! test -f "$DATA/PG_VERSION"; then
  "$PG/initdb" -D "$DATA" --auth-local=peer --auth-host=scram-sha-256 >/dev/null
  # The app and worker must authenticate with passwords, even on the private Unix socket.
  { printf 'local all chmod777_app,chmod777_worker scram-sha-256\n'; cat "$DATA/pg_hba.conf"; } > "$DATA/pg_hba.new"
  mv "$DATA/pg_hba.new" "$DATA/pg_hba.conf"
fi
if "$PG/pg_ctl" -D "$DATA" status >/dev/null 2>&1; then
  echo "A dedicated portal database is already running. Close the other launcher first."
  exit 1
fi
"$PG/pg_ctl" -D "$DATA" -l "$CHMOD_STATE_DIR/postgres.log" -o "-k $CHMOD_STATE_DIR/pgsocket -p 55432 -c listen_addresses=''" start >/dev/null
WORKER_PID=''
API_PID=''
cleanup(){
  if [[ -n "$API_PID" ]]; then kill "$API_PID" 2>/dev/null || true; wait "$API_PID" 2>/dev/null || true; fi
  if [[ -n "$WORKER_PID" ]]; then kill "$WORKER_PID" 2>/dev/null || true; wait "$WORKER_PID" 2>/dev/null || true; fi
  "$PG/pg_ctl" -D "$DATA" -m fast stop >/dev/null 2>&1 || true
}
trap cleanup EXIT
trap 'exit 130' INT TERM HUP
"$PY" -m integration.setup_portal
source "$CHMOD_STATE_DIR/portal.env"
export APP_ORIGIN='https://localhost:8443' APP_MODE=development CHMOD_LOCAL_PORTAL=1 DEV_EMAIL_MODE=disabled
export CHMOD_RUNTIME_SOCKET="$CHMOD_STATE_DIR/runtime.sock"
if ! test -f "$CHMOD_STATE_DIR/tls.crt"; then
  openssl req -x509 -newkey rsa:3072 -sha256 -nodes -days 365 -keyout "$CHMOD_STATE_DIR/tls.key" -out "$CHMOD_STATE_DIR/tls.crt" -subj "/CN=localhost" -addext 'subjectAltName=DNS:localhost' >/dev/null 2>&1
fi
rm -f "$CHMOD_RUNTIME_SOCKET"
# Runtime gets neither DB credentials nor encryption secrets.
env -u DATABASE_URL -u MFA_ENCRYPTION_KEY -u CONTAINER_SECRET_KEY "$PY" -u -m integration.runtime_worker &
WORKER_PID=$!
for i in {1..100}; do
  [[ -S "$CHMOD_RUNTIME_SOCKET" ]] && break
  kill -0 "$WORKER_PID" || exit 1
  sleep .1
done
[[ -S "$CHMOD_RUNTIME_SOCKET" ]]
echo "Original Project Cloud portal: https://localhost:8443"
echo "Local development certificate: $CHMOD_STATE_DIR/tls.crt"
echo "The browser may warn about the self-signed localhost certificate."
"$PY" -m uvicorn integration.serve_portal:app --host 127.0.0.1 --port 8443 --ssl-keyfile "$CHMOD_STATE_DIR/tls.key" --ssl-certfile "$CHMOD_STATE_DIR/tls.crt" --ws-max-size 1048576 --no-access-log &
API_PID=$!
sleep 2
cmd.exe /c start "" 'https://localhost:8443' >/dev/null 2>&1 || true
# Either process terminating tears down the local session.
wait -n "$API_PID" "$WORKER_PID"
