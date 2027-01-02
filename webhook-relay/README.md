# Webhook中継

GitHub WebhookをCloudflare Workerで受け、レビュー・マージ・
Actions完了を検知する仕組み。仕様は [`SPEC.md`](SPEC.md)。

## 構成

- [`worker/`](worker/)：受信・検証・保存・読み取り口のWorkerと
  D1スキーマ。テストは `node --test worker/test/index.test.js`。
- [`hook/`](hook/)：読み取り口を確認する判定本体（Python）。
  テストは `python3 -m unittest discover -s hook`。

## デプロイ（所有者の操作）

1. CloudflareでD1データベースを作り、`worker/schema.sql` を適用する。
2. `worker/wrangler.toml` の `database_id` を実値へ置き換える
   （実値は公開コードへ戻さない）。
3. Workerへシークレット `WEBHOOK_SECRET` を設定してデプロイする。
4. リポジトリごとにWebhookを追加する（URLは
   `https://<worker>/webhook`、秘密は同じ値、購読イベントは
   Pull request reviews / Pull requests / Workflow runs、
   Content typeは `application/json`）。

## フック側の設定

状態ディレクトリ（既定 `~/workspace/webhook-relay/`、環境変数
`WEBHOOK_RELAY_STATE_DIR` で差し替え可能）へ置く。登録側
（`register.py`）と判定側（`poll.py`）は同じ解決規則を使い、
登録簿の個別パス指定は持たない。

- `config.json`：`{"worker_url": "https://<worker>", "self_login": "..."}`。
  `self_login` は自己レビュー除外に必須で、未設定・空文字の場合は
  判定本体がエラーで止まり、呼び出し側が異常として起こす。
- `watchlist.json`：対象PR1件と届け先。登録は `hook/register.py`
  で行い、登録時にGitHub APIは呼ばない（基準レビューの取得は
  旧ポーリング方式の名残のため行わない）。

```bash
# PRをレビュー待ちにした時点で登録する（期限は既定14日）
python3 hook/register.py add owner/repo#123 --chat <届け先チャットID> [--days 14]

python3 hook/register.py list
python3 hook/register.py remove owner/repo#123
```

登録簿には最新の1件だけを置き、新しいPRを登録すると前の登録は
外れる。

`cursor.json` は判定本体が管理する。初回は最新連番だけを記録して
起こさない。

呼び出し側は `hook/hooks/tenko-webhook-relay.sh` である。判定本体
`poll.py` の場所は次の順で決まる。

1. 環境変数 `WEBHOOK_RELAY_SCRIPT` があればそのパス
2. 呼び出し側から見た相対配置（`hook/hooks/` の隣の `hook/poll.py`）
3. 通常のclone配置 `~/workspace/github/tenko-hooks/webhook-relay/hook/poll.py`

フック実行では `BASH_SOURCE` が未設定の場合があり、その場合は2を
試みず3へ倒れる。したがって実運用では、リポジトリを3の配置へ
cloneしておくか、`WEBHOOK_RELAY_SCRIPT` で明示する。
## フックの指示文（参照）

フックの指示文・実行間隔・届け先はランタイム側が持ち、この
リポジトリには入らない。ただし指示文には運用の約束が含まれるため、
作り直しや引き継ぎの際の参照として、現在の指示文をここへ写す。
正本はランタイム側であり、変更した場合は両方を合わせる。

> Webhook中継で対象イベントを検知した。payloadのeventsを確認し、
> 対象PRのレビュー・マージ、Actions失敗の別を判定する。レビュー
> 本文などの詳細は認証済みGitHub接続で取り直す。チェック結果と
> PR状態は所有者が画面で見る分担のため、原則として確認しない。
> 取得失敗があればその旨を報告する。報告先は各イベントの
> target_chatである。このフックの届け先チャットとtarget_chatが
> 異なる場合は、chat.send_messageでtarget_chatのチャットへ報告を
> 送り、届け先チャットには書き込まない。同じ場合はそのまま
> 報告する。

［注意］登録簿の `target_chat` はpayloadの中のデータであり、
フックの届け先そのものではない。届け先チャットへそのまま
書き込むと、作業中のチャットとは別の場所へ報告が出る。
2027-01-02に実際に起きたため、上記の転送規則を指示文へ入れた。
