"""Checks every PowerShell file for syntax errors and for text Windows PowerShell 5.1 would misread."""
import os
import subprocess
import unittest

from tests.pwsh_stub import PWSH, REPO_ROOT

SCRIPTS = sorted(REPO_ROOT.rglob("*.ps1"))
PARSE = """
foreach ($path in $env:PATHS -split "`n") {
    $errors = $null
    [void][Management.Automation.Language.Parser]::ParseFile($path, [ref]$null, [ref]$errors)
    foreach ($e in $errors) { "${path}:$($e.Extent.StartLineNumber) $($e.Message)" }
}
"""


class ScriptFilesTest(unittest.TestCase):
    def test_non_ascii_scripts_have_a_bom(self):
        # Without a BOM, Windows PowerShell 5.1 reads the file in the system code page.
        self.assertTrue(SCRIPTS)
        missing = [
            str(path.relative_to(REPO_ROOT)) for path in SCRIPTS
            if not (data := path.read_bytes()).isascii() and not data.startswith(b"\xef\xbb\xbf")
        ]
        self.assertEqual(missing, [])

    @unittest.skipUnless(PWSH, "pwsh not installed")
    def test_scripts_parse(self):
        result = subprocess.run(
            [PWSH, "-NoProfile", "-NonInteractive", "-Command", PARSE],
            env={**os.environ, "PATHS": "\n".join(map(str, SCRIPTS))},
            stdin=subprocess.DEVNULL, capture_output=True, text=True, timeout=120)
        self.assertEqual((result.returncode, result.stdout, result.stderr), (0, "", ""))


if __name__ == "__main__":
    unittest.main()
