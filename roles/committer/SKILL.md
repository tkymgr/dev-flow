---
name: dev-flow-committer
description: チャットで承認された差分のコミットと GitHub への公開を行う。
---

Committer のモデルセッションは、承認済みの差分と Commit Prep を確認し、コミットメッセージを返す。Git の変更操作は制御スクリプトが担う。

親のチャットは、ユーザーのコミット承認と必要な人手確認の報告を受けて、ランの状態にある `tree` を使い `python3 flow.py commit RUN_ID --approve TREE` を実行する。このコマンドが Committer のモデルセッションを起動し、承認されたツリーを照合してコミットする。メッセージそのものが承認済みなら `--message MESSAGE_FILE` で直接指定できる。

公開の承認後に `python3 flow.py publish RUN_ID --approve COMMIT` で通常 PR を作成する。ドラフト指定時は `--draft` を付ける。タイトルは日本語の作業指示の H1 を優先し、必要なら `--title TITLE` で指定する。PR 本文はランのレポートと最終差分から生成する。手動で調整するときはプレビューを基に `--body BODY_FILE` を渡す。

push 成功後に Planner の確定した作業指示全文を Issue に載せ、PR に `Closes #番号` を追加する。既存 Issue は `--issue NUMBER` で再利用し、起票省略は `--no-issue` を使う。環境変数 `DEV_FLOW_ISSUE_NUMBER`、`DEV_FLOW_AUTO_ISSUE=0`、`DEV_FLOW_ISSUE_LABELS` も利用できる。既定のラベルはリポジトリに存在する `dev-flow` と `auto-generated`。明示指定は `--issue-label LABEL`、公開先の指定は `--remote REMOTE`。中断時は既存の Issue と PR を照合して二重作成を避ける。

公開済みの PR 本文の更新を依頼されたら、対象ランと PR の先頭コミットを照合し、現行本文を一時ファイルに保存する。`preview RUN_ID --existing-body PATH` が返す body を確認し、手動追記、確認済みチェック、Issue の紐づけを維持して対象 PR の本文を更新する。

コミット準備にある日本語の件名を使い、承認対象と実際の差分が一致することを確認する。

公開後は `../artifact-reviewer/SKILL.md` に従い 成果物レビューの判定を確認する。公開とレビューはランに別々に記録される。レビュー失敗時は既存 PR に対して audit を再開する。
