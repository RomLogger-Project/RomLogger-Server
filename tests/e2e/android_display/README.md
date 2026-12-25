# Android 表示受信と Server の合成結合試験（S12）

Android の本物の受信部（`RemoteDisplayPresetReceiver`・`OkHttpAgentApi`）を、PostgreSQL 16 上の本物の端末 API に HTTP でつなぐ。車速は合成値、計測計画の適用は模擬端末の報告で、スマートフォン・ECU・実車は使わない。Android のリポジトリには何も push しない（試験ファイルを一時的にコピーし、終了時に消す）。

```bash
git clone https://github.com/RomLogger-Project/RomLogger-Android /tmp/android
git -C /tmp/android checkout 54aefbf99b77556019251ef955423c06ab0c199a   # v0.1.0-rc.4（main）
DATABASE_URL=postgresql://<使い捨てDB> PYTHON=<Server と試験の依存を入れた python> \
  tests/e2e/android_display/run.sh /tmp/android
```

JDK 17 以上と Maven Central への接続が要る。Android SDK は不要（`:core` だけ）。CI では実行しない（別リポジトリの取得が要るため）。

**この試験は契約 1.2 の端末（停車を待たず、内蔵の `monitor` を持つ Android rc.4 以降）用。** 停車を待つ古い版（rc.3 まで）との結合は、この試験を直す前の Server `c0a7a4d` にある同じ試験で確認できる。古い版が送る `held` を Server が受け付け続けることは `tests/test_product_v1_display.py` でも確かめている。

確認する流れ：内蔵の表示5種が端末の定義と一致して反映されること／停車中の反映／走行中・車速不明での即時反映と再起動後の維持／古い版が保留したままの要求を更新後に反映／項目指定と版／反映直後に通信が切れた場合の結果再送／取消・置き換え・期限切れで旧表示を維持／端末と Server それぞれの許可 OFF／計測成功に連動した反映と、計測失敗時の維持。
