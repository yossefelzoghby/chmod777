"""Static safety checks for the per-VM network helper."""
from pathlib import Path
import subprocess


def test_guest_network_helper_has_valid_shell_syntax():
    helper = Path(__file__).with_name("guest-network-helper")
    subprocess.run(["bash", "-n", str(helper)], check=True)


def test_only_host_to_guest_ssh_forward_is_allowed():
    helper = Path(__file__).with_name("guest-network-helper").read_text()
    expected = 'oifname "$dev" ip saddr "$host" ip daddr "$guest" tcp dport 2222 ct state new accept'
    assert expected in helper
    assert 'oifname "$dev" drop' in helper
    assert 'iifname "$dev" drop' in helper
