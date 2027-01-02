# 禁止語検索

公開リポジトリへpush・投稿する前に、私的な名前や固有IDの混入を決定的に確認する道具。ローカル実行のみで、禁止語一覧そのものは公開コードへ置かない。

## 使い方

```sh
# ファイル・ディレクトリ群
python3 scan.py path/to/repo

# PR題名・本文・コミットメッセージ（標準入力）
printf '%s' "$text" | python3 scan.py --stdin --source-name PR本文
```

終了コードは 0=混入なし、1=混入あり、2=設定・使い方の誤り、3=読めないファイルがあり検査が不完全（混入なしとは扱わない）。混入時はファイル・行・ラベルだけを出し、禁止語そのものは出力しない。

## 設定

禁止語一覧はローカルのJSONファイルから読む。既定は `~/workspace/forbidden-word-scan/words.json` で、環境変数 `FORBIDDEN_WORDS_FILE` か `--words` で差し替えられる。

```json
[
  {"label": "partner-name", "word": "…"},
  {"label": "handle", "word": "…", "boundary": true},
  {"label": "account-id", "pattern": "[0-9a-f]{32}"}
]
```

- `label` は出力に使う一般化した分類名
- `word` は部分一致（ASCIIは大文字小文字を区別しない）。`boundary: true` で単語境界の一致に限る
- `pattern` は正規表現

## 約束

- 確認範囲は一覧にある語だけであり、それ以外は確認済みとして扱う。目視確認の置き換えとして使う
- バイナリファイルと `.git`、`__pycache__`、`node_modules` は飛ばす
- 一覧ファイル自体は対象に含めないこと（当然ながら全語に一致する）
