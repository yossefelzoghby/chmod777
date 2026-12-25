import subprocess
import unittest
from pathlib import Path
from tempfile import TemporaryDirectory
from types import SimpleNamespace
from unittest.mock import patch
from integration.guest_password import hash_guest_password, password_mode
from integration.local_cloud import Cloud

class GuestPasswordTests(unittest.TestCase):
    def test_modes(self):
        for os in ("ubuntu","debian","fedora","linux-mint","centos-stream","rocky-linux"):
            self.assertEqual(password_mode(os),"automatic")
        with patch("integration.guest_password.offline_available",return_value=False):
            for os in ("arch-linux","bedrock-linux","freebsd","windows-11"):
                self.assertEqual(password_mode(os),"unsupported")
        with patch("integration.guest_password.offline_available",return_value=True):
            for os in ("arch-linux","bedrock-linux","windows-11"):
                self.assertEqual(password_mode(os),"automatic")
        self.assertEqual(password_mode("freebsd",freebsd_ready=True),"automatic")

    def test_hash_and_salt(self):
        password="Example-Guest!123"
        first=hash_guest_password(password)
        second=hash_guest_password(password)
        self.assertNotEqual(first,second)
        salt=first.split("$")[2]
        expected=subprocess.check_output(["openssl","passwd","-6","-salt",salt,"-stdin"],input=(password+"\n").encode()).decode().strip()
        self.assertEqual(first,expected)
        self.assertNotIn(password,first)

    def test_reject_unsafe_inputs(self):
        for value in (None,10,"short","a"*129,"a"*12+"\n","a"*12+"\0","a"*12+"\x7f"):
            with self.assertRaises(ValueError):hash_guest_password(value)

    def test_seed_hash_reaches_provisioning_and_vnc_has_no_ssh_forward(self):
        with TemporaryDirectory() as tmp:
            root=Path(tmp)
            guest=root/"guest"
            guest.mkdir()
            external=root/"created.iso"
            external.write_bytes(b"fake iso")
            v=SimpleNamespace(path=guest,id="example",profile={"id":"ubuntu"})
            def write_key(path):Path(path).write_text("fake private")
            key=SimpleNamespace(write_private_key=write_key,export_public_key=lambda:b"ssh-ed25519 fake")
            fake_ssh=SimpleNamespace(generate_private_key=lambda _:key)
            hash_value=hash_guest_password("Example-Guest!123")
            with patch.dict("sys.modules",{"asyncssh":fake_ssh}), patch("provisioning.seed_manager.create_provisioning_seed",return_value={"seed_path":str(external)}) as seed:
                Cloud._seed(None,v,{"username":"clouduser","hostname":"testvm","connection":"vnc","desktop_password_hash":hash_value})
            self.assertEqual(seed.call_args.kwargs["desktop_password_hash"],hash_value)
            self.assertFalse(v.ssh_enabled)
            self.assertTrue(v.seed.is_file())
            self.assertEqual(v.seed.stat().st_mode & 0o777,0o600)
            self.assertFalse(external.exists())

if __name__=="__main__":unittest.main()
