"""Offline checks for Generate-M365InventoryReport.ps1 with stub Graph and Exchange modules."""
import csv
import shutil
import tempfile
import unittest
from pathlib import Path

from tests.pwsh_stub import PWSH, REPO_ROOT, run_script

SCRIPT = REPO_ROOT / "All" / "Generate-M365InventoryReport.ps1"
SETUP = REPO_ROOT / "All" / "Setup-InventoryReportPrereqs.ps1"

GRAPH = """
function Test-Fail($name) { ($env:FAIL -split ',') -contains $name }
function Stop-Statement($cmdlet, $text) {
    $cmdlet.ThrowTerminatingError([Management.Automation.ErrorRecord]::new(
        [Exception]::new($text), 'Stub', 'NotSpecified', $null))
}
function Connect-MgGraph { [CmdletBinding()] param($Scopes, [switch]$NoWelcome, [switch]$UseDeviceCode)
    if (Test-Fail 'connect') { Stop-Statement $PSCmdlet 'sign-in failed' } }
function Disconnect-MgGraph { }
function Get-MgContext { [pscustomobject]@{ Account = 'admin@example.com'; TenantId = 'stub-tenant' } }
function New-StubUser($id) {
    [pscustomobject]@{ id = $id; displayName = $(if ($id -eq 'guest1') { '=1+1' } else { "Name $id" }); mail = "$id@example.com"; userPrincipalName = "$id@example.com"
        accountEnabled = $true; proxyAddresses = @("smtp:$id@example.com"); externalUserState = 'Accepted'; userType = 'Member' }
}
function Get-MgUser {
    [CmdletBinding()] param([switch]$All, $Filter, $Property, $UserId)
    if ($UserId) {
        if ($UserId -eq 'gone') { Write-Error 'user not found'; return }
        return New-StubUser $UserId
    }
    if ((Test-Fail 'users') -and $Filter -match 'Member') { Stop-Statement $PSCmdlet 'users unavailable' }
    New-StubUser $(if ($Filter -match 'Guest') { 'guest1' } else { 'user1' })
}
function Get-MgGroup {
    [CmdletBinding()] param([switch]$All, $Filter, $Property)
    if ($Filter -and (Test-Fail 'teams')) { Stop-Statement $PSCmdlet 'teams unavailable' }
    [pscustomobject]@{ id = 't1'; displayName = '営業部'; mail = 't1@example.com'; mailNickname = 't1'; mailEnabled = $true
        groupTypes = @('Unified'); visibility = 'Private'; createdDateTime = '2026-01-01'; proxyAddresses = @() }
}
function New-Reference($id, $type = 'user') {
    [pscustomobject]@{ Id = $id; AdditionalProperties = @{ '@odata.type' = "#microsoft.graph.$type"; displayName = "Ref $id" } }
}
function Get-MgGroupMember { [CmdletBinding()] param($GroupId, [switch]$All)
    if (Test-Fail 'members') { Stop-Statement $PSCmdlet 'members unavailable' }
    New-Reference 'm1'; New-Reference 'gone'; New-Reference 'm3' }
function Get-MgGroupOwner { [CmdletBinding()] param($GroupId, [switch]$All)
    New-Reference 'o1'; New-Reference 'app1' 'servicePrincipal'
    if ($All) { New-Reference 'o101' } }
Export-ModuleMember -Function *-Mg*
"""

EXO = """
function Test-Fail($name) { ($env:FAIL -split ',') -contains $name }
function Connect-ExchangeOnline { [CmdletBinding()] param([switch]$Device) }
function Disconnect-ExchangeOnline { [CmdletBinding(SupportsShouldProcess)] param() }
function Get-ConnectionInformation { [CmdletBinding()] param() [pscustomobject]@{ State = 'Connected' } }
function Get-ExoMailbox { [CmdletBinding()] param($Identity, $RecipientTypeDetails, $ResultSize, $Properties)
    if (Test-Fail 'mailboxes') { throw 'mailboxes unavailable' }
    [pscustomobject]@{ Guid = 'g'; DisplayName = 'Box'; PrimarySmtpAddress = 'box@example.com'; UserPrincipalName = 'box@example.com'
        EmailAddresses = @('SMTP:box@example.com'); GrantSendOnBehalfTo = @() } }
function Get-ExoMailboxPermission { [CmdletBinding()] param($Identity)
    if (Test-Fail 'permissions') { throw 'permissions unavailable' } }
function Get-ExoRecipientPermission { [CmdletBinding()] param($Identity) }
function Get-ExoRecipient { [CmdletBinding()] param($RecipientTypeDetails, $ResultSize) }
function Get-DistributionGroupMember { [CmdletBinding()] param($Identity, $ResultSize) }
Export-ModuleMember -Function *-*
"""


@unittest.skipUnless(PWSH, "pwsh not installed")
class InventoryReportTest(unittest.TestCase):
    def run_it(self, fail=""):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        # The script writes next to itself, so run a copy.
        script = Path(shutil.copy(SCRIPT, temp.name))
        result = run_script(
            script, {"Microsoft.Graph": GRAPH, "ExchangeOnlineManagement": EXO},
            "& $env:SCRIPT; exit $LASTEXITCODE", temp.name, {"FAIL": fail})
        output = Path(temp.name) / "output"
        rows = {p.stem: list(csv.DictReader(p.read_text(encoding="utf-8-sig").splitlines())) for p in output.glob("*.csv")}
        notes = [p.read_text(encoding="utf-8-sig") for p in output.glob("*INCOMPLETE*")]
        return result, rows, notes

    def test_one_unreadable_member_does_not_drop_the_others(self):
        result, rows, notes = self.run_it()
        self.assertEqual([r["MemberId"] for r in rows["TeamMembers"]], ["m1", "gone", "m3"])
        self.assertEqual(rows["TeamMembers"][0]["MemberUPN"], "m1@example.com")
        self.assertEqual(rows["TeamMembers"][1]["MemberUPN"], "")
        self.assertNotEqual(result.returncode, 0)
        self.assertIn("gone", notes[0])

    def test_every_owner_page_and_non_user_owner_is_reported(self):
        _, rows, _ = self.run_it()
        self.assertEqual([r["OwnerId"] for r in rows["TeamOwners"]], ["o1", "app1", "o101"])
        self.assertEqual(rows["TeamOwners"][1]["OwnerType"], "Group/Other")

    def test_failed_queries_are_named_and_the_rest_is_still_exported(self):
        cases = {"users": "Users", "teams": "Teams", "members": "TeamMembers",
                 "mailboxes": "SharedMailboxes", "permissions": "FullAccess"}
        for fail, name in cases.items():
            with self.subTest(fail=fail):
                result, rows, notes = self.run_it(fail)
                self.assertNotEqual(result.returncode, 0)
                self.assertEqual(len(notes), 1)
                self.assertIn(name, notes[0])
                self.assertEqual(len(rows["Guests"]), 1)

    def test_columns_and_file_names_are_unchanged(self):
        _, rows, _ = self.run_it()
        self.assertEqual(sorted(rows), sorted([
            "Users", "Guests", "Groups", "Teams", "TeamMembers", "TeamOwners", "SharedMailboxes",
            "SharedMailboxPermissions", "DistributionGroups", "DLMembers"]))
        self.assertEqual(list(rows["TeamMembers"][0]), [
            "ParentTeamId", "ParentTeamName", "MemberId", "MemberDisplayName", "MemberUPN", "MemberEmail", "MemberType"])
        self.assertEqual(list(rows["TeamOwners"][0]), [
            "ParentTeamId", "ParentTeamName", "OwnerId", "OwnerDisplayName", "OwnerUPN", "OwnerEmail", "OwnerType"])
        self.assertEqual(rows["Teams"][0]["displayName"], "営業部")

    def test_names_are_not_exported_as_formulas(self):
        _, rows, _ = self.run_it()
        self.assertEqual(rows["Guests"][0]["displayName"], "'=1+1")
        self.assertEqual(rows["Users"][0]["accountEnabled"], "True")

    def test_setup_does_not_claim_success_after_a_failed_sign_in(self):
        modules = {"Microsoft.Graph": GRAPH, "ExchangeOnlineManagement": EXO, "ImportExcel": "function Export-Excel { }"}
        prelude = "function Update-Module { param($Name, $ErrorAction) }"
        for fail, code in (("", 0), ("connect", 1)):
            with self.subTest(fail=fail), tempfile.TemporaryDirectory() as cwd:
                result = run_script(SETUP, modules, "& $env:SCRIPT; exit $LASTEXITCODE", cwd, {"FAIL": fail}, prelude)
                self.assertEqual(result.returncode, code, result.stderr)
                self.assertEqual("Prerequisite setup finished." in result.stdout, code == 0)


if __name__ == "__main__":
    unittest.main()
