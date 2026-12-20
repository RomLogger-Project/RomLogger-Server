# Lab（隔離環境）での検証手順

外部公開なし・合成データのみ・自作リソースだけを作って消す手順です。他タスクのコンテナ・ボリュームは触らず、`docker system prune` 等の全体削除はしません。

```bash
git clone --branch experiment/web-console-transfer https://github.com/zawa356/RomRaiderServer rlweb-lab
cd rlweb-lab/webconsole-standalone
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
