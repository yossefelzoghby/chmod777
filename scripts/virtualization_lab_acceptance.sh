#!/usr/bin/env bash

set -euo pipefail
umask 077

ROOT=/var/lib/libvirt/images/chmod777

WORKER=chmod777-vm

REPO=$(cd -- "$(dirname -- "$0")/.." && pwd)

if [[ $EUID != 0 || ${AUTHORIZED_KVM_LAB:-} != YES ]]; then

    echo 'Run only on the dedicated authorized Ubuntu lab:'

    echo 'sudo env AUTHORIZED_KVM_LAB=YES bash scripts/virtualization_lab_acceptance.sh'

    exit 2

fi

# The recovery tests deliberately simulate a missing subscription.
# Do not run them concurrently with the persistent listener.

if systemctl is-active --quiet chmod777-virtualization.service; then

    echo 'Stop the lab lifecycle worker before running acceptance tests.'

    exit 1

fi

SETTINGS="$ROOT/runtime/lab_settings.json"

[[ -f $SETTINGS && ! -L $SETTINGS ]]

# Run code from a trusted checkout readable by the worker.

runuser -u "$WORKER" -- \
    test -r "$REPO/virtualization/__init__.py"

EVIDENCE=$(mktemp -d /var/tmp/chmod777-evidence.XXXXXXXX)

echo "Private evidence directory: $EVIDENCE"

bash "$REPO/scripts/virtualization_host_check.sh" \
    2>&1 | tee "$EVIDENCE/host.log"

cd "$REPO"

runuser -u "$WORKER" -- env \
    RUN_REAL_VM_TESTS=1 \
    VIRTUALIZATION_LAB_SETTINGS="$SETTINGS" \
    /usr/bin/python3 -m pytest \
    -p no:cacheprovider \
    virtualization/tests \
    -v -s -ra \
    2>&1 | tee "$EVIDENCE/acceptance.log"

echo 'Test command succeeded.'

echo 'Review skipped tests, guest evidence and remaining manual checks.'