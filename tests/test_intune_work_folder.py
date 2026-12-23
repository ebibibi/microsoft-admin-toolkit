"""Static checks: installers run as SYSTEM stay in a folder that users cannot write to.

Creating the folder needs Windows and is recorded in evidence.
"""
import re
import unittest
from pathlib import Path

REMEDIATIONS = Path(__file__).resolve().parents[1] / "Intune" / "Remediations"
ONE_RUN = ("NodeJsMsiUpdate", "MelissaPlayer", "VCRedistX64")
SDDL = "'D:P(A;OICI;FA;;;SY)(A;OICI;FA;;;BA)'"


def text(folder):
    return (REMEDIATIONS / folder / "Remediate.ps1").read_text(encoding="utf-8-sig").replace("\r\n", "\n")


def function(script, name):
    match = re.search(rf"^function {name} \{{.*?^\}}", script, re.S | re.M)
    return match.group(0) if match else ""


class WorkFolderTest(unittest.TestCase):
    def test_the_folder_is_restricted_at_creation(self):
        blocks = {function(text(folder), "New-SecureWorkDir") for folder in ONE_RUN}
        self.assertEqual(len(blocks), 1, "the inlined copies differ")
        for block in (*blocks, function(text("KeePassXCUpdate"), "Initialize-WorkDir")):
            self.assertIn(SDDL, block)
            self.assertIn("::CreateDirectory(", block)
            self.assertNotIn("New-Item", block)

    def test_downloads_go_to_a_new_folder_that_is_removed(self):
        for folder in ONE_RUN:
            with self.subTest(folder):
                script = text(folder)
                self.assertIn("[guid]::NewGuid()", function(script, "New-SecureWorkDir"))
                self.assertNotIn("$env:TEMP", script)
                body = script[script.index("\ntry {"):]
                self.assertLess(body.find("$WorkDir = New-SecureWorkDir"), body.index("-OutFile"))
                self.assertIn("$WorkDir = New-SecureWorkDir", body)
                self.assertIn("Remove-Item -Path $WorkDir -Recurse", body[body.rindex("finally"):])

    def test_a_kept_folder_and_file_must_have_a_trusted_owner(self):
        script = text("KeePassXCUpdate")
        self.assertIn("Test-TrustedOwner $WorkDir", function(script, "Initialize-WorkDir"))
        self.assertIn("ReparsePoint", function(script, "Initialize-WorkDir"))
        self.assertIn("Test-TrustedOwner $msi", function(script, "Get-CheckedMsi"))


if __name__ == "__main__":
    unittest.main()
