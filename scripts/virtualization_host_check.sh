#!/usr/bin/env bash

set -uo pipefail

URI="qemu:///system"
WORKER="chmod777-vm"
STORAGE="/var/lib/libvirt/images/chmod777"

FAILED=0

check() {
    local label="$1"
    shift

    if "$@"; then
        echo "PASS: $label"
    else
        echo "FAIL: $label"
        FAILED=1
    fi
}

echo "=== chmod777 host readiness ==="

date -u
uname -a
cat /etc/os-release

lscpu
free -h

df -h "$STORAGE" || FAILED=1

check "Ubuntu host" \
    grep -q '^ID=ubuntu$' /etc/os-release

check "Hardware virtualization" \
    grep -Eq '(^|[[:space:]])(vmx|svm)([[:space:]]|$)' \
    /proc/cpuinfo

check "KVM device" \
    test -c /dev/kvm

check "cgroups v2" \
    test -f /sys/fs/cgroup/cgroup.controllers

check "AppArmor enabled" \
    aa-enabled --quiet

check "Libvirt active" \
    systemctl is-active --quiet libvirtd

check "OVMF firmware" \
    test -d /usr/share/OVMF

for tool in \
    qemu-system-x86_64 \
    qemu-img \
    virsh \
    swtpm
do
    check "$tool installed" \
        command -v "$tool"
done

for package in \
    qemu-kvm \
    qemu-system-x86 \
    qemu-utils \
    libvirt-daemon-system \
    libvirt-clients \
    python3-libvirt \
    python3-psutil \
    ovmf \
    swtpm \
    apparmor
do
    check "$package version" \
        dpkg-query -W \
        -f='${Package} ${Version}\n' \
        "$package"
done

if [[ "$(id -u)" != 0 ]]; then

    echo "Run as root for worker permission verification."
    FAILED=1

else

    check "Worker exists" \
        id "$WORKER"

    check "Worker KVM read" \
        runuser -u "$WORKER" -- test -r /dev/kvm

    check "Worker KVM write" \
        runuser -u "$WORKER" -- test -w /dev/kvm

    check "Worker Libvirt access" \
        runuser -u "$WORKER" -- \
        virsh -c "$URI" list --all

    check "Worker Python dependencies" \
        runuser -u "$WORKER" -- \
        /usr/bin/python3 -c 'import libvirt, psutil'

    check "Worker storage writable" \
        runuser -u "$WORKER" -- \
        test -w "$STORAGE/instances"

    check "Templates protected" \
        runuser -u "$WORKER" -- \
        test ! -w "$STORAGE/templates"

fi

if [[ "$FAILED" == 0 ]]; then

    echo "Host prerequisites passed."
    echo "Guest boot/security tests still required."

else

    echo "Host is not ready for real acceptance tests."

fi

exit "$FAILED"