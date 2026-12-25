# RomLogger Server（製品版 v1）

車載クライアント（Android／Windows Agent）から送られる ECU・GNSS・IMU の読み取り計測データを PostgreSQL に保存し、認証付き MCP を通じて ChatGPT／Claude などの AI から検索・統計・計測計画の下書きを行うためのサーバーです。

> **現状（2026-12-20、Server MVP 区切り時点）**
> - 製品 v1 の受信 API・参照層・計測計画（承認と模擬配送）・認証付き MCP・端末ペアリング・本番用 Compose は実装済みで、**合成データ**による自動受入（PostgreSQL 16、CI の使い捨て Compose）は PASS しています。
> - 専用本番VPSで非公開構築と、合成データ限定の HTTPS 入口公開試験を行いました。ChatGPT／Claude の実接続（認証、付与車両だけの取得、権限外の拒否、再起動後とトークン更新後の継続）をオーナーが確認し、サーバー側の構築・受入は完了扱いです（合成データのみ）。
> - **実車・Android 実機・実データでの受入は未実施**です。走行中の計測切替や ECU 書き込みは実装していません。
>
> 詳細な PASS／FAIL／NOT RUN／BLOCKED の一覧は [Server MVP 現況と引継ぎ](docs/server_mvp_status.md) を参照してください。

## すぐに動かす

```bash
git clone https://github.com/RomLogger-Project/RomLogger-Server.git
cd RomLogger-Server
docker compose up -d --build
docker compose logs web        # 確認コードが表示される
```

`http://localhost:8080` を開き、確認コードを入力して最初の利用者を作ります。`.env` は不要で、公開 URL、AI 接続、利用者、SSO はブラウザーで設定します。ポートもドメインも1つで足ります。スマホや AI をつなぐには HTTPS の入口が必要です。手順、更新、バックアップは [1台で動かす手順](docs/ops/standalone.md) にあります。

## 構成

次の図と表は、`compose.production.yaml` による従来の構成です。


```mermaid
flowchart LR
  subgraph Clients["車載クライアント（別リポジトリ）"]
    A["Android アプリ<br/>ECU・GNSS・IMU"]
    W["Windows Agent<br/>RRBridge（凍結中）"]
  end
  subgraph AI["AI クライアント"]
    C["ChatGPT / Claude<br/>（カスタムコネクタ）"]
  end
  CF["Cloudflare edge<br/>TLS 終端"] --> T["cloudflared<br/>（外向き接続のみ）"] --> N["nginx<br/>127.0.0.1:18080<br/>ホスト・パス限定"]
  A -- "HTTPS + 端末 Bearer" --> CF
  W -. "HTTPS + 端末 Bearer" .-> CF
  C -- "HTTPS + OAuth" --> CF
  N -- "/api/agent/v1/*, /health" --> API["api-v1<br/>FastAPI 127.0.0.1:18083"]
  N -- "/mcp, OAuth 経路" --> MCP["product-mcp<br/>FastMCP 127.0.0.1:18090"]
  MCP -- "上流 IdP" --> E["Microsoft Entra ID<br/>（単一テナント）"]
  API --> DB[("PostgreSQL 16<br/>v1_* テーブル")]
  MCP --> DB
```

| 構成要素 | 実体 | 定義場所 |
| --- | --- | --- |
| 製品 Agent API | `product_v1.api:app`（FastAPI）。端末 Bearer 認証、原子的 ACK | [product_v1/](product_v1/README.md) |
| 製品 MCP | `python -m product_mcp`（FastMCP の OAuth プロキシ＋Entra ID）。付与表による reader／planner と車両スコープ | [product_mcp/](product_mcp/README.md) |
| DB | PostgreSQL 16、Alembic（`python -m product_v1.migrate`）。現行 head は `0018_vehicle_device_admin` | `product_v1/migrations/` |
| 単独構成 | `compose.yaml`（`.env` なし。入口の nginx が1ポートで受け、パスで振り分ける） | [1台で動かす手順](docs/ops/standalone.md) |
| 本番 Compose | `compose.production.yaml`（`--env-file .env.production`、単体で使う。旧 `compose.poc.yaml` と重ねない） | [本番運用の最小準備](docs/ops/production_readiness.md) |
| 入口 | nginx と Cloudflare named tunnel（`deploy/ingress/compose.ingress.yaml`、製品 Compose とは独立） | [入口 README](deploy/ingress/README.md) |
| Web Console（任意） | `webconsole/`（閲覧 SPA＋API、読み取り専用ロール `romlogger_web`）と管理 API `product_v1/admin_api`（専用ロール `romlogger_admin`、内部 network のみ）。本番 Compose への任意 overlay `compose.webconsole.yaml`（例、適用はオーナー承認後）。既定の本番構成には含まれません。Web はアプリ自身のログインが必須（既定はユーザー名・パスワード、汎用 OIDC SSO は任意、Cloudflare Access は不要で任意の外側の層）。最初の owner は `docker compose ... exec web python -m romlogger_web.auth.cli create-owner --username <name>` で作成。管理 API へは Web が署名する owner assertion で接続 | [webconsole/README.md](webconsole/README.md)、[認証の運用](webconsole/docs/ops/operations.md)（§7）、[Web 認証契約](docs/interfaces/web_auth_v1.md) |
| ローカル開発用 | `compose.poc.yaml` + `compose.product-v1.yaml` + `compose.product-mcp.yaml`（loopback のみ） | [Server runbook](docs/ops/server_runbook.md) |

Traefik や Authentik などは使っていません。旧PoC の Caddy（`Caddyfile`）は旧 `compose.poc.yaml` 専用です。

## できること（現行実装の範囲）

- **データ受信**：端末ごとの Bearer で、ECU・GNSS・IMU の観測をバッチ受信します。バッチ単位で 1 トランザクションに保存し、commit 後にだけ ACK を返します。原本 ID による重複排除と再送に対応し、実測（`device_sensor`）と合成（`synthetic`）を区別します。run／segment／sequence の単位で記録します。
- **検索・統計（MCP）**：車両一覧、最新状態、項目一覧、計測 run 一覧、時系列取得、短期統計を提供します。値には単位、取得時刻と受信時刻、鮮度（stale）、合成フラグが付きます。欠測は `null` と理由で返し、補完しません。
- **計測計画**：MCP からは下書きの保存だけを行います（planner 権限）。承認はサーバー上の CLI で内容ハッシュを確認して行い、配送は模擬端末に限定しています。実車へ設定を適用するスイッチはありません。
- **端末の初回登録**：管理者が発行する短期・単回の 8 桁ペアリングコードと、サーバー URL を入力して登録します（[契約](docs/interfaces/device_enrollment_v1.md)）。有効化には秘密鍵の設定が必要で、既定では無効です。
- **端末座標系の IMU**：未校正のまま保存しています。車両基準の横 G などとして扱う機能はありません（[#92](https://github.com/RomLogger-Project/RomLogger-Server/issues/92)）。

API の一覧は [Agent API v1 OpenAPI](docs/interfaces/agent_api_v1.openapi.json) と [通信契約 v1](docs/interfaces/server_agent_wire_v1.md)、MCP ツールの一覧は [製品MCP運用ガイド §6](docs/ops/product_mcp.md) にあります。

## 始め方

| 立場 | 最初に読む資料 |
| --- | --- |
| AI から使う利用者（ChatGPT／Claude） | [Entra／ChatGPT／Claude 接続手順](docs/ops/product_mcp_entra_chatgpt_setup.md)。管理者に `get_my_access` の `subject` を伝え、reader の付与を受けます |
| はじめて動かす人 | [1台で動かす手順](docs/ops/standalone.md) |
| サーバー管理者（従来の構成） | [本番運用の最小準備](docs/ops/production_readiness.md)、[入口 README](deploy/ingress/README.md)、[Server runbook](docs/ops/server_runbook.md) |
| 端末を登録する管理者 | [ペアリング登録 runbook](docs/ops/device_enrollment.md) |
| 開発者 | [AGENTS.md](AGENTS.md)、[ドキュメント一覧](docs/README.md)、[総合受入の手順と受入表](docs/ops/acceptance_s4.md) |

従来の構成での初回の最小手順は次のとおりです。詳細と注意点、更新時の手順（`git` で固定 SHA に更新してから `up -d --build`。`.env.production` はコピーし直さない）は上記の資料を正本としてください。

```bash
# 初回だけ：既存の .env.production を上書きしない（-n）。秘密を入れる前に 0600 にする
cp -n .env.production.example .env.production && chmod 600 .env.production   # CHANGE_ME をすべて端末で置換
docker compose -f compose.production.yaml --env-file .env.production up -d --build
docker compose -f compose.production.yaml --env-file .env.production ps
# 管理操作（owner 接続の一回実行コンテナ）
docker compose -f compose.production.yaml --env-file .env.production --profile ops run --rm mcp-admin show --subject '<issuer>|<sub>'
```

`.env.production` を変更したら、`restart` ではなく `up -d` で該当コンテナを作り直してください（`restart` は新しい設定を読み込みません）。

## 制約と安全方針

- ECU への書き込み、ROM の読み書き、DTC 消去などの車両操作は実装しません。計測は読み取りだけです。例外は Android 版の故障コード消去だけで、端末の許可スイッチと毎回の本人確認が必要です。Server や AI からは消去できません。
- 走行中の計測設定の切替、常駐 LLM による自律計画、音声（Live）での運用は対象外か未検証です。
- 位置情報は認証と車両スコープの対象です。実 GNSS を MCP で扱う前に [#91](https://github.com/RomLogger-Project/RomLogger-Server/issues/91) を決める必要があります。
- 公開リポジトリのため、実ホスト名・ID・座標・秘密値はリポジトリに置きません。資料中の値はすべて例示用です。

## 関連リポジトリ

| リポジトリ | 役割 |
| --- | --- |
| [RomLogger-Android](https://github.com/RomLogger-Project/RomLogger-Android) | Android 車載クライアント（ECU・GNSS・IMU の取得、送信、表示）。Lab での実機検証（Android 端末から隔離 Server への HTTPS 送信・再送、実測 IMU など）は Android 側で実施済み。本番 Server との結合と実 ECU は未検証 |
| [RomLogger-Windows](https://github.com/RomLogger-Project/RomLogger-Windows) | Windows 版 RomRaider 連携 Agent（RRBridge）。Server MVP の間は追加開発を凍結 |

## 旧PoC について

2026年10月の旧PoC（`app/`、`compose.poc.yaml`、静的 Bearer の `/mcp`、匿名の `voice-demo`、X270 模擬エージェント）はリポジトリに残っていますが、製品の手順ではありません。説明は [旧PoC README](docs/legacy/poc_readme.md) に移しました。

## ライセンス

このリポジトリのコードと文書は [MIT License](LICENSE) です。依存ライブラリはそれぞれのライセンスに従います。RomRaider のコードと Logger 定義 XML は含まれておらず、このライセンスの対象ではありません。 Android アプリと Windows Agent のライセンスは、それぞれのリポジトリに従います。
