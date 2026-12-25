#!/usr/bin/env bash
# Local development environment: no root, no Podman, no database server needed.
# Creates a virtualenv, installs pinned dependencies and runs both test suites.
set -euo pipefail

cd "$(dirname "$0")/../.."
python3 -m venv .venv
# shellcheck disable=SC1091
source .venv/bin/activate
python3 -m pip install --quiet --upgrade pip
if [[ -f requirements.txt ]]; then
  python3 -m pip install --quiet -r requirements.txt
else
  echo "no root requirements.txt in this checkout; the modules are standard-library only"
fi

echo "== billing tests =="
python3 -m unittest discover -s billing/tests -t . -v

echo "== container-management tests =="
python3 -m unittest discover -s docker_management/tests -t . -v

echo "== demos (simulated runtime, no containers) =="
python3 -m billing.demo >/dev/null && echo "billing demo ok"
python3 -m docker_management.demo_podman_workflow >/dev/null && echo "container demo ok"
