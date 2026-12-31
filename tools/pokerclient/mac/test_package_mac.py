"""Pure local packaging tests. No app launch, network or signing identity needed."""

import plistlib
import struct
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from zipfile import ZipFile

import package_mac as package


class PackageTest(unittest.TestCase):
    def test_header_and_architecture(self):
        fixture = struct.pack("<10I", 0xFEEDFACF, package.CPU["amd64"], 3, 2, 1, 8, 0, 0, 1, 8)
        package.verify_macho(fixture, "amd64")
        for data, arch in ((fixture, "arm64"), (fixture[:20], "amd64"), (fixture[:-1], "amd64")):
            with self.assertRaises(ValueError):
                package.verify_macho(data, arch)

    def test_arm64_requires_linker_signature(self):
        fixture = struct.pack("<10I", 0xFEEDFACF, package.CPU["arm64"], 0, 2, 1, 8, 0, 0, 1, 8)
        with self.assertRaises(ValueError):
            package.verify_macho(fixture, "arm64")

    def test_macos_layout(self):
        with TemporaryDirectory() as tmp:
            path = Path(tmp) / "package.zip"
            package.archive(path, b"program", package.metadata(5), b"guide", {"licenses/Go.txt": b"notice"})
            with ZipFile(path) as archive:
                info = plistlib.loads(archive.read(package.CONTENTS + "Info.plist"))
                self.assertEqual(info["CFBundleVersion"], "5")
                self.assertEqual(info["CFBundleShortVersionString"], "1.0.5")
                entry = archive.getinfo(package.CONTENTS + "MacOS/" + info["CFBundleExecutable"])
                self.assertEqual(archive.read(entry), b"program")
                self.assertEqual(entry.create_system, 3)
                self.assertEqual(entry.external_attr >> 16, 0o100755)
                self.assertEqual(len(archive.infolist()), 4)


if __name__ == "__main__":
    unittest.main()
