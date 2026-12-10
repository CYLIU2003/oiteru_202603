# 子機のリーダーから学生証を登録する

親機の `/register` で、rpi2などの子機または親機PCのUSBリーダーを選べます。登録操作は **登録する** の一つに統一しています。

## 操作

1. 親機の登録画面をHTTPSで開く。管理者ログインは不要。
2. 学生証をまだかざさず、子機名（例：rpi2の設定名「1号機」）を選んで **登録する** を押す。
3. 「学生証をかざしてください」が表示されたら、60秒以内にその子機へかざす。
4. 登録完了または登録済みの表示を確認し、カードを離す。
5. **カードを離しました。確認を終了** を押す。受け取りたい場合は改めてかざす。

親機PCのUSBリーダーを選ぶ場合は、画面の案内に従い、学生証を置いてからボタンを押す。子機のリーダーとは別の接続先である。

## 利用状況の確認

`/usage` でも同じリーダー選択を使う。**利用状況を確認** を押してから、待機開始の表示を確認して子機にかざす。結果は同じ画面に表示し、カードを離して確認を終了する。接続中の子機を優先して選択し、親機リーダーだけがある場合は明示的に選択する。

利用確認はユーザー・残り回数・在庫・排出イベント・履歴を変更しない。未登録カードを確認しても自動登録しない。期間が変わった残り回数は次回認可時と同じ値を読み取り専用で計算する。ブラウザにUID・カード参照IDは返さない。

登録と利用確認は同じ子機単位の待機枠を共有するため、同時開始できない。migration `016_add_remote_usage_lookup` で待機テーブルに目的と結果を追加する。実DBへの直接DDLではなく `app.migrations.run_all_migrations()` を使う。環境変数の追加は不要。

利用確認のAPIは `/api/v1/card-lookup`、`/units`、`/{request_id}`。登録APIと同じ入力・CSRF・ブラウザ所有者の制約に加え、目的の一致も検証する。結果の `usage` は登録有無・許可・残り回数・累計・登録日だけを返し、待機期限後は返さない。応答は `Cache-Control: no-store`。

登録ではモーターを動かさず、在庫・利用回数を消費しない。既存カードの利用停止・残り枠は維持する。新規カードの初期枠は親機の既存設定 `auto_register_stock` を使う。UIDは子機から親機へHTTPSで送信した直後にHMAC化し、ブラウザ・登録待機テーブル・ログへ出さない。

## 子機が一覧に出ないとき

- 親機と子機双方にこの機能のコードが必要。親機の起動時migration `015_add_remote_card_registration` を適用する。
- 子機を親機管理モードで起動し、heartbeatを待つ（通常30秒）。最終heartbeatから90秒以内の対応子機を表示する。
- 登録対応子機はheartbeatのconfigに `REMOTE_CARD_REGISTRATION: 1` と `OFFLINE_MODE_ENABLED: false` を送る。
- この操作では、子機の既存設定 `OFFLINE_MODE_ENABLED` がfalseの場合だけ対象にする。通信断時のオフライン排出と登録待機を混同しないため。オフライン機能の設定を画面から自動変更しない。
- 処理中・結果不明の排出イベントがある場合は開始できない。実物とイベントを確認して既存の復旧手順を使う。

## 中止・通信断・再起動

登録待機はMySQL/InnoDBに保持し、Gunicornの複数workerや親機再起動をまたいでも共有する。子機単位の行ロックで、待機開始とカード処理を直列化する。同じrequest_idの開始は冪等で、別のブラウザが同じ子機の待機を上書きできない。

登録完了までは登録を開始したブラウザで状態を確認する。通信が切れたらカードを離して接続を戻し、同じ画面で状態を再確認する。再送では同じ登録番号を使う。カードUID・パスワードを入力し直す必要はない。

中止・期限切れの後は、次の1回のタッチを安全確認として消費し、排出しない。その後は通常利用へ戻る。登録完了後も、終了ボタンを押すか期限後の安全確認タッチまでは追加タッチを排出へ渡さない。終了ボタンはカードを離してから押す。

子機は `registration_only: true` または `scan_only: true` の応答を受けたら、成功・失敗どちらでも排出処理を呼ばない。利用確認でも互換用の `registration_only: true` と `authorized: false`、`event_id: null` を返す。通常排出も `authorized` がbooleanのtrueの場合に限る。

## API

ブラウザ用APIはセッションに所有者を結び付け、POSTには `X-CSRF-Token` が必要。API応答は `success` と `data`、失敗時は `success: false` と `error.code`。

| API | 入力／出力 |
| --- | --- |
| `GET /api/v1/card-registration/units` | `data.units: [{name}]`。IP・秘密情報は返さない |
| `POST /api/v1/card-registration` | `{unit_name: string(1..255), request_id: string(32桁小文字hex)}` |
| `GET /api/v1/card-registration/{request_id}` | 所有者のstatus・result_code・残秒・releasedを返す |
| `POST /api/v1/card-registration/{request_id}` | `{action: "cancel"}` または `{action: "release"}` |

子機の既存認証付き `POST /api/record_usage` に、1タッチごとの `registration_scan_id`（32桁小文字hex）を追加する。登録待機がない通常利用の動作は既存どおり。登録処理だけを独立したrepository/serviceへ置く。追加の環境変数や秘密情報は不要。

## 検証

`python -m pytest -q tests/test_remote_card_registration.py tests/test_remote_card_registration_mysql.py tests/test_usage_lookup.py tests/test_usage_lookup_mysql.py tests/test_public_user_flow.py`

MySQL統合テストは `OITERU_TEST_MYSQL=1` と専用の `*_test` DBで実行する。実機のリーダー・モーターをモック化し、DB障害時のロールバック、同時開始、重複・期限切れ・中止・所有者・CSRF・子機認証を確認する。
