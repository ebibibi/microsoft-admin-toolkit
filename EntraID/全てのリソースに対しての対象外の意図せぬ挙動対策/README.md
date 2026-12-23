# setattribute.ps1

Entra ID のサービスプリンシパルにカスタムセキュリティ属性を設定するスクリプトです。

## 概要

条件付きアクセスポリシーなどで特定のアプリケーションを除外対象として識別するために、カスタムセキュリティ属性 `isExcludeApp` を設定します。

## 前提条件

- PowerShell 7 以上
- Microsoft.Graph モジュール
- 以下のカスタムセキュリティ属性が事前に作成済みであること:
  - 属性セット: `isExcludeApps`
  - 属性定義: `isExcludeApp`

## 必要な権限

- Application.ReadWrite.All
- Directory.ReadWrite.All
- CustomSecAttributeAssignment.ReadWrite.All

## 使い方

```powershell
pwsh ./setattribute.ps1
```

## 設定方法

スクリプト内の `$excludedAppNames` 配列に、除外対象としたいアプリケーションの DisplayName を記載します。

```powershell
$excludedAppNames = @(
    "ConditionalAccessTest",
    "Sample App A",
    "Sample App B"
)
```

## 動作

1. Microsoft Graph に接続
2. すべてのサービスプリンシパルを取得
3. 各アプリケーションに対して:
   - 除外リストに含まれる場合: `isExcludeApp = "true"`
   - 含まれない場合: `isExcludeApp = "false"`

## 安全のための動作

- 変更する前に、接続先のテナント ID とアカウントを表示します。別のテナントなら Ctrl+C で止めてください。
- `-WhatIf` を付けると、何も変更せずに予定だけを表示します。`-Confirm` を付けると、1件ずつ確認します。
- **テナント内のすべてのサービスプリンシパルに書き込みます。** 除外リストに無いアプリは、手作業で `"true"` にしてあっても `"false"` に上書きします。最初に `-WhatIf` で確認してください。
- DisplayName は重複できます。同じ名前のアプリはすべて `"true"` になるため、一致が1件でない名前は警告します。
- サインインや一覧の取得に失敗したときは、何も変更しません。一部の更新に失敗したときは、残りを続けて終了コード 1 で終わります。

## 認証について

スクリプト実行時にデバイスコード認証が行われます。
表示されるコードを https://microsoft.com/devicelogin で入力して認証してください。
