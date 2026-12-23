"""Offline checks for Invoke-ADStaleInventory.ps1 using stub ActiveDirectory and DnsServer commands."""
import csv
import tempfile
import unittest
from pathlib import Path

from tests.pwsh_stub import PWSH, REPO_ROOT, run_script

SCRIPT = REPO_ROOT / "ActiveDirectory" / "Invoke-ADStaleInventory" / "Invoke-ADStaleInventory.ps1"

# Forest: example.test (dc1) and child.example.test (dc2). "old" was demoted without cleanup.
AD = r"""
$config = 'CN=Configuration,DC=example,DC=test'
$sites = "CN=Sites,$config"
function Fail($cmdlet, $name) {
    if ($env:FAIL -eq $name) {
        $cmdlet.ThrowTerminatingError([Management.Automation.ErrorRecord]::new([Exception]::new("$name failed"), 'Stub', 'NotSpecified', $null))
    }
}
function Get-ADRootDSE {
    [CmdletBinding()] param()
    Fail $PSCmdlet 'rootdse'
    [pscustomobject]@{ configurationNamingContext = $config; defaultNamingContext = 'DC=example,DC=test' }
}
function Get-ADForest {
    [CmdletBinding()] param()
    [pscustomobject]@{ RootDomain = 'example.test'; Domains = @('example.test', 'child.example.test') }
}
function Get-ADDomainController {
    [CmdletBinding()] param($Filter, $Server = 'example.test')
    if ($Server -eq 'example.test') { [pscustomobject]@{ HostName = 'dc1.example.test'; Name = 'dc1' } }
    else { Fail $PSCmdlet 'child'; [pscustomobject]@{ HostName = 'dc2.child.example.test'; Name = 'dc2' } }
}
function Get-ADComputer {
    [CmdletBinding()] param($Filter, $Properties, $Server = 'example.test')
    if ($Filter -ne '*') {
        $name = $Filter -replace "^dnsHostName -eq '|'$"
        if ($name -match '^old' -or ($name -split '\.', 2)[1] -ne $Server) { return }
        return [pscustomobject]@{ DistinguishedName = "CN=$name"; Enabled = $true; whenCreated = (Get-Date); lastLogonTimestamp = $null }
    }
    Fail $PSCmdlet 'computers'
    [pscustomobject]@{ Name = 'pc1'; DistinguishedName = 'CN=pc1'; Enabled = $false; whenCreated = (Get-Date); lastLogonTimestamp = $null }
}
function Get-ADUser {
    [CmdletBinding()] param($Filter, $Properties)
    Fail $PSCmdlet 'users'
    $n = 499
    foreach ($name in 'Administrator', 'Guest', 'krbtgt', 'DefaultAccount', 'krbtgt_1234', '=1+1') {
        $n++
        $rid = if ($n -ge 504) { $n + 1000 } else { $n }
        [pscustomobject]@{ SamAccountName = $name; DistinguishedName = "CN=$name"; Enabled = $false; whenCreated = (Get-Date)
            lastLogonTimestamp = $null; PasswordNeverExpires = $false; SID = "S-1-5-21-1-2-3-$rid" }
    }
}
function Get-ADObject {
    [CmdletBinding()] param($SearchBase, $LDAPFilter, $Identity, $Properties)
    function Site($name) { [pscustomobject]@{ Name = $name; DistinguishedName = "CN=$name,$sites" } }
    function Subnet($cidr, $site) { [pscustomobject]@{ Name = $cidr; DistinguishedName = "CN=$cidr"; siteObject = "CN=$site,$sites" } }
    if ($Identity) {
        $name = ($Identity -split ',')[0] -replace '^CN='
        $suffix = if ($name -eq 'dc2') { 'child.example.test' } else { 'example.test' }
        return [pscustomobject]@{ DistinguishedName = $Identity; dNSHostName = "$name.$suffix" }
    }
    switch ($LDAPFilter) {
        '(objectClass=nTDSDSA)' {
            foreach ($name in 'dc1', 'dc2', 'old') { [pscustomobject]@{ DistinguishedName = "CN=NTDS Settings,CN=$name,CN=Servers,CN=Main,$sites" } }
        }
        '(objectClass=site)' { Fail $PSCmdlet 'sites'; Site 'Main'; if (-not $env:ONE_SITE) { Site 'Branch' } }
        '(objectClass=subnet)' {
            Fail $PSCmdlet 'subnets'
            Subnet '10.0.0.0/8' 'Main'; Subnet '192.168.0.0/16' 'Main'; Subnet '192.168.10.0/24' 'Branch'; Subnet '172.16.0.0/12' 'Main'
        }
        '(objectClass=siteLink)' {
            if ($SearchBase -match '^CN=IP,') {
                Fail $PSCmdlet 'links'
                $list = @("CN=Main,$sites"); if (-not $env:ONE_SITE) { $list += "CN=Branch,$sites" }
                [pscustomobject]@{ Name = 'DEFAULTIPSITELINK'; DistinguishedName = 'CN=link'; siteList = $list }
            }
        }
        '(objectClass=server)' { Fail $PSCmdlet 'servers'; if ($SearchBase -match 'CN=Main') { [pscustomobject]@{ Name = 'dc1' } } }
    }
}
Export-ModuleMember -Function Get-*
"""

DNS = r"""
function Get-DnsServerResourceRecord {
    [CmdletBinding()] param($ComputerName, $ZoneName, $Name)
    if ($ZoneName -like '_msdcs.*') {
        if ($env:FAIL -eq 'msdcs') { Write-Error 'access denied' -ErrorId 'WIN32 5'; return }
        # The text form of the real RecordData is only its class name.
        $data = [pscustomobject]@{ HostNameAlias = 'old.example.test.' }
        $data | Add-Member -MemberType ScriptMethod -Name ToString -Value { 'DnsServerResourceRecordCName' } -Force
        if ($env:MSDCS) { return [pscustomobject]@{ HostName = 'guid'; RecordData = $data } }
        return
    }
    $id = if ($env:FAIL -eq 'dns') { 'WIN32 5' } else { 'WIN32 9714' }
    Write-Error "Failed to get $Name" -ErrorId $id
}
Export-ModuleMember -Function Get-*
"""


@unittest.skipUnless(PWSH, "pwsh not installed")
class StaleInventoryTest(unittest.TestCase):
    def run_it(self, fail="", modules=None, **env):
        with tempfile.TemporaryDirectory() as cwd:
            modules = modules or {"ActiveDirectory": AD, "DnsServer": DNS}
            result = run_script(SCRIPT, modules, "& $env:SCRIPT -OutputPath out | Out-Null", cwd, {"FAIL": fail, **env})
            rows, note = [], None
            for path in Path(cwd, "out").glob("*"):
                if path.name.endswith("INCOMPLETE.txt"):
                    note = path.read_text(encoding="utf-8-sig")
                elif path.name.count("-") == 3:  # the file with every category
                    rows = list(csv.DictReader(path.read_text(encoding="utf-8-sig").splitlines()))
            return result, rows, note

    @staticmethod
    def names(rows, category):
        return sorted(r["Name"] for r in rows if r["Category"] == category)

    def test_only_the_demoted_dc_is_a_leftover(self):
        result, rows, note = self.run_it()
        self.assertEqual(self.names(rows, "DC-Metadata"), ["old.example.test"])
        self.assertIsNone(note)
        self.assertEqual(result.stderr, "")
        self.assertIn("[完了]", result.stdout)
        self.assertEqual(list(rows[0]), ["Category", "Name", "DN", "Detail", "LastSeen", "Confidence", "RecommendedAction"])

    def test_an_unreadable_domain_withholds_the_leftover_finding(self):
        result, rows, note = self.run_it("child")
        self.assertEqual(self.names(rows, "DC-Metadata"), [])
        self.assertIn("child.example.test", note)
        self.assertIn("[未完了]", result.stdout)
        self.assertNotEqual(result.stderr, "")
        self.assertEqual(self.names(rows, "Stale-Computer"), ["pc1"])

    def test_failed_reads_are_not_reported_as_nothing_found(self):
        for fail in ("users", "computers", "sites", "subnets", "links", "servers", "msdcs", "dns"):
            with self.subTest(fail):
                result, rows, note = self.run_it(fail)
                self.assertTrue(note)
                self.assertNotEqual(result.stderr, "")
                # Nothing about sites may be concluded from a failed read.
                self.assertFalse([r for r in rows if r["Category"] in ("AD-Site", "AD-SiteLink") and r["Confidence"] == "High"])
                self.assertFalse([r for r in rows if "存在しないサイト" in r["Detail"]])
                if fail == "subnets":
                    self.assertEqual(self.names(rows, "AD-Site"), [])

    def test_no_connection_stops_without_a_report(self):
        result, rows, _ = self.run_it("rootdse")
        self.assertEqual(rows, [])
        self.assertNotIn("[完了]", result.stdout)
        self.assertNotEqual(result.stderr, "")

    def test_built_in_accounts_are_not_deletion_candidates(self):
        _, rows, _ = self.run_it()
        self.assertEqual(self.names(rows, "Stale-User"), ["'=1+1"])

    def test_ipv4_ranges(self):
        _, rows, _ = self.run_it()
        subnets = [r for r in rows if r["Category"] == "AD-Subnet"]
        self.assertEqual([(r["Name"], r["Confidence"]) for r in subnets], [("192.168.0.0/16 ↔ 192.168.10.0/24", "Low")])

    def test_dns_leftovers_are_found_in_msdcs(self):
        self.assertEqual(self.names(self.run_it(MSDCS="1")[1], "Stale-DC-DNS"), ["old.example.test"])
        self.assertEqual(self.names(self.run_it()[1], "Stale-DC-DNS"), [])

    def test_a_missing_dns_module_is_reported(self):
        _, _, note = self.run_it(modules={"ActiveDirectory": AD})
        self.assertIn("DnsServer", note or "")

    def test_the_default_link_of_a_single_site_forest_is_normal(self):
        _, rows, _ = self.run_it(ONE_SITE="1")
        self.assertEqual(self.names(rows, "AD-SiteLink"), [])


if __name__ == "__main__":
    unittest.main()
