import json
import tempfile
import unittest
import uuid
from pathlib import Path
from unittest.mock import patch
from xml.etree import ElementTree as ET

from integration.guest_password import hash_guest_password
from integration.offline_guest_password import private_disk, OfflineGuestError, update_linux_firstboot, inject_windows_password
from integration.freebsd_password_master import derived_master, FILENAME, MANIFEST, patch_digest
from provisioning.seed_manager import create_provisioning_seed
from provisioning.windows.unattend import generate_unattend_xml, UNATTEND_NS
from provisioning.freebsd import firstboot as bsd, guest_firstboot as bsd_guest
from provisioning.bedrock import firstboot as bedrock

class RemainingPasswords(unittest.TestCase):
    def test_seed_dispatch(self):
        h=hash_guest_password("Demo-Password123!")
        for os,func in [("arch-linux","create_firstboot_seed"),("bedrock-linux","create_bedrock_seed"),("freebsd","create_freebsd_seed")]:
            with patch("provisioning.seed_manager."+func,return_value={"seed_path":"/tmp/example.iso"}) as seed:
                create_provisioning_seed(str(uuid.uuid4()),os,"testvm","clouduser","test",desktop_password_hash=h)
                self.assertEqual(seed.call_args.kwargs["desktop_password_hash"],h)
                if os!="arch-linux":self.assertNotIn("os_id",seed.call_args.kwargs)

    def test_freebsd_and_bedrock_host_hash(self):
        h=hash_guest_password("Demo-Password123!")
        for module,fn in [(bsd,bsd.generate_freebsd_config),(bedrock,bedrock.generate_bedrock_config)]:
            with patch.object(module,"validate_ssh_key",return_value="ssh-ed25519 test"):
                config=fn(str(uuid.uuid4()),"testvm","clouduser","key",desktop_password_hash=h)
                self.assertEqual(config["desktop_password_hash"],h)
                self.assertTrue(config["security"]["disable_password_authentication"])
        self.assertEqual(bsd_guest.validate_desktop_password_hash(h),h)
        with self.assertRaises(ValueError):bsd_guest.validate_desktop_password_hash("plaintext")

    def test_windows_answer_uses_requested_password_and_standard_account(self):
        p="Demo-Passw0rd!"
        result=generate_unattend_xml(str(uuid.uuid4()),"windows-11","CLOUD-WIN","tenant",password=p)
        root=ET.fromstring(result["xml_content"]);ns={"u":UNATTEND_NS}
        self.assertEqual(root.find(".//u:LocalAccount/u:Password/u:Value",ns).text,p)
        self.assertEqual(root.find(".//u:LocalAccount/u:Group",ns).text,"Users")
        self.assertIsNone(root.find(".//u:AutoLogon",ns))
        with self.assertRaises(ValueError):generate_unattend_xml(str(uuid.uuid4()),"windows-11","CLOUD-WIN","tenant",password="short")

    def test_overlay_only_and_source_selection(self):
        with tempfile.TemporaryDirectory() as d:
            root=Path(d);p=root/("a"*32);p.mkdir(mode=0o700)
            disk=p/"instance.qcow2";disk.touch(mode=0o600)
            self.assertEqual(private_disk(disk),disk)
            master=root/"ubuntu.qcow2";master.touch()
            with self.assertRaises(OfflineGuestError):private_disk(master)
            with patch("integration.offline_guest_password.locate",return_value="/dev/sda2"), patch("integration.offline_guest_password.fish",return_value="false"),patch("integration.offline_guest_password.upload_verified") as upload:
                update_linux_firstboot(disk)
                self.assertEqual(upload.call_args.args[0],disk)
                self.assertEqual(upload.call_args.args[3],"/opt/chmod777/guest_firstboot.py")
            with patch("integration.offline_guest_password.locate",return_value="/dev/sda3"), patch("integration.offline_guest_password.fish",side_effect=["true",""]),patch("integration.offline_guest_password.upload_verified") as upload:
                def capture(disk,dev,src,dst):
                    self.assertEqual(src.stat().st_mode & 0o777,0o600)
                    self.assertIn("Demo-Passw0rd!",src.read_text())
                    self.assertEqual(dst,"/Windows/Panther/Unattend.xml")
                upload.side_effect=capture
                inject_windows_password(disk,str(uuid.uuid4()),"CLOUD-WIN","tenant","Demo-Passw0rd!")
                self.assertFalse(any(p.name.startswith("answer-") for p in disk.parent.iterdir()))

    def test_freebsd_derivative_qualified_by_manifest(self):
        with tempfile.TemporaryDirectory() as d:
            r=Path(d);(r/FILENAME).write_bytes(b"test");(r/FILENAME).chmod(0o400)
            (r/MANIFEST).write_text(json.dumps({"source_sha256":"a"*64,"guest_script_sha256":patch_digest(),"sha256":"b"*64}))
            self.assertEqual(derived_master(r,"a"*64),(FILENAME,"b"*64))
            self.assertIsNone(derived_master(r,"c"*64))

if __name__=="__main__":unittest.main()
