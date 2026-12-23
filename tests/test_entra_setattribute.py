"""Offline checks for setattribute.ps1 using stub Microsoft Graph commands."""
import tempfile
import unittest

from tests.pwsh_stub import PWSH, REPO_ROOT, calls, run_script

SCRIPT = REPO_ROOT / "EntraID" / "全てのリソースに対しての対象外の意図せぬ挙動対策" / "setattribute.ps1"

STUB = """
function Log($text) { Add-Content -LiteralPath $env:CALL_LOG -Value $text -Encoding utf8 }
# The real cmdlets end only the failing statement; the calling script keeps running.
function Stop-Statement($cmdlet, $text) {
    $cmdlet.ThrowTerminatingError([Management.Automation.ErrorRecord]::new(
        [Exception]::new($text), 'Stub', 'NotSpecified', $null))
}
function Connect-MgGraph {
    [CmdletBinding()] param($Scopes, [switch]$UseDeviceCode)
    if ($env:FAIL -eq 'connect') { Stop-Statement $PSCmdlet 'sign-in failed' }
}
function Get-MgContext { [pscustomobject]@{ TenantId = 'stub-tenant'; Account = 'admin@example.com' } }
function Invoke-MgGraphRequest {
    [CmdletBinding()] param($Method, $Uri)
    Log "GET $Uri"
    if ($Uri -match 'page2') {
        if ($env:FAIL -eq 'page2') {
            if (@(Get-Content $env:CALL_LOG).Count -gt 5) { [Environment]::Exit(99) }
            Stop-Statement $PSCmdlet 'page 2 failed'
        }
        return @{ value = @(@{ id = '3'; displayName = 'Other' }) }
    }
    @{ value = @(@{ id = '1'; displayName = 'Sample App A' }, @{ id = '2'; displayName = 'Sample App A' })
       '@odata.nextLink' = 'https://graph.microsoft.com/v1.0/servicePrincipals?page2' }
}
function Update-MgServicePrincipal {
    [CmdletBinding()] param($ServicePrincipalId, $BodyParameter)
    if ($env:FAIL -eq "update$ServicePrincipalId") { Write-Error 'denied'; return }
    Log "SET $ServicePrincipalId $($BodyParameter.customSecurityAttributes.isExcludeApps.isExcludeApp)"
}
Export-ModuleMember -Function *-*
"""


@unittest.skipUnless(PWSH, "pwsh not installed")
class SetAttributeTest(unittest.TestCase):
    def run_it(self, args="", fail=""):
        with tempfile.TemporaryDirectory() as cwd:
            result = run_script(SCRIPT, {"Microsoft.Graph": STUB}, f"& $env:SCRIPT {args}; exit $LASTEXITCODE", cwd, {"FAIL": fail})
            return result, [c for c in calls(cwd) if c.startswith("SET")]

    def test_every_page_is_updated_and_the_tenant_is_shown(self):
        result, sets = self.run_it()
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(sets, ["SET 1 true", "SET 2 true", "SET 3 false"])
        self.assertIn("stub-tenant", result.stdout)

    def test_names_that_match_nothing_or_several_apps_are_reported(self):
        result, _ = self.run_it()
        self.assertRegex(result.stdout, r"Sample App A.*2")
        self.assertIn("ConditionalAccessTest", result.stdout)

    def test_whatif_changes_nothing(self):
        result, sets = self.run_it("-WhatIf")
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(sets, [])
        self.assertNotIn("[OK]", result.stdout)

    def test_nothing_changes_when_sign_in_or_a_page_fails(self):
        for fail in ("connect", "page2"):
            with self.subTest(fail=fail):
                result, sets = self.run_it(fail=fail)
                self.assertEqual(result.returncode, 1)
                self.assertEqual(sets, [])

    def test_failed_update_is_counted_and_the_rest_continue(self):
        result, sets = self.run_it(fail="update1")
        self.assertEqual(result.returncode, 1)
        self.assertEqual(sets, ["SET 2 true", "SET 3 false"])
        self.assertNotIn("[OK] Sample App A: true\n[OK] Sample App A: true", result.stdout)


if __name__ == "__main__":
    unittest.main()
