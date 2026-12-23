[CmdletBinding(SupportsShouldProcess)]
param()

# 接続や一覧の取得に失敗したら、何も変更せずに止める
$ErrorActionPreference = 'Stop'

try {
    # Microsoft Graph SDK に接続（デバイスコード認証）
    Connect-MgGraph -Scopes "Application.ReadWrite.All", "Directory.ReadWrite.All", "CustomSecAttributeAssignment.ReadWrite.All", "Application.Read.All", "CustomSecAttributeAssignment.Read.All" -UseDeviceCode

    # 別のテナントを変更しないよう、接続先を表示する
    $context = Get-MgContext
    Write-Host "接続先: テナント $($context.TenantId) / アカウント $($context.Account)"

    # 除外対象アプリの DisplayName のリストをここに記述
    $excludedAppNames = @(
        "ConditionalAccessTest",
        "Sample App A",
        "Sample App B"
    )

    # 属性セットと定義名（既に作成済みのものを使用）
    $attributeSetName = "isExcludeApps"
    $attributeDefinitionName = "isExcludeApp"

    # すべての ServicePrincipal を取得（ページング対応）
    $allApps = @()
    $nextLink = "https://graph.microsoft.com/v1.0/servicePrincipals"
    do {
        $result = Invoke-MgGraphRequest -Method GET -Uri $nextLink
        $allApps += $result.value
        $nextLink = $result.'@odata.nextLink'
    } while ($nextLink)
} catch {
    Write-Error "準備中にエラーが発生したため、何も変更していません: $($_.Exception.Message)" -ErrorAction Continue
    exit 1
}

Write-Host "合計アプリ数: $($allApps.Count)"

# DisplayName は重複できるので、0件と複数件は人が確かめられるように知らせる
foreach ($name in $excludedAppNames) {
    $matchCount = @($allApps | Where-Object { $_.DisplayName -eq $name }).Count
    if ($matchCount -ne 1) {
        Write-Warning "除外対象 '$name' に一致するアプリは $matchCount 件です。"
    }
}

# アプリごとに属性をセット
$failedCount = 0
foreach ($app in $allApps) {
    $attributeValue = if ($excludedAppNames -contains $app.DisplayName) { "true" } else { "false" }

    # 属性セットの設定
    $params = @{
        customSecurityAttributes = @{
            $attributeSetName = @{
                "@odata.type" = "#Microsoft.DirectoryServices.CustomSecurityAttributeValue"
                $attributeDefinitionName = $attributeValue
            }
        }
    }

    if (-not $PSCmdlet.ShouldProcess("$($app.DisplayName) ($($app.Id))", "$attributeDefinitionName = $attributeValue")) { continue }
    try {
        Update-MgServicePrincipal -ServicePrincipalId $app.Id -BodyParameter $params -ErrorAction Stop
        Write-Host "[OK] $($app.DisplayName): $attributeValue"
    } catch {
        $failedCount++
        Write-Warning "[NG] $($app.DisplayName): $($_.Exception.Message)"
    }
}

if ($failedCount -gt 0) {
    Write-Error "$($allApps.Count) 件中 $failedCount 件の更新に失敗しました。" -ErrorAction Continue
    exit 1
}
exit 0
