#!/bin/bash
set -euo pipefail
export PATH=/bedrock/bin:/bedrock/cross/bin:/usr/local/sbin:/usr/local/bin:/usr/sbin:/usr/bin:/sbin:/bin
umask 077

test "$EUID" -eq 0
test "$(hostname)" = bedrock-build
test "$(systemd-detect-virt)" = kvm
test ! -e /var/lib/chmod777/firstboot-completed

/bedrock/bin/brl version
/bedrock/bin/brl status

systemctl is-enabled --quiet chmod777-firstboot.service
test -f /etc/cloud/cloud-init.disabled

echo "===== REMOVING BUILD ADMINISTRATOR ====="

ADMIN_UID="$(id -u templateadmin)"

passwd -l templateadmin
systemctl stop ssh.service

loginctl terminate-user templateadmin || true
pkill -TERM -u "$ADMIN_UID" || true
sleep 3

if pgrep -u "$ADMIN_UID" >/dev/null; then
    pkill -KILL -u "$ADMIN_UID"
    sleep 2
fi

if pgrep -u "$ADMIN_UID" >/dev/null; then
    echo "FAIL: Administrator processes remain."
    exit 1
fi

userdel -r templateadmin

rm -f /etc/sudoers.d/90-cloud-init-users

if getent passwd templateadmin >/dev/null; then
    exit 1
fi

test ! -e /home/templateadmin

if getent passwd | awk -F: \
    '$3 >= 1000 && $3 < 65534 {found=1} END {exit !found}'
then
    echo "FAIL: Unexpected regular accounts."
    exit 1
fi

echo "PASS: Temporary administrator removed"

echo "===== CLEANING CLOUD-INIT ====="

cloud-init clean --logs --seed

rm -rf /var/lib/cloud
rm -f /etc/ssh/sshd_config.d/50-cloud-init.conf

test -f /etc/cloud/cloud-init.disabled

echo "===== CLEANING MASTER IDENTITY ====="

passwd -l root

rm -f /root/.ssh/authorized_keys
rm -f /root/.bash_history
rm -f /etc/ssh/ssh_host_*
rm -f /var/lib/systemd/random-seed
rm -f /var/lib/chmod777/firstboot-completed
rm -f /bedrock/etc/bedrock.conf.build-backup

truncate -s 0 /bedrock/strata/bedrock/etc/machine-id

test ! -s /etc/machine-id
test ! -s /bedrock/strata/bedrock/etc/machine-id

rm -f /var/lib/dbus/machine-id
ln -s /etc/machine-id /var/lib/dbus/machine-id

echo "===== FINAL SECURITY CHECKS ====="

test ! -e /root/.ssh/authorized_keys
test ! -e /etc/sudoers.d/90-cloud-init-users
test ! -e /var/lib/chmod777/firstboot-completed

if compgen -G '/etc/ssh/ssh_host_*' >/dev/null; then
    echo "FAIL: SSH host keys remain."
    exit 1
fi

echo "PASS: Master identity cleared"
echo "PASS: SSH host keys removed"
echo "PASS: Firstboot marker absent"

sync

echo "===== GENERALIZATION COMPLETED ====="

systemctl poweroff
