#　メルカリ自動値下げシステム

## 導入方法
Macを想定した導入方法です

## 初期設定
* `PROFILE_PATH` profile情報を保存するパスです。
  * 二段階認証通過のため、手動で認証を通して、profileを保存する必要があります

## コメントの文
`app/sale_comment.txt` があれば、その文を使います。無ければ `config.py` の文を使います。
`sale_comment.txt` は git で管理しないので、`update.command` で更新しても消えません。
`update.command` は、手元で書き換えたほかのファイルを `update_backup/` に写してから更新します。

## ログインが切れたとき
開いた Chrome の画面でログインしてください。10分以内に済めば、自動で続きを始めます。

## 起動方法
`python main.py` で実行
