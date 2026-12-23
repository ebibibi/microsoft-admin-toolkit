"""Offline checks: an export must not show a failed query as an empty result."""
import csv
import tempfile
import unittest
from pathlib import Path

from tests.pwsh_stub import PWSH, REPO_ROOT, run_script

TEAMS = REPO_ROOT / "Teams" / "TeamおよびTeamメンバーの一覧表示" / "Export-TeamsMembers.ps1"
CHANNELS = REPO_ROOT / "Teams" / "Teamチャンネル一覧およびメンバーの一覧表示" / "Export-TeamsMembers_IncludeChannels.ps1"
USER_INFO = REPO_ROOT / "Exchange" / "ユーザー情報を出力" / "Get-UserInformation.ps1"
MARK = "(取得失敗)"

TEAMS_STUB = """
function Stop-Statement($cmdlet, $text) {
    $cmdlet.ThrowTerminatingError([Management.Automation.ErrorRecord]::new(
        [Exception]::new($text), 'Stub', 'NotSpecified', $null))
}
function Connect-MicrosoftTeams { [CmdletBinding()] param([switch]$UseDeviceAuthentication)
    if ($env:FAIL -eq 'connect') { Stop-Statement $PSCmdlet 'sign-in failed' } }
function Get-Team { [CmdletBinding()] param()
    if ($env:FAIL -in 'connect', 'teams') { Stop-Statement $PSCmdlet 'teams unavailable' }
    [pscustomobject]@{ GroupId = 'g1'; DisplayName = $(if ($env:FAIL -eq 'formula') { '=1+1' } else { '営業部' }) }
    [pscustomobject]@{ GroupId = 'g2'; DisplayName = 'Second' } }
function Get-TeamUser { [CmdletBinding()] param($GroupId, $Role)
    if ($env:FAIL -eq 'users' -and $GroupId -eq 'g1' -and $Role -eq 'Owner') { Stop-Statement $PSCmdlet 'users unavailable' }
    [pscustomobject]@{ User = "$Role-$GroupId@example.com" } }
function Get-TeamChannel { [CmdletBinding()] param($GroupId)
    if ($env:FAIL -eq 'channels' -and $GroupId -eq 'g1') { Stop-Statement $PSCmdlet 'channels unavailable' }
    [pscustomobject]@{ DisplayName = 'General' } }
function Get-TeamChannelUser { [CmdletBinding()] param($GroupId, $DisplayName, $Role)
    if ($env:FAIL -eq 'channelusers' -and $GroupId -eq 'g1') { Stop-Statement $PSCmdlet 'channel users unavailable' }
    [pscustomobject]@{ User = "$Role-$DisplayName@example.com" } }
Export-ModuleMember -Function *-Team*, Connect-MicrosoftTeams
"""

EXO_STUB = """
function Connect-ExchangeOnline { param([switch]$Device, $ShowProgress) }
function Get-ExoMailbox { param($ResultSize) }
function Get-Recipient { [CmdletBinding()] param($Identity)
    if ($env:FAIL -eq 'recipient') { Write-Error 'recipient not found'; return }
    [pscustomobject]@{ LastName = 'Doe'; FirstName = 'Jo'; DisplayName = 'Jo Doe'; PrimarySmtpAddress = 'u@example.com' } }
function Get-DistributionGroup { [CmdletBinding()] param($ResultSize)
    foreach ($n in 'Large', 'Other') { [pscustomobject]@{ Identity = $n; Name = $n } } }
function Get-DistributionGroupMember { [CmdletBinding()] param([Parameter(Position = 0)]$Identity, $ResultSize)
    if ($env:FAIL -eq 'members' -and $Identity -eq 'Other') { Write-Error 'members unavailable'; return }
    # The service returns 1,000 members unless ResultSize asks for more.
    if ($Identity -eq 'Large' -and $ResultSize -eq 'Unlimited') { [pscustomobject]@{ PrimarySmtpAddress = 'u@example.com' } }
    [pscustomobject]@{ PrimarySmtpAddress = $null } }
function Get-Mailbox { [CmdletBinding()] param($RecipientTypeDetails, $ResultSize)
    foreach ($n in 'box1', 'box2') { [pscustomobject]@{ Alias = $n; Name = $n } } }
function Get-MailboxPermission { [CmdletBinding()] param($Identity, $User)
    if ($env:FAIL -eq 'permissions' -and $Identity -eq 'box2') { Write-Error 'permissions unavailable'; return }
    if ($Identity -eq 'box1') { [pscustomobject]@{ User = $User } } }
Export-ModuleMember -Function *-*
"""


@unittest.skipUnless(PWSH, "pwsh not installed")
class ExportFailureTest(unittest.TestCase):
    def export(self, script, fail):
        with tempfile.TemporaryDirectory() as cwd:
            result = run_script(script, {"MicrosoftTeams": TEAMS_STUB}, "& $env:SCRIPT; exit $LASTEXITCODE", cwd, {"FAIL": fail})
            report = Path(cwd) / "TeamsReport.csv"
            rows = list(csv.DictReader(report.read_text(encoding="utf-8-sig").splitlines())) if report.exists() else None
            return result, rows

    def test_no_report_is_written_when_the_team_list_fails(self):
        for script in (TEAMS, CHANNELS):
            for fail in ("connect", "teams"):
                with self.subTest(script=script.name, fail=fail):
                    result, rows = self.export(script, fail)
                    self.assertNotEqual(result.returncode, 0)
                    self.assertIsNone(rows)

    def test_unreadable_cell_is_marked_and_other_teams_are_exported(self):
        for script in (TEAMS, CHANNELS):
            with self.subTest(script=script.name):
                result, rows = self.export(script, "users")
                self.assertNotEqual(result.returncode, 0)
                self.assertEqual(rows[0]["Owners"], MARK)
                self.assertEqual(rows[0]["Members"], "Member-g1@example.com")
                self.assertEqual(rows[-1]["TeamName"], "Second")
                self.assertNotIn(MARK, rows[-1].values())

    def test_unreadable_channels_are_marked(self):
        result, rows = self.export(CHANNELS, "channels")
        self.assertNotEqual(result.returncode, 0)
        self.assertEqual([(r["TeamName"], r["ChannelName"]) for r in rows],
                         [("営業部", "N/A"), ("営業部", MARK), ("Second", "N/A"), ("Second", "General")])
        result, rows = self.export(CHANNELS, "channelusers")
        self.assertNotEqual(result.returncode, 0)
        self.assertEqual(rows[1]["Owners"], MARK)

    def test_complete_export_succeeds(self):
        for script in (TEAMS, CHANNELS):
            with self.subTest(script=script.name):
                result, rows = self.export(script, "")
                self.assertEqual(result.returncode, 0, result.stderr)
                self.assertEqual(rows[0]["Guests"], "Guest-g1@example.com")

    def test_names_are_not_exported_as_formulas(self):
        for script in (TEAMS, CHANNELS):
            with self.subTest(script=script.name):
                result, rows = self.export(script, "formula")
                self.assertEqual(result.returncode, 0, result.stderr)
                self.assertEqual(rows[0]["TeamName"], "'=1+1")
                self.assertEqual(rows[0]["Owners"], "Owner-g1@example.com")

    def user_info(self, fail=""):
        with tempfile.TemporaryDirectory() as cwd:
            return run_script(USER_INFO, {"ExchangeOnlineManagement": EXO_STUB},
                              "& $env:SCRIPT -User u@example.com; exit $LASTEXITCODE", cwd, {"FAIL": fail})

    def test_user_information_reads_large_groups(self):
        result = self.user_info()
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertIn("所属グループ: Large\n", result.stdout)
        self.assertIn("権限を持っている共有メールボックス: box1\n", result.stdout)

    def test_user_information_names_what_it_could_not_check(self):
        for fail, name in (("members", "Other"), ("permissions", "box2")):
            with self.subTest(fail=fail):
                result = self.user_info(fail)
                self.assertNotEqual(result.returncode, 0)
                self.assertRegex(result.stdout, rf"確認できなかった.*{name}")

    def test_user_information_stops_when_the_user_is_not_found(self):
        result = self.user_info("recipient")
        self.assertNotEqual(result.returncode, 0)
        self.assertNotIn("所属グループ", result.stdout)


if __name__ == "__main__":
    unittest.main()
