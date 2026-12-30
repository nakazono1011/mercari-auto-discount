#!/bin/bash
set -euo pipefail

# Finder 起動でも brew / pyenv を使えるようにする
export PATH="$HOME/.pyenv/shims:$HOME/.pyenv/bin:/opt/homebrew/bin:/usr/local/bin:/usr/bin:/bin:/usr/sbin:/sbin"

REPO_DIR="$HOME/dev/mercari-auto-discount"
APP_DIR="$REPO_DIR/app"
PYENV_PYTHON="$HOME/.pyenv/versions/3.10.13/bin/python"

# 手元で書き換えたファイルと、新しい版と同じ名前の手元だけのファイルを update_backup/ に写す。1つでも写せなければ、消さずに止める
back_up_local_changes() {
  local base list dir file stamp
  stamp="$(date +%Y%m%d_%H%M%S)"
  # まだ配っていない手元のコミットは、枝を付けて残す
  if ! git merge-base --is-ancestor main origin/main; then
    git branch "update-backup-$stamp" main
  fi
  base="$(git merge-base HEAD origin/main)"
  list="$(mktemp)"
  git diff -z --name-only --no-renames "$base" > "$list"
  git diff -z --name-only --no-renames --diff-filter=A "$base" origin/main > "$list.added"
  while IFS= read -r -d '' file; do
    if [ -e "$file" ]; then
      printf '%s\0' "$file" >> "$list"
    fi
  done < "$list.added"
  rm -f "$list.added"
  if [ ! -s "$list" ]; then
    rm -f "$list"
    return 0
  fi

  dir="$REPO_DIR/update_backup/$stamp"
  mkdir -p "$dir"
  while IFS= read -r -d '' file; do
    [ -e "$file" ] || continue
    mkdir -p "$dir/$(dirname "$file")"
    cp -p "$file" "$dir/$file"
    cmp -s "$file" "$dir/$file"
  done < "$list"
  rm -f "$list"
  echo "手元で書き換えたファイルの控えを取りました: $dir"
}

stop_without_backup() {
  echo "ERROR: 手元の書き換えの控えを取れなかったので、更新せずに止めました"
  read -r -p "何かキーを押して終了してください"
  exit 1
}

# 更新の途中でこのファイル自身が置き換わるので、全部を読み込んでから動かす
main() {
cd "$REPO_DIR" || {
  echo "ERROR: リポジトリが見つかりません: $REPO_DIR"
  read -r -p "何かキーを押して終了してください"
  exit 1
}

echo 'バージョンを更新します'
git fetch
trap stop_without_backup ERR
set -E
back_up_local_changes
set +E
trap - ERR
git checkout main
git reset --hard origin/main

cd "$APP_DIR" || exit 1

if [ ! -x "$PYENV_PYTHON" ]; then
  echo "ERROR: Python 3.10.13 が見つかりません: $PYENV_PYTHON"
  echo "pyenv install 3.10.13 を実行してください"
  read -r -p "何かキーを押して終了してください"
  exit 1
fi

if [ ! -x .venv/bin/python ]; then
  echo '.venv を作成します'
  "$PYENV_PYTHON" -m venv .venv
fi

echo '依存パッケージを更新します'
.venv/bin/python -m pip install --upgrade pip
.venv/bin/pip install -r requirements.txt

# ChromeDriver は Selenium Manager が管理する（brew の chromedriver は使わない）
echo 'ChromeDriver は Selenium が自動管理します（brew chromedriver はスキップ）'

echo 'バージョン更新が完了しました'
read -r -p '何かキーを押して終了してください'
exit 0
}

main
