# Add-SecondaryAddressToMailbox.ps1

このスクリプトは指定されたメールボックスに、セカンダリアドレスを追加するスクリプトです。

## 前提条件

- PowerShell 7 以上
- ExchangeOnlineManagement モジュール

## 使い方

```powershell
pwsh ./Add-SecondaryAddressToMailbox.ps1 -Mailbox '<メールボックスのアドレス>' -email '<追加するセカンダリアドレス>'
```

### 例

```powershell
pwsh ./Add-SecondaryAddressToMailbox.ps1 -Mailbox 'shared@example.com' -email 'alias@example.com'
```

## 動作

1. Exchange Onlineへの接続状態を確認
2. 未接続の場合、デバイスコード認証で接続（ブラウザでの認証が必要）
3. 指定メールボックスの現在のメールアドレス一覧を表示
4. セカンダリアドレスが既に存在するか確認
5. 存在しなければ追加

## 安全のための動作

- 変更する前に、接続先のテナント ID とアカウントを表示します。別のテナントなら Ctrl+C で止めてください。
- `-WhatIf` を付けると、何も変更せずに予定だけを表示します。`-Confirm` を付けると、1件ずつ確認します。
- 変更前のアドレス一覧を、実行したフォルダーの `mailaddresses.txt` に保存します（毎回上書き。`-WhatIf` のときは保存しません）。
- 失敗した場合は終了コード 1 で終わります。

## 認証について

スクリプト実行時にExchange Onlineに未接続の場合、デバイスコード認証が行われます。
表示されるコードを https://microsoft.com/devicelogin で入力して認証してください。
