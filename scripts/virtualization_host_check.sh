#!/usr/bin/env bash

set -u

echo "=========================================="
echo "chmod777 Virtualization Host Check"
echo "=========================================="

echo
echo "[1] Operating System"

if [ -f /etc/os-release ]; then
    cat /etc/os-release
fi

echo
echo "[2] CPU Information"

if command -v lscpu >/dev/null 2>&1; then
    lscpu
else
    echo "lscpu unavailable"
fi

echo
echo "[3] Hardware Virtualization"

if grep -Eq 'vmx|svm' /proc/cpuinfo; then
    echo "Virtualization CPU flags detected"
else
    echo "WARNING: Virtualization CPU flags not detected"
fi

echo
echo "[4] KVM Device"

if [ -c /dev/kvm ]; then
    ls -l /dev/kvm

    if [ -r /dev/kvm ] && [ -w /dev/kvm ]; then
        echo "Current user can access /dev/kvm"
    else
        echo "WARNING: Current user lacks KVM access"
    fi
else
    echo "WARNING: /dev/kvm is unavailable"
fi

echo
echo "[5] Memory"

free -h

echo
echo "[6] Storage"

df -h

echo
echo "[7] Required Commands"

for command_name in \
    qemu-system-x86_64 \
    qemu-img \
    virsh \
    swtpm
do
    if command -v "$command_name" >/dev/null 2>&1; then
        echo "$command_name: installed"
    else
        echo "$command_name: missing"
    fi
done

echo
echo "[8] Cgroups"

if [ -f /sys/fs/cgroup/cgroup.controllers ]; then
    echo "cgroups v2 detected"
else
    echo "WARNING: cgroups v2 not detected"
fi

echo
echo "[9] AppArmor"

if command -v aa-status >/dev/null 2>&1; then
    aa-status
else
    echo "AppArmor status command unavailable"
fi

echo
echo "[10] Libvirt Connectivity"

if command -v virsh >/dev/null 2>&1; then
    if virsh -c qemu:///system list --all; then
        echo "Libvirt connection successful"
    else
        echo "WARNING: Libvirt connection failed"
    fi
fi

echo
echo "[11] Firmware"

if [ -d /usr/share/OVMF ]; then
    ls /usr/share/OVMF
else
    echo "WARNING: OVMF directory not detected"
fi

echo
echo "Host inspection completed."
echo "No software or VM images were installed."
echo "This inspection is not a security certification."