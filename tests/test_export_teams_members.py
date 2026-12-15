"""Offline checks for Export-TeamsMembers.ps1 using a stub MicrosoftTeams module.

The stub answers only for the role it is asked for, so a role the script never
queries is missing from the report. Nothing here contacts a tenant.
"""
import csv
import os
import shutil
import subprocess
import tempfile
import unittest
from pathlib import Path

PWSH = shutil.which("pwsh")
REPO_ROOT = Path(__file__).resolve().parent.parent
SCRIPT = REPO_ROOT / "Teams" / "TeamおよびTeamメンバーの一覧表示" / "Export-TeamsMembers.ps1"

STUB_MODULE = """
function Connect-MicrosoftTeams { param([switch]$UseDeviceAuthentication) }
function Get-Team {
    [PSCustomObject]@{ GroupId = 'g1'; DisplayName = '営業部' }
    [PSCustomObject]@{ GroupId = 'g2'; DisplayName = 'No guests' }
}
function Get-TeamUser {
    param([string]$GroupId, [ValidateSet('Owner', 'Member', 'Guest')][string]$Role)
    $users = @(
        @{ G = 'g1'; R = 'Owner';  U = 'owner@example.com' }
        @{ G = 'g1'; R = 'Member'; U = 'member@example.com' }
        @{ G = 'g1'; R = 'Guest';  U = 'guest1@example.net' }
        @{ G = 'g1'; R = 'Guest';  U = 'guest2@example.net' }
        @{ G = 'g2'; R = 'Owner';  U = 'owner@example.com' }
    )
    $users | Where-Object { $_.G -eq $GroupId -and $_.R -eq $Role } |
        ForEach-Object { [PSCustomObject]@{ User = $_.U; Role = $_.R } }
}
Export-ModuleMember -Function *
"""

# pwsh puts the user's module folder ahead of an inherited PSModulePath, so a real
# MicrosoftTeams module would win and wait for a sign-in. Set the path inside the
# session, and refuse to run the script unless the stub is the only candidate.
LAUNCHER = """
$ErrorActionPreference = 'Stop'
$env:PSModulePath = $env:STUB_MODULES + [IO.Path]::PathSeparator + (Join-Path $PSHOME 'Modules')
$found = @(Get-Module -ListAvailable MicrosoftTeams)
if ($found.Count -ne 1 -or -not $found[0].Path.StartsWith($env:STUB_MODULES)) {
    throw 'The stub MicrosoftTeams module is not the only candidate.'
}
& $env:SCRIPT
"""


@unittest.skipUnless(PWSH, "pwsh not installed")
class ExportTeamsMembersTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        with tempfile.TemporaryDirectory() as temp:
            module = Path(temp) / "modules" / "MicrosoftTeams"
            module.mkdir(parents=True)
            (module / "MicrosoftTeams.psm1").write_text(STUB_MODULE, encoding="utf-8")
            result = subprocess.run(
                [PWSH, "-NoProfile", "-NonInteractive", "-Command", LAUNCHER],
                cwd=temp,
                env={**os.environ, "STUB_MODULES": str(module.parent), "SCRIPT": str(SCRIPT)},
                stdin=subprocess.DEVNULL,
                capture_output=True,
                text=True,
                timeout=120,
            )
            if result.returncode != 0:
                raise AssertionError(result.stdout + result.stderr)
            cls.raw = (Path(temp) / "TeamsReport.csv").read_bytes()
        cls.rows = list(csv.DictReader(cls.raw.decode("utf-8-sig").splitlines()))

    def test_guests_are_reported(self):
        self.assertEqual(self.rows[0]["Guests"], "guest1@example.net, guest2@example.net")

    def test_existing_columns_keep_their_order_and_values(self):
        self.assertEqual(list(self.rows[0]), ["TeamName", "Owners", "Members", "Guests"])
        self.assertEqual(self.rows[0]["Owners"], "owner@example.com")
        self.assertEqual(self.rows[0]["Members"], "member@example.com")

    def test_team_without_guests_keeps_its_row(self):
        self.assertEqual(self.rows[1]["TeamName"], "No guests")
        self.assertEqual(self.rows[1]["Guests"], "")

    def test_report_is_utf8_with_bom(self):
        self.assertTrue(self.raw.startswith(b"\xef\xbb\xbf"))
        self.assertEqual(self.rows[0]["TeamName"], "営業部")


if __name__ == "__main__":
    unittest.main()
