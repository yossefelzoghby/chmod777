#!/usr/bin/env bash

set -euo pipefail
umask 027

WORKER="chmod777-vm"
STORAGE="/var/lib/libvirt/images/chmod777"

if [[ "$(id -u)" -ne 0 ]]; then
    echo "Run this script using sudo."
    exit 1
fi

source /etc/os-release

if [[ "$ID" != "ubuntu" ]]; then
    echo "This installation script requires Ubuntu."
    exit 1
fi

if ! grep -Eq '(^|[[:space:]])(vmx|svm)([[:space:]]|$)' /proc/cpuinfo; then
    echo "Hardware virtualization is unavailable."
    exit 1
fi

if [[ ! -c /dev/kvm ]]; then
    echo "/dev/kvm is unavailable."
    exit 1
fi

if [[ ! -f /sys/fs/cgroup/cgroup.controllers ]]; then
    echo "cgroups v2 is required."
    exit 1
fi

echo "===== INSTALLING REQUIRED PACKAGES ====="

apt-get update

DEBIAN_FRONTEND=noninteractive apt-get install -y \
    qemu-kvm \
    qemu-system-x86 \
    qemu-utils \
    libvirt-daemon-system \
    libvirt-clients \
    python3-libvirt \
    python3-psutil \
    python3-venv \
    ovmf \
    swtpm \
    swtpm-tools \
    cpu-checker \
    apparmor \
    apparmor-utils \
    acl

echo "===== STARTING SERVICES ====="

systemctl enable --now apparmor
systemctl enable --now libvirtd

if ! aa-enabled --quiet; then
    echo "AppArmor is not enabled."
    exit 1
fi

systemctl is-active --quiet libvirtd

echo "===== CREATING WORKER ACCOUNT ====="

if ! id "$WORKER" >/dev/null 2>&1; then
    useradd \
        --system \
        --create-home \
        --user-group \
        --shell /usr/sbin/nologin \
        "$WORKER"
fi

usermod -aG libvirt,kvm "$WORKER"

QEMU_USER="libvirt-qemu"

if ! id "$QEMU_USER" >/dev/null 2>&1; then
    echo "Expected Ubuntu QEMU account was not found."
    exit 1
fi

echo "===== PREPARING STORAGE ====="

install -d -o root -g root -m 0755 \
    "$STORAGE"

install -d -o root -g root -m 0755 \
    "$STORAGE/templates"

install -d -o "$WORKER" -g "$WORKER" -m 0700 \
    "$STORAGE/instances" \
    "$STORAGE/runtime"

setfacl -m "u:${QEMU_USER}:--x" \
    "$STORAGE/instances"

echo "===== VERIFYING KVM ====="

kvm-ok

runuser -u "$WORKER" -- test -r /dev/kvm
runuser -u "$WORKER" -- test -w /dev/kvm

echo "===== VERIFYING LIBVIRT ====="

runuser -u "$WORKER" -- \
    virsh -c qemu:///system list --all

echo "===== VERIFYING PYTHON ====="

runuser -u "$WORKER" -- \
    /usr/bin/python3 -c \
    "import libvirt, psutil; print('Python dependencies available')"

echo "===== RECORDING PACKAGE VERSIONS ====="

dpkg-query -W \
    qemu-kvm \
    qemu-system-x86 \
    qemu-utils \
    libvirt-daemon-system \
    libvirt-clients \
    python3-libvirt \
    python3-psutil \
    ovmf \
    swtpm \
    apparmor \
    > "$STORAGE/runtime/package_versions.txt"

chmod 640 "$STORAGE/runtime/package_versions.txt"

echo "===== HOST INFORMATION ====="

lscpu
free -h
df -h "$STORAGE"

echo "===== SECURITY STATUS ====="

aa-status

echo "===== INSTALLATION COMPLETED ====="

echo "Worker: $WORKER"
echo "Storage: $STORAGE"
echo "Libvirt URI: qemu:///system"
echo "Package versions recorded."

echo "Real guest confinement and boot tests are still required."