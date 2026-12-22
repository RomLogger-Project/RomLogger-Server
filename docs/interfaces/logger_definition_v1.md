# ロガー定義 XML の配布契約 v1（案）

| 項目 | 内容 |
| --- | --- |
| 版 | **0.1（案、2026-12-22）**。Android 側の合意後に 1.0 とし、それから実装する。1.0 以後は後方互換の追加だけにする |
| 対象 | Server（端末 API・管理 API・Web Console）と Android（定義の取込み） |
| 状態 | **未実装**。この文書のパス・表・画面はまだ存在しない |
| 確認した版 | Server main `7967010`、Android main `ccd9319`、Android PR #83 `b5992fb` |

RomRaider のロガー定義 XML（`logger_*.xml`）を所有者が PC のブラウザから登録し、ペアリング済みの端末が取得する。端末での手動取込みは残す。ECU とは通信しない。

## 1. 決めごと

1. **登録単位は車両。** 端末は、自分が属する車両の「現在の定義」1件だけを取得できる。端末を登録し直しても、同じ車両なら定義の再登録は要らない。
2. **中身は1バイトも変えない。** BOM・改行・DOCTYPE・コメントを含め、登録時のバイト列をそのまま返す。
3. **使えるかどうかの最終判断は端末。** Server の検査（§4.2）は取り違えの早期発見だけで、登録できても端末が拒否することがある。
4. **端末は失敗しても手元の定義を消さない。** 未登録・取下げ・エラーのどれでも、適用済みの定義を使い続ける。
5. **公開しない。** 公開リンク、MCP、管理 API からの本文の再取得は設けない。XML は再配布の許可を確認できていないため、リポジトリ・試験・CI には合成の XML だけを置く。

## 2. 端末 API

認証は既存の端末トークン（`Authorization: Bearer`）。車両はトークンから決まるので、要求に ID を含めない。エラーは wire v1 の共通形式。応答は `Cache-Control: no-store`（HTTP キャッシュ向けの指定で、端末が明示的に保存することは妨げない）。端末は応答の知らないキーを無視する。

### 2.1 現在の定義を確認 `GET /api/agent/v1/logger-definition`

登録あり（200）：

```json
{"status": "available",
 "definition": {
   "definition_id": "5b0c6c0e-0000-4000-8000-000000000001",
   "sha256": "<64桁の小文字16進>",
   "byte_size": 2400000,
   "file_name": "logger_synthetic.xml",
   "definition_version": "370",
   "registered_at": "2026-12-22T14:00:00+00:00"}}
```

未登録、または取下げ済み（200）：

```json
{"status": "none", "definition": null}
```

| キー | 内容 |
| --- | --- |
| `definition_id` | 登録ごとの UUID。**版の識別子**で、大小や順序の意味はない |
| `sha256` / `byte_size` | 登録したバイト列の SHA-256 と長さ。`sha256` は Android の `LoggerDefinitionParser` の `fingerprint` と同じ計算 |
| `file_name` | 表示専用。128 文字まで。**保存先のパスに使わない** |
| `definition_version` | `<logger version="…">` の値。表示専用。読み取れなければ `null` |

### 2.2 本文を取得 `GET /api/agent/v1/logger-definition/{definition_id}/content`

200 で XML のバイト列を返す。`Content-Type: application/xml`。

- `Accept-Encoding: gzip` があれば gzip で返すことがある。**`sha256` と `byte_size` は展開後のバイト列の値。** `Content-Length` や `ETag` で完全性を判定しない。OkHttp は `Accept-Encoding` を自分で指定しなければ自動で展開する。
- 現在の定義以外は 404 `DEFINITION_NOT_CURRENT`。確認と取得の間に差し替わった場合に起きるので、§2.1 から1回だけやり直す。
- 途中再開（Range）には対応しない。

### 2.3 応答の区別

| 応答 | 意味 | 端末の動作 |
| --- | --- | --- |
| 200 `available` | 登録あり | §3 |
| 200 `none` | **未登録** | 「Server に定義が登録されていません」。手元の定義は維持 |
| 404 で `error.code` がない | **未対応の Server** | この機能だけ止め、手動取込みを案内する。計測・送信は続ける。次の起動時に再確認してよい |
| 404 `DEFINITION_NOT_CURRENT` | 差し替わった・取り下げられた（§2.2 だけ） | §2.1 から1回だけやり直す |
| 401 `UNAUTHORIZED` | **認証エラー**（失効を含む） | 既存 API の 401 と同じ扱い |
| 429・5xx・通信断・途中切断 | 一時的な失敗 | 既存と同じ backoff で再試行。`Retry-After` があれば従う |

現行 main で未定義のパスを呼ぶと `404 {"detail":"Not Found"}` になり、`error.code` を含まないことを確認済み。

## 3. 端末の手順

1. **確認する時機**：ペアリング成功後、アプリの起動時、利用者の「今すぐ確認」。自動の定期確認を設けるなら 1 時間以上あける。計測指示の claim（数秒周期）には載せない。
2. **取得の要否**：`definition_id` が最後に処理したものと同じなら何もしない。違っても `sha256` が手元の定義と同じなら取得せず、`definition_id` だけ記録する。
3. **取得と照合**：8 MiB で打ち切る。展開後の長さと SHA-256 の両方が一致しなければ破棄し、再試行の対象にする。
4. **取込み**：既存の手動取込みと同じ検査と保存（`DefinitionCatalogStore.import`）を通す。拒否したら旧定義を維持し、理由を画面に出す。その `definition_id` は自動で再取得しない（利用者の操作では再試行してよい）。アプリを更新したときは1回だけ試し直す。
5. **切替**：計測中は切り替えず、次の計測開始前に反映する。
6. **手動取込みとの関係**：後から手動で取り込んだ定義を、同じ `definition_id` の配布で上書きしない。Server に新しい登録があったときだけ置き換える。
7. **反映後**：[能力情報](capability_snapshot_v1.md)を送り直す。`definition_fingerprint` に定義の `sha256` を入れる（現行 Android の実装と同じ）。Server はこれを照合して「端末に反映済み」と表示するため、**専用の結果報告 API は設けない**。

別の車両へ登録し直したら、最後に処理した `definition_id` の記録は捨てる。

## 4. 登録（所有者、PC のブラウザ）

### 4.1 管理 API

認証・監査・エラー形式は[管理 API v1](admin_api_v1.md)のまま（Web Console の owner だけ）。Android は使わない。

| 操作 | 内容 |
| --- | --- |
| `POST /admin/v1/vehicles/{vehicle_id}/logger-definitions` | 登録。`{"file_name": "…", "content_base64": "…"}`。新規は 201、現在の定義と同じ内容なら登録を増やさず 200 `already_registered` |
| `GET /admin/v1/vehicles/{vehicle_id}/logger-definitions` | 履歴（本文なし）と、端末ごとの反映状況（§3 の 7） |
| `POST /admin/v1/vehicles/{vehicle_id}/logger-definitions/{definition_id}/withdraw` | 取下げ。以後 §2.1 は `none`。端末に保存済みの定義は消えない |

新しく登録すると、それが現在の定義になる。前の版へ戻すときは、そのファイルを登録し直す。取下げで前の版が自動的に復活することはない。

本文を base64 の JSON で送るのは、管理 API の「変更は JSON だけ」という CSRF 対策を崩さず、文字コード変換によるバイトの変化も避けるため。この登録だけ本文上限を 12 MiB に広げ、ほかの管理 API は 64 KiB のままにする。

### 4.2 登録時の検査

上限は Android の `MAX_DEFINITION_BYTES` と同じ **8 MiB**（8,388,608 バイト）。

| 拒否する条件 | 理由 |
| --- | --- |
| 空、8 MiB 超 | 端末も拒否する |
| UTF-16 の BOM、NUL バイト | 端末は UTF-8 だけを受け付ける |
| ルート要素が `<logger>` でない | ECU 定義（`<roms>`）などの取り違え |
| `<!ENTITY` を含む | 端末が必ず拒否する |

**DOCTYPE は拒否しない**（外部参照・内部 DTD とも）。Server は XML パーサーに通さず、DTD や外部実体を読まない。ルート要素と `version` は先頭部分の文字列検査だけで得る。

## 5. 保存

- 新しい表 `v1_logger_definitions`（追加だけの migration）。本文は `bytea` で、登録後は変更できない。前の版の本文も残すが、端末には渡さない。
- DB ロール：`app`（端末 API）は読取りだけ、`admin` は追加・取下げと本文以外の列の読取り、`mcp` と Web の読取りロールは権限なし。
- DB のバックアップには XML が含まれる。バックアップの共有先も §1 の 5 に従う。
- 監査は `logger_definition.register`・`logger_definition.withdraw`。ファイル名と本文は記録しない。

## 6. 受入例（合成 XML だけを使う）

| # | 条件 | 期待 |
| --- | --- | --- |
| L1 | 未登録で確認 | 200 `none` |
| L2 | 内部 DTD・BOM・CRLF を含む約 2.3 MB の合成 XML を登録して取得 | 登録時と全バイト一致、SHA-256 一致。gzip の有無によらない |
| L3 | 別の車両の端末が L2 の `definition_id` を取得 | 404 `DEFINITION_NOT_CURRENT`（存在を知らせない） |
| L4 | 確認後に差し替え、古い ID で取得 | 404 `DEFINITION_NOT_CURRENT`、確認し直すと新しい ID |
| L5 | 失効した端末、トークンなし | 401 `UNAUTHORIZED` |
| L6 | 未対応の Server | 404、`error.code` なし |
| L7 | 同じ内容を再登録 | 200 `already_registered`、`definition_id` は不変 |
| L8 | 取下げ後に確認 | 200 `none`、端末の定義は維持 |
| L9 | 8 MiB ちょうど／1 バイト超過 | 登録可／拒否 |
| L10 | 取得を途中で切断 | 端末は破棄して再試行、旧定義は維持 |

## 7. Android 側の前提

- **内部 DTD の受理は Android PR #83 が必要。** main `ccd9319` のパーサーは内部 DTD を拒否するため、v370 は配布できても取り込めない。
- **応答サイズの上限。** 現行 `OkHttpAgentApi` は応答を 256 KiB で打ち切る。本文の取得には 8 MiB まで読める別経路が要る。呼出し全体の時限（現行 60 秒）も、遅い回線で足りるか確認する。
