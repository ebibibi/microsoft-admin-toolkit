param (
    [Parameter(Mandatory=$true)]
    [string]$User
)

# Exchange Onlineに接続済みかどうかを判定する関数
function Test-ExchangeOnlineConnection {
    try {
        # Get-ExoMailboxを使って接続の確認を試みる
        Get-ExoMailbox -ResultSize 1 > $null
        return $true
    } catch {
        return $false
    }
}

# Exchange Onlineに接続されていない場合のみ接続を実行
if (-not (Test-ExchangeOnlineConnection)) {
    Import-Module ExchangeOnlineManagement
    # デバイスコード認証で接続（GUI環境がなくても動作する）
    Connect-ExchangeOnline -Device -ShowProgress $false
    Write-Host "Exchange Onlineに接続しました。"
} else {
    Write-Host "既にExchange Onlineに接続されています。"
}

# ユーザー情報を取得・表示する
$recipientObject = @(Get-Recipient -Identity $User -ErrorAction Stop)
if ($recipientObject.Count -ne 1) { throw "ユーザー '$User' を1件に特定できません（$($recipientObject.Count) 件）。" }
$recipientObject = $recipientObject[0]
if (-not $recipientObject.PrimarySmtpAddress) { throw "ユーザー '$User' にメールアドレスがないため、所属と権限を確認できません。" }
Write-Host "姓: $($recipientObject.LastName)"
Write-Host "名: $($recipientObject.FirstName)"
Write-Host "表示名: $($recipientObject.DisplayName)"
Write-Host "メールアドレス: $($recipientObject.PrimarySmtpAddress)"

# 読めなかったものを「所属していない」「権限がない」と区別して最後に表示する
$uncheckedGroups = @()
$groups = @()
foreach ($group in Get-DistributionGroup -ResultSize Unlimited -ErrorAction Stop) {
    try {
        # 既定では 1,000 人までしか返らない
        $members = Get-DistributionGroupMember -Identity $group.Identity -ResultSize Unlimited -ErrorAction Stop
        if ($members | Where-Object { $_.PrimarySmtpAddress -eq $recipientObject.PrimarySmtpAddress }) { $groups += $group }
    } catch {
        $uncheckedGroups += $group.Name
    }
}
Write-Host "所属グループ: $($groups.Name -join ', ')"

$uncheckedMailboxes = @()
$sharedMailboxes = @()
foreach ($mailbox in Get-Mailbox -RecipientTypeDetails SharedMailbox -ResultSize Unlimited -ErrorAction Stop) {
    try {
        if (Get-MailboxPermission -Identity $mailbox.Alias -User $recipientObject.PrimarySmtpAddress -ErrorAction Stop) { $sharedMailboxes += $mailbox }
    } catch {
        $uncheckedMailboxes += $mailbox.Name
    }
}
Write-Host "権限を持っている共有メールボックス: $($sharedMailboxes.Name -join ', ')"

if ($uncheckedGroups) { Write-Host "確認できなかったグループ: $($uncheckedGroups -join ', ')" -ForegroundColor Yellow }
if ($uncheckedMailboxes) { Write-Host "確認できなかった共有メールボックス: $($uncheckedMailboxes -join ', ')" -ForegroundColor Yellow }
if ($uncheckedGroups -or $uncheckedMailboxes) { exit 1 }
exit 0
