# Add-RightsToSharedMailbox.ps1

このスクリプトは指定された共有メールボックスに、指定されたユーザーのフルアクセス権限と所有者権限を追加するスクリプトです。

# Add-RightsToSharedMailboxes.ps1

このスクリプトは指定された複数の共有メールボックスに、指定されたユーザーのフルアクセス権限と所有者権限を追加するスクリプトです。

## 使用方法

### 1. 文字列で直接指定する方法
```powershell
.\Add-RightsToSharedMailboxes.ps1 -User "user@example.com" -SharedMailboxesRaw "mailbox1@example.com
mailbox2@example.com
mailbox3@example.com"
```

### 2. ファイルから読み込む方法（推奨）
```powershell
# まず、メールボックスのリストをファイルに保存します
@"
mailbox1@example.com
mailbox2@example.com
mailbox3@example.com
"@ > mailboxes.txt

# ファイルを指定して実行します
.\Add-RightsToSharedMailboxes.ps1 -User "user@example.com" -SharedMailboxesFile "mailboxes.txt"
```

この方法では、PowerShellの入力制限に悩まされることなく、大量のメールボックスを処理できます。

## 安全のための動作

- 変更する前に、接続先のテナント ID とアカウントを表示します。別のテナントなら Ctrl+C で止めてください。
- `-WhatIf` を付けると、何も変更せずに予定だけを表示します。`-Confirm` を付けると、1件ずつ確認します。
- 失敗した場合は、付与済みの権限を表示して終了コード 1 で終わります。複数版は残りのメールボックスを続けて処理し、最後に失敗したものを一覧で表示します。

## 前提条件

- PowerShell 7 以上
- ExchangeOnlineManagement モジュール

## 認証について

スクリプト実行時にExchange Onlineに未接続の場合、デバイスコード認証が行われます。
表示されるコードを https://microsoft.com/devicelogin で入力して認証してください。
