# Android 表示受信と Server の合成結合試験（S12）

Android の本物の受信部（`RemoteDisplayPresetReceiver`・`OkHttpAgentApi`）を、PostgreSQL 16 上の本物の端末 API に HTTP でつなぐ。車速は合成値、計測計画の適用は模擬端末の報告で、スマートフォン・ECU・実車は使わない。Android のリポジトリには何も push しない（試験ファイルを一時的にコピーし、終了時に消す）。

```bash
git clone https://github.com/zawa356/RomLogger_AndroidApp /tmp/android
git -C /tmp/android checkout f5ccc7b5538f7490136d8b2bba60e574023c76fe   # sprint/s12-android-display
DATABASE_URL=postgresql://<使い捨てDB> PYTHON=<Server と試験の依存を入れた python> \
  tests/e2e/android_display/run.sh /tmp/android
```

JDK 17 以上と Maven Central への接続が要る。Android SDK は不要（`:core` だけ）。CI では実行しない（別リポジトリの取得が要るため）。

**この試験は契約 1.0 の端末（停車を待つ版）用**で、`held` を送る古い版が新しい Server でも動くことを確かめる。1.1 の端末（停車を待たない版）では、走行中の保留を期待する箇所を Android の変更に合わせて直す。

確認する流れ：停車中の反映／走行中の保留・停車不明・再起動・停車後の反映／項目指定と版／通信断後の結果再送／取消・置き換え・期限切れで旧表示を維持／端末と Server それぞれの許可 OFF／計測成功に連動した反映と、計測失敗時の維持。
