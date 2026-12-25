# Lab（隔離環境）での検証手順

外部公開なし・合成データのみ・自作リソースだけを作って消す手順です。他タスクのコンテナ・ボリュームは触らず、`docker system prune` 等の全体削除はしません。

```bash
git clone --branch sprint/web-console-w1-w4 https://github.com/RomLogger-Project/RomLogger-Server rlweb-lab
cd rlweb-lab/webconsole
cp lab.env.example lab.env
sed -i "s/^LAB_ADMIN_PASSWORD=.*/LAB_ADMIN_PASSWORD=$(openssl rand -hex 16)/; s/^LAB_WEB_PASSWORD=.*/LAB_WEB_PASSWORD=$(openssl rand -hex 16)/" lab.env
docker compose -f compose.lab.yaml --env-file lab.env up -d --build
docker compose -f compose.lab.yaml --env-file lab.env run --rm seed      # LAB_BULK_HOURS=1 で 1 時間分の追加 run
curl -s http://127.0.0.1:28091/api/status          # contract.ok = true
# 権限: web ロールで秘密列・書込みが失敗すること
docker compose -f compose.lab.yaml --env-file lab.env exec db psql -U lab_admin -d rlweb_lab \
  -c "SET ROLE romlogger_web; SELECT token_sha256 FROM v1_devices;"      # permission denied
# ブラウザ E2E（Node と Chromium がある場合）
cd frontend && npm ci && E2E_BASE_URL=http://127.0.0.1:28091 npx playwright test --trace off; cd ..
# 片付け（このプロジェクトのコンテナ・ボリューム・ネットワークだけ削除）
docker compose -f compose.lab.yaml --env-file lab.env down -v
docker image rm romlogger-web:local
```

## W5 統合受入（Server＋管理 API＋Web Console、2026-12-21）

リポジトリ直下の `compose.webconsole.lab.yaml`（プロジェクト名 `rl-web-w5-lab`）を使います。実 migration・`db_roles apply`・web ロール・合成 seed・api-v1（HTTP ペアリング／claim／模擬配送は Lab 専用で有効）・管理 API（TEST JWKS で JWT 検証、ホストに公開しない）・Web を起動し、W3/W4 フロー（36 検査）、loopback 検査、管理 API 停止時の閲覧継続、コンテナログの秘密検査を行ってから `down -v` します。

```bash
git clone --branch sprint/web-console-w1-w4 https://github.com/RomLogger-Project/RomLogger-Server rl-w5-lab
cd rl-w5-lab
sh scripts/acceptance/web_w5_lab.sh            # 終了コード 0 = PASS、結果は .lab/w5/result.json と flow.json
# 失敗の調査で残したいとき: sh scripts/acceptance/web_w5_lab.sh --keep
#   片付け: docker compose -p rl-web-w5-lab -f compose.webconsole.lab.yaml --env-file .lab/w5/lab.env down -v
```

- 使うポートは 127.0.0.1:28183（agent API）と 127.0.0.1:28191（Web）。使用中なら `LAB_AGENT_PORT` / `LAB_WEB_PORT` を指定（初回の `.lab/w5/lab.env` 生成時に反映）。
- `.lab/w5/` には実行ごとの乱数パスワードと TEST 鍵が入ります（`.gitignore` 済み、共有しない）。
- 作成物はプロジェクト `rl-web-w5-lab` のコンテナ・ネットワーク・ボリュームと、イメージ `romlogger-server:w5lab` / `romlogger-web:w5lab` だけです。

### CSV 再計測（W2-B）

```bash
rm -f .lab/w5/lab.env      # 新しい乱数で作り直す（任意）
LAB_BULK_HOURS=1 sh scripts/acceptance/web_w5_lab.sh
```

上の受入に加えて 1 時間・高頻度の run（ECU 8 Hz×12、IMU 20 Hz×6、GNSS 1 Hz、約 79 万行）を投入し、その run の全項目 CSV を非圧縮・gzip で各 3 回取得して `.lab/w5/csv_bench.txt`（時間・最初のバイト・サイズ）、`csv_estimate.json`、Web コンテナの最大メモリを記録します。条件は `webconsole/docs/progress/W2-B-export.md` §3 と同じです。クラウドセッションの Docker では非圧縮 8.6 秒・261 MB、gzip 8.9〜9.2 秒・19.3 MB、最大 80 MiB でした（2026-12-21、45d4e28 相当）。
