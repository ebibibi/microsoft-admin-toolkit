[CmdletBinding(SupportsShouldProcess)]
param (
    [Parameter(Mandatory=$true)]
    [string]$UserId,  # ユーザーのメールIDを受け取る
    [Parameter(Mandatory=$true)]
    [string]$SecurityGroup,  # セキュリティグループの名前を受け取る
    [Parameter(Mandatory=$true)]
    [string]$adminUserId # ExchangeOnlineに接続する管理者ユーザー名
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

# 別のテナントを変更しないよう、接続先を表示する
Get-ConnectionInformation -ErrorAction SilentlyContinue | Where-Object { $_.State -eq 'Connected' } | ForEach-Object {
    Write-Host "接続先: テナント $($_.TenantID) / アカウント $($_.UserPrincipalName)"
}

try {
    # 変更する前に、対象がすべて1件に決まることを確かめる
    $currentUser = @(Get-User -Identity $adminUserId -ErrorAction Stop)
    $group = @(Get-DistributionGroup -Identity $SecurityGroup -ErrorAction Stop)
    $user = @(Get-Recipient -Identity $UserId -ErrorAction Stop)

    if ($currentUser.Count -ne 1) { throw "管理者 '$adminUserId' を1件に特定できません（$($currentUser.Count) 件）。" }
    if ($group.Count -ne 1) { throw "セキュリティグループ '$SecurityGroup' を1件に特定できません（$($group.Count) 件）。" }
    if ($user.Count -ne 1) { throw "ユーザー '$UserId' を1件に特定できません（$($user.Count) 件）。" }

    # 現在のユーザーがManagedByに含まれているかを確認
    if ($group[0].ManagedBy -notcontains $currentUser[0].Name -and
        $PSCmdlet.ShouldProcess($SecurityGroup, "'$($currentUser[0].Name)' を ManagedBy に追加")) {
        # 現在のユーザーをManagedBy属性に追加
        Set-DistributionGroup -Identity $SecurityGroup -ManagedBy @{Add="$($currentUser[0].Name)"} -BypassSecurityGroupManagerCheck -ErrorAction Stop
        Write-Output "現在のユーザーをグループ '$SecurityGroup' のManagedBy属性に追加しました。"
    }

    # ユーザーをグループに追加
    if ($PSCmdlet.ShouldProcess($SecurityGroup, "'$UserId' をメンバーに追加")) {
        Add-DistributionGroupMember -Identity $SecurityGroup -Member $UserId -ErrorAction Stop
        Write-Output "ユーザー '$UserId' をセキュリティグループ '$SecurityGroup' に追加しました。"
    }
} catch {
    Write-Error "エラーが発生しました: $_"
    exit 1
}
exit 0
