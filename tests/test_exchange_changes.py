"""Offline checks for the scripts that change Exchange Online, using a stub module."""
import tempfile
import unittest
from pathlib import Path

from tests.pwsh_stub import PWSH, REPO_ROOT, calls, run_script

EXCHANGE = REPO_ROOT / "Exchange"
RIGHTS = EXCHANGE / "共有メールボックスへの権限付与" / "Add-RightsToSharedMailbox.ps1"
RIGHTS_MANY = EXCHANGE / "共有メールボックスへの権限付与" / "Add-RightsToSharedMailboxes.ps1"
ADDRESS = EXCHANGE / "セカンダリアドレスの追加" / "Add-SecondaryAddressToMailbox.ps1"
GROUP = EXCHANGE / "セキュリティグループへの追加" / "Add-UserToSecurityGroup.ps1"

# Failures are non-terminating unless the caller asks for Stop, like the real cmdlets.
STUB = """
function Log($text) { Add-Content -LiteralPath $env:CALL_LOG -Value $text -Encoding utf8 }
function Test-Fail($name) { ($env:FAIL -split ',') -contains $name }
function Connect-ExchangeOnline { param([switch]$Device, $ShowProgress) }
function Get-ExoMailbox { param($ResultSize) [pscustomobject]@{ Name = 'any' } }
function Get-ConnectionInformation {
    [CmdletBinding()] param()
    [pscustomobject]@{ State = 'Connected'; TenantID = 'stub-tenant'; UserPrincipalName = 'admin@example.com' }
}
function Add-MailboxPermission {
    [CmdletBinding(SupportsShouldProcess)] param($Identity, $User, $AccessRights, $InheritanceType)
    if (Test-Fail "FullAccess:$Identity") { Write-Error "denied $Identity"; return }
    Log "FullAccess $Identity $User"
}
function Add-RecipientPermission {
    [CmdletBinding(SupportsShouldProcess)] param($Identity, $Trustee, $AccessRights)
    if (Test-Fail "SendAs:$Identity") { Write-Error "denied $Identity"; return }
    Log "SendAs $Identity $Trustee"
}
function Get-Mailbox {
    [CmdletBinding()] param($Identity)
    [pscustomobject]@{ EmailAddresses = @('SMTP:shared@example.com', 'smtp:old@example.com') }
}
function Set-Mailbox {
    [CmdletBinding()] param($Identity, $EmailAddresses)
    if (Test-Fail 'Set-Mailbox') { Write-Error 'denied'; return }
    $text = if ($EmailAddresses -is [hashtable]) { "Add=$($EmailAddresses.Add)" } else { "Replace=$($EmailAddresses -join ';')" }
    Log "Set-Mailbox $Identity $text"
}
function Get-User {
    [CmdletBinding()] param($Identity)
    if (Test-Fail 'Get-User') { Write-Error 'not found'; return }
    [pscustomobject]@{ Name = 'Admin'; RecipientType = 'UserMailbox' }
}
function Get-DistributionGroup {
    [CmdletBinding()] param($Identity)
    if (Test-Fail 'Get-DistributionGroup') { Write-Error 'not found'; return }
    [pscustomobject]@{ Name = $Identity; ManagedBy = @('Someone') }
}
function Get-Recipient {
    [CmdletBinding()] param($Identity)
    if (Test-Fail 'Get-Recipient') { Write-Error 'not found'; return }
    [pscustomobject]@{ Name = $Identity }
}
function Set-DistributionGroup {
    [CmdletBinding()] param($Identity, $ManagedBy, [switch]$BypassSecurityGroupManagerCheck)
    Log "Set-DistributionGroup $Identity Add=$($ManagedBy.Add)"
}
function Add-DistributionGroupMember {
    [CmdletBinding()] param($Identity, $Member)
    if (Test-Fail 'Add-DistributionGroupMember') { Write-Error 'denied'; return }
    Log "Add-DistributionGroupMember $Identity $Member"
}
Export-ModuleMember -Function *-*
"""


@unittest.skipUnless(PWSH, "pwsh not installed")
class ExchangeChangeTest(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.cwd = temp.name

    def run_it(self, script, args, fail=""):
        result = run_script(
            script, {"ExchangeOnlineManagement": STUB}, f"& $env:SCRIPT {args}; exit $LASTEXITCODE",
            self.cwd, {"FAIL": fail},
        )
        return result, calls(self.cwd)

    def test_rights_are_granted_and_target_tenant_is_shown(self):
        result, log = self.run_it(RIGHTS, "-SharedMailbox box@example.com -User u@example.com")
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(log, ["FullAccess box@example.com u@example.com", "SendAs box@example.com u@example.com"])
        self.assertIn("stub-tenant", result.stdout)

    def test_failed_grant_is_not_reported_as_success(self):
        result, log = self.run_it(RIGHTS, "-SharedMailbox box@example.com -User u@example.com", "FullAccess:box@example.com")
        self.assertEqual(result.returncode, 1)
        self.assertNotIn("付与しました", result.stdout)
        self.assertEqual(log, [])

    def test_whatif_changes_nothing(self):
        cases = [
            (RIGHTS, "-SharedMailbox box@example.com -User u@example.com -WhatIf"),
            (RIGHTS_MANY, "-User u@example.com -SharedMailboxesRaw \"a@example.com`nb@example.com\" -WhatIf"),
            (ADDRESS, "-Mailbox shared@example.com -email new@example.com -WhatIf"),
            (GROUP, "-UserId u@example.com -SecurityGroup g -adminUserId admin@example.com -WhatIf"),
        ]
        for script, args in cases:
            with self.subTest(script=script.name):
                result, log = self.run_it(script, args)
                self.assertEqual(result.returncode, 0, result.stderr)
                self.assertEqual(log, [])
                self.assertNotIn("付与しました", result.stdout)
                self.assertNotIn("追加しました", result.stdout)

    def test_bulk_run_continues_and_names_the_failed_mailbox(self):
        result, log = self.run_it(
            RIGHTS_MANY, "-User u@example.com -SharedMailboxesRaw \"a@example.com`nb@example.com\"", "FullAccess:a@example.com")
        self.assertEqual(result.returncode, 1)
        self.assertNotIn("'a@example.com' の処理が正常に完了", result.stdout)
        self.assertIn("'b@example.com' の処理が正常に完了", result.stdout)
        self.assertEqual(log, ["FullAccess b@example.com u@example.com", "SendAs b@example.com u@example.com"])

    def test_bulk_run_succeeds_when_every_mailbox_succeeds(self):
        result, _ = self.run_it(RIGHTS_MANY, "-User u@example.com -SharedMailboxesRaw 'a@example.com'")
        self.assertEqual(result.returncode, 0, result.stderr)

    def test_address_is_added_without_rewriting_the_list(self):
        result, log = self.run_it(ADDRESS, "-Mailbox shared@example.com -email new@example.com")
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(log, ["Set-Mailbox shared@example.com Add=smtp:new@example.com"])

    def test_existing_address_is_left_alone(self):
        for address in ("old@example.com", "shared@example.com"):
            with self.subTest(address=address):
                _, log = self.run_it(ADDRESS, f"-Mailbox shared@example.com -email {address}")
                self.assertEqual(log, [])

    def test_failed_address_change_exits_with_an_error(self):
        result, _ = self.run_it(ADDRESS, "-Mailbox shared@example.com -email new@example.com", "Set-Mailbox")
        self.assertEqual(result.returncode, 1)
        self.assertNotIn("追加しました", result.stdout)

    def test_group_owner_changes_only_after_every_lookup_succeeds(self):
        for failing in ("Get-User", "Get-Recipient", "Get-DistributionGroup"):
            with self.subTest(failing=failing):
                result, log = self.run_it(
                    GROUP, "-UserId u@example.com -SecurityGroup g -adminUserId admin@example.com", failing)
                self.assertEqual(result.returncode, 1)
                self.assertEqual(log, [])

    def test_admin_with_a_mailbox_becomes_owner_then_member_is_added(self):
        result, log = self.run_it(GROUP, "-UserId u@example.com -SecurityGroup g -adminUserId admin@example.com")
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(log, ["Set-DistributionGroup g Add=Admin", "Add-DistributionGroupMember g u@example.com"])

    def test_failed_membership_change_is_not_reported_as_success(self):
        result, _ = self.run_it(
            GROUP, "-UserId u@example.com -SecurityGroup g -adminUserId admin@example.com", "Add-DistributionGroupMember")
        self.assertEqual(result.returncode, 1)
        self.assertNotIn("に追加しました。\n", result.stdout.replace("ManagedBy属性に追加しました。\n", ""))


if __name__ == "__main__":
    unittest.main()
