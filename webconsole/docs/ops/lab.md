# Lab（隔離環境）での検証手順

外部公開なし・合成データのみ・自作リソースだけを作って消す手順です。他タスクのコンテナ・ボリュームは触らず、`docker system prune` 等の全体削除はしません。

```bash
git clone --branch sprint/web-console-w1-w4 https://github.com/zawa356/RomRaiderServer rlweb-lab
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
git clone --branch sprint/web-console-w1-w4 https://github.com/zawa356/RomRaiderServer rl-w5-lab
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
sh scripts/acceptance/web_w5_lab.sh --keep
docker compose -p rl-web-w5-lab -f compose.webconsole.lab.yaml --env-file .lab/w5/lab.env run --rm --no-deps \
  --entrypoint python seed tools/synthdb.py bulk-existing --admin-url "postgresql://romlogger:$(grep ^LAB_OWNER_PASSWORD .lab/w5/lab.env | cut -d= -f2)@db:5432/rlweb_w5lab" --confirm-isolated rlweb_w5lab --hours 1
```

bulk 追加の手順は `webconsole/docs/progress/W2-B-export.md` §3 と同じ条件（1 時間・全項目、非圧縮と gzip を各 3 回、`curl -w '%{time_total} %{time_starttransfer} %{size_download}'`）で、`docker stats --no-stream rl-web-w5-lab-web-1` の最大メモリも記録します。
