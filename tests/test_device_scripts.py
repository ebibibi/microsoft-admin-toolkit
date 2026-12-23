"""Offline checks for the DNS registry report and the SYSTEM saved credential functions."""
import csv
import tempfile
import unittest
from pathlib import Path

from tests.pwsh_stub import PWSH, REPO_ROOT, run_script

DNS_SCRIPT = REPO_ROOT / "ActiveDirectory" / "DNSClient" / "Check-DnsUpdateRegistry.ps1"
CREDENTIAL_SCRIPT = REPO_ROOT / "ActiveDirectory" / "SYSTEM保存資格情報の確認" / "SystemSavedCredential.ps1"

# The real InterfaceGuid is a string.
NET = """
function Get-NetAdapter {
    [CmdletBinding()] param()
    [pscustomobject]@{ InterfaceGuid = '{aaaaaaaa-0000-0000-0000-000000000001}'; Name = 'Ethernet' }
}
Export-ModuleMember -Function Get-NetAdapter
"""
REGISTRY = r"""
$null = New-PSDrive -Name HKLM -PSProvider FileSystem -Root ([IO.Path]::GetTempPath())
function Test-Path { param($LiteralPath) $true }
function Get-ItemProperty {
    [CmdletBinding()] param($LiteralPath)
    if ($env:FAIL -and $LiteralPath -match "$env:FAIL$") { throw 'access denied' }
    if ($LiteralPath -match 'Parameters$') { [pscustomobject]@{ DisableDynamicUpdate = 0 } } else { [pscustomobject]@{ Other = 1 } }
}
function Get-ChildItem {
    [CmdletBinding()] param($LiteralPath)
    $name = if ($LiteralPath -match 'Interfaces$') { '{aaaaaaaa-0000-0000-0000-000000000001}' } else { 'Adapter1' }
    [pscustomobject]@{ PSChildName = $name; PSPath = "HKLM:\$name" }
}
"""


@unittest.skipUnless(PWSH, "pwsh not installed")
class DnsRegistryReportTest(unittest.TestCase):
    def run_it(self, fail=""):
        with tempfile.TemporaryDirectory() as cwd:
            result = run_script(DNS_SCRIPT, {"NetAdapter": NET}, "& $env:SCRIPT", cwd, {"FAIL": fail}, REGISTRY)
            reports = {
                path.stem: list(csv.DictReader(path.read_text(encoding="utf-8-sig").splitlines()))
                for path in Path(cwd).glob("DNSUpdateRegistryReport_*/*.csv")
            }
            return result, reports

    def test_complete_report(self):
        result, reports = self.run_it()
        self.assertEqual(result.returncode, 0, result.stderr)
        row = reports["interfaces"][0]
        self.assertEqual((row["InterfaceName"], row["Value"], row["DNS_Update_Effective"]), ("Ethernet", "(not set)", "Enabled"))
        self.assertEqual([r["Present"] for r in reports["global"]], ["Yes"] + ["No"] * 5)
        self.assertEqual((reports["adapters"][0]["Effective"]), "1")

    def test_an_unreadable_global_value_is_not_the_default(self):
        result, reports = self.run_it("Parameters")
        self.assertNotEqual(result.returncode, 0)
        for row in reports["global"]:
            self.assertEqual((row["Present"], row["Value"], row["Effective"]), ("Unknown", "(取得失敗)", "Unknown"))
        self.assertEqual(reports["interfaces"][0]["DNS_Update_Effective"], "Unknown")

    def test_an_unreadable_interface_or_adapter_is_not_the_default(self):
        result, reports = self.run_it("000001}")
        self.assertNotEqual(result.returncode, 0)
        self.assertEqual(reports["interfaces"][0]["DNS_Update_Effective"], "Unknown")
        self.assertEqual(reports["adapters"][0]["Effective"], "1")
        _, reports = self.run_it("Adapter1")
        self.assertEqual((reports["adapters"][0]["Present"], reports["adapters"][0]["Effective"]), ("Unknown", "Unknown"))


@unittest.skipUnless(PWSH, "pwsh not installed")
class SavedCredentialTest(unittest.TestCase):
    def run_it(self, call):
        stub = """
        . $env:SCRIPT
        function Invoke-CmdkeyAsSystem { param($CmdkeyArguments) Write-Host "CMDKEY $CmdkeyArguments"; [pscustomobject]@{ ExitCode = 0; Output = 'x' } }
        function Get-SystemSavedCredential { }
        """
        with tempfile.TemporaryDirectory() as cwd:
            return run_script(CREDENTIAL_SCRIPT, {"NetAdapter": NET}, stub + call, cwd)

    def test_whatif_deletes_nothing(self):
        result = self.run_it("Remove-SystemSavedCredential -FullTarget 'Domain:target=dc1' -WhatIf")
        self.assertEqual(result.stderr, "")
        self.assertNotIn("CMDKEY", result.stdout)
        self.assertIn("Domain:target=dc1", result.stdout)

    def test_deletion_still_runs_without_a_prompt(self):
        result = self.run_it("Remove-SystemSavedCredential -FullTarget 'Domain:target=dc1'")
        self.assertIn("CMDKEY /delete:Domain:target=dc1", result.stdout)
        self.assertEqual(result.stderr, "")


if __name__ == "__main__":
    unittest.main()
