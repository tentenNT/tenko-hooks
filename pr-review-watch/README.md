# PRレビュー見張り

Pull Requestのレビュー更新を見張り、新規レビュー・状態変化
（承認・変更要求・却下）・本文編集があったときだけエージェントを起こす
フック。チェック結果とPR状態は見ない（所有者が画面で見る）。

登録簿には最新の1件だけを置く。その日開発中のPRに集中するためで、
新しいPRを登録すると前の登録は外れる。放置したPRを再開するときは、
所有者が直接起こして再登録する。

## 構成

- `watch.py`：判定本体。登録簿と未認証REST APIの取得結果を比べて、
  `wake` / `silent` のJSONを標準出力へ出す。
- `register.py`：登録・解除・一覧。登録時に現在のレビューを基準として記録する。
- `test_watch.py`：判定テスト（`python3 -m unittest test_watch`）。
- `hooks/tenko-pr-review-watch.sh`：薄い呼び出し側。判定結果を
  ランタイムの `wake` / `silent` へ翻訳する。

## 状態と設定

登録簿と設定はリポジトリへ入れず、状態ディレクトリに置く。
既定は `~/workspace/pr-review-watch/` で、環境変数
`PR_REVIEW_WATCH_STATE_DIR` で差し替えられる。

- `watchlist.json`：登録簿（見張るPR、届け先、有効期限、基準レビュー）。
- `config.json`：`{"self_login": "<自分のアカウント名>"}`。
  自分のレビューを合図にしないための除外対象で、環境変数
  `PR_REVIEW_WATCH_SELF_LOGIN` が優先する。未設定なら設定エラーとして起こす。

## 使い方

```bash
# PRをレビュー待ちにした時点で登録する（期限は既定14日）
python3 register.py add owner/repo#123 --chat <届け先チャットID> [--days 14]

python3 register.py list
python3 register.py remove owner/repo#123
```

## 判定の約束

- 自分のアカウントのレビューは合図にしない（基準にも入れない）。
- 取得失敗（403のレート制限、通信断、想定外のJSON）では黙って
  次回再試行し、基準は更新しない。取りこぼしではなく遅れになる。
- 期限切れの登録は対象から外す。登録が空ならAPIを呼ばない。
- 登録簿に複数入っていたら、登録時刻が最新の1件だけを確認して
  残りを外す。消費は未認証APIの上限（IPあたり毎時60回）に収まる。
- dry-run（`HATCH_HOOK_DRY_RUN=1`）では登録簿へ書き込まない。
- 通常の会話コメントや、投稿済みレビューの行コメントだけの編集は拾わない。
