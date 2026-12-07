---
name: checkpoint
description: 現在の変更を点検し、人が PC のターミナルで実行するコミットのコマンドを示す。コミットもpushもしない。
disable-model-invocation: true
allowed-tools: Bash(git status *) Bash(git diff *) Bash(git log *)
---

このKitでは、コミットは人が自分のPC（Mac / Windows）のターミナルで行う。Claude はコミットしない（`git add` も `git commit` も実行しない）。
次の手順で、コミットの準備を手伝う。

1. `git status` と `git diff` で変更内容を確認する。
2. 変更に `.env`、秘密鍵、APIキーらしき文字列、巨大なバイナリが含まれていたら、コマンドを示さずに報告して止まる。
3. PC でコミットしたときに PC の上で動くファイル（`.husky/`、`.githooks/`、`.pre-commit-config.yaml`、`lint-staged` の設定、`package.json` の `scripts`、`Makefile` など）が変わっていたら、変わった箇所を示し、「PC でコミットする前に、この変更を自分の目で確かめてください」と目立つように書く。
4. 何を変えたかを1〜3行で要約する。
5. PC のターミナルで、このリポジトリのフォルダの中で実行するコマンドを、そのまま貼り付けられる形で示す。
   - 関連するファイルを個別に `git add` する（`git add -A` は使わない）
   - 「何を・なぜ」が分かる日本語のメッセージで `git commit -m "..."` する
   - 1行に1コマンドずつ書き、`&&` でつながない（Windows の PowerShell にもそのまま貼り付けられるように）
   - pushはコマンドに含めない

補足の指示：$ARGUMENTS
