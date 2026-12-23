# Install the Microsoft Teams PowerShell module
# Install-Module -Name MicrosoftTeams -Force -AllowClobber

# Import the Microsoft Teams module
Import-Module MicrosoftTeams

# 接続やチーム一覧の取得に失敗したら、空のレポートを作らずに止める
$ErrorActionPreference = 'Stop'

# デバイスコード認証で接続（GUI環境がなくても動作する）
Connect-MicrosoftTeams -UseDeviceAuthentication

# 取得に失敗したものを空欄（該当なし）と区別するための目印と記録
$failedMark = "(取得失敗)"
$failures = New-Object System.Collections.Generic.List[string]

function Get-UserList {
    param([string]$Target, [scriptblock]$Query)
    try {
        @(& $Query | ForEach-Object { $_.User }) -join ", "
    } catch {
        $failures.Add("${Target}: $($_.Exception.Message)")
        $failedMark
    }
}

# Names come from users. Text such as "=1+1" would run as a formula when the report is opened in Excel.
function Protect-SpreadsheetText {
    process {
        foreach ($property in $_.PSObject.Properties) {
            if ($property.Value -is [string] -and $property.Value -match '^\s*[=+\-@]') { $property.Value = "'" + $property.Value }
        }
        $_
    }
}

# Get the list of Teams
$teams = Get-Team -ErrorAction Stop

# Prepare the CSV file
$output = @()

foreach ($team in $teams) {
    $teamId = $team.GroupId
    $teamName = $team.DisplayName

    # Get the team owners
    $ownerNames = Get-UserList "$teamName / Owner" { Get-TeamUser -GroupId $teamId -Role Owner -ErrorAction Stop }

    # Get the team members
    $memberNames = Get-UserList "$teamName / Member" { Get-TeamUser -GroupId $teamId -Role Member -ErrorAction Stop }

    # Get the team guests (guests are not returned by -Role Member)
    $guestNames = Get-UserList "$teamName / Guest" { Get-TeamUser -GroupId $teamId -Role Guest -ErrorAction Stop }

    # Add team info to the output array
    $output += [PSCustomObject]@{
        TeamName  = $teamName
        ChannelName  = "N/A"
        Owners    = $ownerNames
        Members   = $memberNames
        Guests    = $guestNames
    }

    # Get the list of channels for the team
    try {
        $channels = Get-TeamChannel -GroupId $teamId -ErrorAction Stop
    } catch {
        $failures.Add("$teamName / channels: $($_.Exception.Message)")
        $output += [PSCustomObject]@{
            TeamName     = $teamName
            ChannelName  = $failedMark
            Owners = $failedMark
            Members = $failedMark
            Guests = $failedMark
        }
        continue
    }

    foreach ($channel in $channels) {
        $channelName = $channel.DisplayName

        # Get the channel members
        $channelMemberNames = Get-UserList "$teamName / $channelName / Member" { Get-TeamChannelUser -GroupId $teamId -DisplayName $channelName -Role Member -ErrorAction Stop }

        # Get the channel owners
        $channelOwnerNames = Get-UserList "$teamName / $channelName / Owner" { Get-TeamChannelUser -GroupId $teamId -DisplayName $channelName -Role Owner -ErrorAction Stop }

        # Get the channel guests
        $channelGuestNames = Get-UserList "$teamName / $channelName / Guest" { Get-TeamChannelUser -GroupId $teamId -DisplayName $channelName -Role Guest -ErrorAction Stop }

        # Add channel info to the output array
        $output += [PSCustomObject]@{
            TeamName     = $teamName
            ChannelName  = $channelName
            Owners = $channelOwnerNames
            Members = $channelMemberNames
            Guests = $channelGuestNames
        }
    }
}

# Export to CSV (UTF-8 with BOM; the encoding name differs between PowerShell 7 and 5.1)
$finalPath = "TeamsReport.csv"
$encoding = if ($PSVersionTable.PSVersion.Major -ge 6) { 'utf8BOM' } else { 'UTF8' }
$output | Protect-SpreadsheetText | Export-Csv -Path $finalPath -NoTypeInformation -Encoding $encoding

Write-Host "Teams report exported to $finalPath"

if ($failures.Count -gt 0) {
    $failures | ForEach-Object { Write-Warning $_ }
    throw "The report is incomplete: $($failures.Count) queries failed. See the cells marked $failedMark."
}
