import json
import shutil
import stat
import subprocess
import tempfile
import unittest
import uuid

from pathlib import Path
from unittest.mock import patch

import provisioning.linux.seed as seed


@unittest.skipUnless(
    all(
        shutil.which(tool)
        for tool in ("genisoimage", "isoinfo", "ssh-keygen")
    ),
    "Required ISO and SSH tools are not installed."
)
class LinuxSeedIntegrationTests(unittest.TestCase):

    def test_real_mint_seed_generation(self):

        with tempfile.TemporaryDirectory() as directory:

            root = Path(directory)

            key_path = root / "id_ed25519"

            subprocess.run(
                [
                    "ssh-keygen",
                    "-q",
                    "-t", "ed25519",
                    "-N", "",
                    "-f", str(key_path)
                ],
                check=True
            )

            public_key = Path(
                str(key_path) + ".pub"
            ).read_text().strip()

            vm_id = str(uuid.uuid4())

            with patch.object(
                seed,
                "FIRSTBOOT_DIR",
                root / "firstboot"
            ), patch.object(
                seed,
                "initialize_storage"
            ):

                result = seed.create_firstboot_seed(
                    vm_id=vm_id,
                    os_id="linux-mint",
                    hostname="mint-integration",
                    username="minttest",
                    ssh_public_key=public_key
                )

                iso = Path(result["seed_path"])

                self.assertTrue(iso.is_file())

                self.assertGreater(
                    iso.stat().st_size, 0
                )

                self.assertEqual(
                    stat.S_IMODE(iso.stat().st_mode),
                    0o600
                )

                volume = subprocess.check_output(
                    ["isoinfo", "-d", "-i", str(iso)],
                    text=True
                )

                self.assertIn(
                    "Volume id: CHMOD777",
                    volume
                )

                config = json.loads(
                    subprocess.check_output(
                        [
                            "isoinfo",
                            "-R",
                            "-i", str(iso),
                            "-x", "/firstboot.json"
                        ],
                        text=True
                    )
                )

                self.assertEqual(config["vm_id"], vm_id)
                self.assertEqual(config["os_id"], "linux-mint")
                self.assertEqual(config["hostname"], "mint-integration")
                self.assertEqual(config["username"], "minttest")

                self.assertEqual(
                    config["ssh_public_key"].split()[:2],
                    public_key.split()[:2]
                )

                self.assertFalse(
                    result["approved_for_deployment"]
                )

                with self.assertRaises(FileExistsError):

                    seed.create_firstboot_seed(
                        vm_id=vm_id,
                        os_id="linux-mint",
                        hostname="mint-integration",
                        username="minttest",
                        ssh_public_key=public_key
                    )


if __name__ == "__main__":
    unittest.main()