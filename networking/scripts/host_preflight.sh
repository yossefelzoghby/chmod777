#!/usr/bin/env bash
# Read-only, intended for the authorized shared Ubuntu host, NOT PowerShell.
set -u
printf '\n===== HOST =====\n'; cat /etc/os-release; uname -r; systemd-detect-virt || true
printf '\n===== NETWORK =====\n'; ip -br addr; ip -4 route show table all; ip -6 route; resolvectl status || true
printf '\n===== LIBVIRT =====\n'; sudo virsh -c qemu:///system net-list --all; sudo virsh -c qemu:///system list --all; sudo virsh -c qemu:///system nwfilter-list
printf '\n===== FIREWALL / LISTENERS =====\n'; sudo nft list ruleset; sudo ss -lntup
printf '\n===== SERVICES =====\n'; systemctl is-active libvirtd virtnetworkd nginx nftables || true
printf '\n===== TOOLS =====\n'; for x in virsh nft ip nginx netplan podman; do command -v "$x" || true; done
