[CmdletBinding(SupportsShouldProcess)]
param (
    [Parameter(Mandatory=$true)]
    [string]$SharedMailbox,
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
    try {
        Import-Module ExchangeOnlineManagement -DisableNameChecking -Force
        Write-Host "Exchange Online Management モジュールを読み込みました。"

        # デバイスコード認証で接続（GUI環境がなくても動作する）
        Connect-ExchangeOnline -Device -ShowProgress $false
        Write-Host "Exchange Onlineに接続しました。"
    } catch {
        Write-Error "Exchange Online Management モジュールの読み込みまたは接続に失敗しました: $($_.Exception.Message)"
        exit 1
    }
} else {
    Write-Host "既にExchange Onlineに接続されています。"
}

# 別のテナントを変更しないよう、接続先を表示する
Get-ConnectionInformation -ErrorAction SilentlyContinue | Where-Object { $_.State -eq 'Connected' } | ForEach-Object {
    Write-Host "接続先: テナント $($_.TenantID) / アカウント $($_.UserPrincipalName)"
}

$granted = @()
try {
    # フルメールボックスアクセス権限を付与します
    if ($PSCmdlet.ShouldProcess($SharedMailbox, "'$User' に FullAccess を付与")) {
        Add-MailboxPermission -Identity $SharedMailbox -User $User -AccessRights FullAccess -InheritanceType All -Confirm:$false -ErrorAction Stop
        $granted += 'FullAccess'
        Write-Host "ユーザー '$User' に '$SharedMailbox' へのフルメールボックスアクセス権限を付与しました。"
    }

    # メールボックス所有者として送信する権限を付与します
    if ($PSCmdlet.ShouldProcess($SharedMailbox, "'$User' に SendAs を付与")) {
        Add-RecipientPermission -Identity $SharedMailbox -Trustee $User -AccessRights SendAs -Confirm:$false -ErrorAction Stop
        $granted += 'SendAs'
        Write-Host "ユーザー '$User' に '$SharedMailbox' から送信する権限 (SendAs) を付与しました。"
    }
} catch {
    $done = if ($granted) { $granted -join ', ' } else { 'なし' }
    Write-Error "権限付与中にエラーが発生しました（付与済み: $done）: $($_.Exception.Message)"
    exit 1
}
exit 0
