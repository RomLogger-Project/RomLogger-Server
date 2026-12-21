# 独立リポジトリへの移し方

独立リポジトリ `zawa356/RomLogger_WebConsole` の作成は、この作業環境の GitHub 権限で拒否されました（`POST /user/repos` → 403 Resource not accessible by integration）。指示書 §0 に従い、RomRaiderServer の一時ブランチ `experiment/web-console-transfer` の `webconsole-standalone/` に自己完結した形で置いています。**このブランチは Server の main へマージしません。**

## 移行手順（オーナーの手元 PC で実行）

1. GitHub で空の private リポジトリ `RomLogger_WebConsole` を作成（README なし）。
2. 履歴付きで切り出して push:
   ```bash
   git clone --branch experiment/web-console-transfer https://github.com/zawa356/RomRaiderServer rr-transfer
   cd rr-transfer
   git subtree split --prefix=webconsole-standalone -b webconsole-main
   git push https://github.com/zawa356/RomLogger_WebConsole webconsole-main:main
   ```
3. 新リポジトリでは `webconsole-standalone/.github/workflows/ci.yml` がルートの `.github/workflows/ci.yml` になり、そのまま CI が動きます。
4. Claude の Project に新リポジトリを追加し、以後の作業は新リポジトリで行う。
5. 移行を確認したら、RomRaiderServer の `experiment/web-console-transfer` ブランチ（ルートの一時ワークフロー `.github/workflows/webconsole-transfer.yml` を含む）を削除してよい（この環境からはブランチ削除が拒否されるため手元で実行）。
