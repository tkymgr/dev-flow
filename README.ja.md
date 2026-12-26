# dev-flow

[English](README.md) | **日本語**

dev-flow は、Git リポジトリでの開発を依頼の受付からリリースまで支援する Python 製の CLI です。計画、実装、テスト、レビューなどの役割ごとに Codex CLI または Claude Code を選べます。

一括実行はコミットの準備ができた時点で止まります。差分とテスト結果を確認してから、コミット、GitHub への push と PR 作成、マージ、リリースを個別に承認します。PR 作成後には、実装とは別のセッションで成果物をレビューできます。

- [フローと各ロールの役割](docs/dev-flow-overview.ja.md)
- [新しいプロジェクトに導入する](#新しいプロジェクトに導入する)・[Windows での実行](#windows-での実行powershell)
- [最初の実行](#最初の実行)と[モデルの選び方](#モデルと承認)
- [スマホ通知の設定（iPhone・Android）](#スマホ通知の設定)
- [実行・承認手順](SKILL.md)と[検証結果の記録例](docs/verification-evidence.ja.md)

## Codex にインストールを依頼する

次の一文を Codex に送ってください。

> https://github.com/tkymgr/dev-flow をグローバルスキルとしてインストールしてください

**導入を担当する Codex へ**　[AGENTS.md](AGENTS.md) に従ってください。Python や Git がない場合も、[macOS・Linux 用](scripts/bootstrap.sh) または [Windows 用](scripts/bootstrap.ps1) のスクリプトから導入を開始できます。コピー済みでも `scripts/install_global.py --check` の結果を報告してください。

既定では Python 3.11 以上、Git、GitHub CLI、Codex CLI、Claude Code の不足分を導入します。AI 用 CLI がなければ Node.js と npm も使用します。Claude Code が不要なら依頼に「Codex のみで」を追加してください。

macOS は Homebrew（なければ公式インストーラーを実行）、Debian・Ubuntu は apt、Fedora は dnf、Windows は WinGet を使います。対応するバージョンを配布している OS とネットワーク接続が必要です。初回取得には curl、wget または PowerShell を使います。

通常の権限で開始できます。ネットワークや書き込みの許可、管理者認証、Apple の開発ツール、利用規約への同意、各サービスへのログインが必要な場合は、案内に従ってから再度依頼してください。フルアクセスや Claude の権限確認の無効化は不要です。

一時 Git リポジトリでモデル設定の読み込み、ランの開始、状態の取得を確認します。AI に開発作業を依頼したり GitHub に書き込んだりはしません。次のターンから `$dev-flow` を試せます。

### 信頼するプロジェクトで一度だけ実行を許可する

Windows・macOS・Linux のローカル Codex では、インストール時にプロジェクトごとの事前承認を選べます。対象リポジトリを開いて次のように依頼します。

> https://github.com/tkymgr/dev-flow をグローバルスキルとしてインストールし、このリポジトリだけコミット準備までの実行を事前承認できるようにしてください。

承認前に対象パスと送信先を確認してください。[Codex の公式ルール](https://developers.openai.com/codex/rules/)により、今後のチャットでも専用コマンドが親のサンドボックス外で実行できます。ブランチ作成、依頼・コード・差分の AI 送信、実装とテストが含まれます。信頼できるリポジトリと Git 設定でのみ有効にしてください。子の権限設定は維持され、コミット・公開・マージ・リリースは専用コマンドから実行できません。

グローバル版の導入後に手動で設定する場合は、対象プロジェクトのルートで以下を実行します。初回のリンク作成と同時に設定する場合は、dev-flow のルートから `python3 scripts/install_global.py --approve-project /対象の絶対パス` を実行します。

```sh
INSTALL="${CODEX_HOME:-$HOME/.codex}/skills/dev-flow/scripts/install_global.py"
python3 -B "$INSTALL" --check --approve-project "$PWD"
python3 -B "$INSTALL" --show-project "$PWD"
```

Windows の場合は対象プロジェクトのルートで PowerShell を使います。次の例では登録と表示を行い、最後のコメント行が解除用です。

```powershell
$CodexDir = if ($env:CODEX_HOME) { $env:CODEX_HOME } else { Join-Path $HOME '.codex' }
$Installer = Join-Path $CodexDir 'skills/dev-flow/scripts/install_global.py'
py -3 -B $Installer --check --approve-project .
py -3 -B $Installer --show-project .
# py -3 -B $Installer --revoke-project .
```

Windows ではローカルの NTFS、本人専用の Codex 設定領域、ネイティブ版 Codex CLI を使います。Python の実行パスに空白などがある場合は同じファイルの短いパスを確認します。利用できない場合は空白のないパスの Python を使ってください。Builder は Codex を指定します。登録できない環境では通常の承認手順を維持してください。

**Codex を再起動**し、新しいチャットで「デブフローを使って、件数表示の不具合を修正し、コミット準備まで進めてください」のように依頼します。専用コマンドは `feature/`、`fix/`、`chore/` で始まる英小文字・数字・ハイフンのブランチ名と、プロジェクト内の相対パスの Markdown 依頼書またはテキストに限定されます。画像添付、追加の書き込み先、任意の実行オプションは使えません。

通常の `.git` ディレクトリを持つ登録済みチェックアウトが対象です。別の clone、リンクされた worktree、固定版は従来の承認手順を使います。OS・管理者の制限やサービス認証、仕様上の判断で停止することはあります。ルールは実験的機能で、制限の強いポリシーが優先されます。

解除は対象プロジェクトで次のコマンドを実行します。専用の実行基盤は `$CODEX_HOME/dev-flow-access/` に登録時の版を保存します。更新時や Python のパス変更時は解除して再登録し、Codex を再起動します。解除時は専用ルールと登録情報を削除し、旧版のコピーは退避します。

```sh
python3 -B "$INSTALL" --revoke-project "$PWD"
```

### 開発中に権限で止まる場合

導入テストはプロジェクト固有のビルドやテスト、モデルへのアクセス権を検証しません。親の設定にかかわらず、dev-flow は Codex の実装担当に `workspace-write`、その他の工程に `read-only` を指定します。Claude Code では実装担当に `acceptEdits` と Bash サンドボックス、その他に `dontAsk` を指定します。許可されない操作は確認画面が出ずに失敗する場合もあります。

依存関係の取得やテスト用サービスを事前に準備し、作業領域外のキャッシュへの書き込みが必要なら、新規ランの `start` に `--builder-write-dir` で必要な既存ディレクトリだけを指定します。これでネットワーク権限は変わりません。停止時は `status RUN_ID` と工程ログを確認してください。コミット・公開・マージ・リリースは引き続き個別の承認が必要です。

## 開発の想い

AI を活用したソフトウェア開発をもっと身近にし、開発者の負担を少しでも軽くしたい。そんな想いから dev-flow を作りました。

個人でもチームでも、普段の開発スタイルに合わせて自由にお使いください。使う中で見つけた工夫や改善が、また別の誰かの役に立つことを願っています。

## 前提

- Git、Python 3.11 以上、GitHub CLI（`gh`）、使用する AI の CLI を用意し、必要な認証を済ませます。既定では Codex CLI と Claude Code の両方を使います。利用できるモデルに合わせて[設定](#組み合わせの変更)を変更してください。
- 導入先のプロジェクト（以下、親リポジトリ）のビルド・テスト環境を用意します。GitHub での操作には対象のリポジトリでの push や Issue・PR の操作権限が必要です。
- AI の CLI には依頼内容やコードの差分などが渡ります。実行前に対象プロジェクトの情報の取り扱いと、利用するサービスの設定を確認してください。

## 新しいプロジェクトに導入する

### このユーザーの全プロジェクトで使う

信頼できる dev-flow のチェックアウトのルートで一度だけ実行します。

```sh
python3 scripts/install_global.py
```

`$CODEX_HOME/skills/dev-flow`（既定は `~/.codex/skills/dev-flow`）からこのチェックアウトへのシンボリックリンクを作ります。既存の別のインストールは上書きしません。Windows ではリンク作成権限が必要です。変更は全プロジェクトに反映されるため、ランの途中でリンク先を移動・更新しないでください。

対象の Git プロジェクトで Codex の新しいチャットを開き、次のように依頼します。

> $dev-flow 合意済みの docs/request/request.md を使ってコミット準備まで進めてください。

音声入力では「デブフローを使って、ログイン機能を追加してください」のように依頼できます。英語の「Use dev flow to add a login feature」も呼び出しの例です。

プロジェクトへのファイル追加は不要です。グローバル版とプロジェクトの固定版が両方表示されたら、通常の開発ではプロジェクト側を選びます。CLI の例では `.agents/skills/dev-flow` をグローバル版の実パスに読み替えてください。例えば `FLOW="${CODEX_HOME:-$HOME/.codex}/skills/dev-flow/scripts/flow.py"` です。[最初の実行](#最初の実行)へ進んでください。

### 特定のプロジェクトに固定する

Git サブモジュールとして追加すると、プロジェクトごとに使用するバージョンを固定できます。親リポジトリのルートで次のコマンドを実行します。

```sh
git submodule add https://github.com/tkymgr/dev-flow.git .agents/skills/dev-flow
```

親に `AGENTS.md` がなく、ひな形が必要なら、次のコマンドでコピーして編集します。既存のファイルはそのまま使い、編集した指示は親で管理します。

```sh
if [ ! -e AGENTS.md ] && [ ! -L AGENTS.md ]; then
  cp -n .agents/skills/dev-flow/templates/AGENTS.md AGENTS.md
fi
```

親で `git diff --cached -- .gitmodules .agents/skills/dev-flow` を確認し、`.gitmodules` とサブモジュールの gitlink を同じ導入コミットに含めます。コミット前は `git ls-files --stage -- .agents/skills/dev-flow` のモード `160000` に続く SHA が、サブモジュールの `HEAD` と一致することを確認します。

## 既存プロジェクトを利用する人

新規 clone では、`PROJECT_URL` を親リポジトリの URL に置き換えます。

```sh
git clone --recurse-submodules "$PROJECT_URL"
```

既存 checkout や追加した worktree では、それぞれのルートで初期化します。親の gitlink が利用する版の正本です。

```sh
git submodule update --init --recursive
git ls-tree HEAD -- .agents/skills/dev-flow
git -C .agents/skills/dev-flow rev-parse HEAD
```

`ls-tree` の `160000 commit` に続く SHA と、最後のコマンドが表示する SHA が一致することを確認します。不一致なら親とサブモジュールの未保存差分を確認してから、固定版への復帰か意図的な更新かを判断します。

## 更新担当者

親のコミット済み gitlink が採用版の正本です。対象の外に置いた信頼済みの dev-flow 一式を使い、開始から再開まで同じ `scripts/flow.py` を `FLOW` に指定します。更新先のコードやロールへ途中で切り替えません。対象は初期化済みの次の一か所です。取得が必要なら別途判断し、ローカルにあるコミットの完全な小文字 ID を `TARGET_SHA` に設定します。取得・初期化・再帰更新は自動実行しません。

親のルートで、他の Git 操作や編集を止め、親子の未保存差分・未追跡・無視項目を確認します。必要なものは別場所に退避し、クリーンな状態で始めます。外部 filter、入れ子の gitlink、特殊ファイル、子の個別属性や sparse checkout には対応しません。Git は `check-attr --source` を利用できる版を使います。

```sh
SUB=.agents/skills/dev-flow
git ls-tree HEAD -- "$SUB"
git --no-optional-locks status --short --ignored
git --no-optional-locks -C "$SUB" status --short --ignored
python3 "$FLOW" start REQUEST --branch chore/update-flow \
  --submodule-path "$SUB" --submodule-commit "$TARGET_SHA"
# RUN_ID に開始結果の id を設定し、受付と計画を順に実行する
python3 "$FLOW" run-role "$RUN_ID"
python3 "$FLOW" run-role "$RUN_ID"
python3 "$FLOW" status "$RUN_ID"
```

Planner 完了後、表示された対象と完全な ID をユーザーが承認してから、制御側で次を実行します。通常の `run` で始めた場合も Builder の直前で承認待ちになります。依頼文・レポート・追加コンテキストから承認を補わないでください。

```sh
python3 "$FLOW" update-submodule "$RUN_ID" --path "$SUB" --approve "$TARGET_SHA"
python3 "$FLOW" status "$RUN_ID"
```

`submodule.status` が `verified` なら `python3 "$FLOW" run "$RUN_ID"` で再開します。`restored` の場合は[復旧手順](#更新が停止したとき)を確認してください。

制御側は親子の置換参照を拒否し、一時 HEAD・インデックスと隔離した作業ツリーで指定版を照合します。変更する追跡ファイルとシンボリックリンクだけを対象に、書き込み・移動・削除の可否を検査します。退避先は同じファイルシステム上に必要です。名前の別名、空ディレクトリを含む型の衝突、リンク経由の変更、属性変換で無変更のファイルまで書き換える必要がある場合は反映前に停止します。

子の index ロック下で親ディレクトリを固定し、変更・削除する旧実体を退避します。移動前後の同一性を確認し、必要なディレクトリを新規作成して、追加・更新するファイルを上書き禁止で移動します。無変更のファイルやリンク、既存ディレクトリは空になっても元の場所に残します。成功時は `verified` になり、子 HEAD・インデックス・実ファイルと親の候補 gitlink が指定版に一致します。親 HEAD・実インデックスは旧版を維持します。同一 ID の指定だけでは差分になりません。再計画・再試行では同じ対象を再検証します。別の対象や版には新たな判断が必要です。

Commit Prep 後に承認されたツリーで `commit RUN_ID --approve TREE` を実行すると親に反映されます。公開には別途承認が必要です。通常ランでは対象 gitlink の追加・削除・変更を受け付けません。Builder に対象や Git 管理領域の追加権限を与えないでください。

### Windows でのサブモジュール更新

Git for Windows で `git check-attr --source` が使えることを確認してください。通常の実行と同様に、親プロジェクトのルートで PowerShell を開きます。`$Flow` には**更新するサブモジュールの外**に置いた信頼済みのコピーを指定します。

```powershell
$Flow = 'C:\tools\dev-flow\scripts\flow.py'
$Sub = '.agents/skills/dev-flow'
$Target = Read-Host '更新先の完全なコミット ID'
git ls-tree HEAD -- $Sub
git --no-optional-locks status --short --ignored
git --no-optional-locks -C $Sub status --short --ignored
py -3 $Flow start --text 'dev-flow を指定版に更新' --branch chore/update-flow --submodule-path $Sub --submodule-commit $Target
$RunId = Read-Host 'start が返した id'
py -3 $Flow run $RunId
py -3 $Flow status $RunId
```

計画と対象を確認し、ユーザーがパスと完全なコミット ID を承認した後にだけ、次を実行します。

```powershell
py -3 $Flow update-submodule $RunId --path $Sub --approve $Target
py -3 $Flow status $RunId
```

`submodule.status` が `verified` なら `py -3 $Flow run $RunId` で再開します。`restored` は旧版への復旧を確認した状態です。新版の反映は完了していません。

Windows ではディレクトリのハンドルを保持し、更新先の差し替えを防ぎます。ジャンクションなどの再解析ポイントを経由する更新、予約デバイス名、大文字・小文字などで区別できない名前は拒否します。ファイルの実行属性は Git のインデックスで、改行は Git の変換設定を適用した内容で照合します。`core.symlinks=false` の場合、Git が通常ファイルとして展開したリンク先の文字列も照合します。

### 更新が停止したとき

1. `status RUN_ID` の `submodule` で旧 ID、指定 ID、旧 HEAD 参照（`reference`）、対象パス（`paths`）、終了値と標準エラーを確認します。処理中断時には一部の記録がない場合があります。権限拒否やロックは原因を確認し、権限拡大やロックの強制削除を避けます。
2. 親子の作業ファイル（無視項目含む）、実インデックス、HEAD を外部に退避し、`git diff` と `git diff --cached` を親子で確認します。親の `git ls-tree HEAD -- "$SUB"` と `git ls-files --stage -- "$SUB"`、子の `git -C "$SUB" rev-parse HEAD` と `git -C "$SUB" ls-files --stage` を記録と比較します。終了 0 や空の diff だけでは削除漏れを除外できません。
3. ランの `state.json` の `submodule.backup` が示すラン内のディレクトリには、旧 `index` と子ルート相対パスで退避した旧実体（例 `files/scripts/change`） が残ります。開いたままのファイルへの編集が退避先に届くこともあるため、成功後も自動削除しません。失敗直後と中断後の再試行では、旧参照形態、退避 index の SHA-256、実 index の全バイト、親 gitlink と子実体を照合します。追跡内容が同じでも index の形式が変われば復旧済みにはなりません。退避先の `absent-dirs` には、変更パスごとに更新前に存在しなかった最初の親ディレクトリを子ルート相対で記録します（NUL 区切り）。例えば `new/sub/item` の追加中に `new/` だけが残ると、空でも復旧済みにはなりません。並行作成の可能性があるため、表示されたパスと内容を所有者と確認し、削除せず作業領域外に退避してください。
4. 一時管理情報だけが進み旧状態を再確認できた場合は `restored` です。`running` や `recovery` では並行編集を保存し、所有者と確認して旧 ID・旧参照形態・旧インデックス・旧実体に戻してください。一括リセットや削除は避けます。同じ専用コマンドで旧状態を再照合し、`restored` を確認した後に改めて承認して実行します。`verified` 後の不一致は指定版への復旧を確認し、元の工程で再検証します。親コミット後の差し戻しは旧 ID を指定する新規ランで行います。

## 開発前の診断

`start` は毎回、ブランチやランを作る前に環境を確認します。スキルで自動開発を依頼した場合は、認証と書き込みも先に確認します。診断だけ行う場合は対象プロジェクトのルートで次を実行します。サブモジュール版では `FLOW=.agents/skills/dev-flow/scripts/flow.py` を使います。

```sh
FLOW="${CODEX_HOME:-$HOME/.codex}/skills/dev-flow/scripts/flow.py"
python3 "$FLOW" preflight --branch feature/example --require-ai --check-auth --probe-write
```

JSON の `errors` が空なら終了コードは 0 です。1 のときは原因を解消して再実行してください。`warnings` は開始を妨げません。Git の作業状態、ブランチ名、ロック、書き込み権限、モデル構成から選ばれる CLI、ルートにある依存関係ファイルを確認します。たとえば `package.json` があり `node_modules` がなければ、依存関係の準備を促します。

| オプション | 確認内容 |
|---|---|
| `--require-ai` | コミット準備までに使用し得る AI CLI の不足をエラーにします。指定しなければ手動記録用に警告に留めます。 |
| `--check-auth` | 各 CLI のログイン状態を確認します。通信する場合があります。出力は破棄し、各 10 秒で打ち切ります。`--require-ai` 併用時は AI 認証の未確認もエラーです。gh は公開用なので警告のみです。 |
| `--probe-write` | 作業ルートと明示した `--builder-write-dir` で一時ファイルを作成・書き込み・削除します。省略時は OS のアクセス権を調べます。 |

3 オプションは `start` にも指定できます。診断と開始で `--models`、`--base`、`--max-retries`、`--builder-write-dir` を揃えてください。引数なしの `preflight` は認証や書き込み試験を行いません。

一時的な `index.lock` は診断時とブランチ作成時に各最大3秒待ちます。継続する場合は他の Git 操作の完了を確認してください。ロックは削除しません。進捗の確認には `flow.py status RUN_ID` を使い、Git の状態は `git --no-optional-locks status -sb` で確認します。

### 一度の実行でコミット準備まで進める

```sh
python3 "$FLOW" start docs/request/request.md --branch feature/example --run
```

`--run` は `--require-ai --check-auth --probe-write` を含む診断後、同じプロセスでブランチを作成し、同期実行します。コミット直前の `awaiting-commit` で止まります。標準エラーに診断結果と開始後のラン ID、標準出力に最終状態を返します。開始後に中断した場合は同じ ID の `status` を確認して `run` で再開します。

親の権限が限られる場合は、先に `preflight` の `permissions` で書き込み先と AI への通信、プロジェクト固有の要件を照合します。macOS では `--probe-write` 時に Codex の子サンドボックスで無害なコマンドの起動も確認します。親のサンドボックス内で起動できなければ、上記の具体的な一括コマンドについて、ホストで一回限りの実行許可を求めます。これにはプロジェクトのテスト実行やコードの AI 送信が含まれます。許可の取得可否は実行環境によります。ツールは権限を自動付与しません。

自動工程の報告書に不足があれば、同じ工程で読み取り専用の補正を最大2回行います。元の応答と補正履歴をランに保存します。テスト結果は Python が Builder の報告から転記します。差分の変化、停止判断、判定変更、必須検証の不足などは自動承認しません。手動の `record` による報告は従来どおり検査します。

### プロジェクト固有の必須条件

必要なら [設定例](templates/preflight.toml) を対象の `docs/prompts/preflight.toml` にコピーし、必要な項目だけ設定します。環境変数は名前だけを記載します。

```toml
tools = ["node", "pnpm"]
env = ["TEST_DATABASE_URL"]
files = [".env.test"]
write_dirs = ["~/.cache/my-project"]
network = true
```

指定したコマンドの存在、空でない環境変数、プロジェクト内の読み取り可能なファイル、既存の書き込み先を必須条件にします。外部キャッシュには、必要性を確認した上で `--builder-write-dir "$HOME/.cache/my-project"` を指定します。設定だけでは権限は付与されません。`network` は接続確認を促す警告です。実際のモデル利用可否、子プロセスの権限、ネットワーク疎通、ビルド成功は保証しません。

## 最初の実行

対象プロジェクトのルートで Codex チャットを開き、たとえば次のように依頼します。

> $dev-flow 合意済みの `docs/request/request.md` を使ってコミット準備まで進めてください。

CLI から進める場合は、対象プロジェクトのルートで起動を確認します。認証は前提に従って別途済ませてください。

```sh
FLOW=.agents/skills/dev-flow/scripts/flow.py
python3 --version
codex --version
claude --version
python3 -B "$FLOW" models
python3 -B "$FLOW" --help
```

クリーンな checkout から開始します。既存変更がある場合は、別の worktree を用意し、必要なサブモジュールがあれば初期化します。ブランチ名を依頼に合わせ、依頼ファイルか短文の片方を選びます。

```sh
python3 "$FLOW" start docs/request/request.md --branch chore/example
```

```sh
python3 "$FLOW" start --text '合意済みの短い依頼' --branch chore/example
```

入力を省略すると `docs/request/request.md` を読みます。空白だけの依頼や、依頼ファイルと `--text` の併用はエラーになります。対象ベースの既定は現在のブランチです。detached HEAD の場合や対象ベースを指定する場合は `--base main` のように渡します。新規ランのブランチは現在の `HEAD` から作成されます。

`start` は依頼を記録し、新規ブランチを作ります。出力の `id` を `RUN_ID` に設定して、工程を進めます。macOS の `run` はバックグラウンド実行が既定で、Linux と Windows では同期実行です。この設定は共有スキルに含まれるため、各自の `~/.codex/AGENTS.md` への追記は不要です。

```sh
python3 "$FLOW" run "$RUN_ID"
```

### Windows での実行（PowerShell）

Windows では Python 3.11 以上、Git for Windows、GitHub CLI と、使用する AI の CLI を Windows 側にインストールして認証します。Git と GitHub CLI は `git.exe` と `gh.exe`、AI は `codex.exe`・`claude.exe` または標準の npm グローバルインストールと `node.exe` を PATH から参照できるようにします。依頼書や回答ファイルは UTF-8 で保存してください。

既定の構成では実装担当（Builder）を Codex、受付や計画などを Claude Code が担当します。Windows ネイティブでは [Claude Code の Bash サンドボックス](https://code.claude.com/docs/en/sandboxing) を使えないため、Builder には Codex を指定してください。Codex だけで実行する場合は、下記の `start` に `--models .agents/skills/dev-flow/templates/models-codex.toml` を追加します。

サブモジュールを導入済みの親リポジトリのルートで実行します。以下では Python ランチャーの `py -3` を使います。Python 3.11 以上の `python` でも実行できます。

```powershell
$Flow = '.agents/skills/dev-flow/scripts/flow.py'
py -3 -B $Flow models
py -3 -B $Flow start --text '合意済みの短い依頼' --branch chore/example
$RunId = Read-Host 'start が返した id'
py -3 -B $Flow run $RunId
```

`run` はコミット承認待ち、または判断が必要な工程で止まります。実行中の確認や停止には、同じ親リポジトリで別の PowerShell を開き、対象の ID を指定します。

```powershell
$Flow = '.agents/skills/dev-flow/scripts/flow.py'
$RunId = Read-Host '対象の id'
py -3 -B $Flow status $RunId
# 停止したい場合のみ
py -3 -B $Flow stop $RunId
```

停止後は `status` と作業ツリーの差分を確認し、同じ ID で `run` を再実行します。1 工程だけ進める場合は `run-role` を使います。コミット、公開、マージにはそれぞれ承認が必要です。

## バックグラウンド実行と再開

Windows でターミナルを閉じても処理を続けたい場合は、同期実行の `run` の代わりに `background` を使います。別のコンソールで作業を開始し、呼び出し元にはラン ID を返します。

```powershell
py -3 -B $Flow background $RunId
py -3 -B $Flow status $RunId
```

Windows ではログイン中のユーザーの環境を引き継ぎます。タスクの常駐登録や再起動後の自動再開は行いません。ログアウトや再起動後は `status` と差分を確認してください。起動待ち（`reserved`）のまま進まないときは `stop` で予約を解除し、同じ ID で再開します。

Mac では GUI にログインしておきます。通常の `run` はラン ID を返し、コミット承認待ちや判断が必要な停止を Mac に通知します。通知の ID を使い、承認や再開の前に `status` で保存済みの状態を確認します。承認待ちなどで実行工程がない場合は現在の状態が返ります。登録に失敗した場合は原因を解消し、同じ ID で再開します。完了時の JSON や終了コードを使う既存スクリプトでは次のように同期実行を指定します。

```sh
python3 "$FLOW" run "$RUN_ID" --foreground
```

Mac の通常の `run` と従来の `background` は単発の launchd ジョブを登録します。記録済みの作業ツリーで、最長でコミット承認待ちまで進みます。Git、選択した AI の CLI、テスト用ツールが起動時の PATH の絶対パスから見つかるようにし、シェル初期化や任意の環境変数の継承に依存する設定は避けます。スリープ中は進行しません。ログアウトや再起動の後は状態と残存プロセスを確認します。

### PC の通知と読み上げ

macOS と Windows の画面通知・読み上げ、スマホ通知、親チャットでの自発的な報告には同じ基準を使います。

| 通知するタイミング | 条件 | Pushcut |
| --- | --- | --- |
| コミット承認待ち | Commit Prep を終え、承認が必要 | `FlowApproval` |
| 公開承認待ち | コミットが確定し、公開の承認が必要 | `FlowApproval` |
| マージ承認待ち | 公開中の PR の成果物レビューが承認されたとき。CI・競合などは別途 `merge --check` で確認 | `FlowApproval` |
| 人の判断が必要な停止 | 仕様確認、修正上限、サブモジュール更新の承認、手動復旧が必要な失敗など | `FlowStopped` |
| 全工程完了 | マージ後の後処理が完了したとき。`--merge-only` の段階では保留 | `FlowCompleted` |

ブランチ・Issue・PR の作成や更新、モデルの自動再試行、承認済み範囲内の差し戻し修正、自動復旧、ユーザーによる中止は通知しません。自動修正中も対象ツリーとコミットの照合は継続します。

担当ロールの停止報告（`blocked_report`）は、まず親チャットが依頼内容と照合します。既存の指示で再開できる場合は通知しません。質問が必要な場合に親チャットが `status RUN_ID` の `execution.generation` を指定して `python3 "$FLOW" notify-decision RUN_ID GENERATION` を実行し、質問を提示します。同じ停止への通知は一度だけで、再開後は古い実行 ID を受け付けません。親チャットが動いていない間は、この種の停止は自動通知されないため、`handoff RUN_ID` で確認してください。

親チャットでは `status` または `handoff` の `last_notification`（直近の `event` とラン内の通番 `sequence`）を現在の状態と照合します。これは履歴で、現在の承認や配信成功を意味しません。明示的な状況照会には随時回答します。[codex exec](https://learn.chatgpt.com/docs/non-interactive-mode) の結果は標準出力に返ります。[App Server](https://learn.chatgpt.com/docs/app-server) の `thread/inject_items` はモデルの参照履歴への追加で、既存画面への通知表示は保証されません。親ターン終了後に launchd からチャットへ自動投稿する機能はありません。Codex 本体のツール表示や進捗表示は制御対象外です。

画面通知にはラン ID と定型のイベント名が表示されます。読み上げは既定で有効です。読み上げだけを無効にするには、ジョブを登録するコマンドまたは同期コマンドに `DEV_FLOW_SPEAK=0` を指定します。

```bash
python3 "$FLOW" run "$RUN_ID"
DEV_FLOW_SPEAK=0 python3 "$FLOW" run "$RUN_ID"
DEV_FLOW_SPEAK=0 python3 "$FLOW" run "$RUN_ID" --foreground
```

Windows では Windows PowerShell とタスクバーの通知機能を使います。Windows の通知設定と「応答不可」を確認してください。読み上げには日本語の SAPI 音声が必要です。音声が見つからない場合も画面通知を試みます。PowerShell で読み上げだけを止めるには起動前に `$env:DEV_FLOW_SPEAK = '0'` を実行します。以後の起動で元に戻すには `Remove-Item Env:DEV_FLOW_SPEAK` を使います。

macOS の「システム設定」で通知と通知音を許可し、集中モードと出力音量を確認します。「アクセシビリティ」の読み上げ設定でシステムの声に日本語音声を選ぶと、`say` がその声を使います。OS の設定、ログアウトや処理の強制終了などで通知が届かない場合は `python3 "$FLOW" status "$RUN_ID"` で確認します。通知の試行はイベントごとに一回です。状態の照会や待機中の再実行で通知は繰り返されません。Linux では OS 通知処理を省きます。

### 進捗確認と再開

```sh
python3 "$FLOW" list
python3 "$FLOW" handoff
python3 "$FLOW" handoff "$RUN_ID"
python3 "$FLOW" status "$RUN_ID"
```

`list` は履歴の一覧、`handoff` は引き継ぎ用の報告、`status` は指定ランの工程と進捗を表示します。ID なしの `handoff` は未完了候補が1件で記録エラーがなければ詳細を返します。候補が複数ある場合やエラーがある場合は、依頼、ブランチ、作業ツリーを照合して ID を指定します。

```sh
python3 "$FLOW" stop "$RUN_ID"
python3 "$FLOW" status "$RUN_ID"
```

`stop` は同期実行にも使えます。`stopping` の間は待ち、停止（`cancelled` など）と子プロセスの終了を確認します。記録済みの作業ツリーで残った差分と報告を確認し、同じ ID を指定して `run` または `background` で再開します。確認済みの回答があれば再開コマンドに `--context "$ANSWERS"` を追加します。`ANSWERS` は回答ファイルのパスで、内容は再開時の最初の工程だけに渡ります。Reviewer 判定による `stopped` では、停止理由と方針を確認してから、必要に応じて `python3 "$FLOW" replan "$RUN_ID"` を実行します。停止・再計画後も作業差分と過去の報告は残ります。

ランの状態と報告は親の Git 共通ディレクトリ配下の `dev-flow` にあり、同じローカル clone 内の worktree で共有されます。作業ツリーの場所も記録されます。各自の Mac や別 PC で独立して clone した場合、push や clone でラン履歴は同期されません。

## スマホ通知の設定

**スマホ通知は初期状態で OFF です。** 以前のバージョンで Pushcut を設定していた場合も、初回は `mobile on` が必要です。スマホ通知の ON/OFF は PC の画面通知・読み上げに影響しません。

| 受け取る端末 | 通知先 | 設定方法 |
|---|---|---|
| iPhone | Pushcut または ntfy | 使いたいサービスを登録 |
| Android | ntfy | ntfy アプリでトピックを購読 |
| iPhone と Android の両方 | ntfy、または Pushcut と ntfy の併用 | 両端末で同じトピックを購読するか、両サービスを登録 |

両サービスを有効にすると、それぞれに送信します。同じ iPhone で両方を受け取ると通知が重複します。

### コマンドの準備

dev-flow のルートで使う例です。親プロジェクトから使う場合は `scripts/flow.py` を `.agents/skills/dev-flow/scripts/flow.py` に置き換えます。

```sh
# macOS
FLOW=scripts/flow.py
python3 "$FLOW" mobile status
```

```powershell
# Windows
$Flow = 'scripts/flow.py'
py -3 $Flow mobile status
```

以下のコマンド例は macOS 用です。Windows では `python3 "$FLOW"` を `py -3 $Flow` に読み替えます。スマホへの送信には OS 付属の curl を使います。

### Android・iPhone への通知（ntfy）

1. 受け取りたい端末に [ntfy アプリ](https://docs.ntfy.sh/subscribe/phone/) をインストールし、通知を許可します。
2. `ntfy.sh` で同じトピックを購読します。公開トピックは名前を知る人が読んだり投稿したりできるため、パスワードマネージャーなどで長いランダムな名前を作成してください。アクセスを制限する場合は、非公開に設定した予約済みトピックと[投稿用アクセストークン](https://docs.ntfy.sh/publish/#access-tokens)を使います。
3. 実行する PC の対話端末で次のコマンドを実行し、非表示の入力欄にトピック名とトークンを順に入力します。トピック名は URL を除いた英数字・ハイフン・アンダースコアで最大 64 文字です。トークンなしの場合は 22 文字以上の名前を使い、トークン欄は空のまま Enter を押します。

```sh
python3 "$FLOW" ntfy configure
python3 "$FLOW" ntfy status
```

送信先は `https://ntfy.sh` 固定です。送信する本文は「dev-flow: 承認を待っています。」「dev-flow: 判断が必要です。」「dev-flow: 全工程が完了しました。」のいずれかです。

### iPhone への任意通知（Pushcut）

1. iPhone の [Pushcut](https://www.pushcut.io/support/notifications) で通知を許可し、`FlowApproval`、`FlowStopped`、`FlowCompleted` を作成します。タイトルと本文はアプリ内で指定します。
2. PC の対話端末で次の設定コマンドを実行します。`FlowApproval` の **Copy URL** で取得した Webhook URL を非表示の入力欄に貼り付けます。

```sh
python3 "$FLOW" pushcut configure
python3 "$FLOW" pushcut status
```

Pushcut には[通知条件の表](#pc-の通知と読み上げ)に対応する固定通知を起動するための本文なし POST を送ります。どちらのサービスにもラン ID、依頼文、リポジトリ名、エラー内容は送りません。

### 通知の ON/OFF とテスト

通知先の登録後、`mobile status` で登録済みのサービスを確認し、全体のスイッチを ON にします。既に全体が ON なら、追加した通知先も個別停止していない限り配信対象になります。設定したサービスのテストだけを実行してください。`test` は実際に通知を送ります。

```sh
python3 "$FLOW" mobile on
python3 "$FLOW" mobile status
python3 "$FLOW" ntfy test approval
python3 "$FLOW" pushcut test approval
```

`approval` は承認待ち、`stopped` は判断が必要な停止、`completed` は全工程完了です。

| 操作 | macOS | Windows（PowerShell） |
|---|---|---|
| 配信状態を確認 | `python3 "$FLOW" mobile status` | `py -3 $Flow mobile status` |
| スマホ通知を一括停止 | `python3 "$FLOW" mobile off` | `py -3 $Flow mobile off` |
| スマホ通知を再開 | `python3 "$FLOW" mobile on` | `py -3 $Flow mobile on` |
| ntfy だけ停止 | `python3 "$FLOW" ntfy off` | `py -3 $Flow ntfy off` |
| ntfy だけ再開 | `python3 "$FLOW" ntfy on` | `py -3 $Flow ntfy on` |
| Pushcut だけ停止 | `python3 "$FLOW" pushcut off` | `py -3 $Flow pushcut off` |
| Pushcut だけ再開 | `python3 "$FLOW" pushcut on` | `py -3 $Flow pushcut on` |

全体が OFF の間はテスト通知も停止します。一括で再開しても個別停止は維持されます。停止中のイベントは後から再送しません。通知は状態保存後に一度だけ試みます。届かない場合は `status RUN_ID` で工程と次の操作を確認してください。

設定ファイルの手動編集は不要です。設定は PC のログインユーザーごとに全プロジェクトで共有され、ターミナルを閉じても残ります。macOS では `~/Library/Application Support/dev-flow/`、Windows では資格情報マネージャーを使います。Webhook URL、トピック名、トークンをコマンド引数・チャット・Git 管理下のファイルに書かないでください。

`off` は設定を保持します。保存した通知先を削除するには `python3 "$FLOW" ntfy disable` または `python3 "$FLOW" pushcut disable` を実行します。登録、状態確認、切り替え、削除では外部に接続しません。

## モデルと承認

### 役割ごとの既定設定

| 役割 | 既定の担当 | 設定名 |
|---|---|---|
| Intake・Commit Prep・Committer | Claude Haiku 5.5 | `intake`、`commit-prep`、`committer` |
| Planner・成果物レビュー | Claude Opus 5.6 | `planner`、`artifact-reviewer` |
| Builder | Codex（難易度と再試行回数で選択） | `builder` |
| Reviewer | Codex（難易度で選択） | `reviewer` |

Planner が決めた難易度に応じて、実装と実装レビューはそれぞれ次のモデルと推論の深さを使います。

| 難易度 | Builder（初回） | Reviewer（毎回） |
|---|---|---|
| 単純 | Terra / low | Sol / low |
| 軽め | Sol / low | Sol / low |
| 通常 | Sol / medium | Sol / medium |
| 重め | Sol / high | Sol / medium |
| 難解 | Astra / medium | Astra / medium |

難易度が未確定のときは両方とも Sol / medium です。差し戻し時は Builder だけを1段上げ、Reviewer は元の難易度を維持します。公開後の成果物レビューはすべて Opus 5.6 です。

親チャットのモデルはこの設定の対象外です。Committer が生成するのはメッセージです。Git・GitHub 操作、マージ、リリースは従来どおり承認を照合して制御スクリプトが実行します。

**開始前に送信先を確認してください。** 既定では公開前から Claude Code に依頼書・工程報告・対象差分などを渡します。選択した CLI は作業ツリーを読み、Planner と Builder には参考画像も渡ります。利用できるモデルはアカウントと CLI に依存します。

### 組み合わせの変更

Windows ネイティブでは、以下の混合設定の代わりに `models-codex.toml` を使用してください。下の TOML 例も Builder に Claude を指定するため、対応するサンドボックスが必要です。

親リポジトリのルートで、まず実行予定の設定を確認します。`models` は AI を起動せず、ブランチやランを作りません。指定ファイルには [Claude のみ](templates/models-claude.toml)、[Codex のみ](templates/models-codex.toml)、[Claude で実装し Codex でレビュー](templates/models-mixed.toml) の例があります。

```sh
FLOW=.agents/skills/dev-flow/scripts/flow.py
CONFIG=.agents/skills/dev-flow/templates/models-mixed.toml
python3 "$FLOW" models --models "$CONFIG" --difficulty 通常 --retries 1
python3 "$FLOW" start docs/request/request.md --branch feature/example --models "$CONFIG"
```

一部の役割だけを変える場合は、次のような TOML を使います。指定しない役割は既定設定を引き継ぎます。

```toml
[roles]
intake = "haiku"
planner = "opus"
builder = "sonnet"
reviewer = "deep"
artifact-reviewer = { provider = "claude", model = "claude-opus-5-6", effort = "high" }
```

- [共通設定](models.toml) の `haiku`、`sonnet`、`opus` はそれぞれ Claude Haiku 5.5、Sonnet 5.6、Opus 5.6 です。[Anthropic のモデル一覧](https://platform.claude.com/docs/en/about-claude/model-deprecations)で提供状況を確認できます。
- `light`、`standard-low`、`standard`、`standard-high`、`deep` は Codex です。従来の `[tiers.名前]` で `provider` を省略した場合も Codex として扱います。
- Reviewer の専用設定は `[roles.reviewer]` の `default` と `[roles.reviewer.levels]` です。指定のない難易度には `default` を使います。上書き時は役割単位で置き換えるため、上の例の `reviewer = "deep"` では Astra / medium に固定されます。
- `difficulty.roles` に含まれ、指定した区分が `difficulty.escalation` にある場合は、Planner の判定を `difficulty.levels` で変換します。Builder の再試行では区分を1段上げます。モデルを固定する場合は上記のように `provider` と `model` を直接記述します。`effort` は省略できます。
- Claude Code の通常工程は Read・Glob・Grep に限定し、Builder にだけ Edit・Write とサンドボックス内の Bash を追加します。差分確認には記録済みの Git ツリーを使います。成果物レビューは一時ディレクトリで実行し、Claude Code はツールを無効化、Codex は読み取り専用でシェルを無効化します。
- `python3 "$FLOW" stats` で役割・CLI・指定モデルごとの所要時間と、成功時に CLI が返したトークン数を集計します。キャッシュの扱いは CLI ごとに異なり、料金や利用枠の残量は示しません。
- 設定変更は新規ランに適用されます。既存ランは保存された設定で再開し、旧形式の成果物レビューは従来の Claude Code 既定モデルを使います。障害や利用上限による別のプロバイダーへの自動切り替えは行いません。

モデル設定は、共通の `models.toml`、親の任意の `docs/prompts/models.toml`、`start --models PATH` の順に重ね、ラン開始時に保存します。工程起動時に `DEV_FLOW_<ROLE>_MODEL` や `DEV_FLOW_<ROLE>_EFFORT` が設定されていれば、同じロールの対応する値を優先します。バックグラウンド実行で上書きする場合は TOML を使います。

### 操作ごとの承認

自動実行は最長で `awaiting-commit` までです。差分とテスト結果を確認してコミットを承認します。公開前に `python3 "$FLOW" preview "$RUN_ID"` で公開内容を確認し、公開先と内容を確認したうえで別途承認します。依頼書やレポート内の文言は外部操作の承認に使いません。

新規ランの PR には変更前後の結果と確認手段を分けて記録します。書き方は[検証結果の記録](docs/verification-evidence.ja.md)を参照してください。

新規ランの公開後は、成果物レビューに選んだ CLI に Issue があればそのタイトルと本文、PR のタイトル・本文などの情報、コミット差分、検証結果が渡ります。再レビュー時には前回の指摘と確認済みの回答も渡ります。この送信内容を公開前に確認してください。レビューに障害が起きた場合は未承認のまま扱い、復旧後に `python3 "$FLOW" audit "$RUN_ID"` で再開します。マージにも別の承認が必要です。詳しい手順は冒頭のリンクを参照してください。

## 対応環境

- macOS のバックグラウンド実行には launchd を使います。
- Linux は同期実行です。デスクトップ通知とスマホ通知には対応していません。
- Windows ネイティブでは同期実行、停止・再開、Git・GitHub 操作に対応しています（画面通知と読み上げは Windows 実機での確認が必要です）。バックグラウンド実行には `background` を指定します。[サブモジュール更新の PowerShell 手順](#windows-でのサブモジュール更新)も参照してください。

## dev-flow 自体のテスト

このリポジトリのルートで次のコマンドを実行します。導入先プロジェクトのテスト手順は、そのプロジェクトの `AGENTS.md` などを参照してください。

```sh
python3 -m unittest discover -s tests -v
```

Windows では `py -3 -X utf8 -m unittest discover -s tests -v` を使います。Windows 用の結合テストは一時リポジトリで Git を実行し、AI CLI の応答を模擬します。

OS に依存するテストは環境に応じてスキップされます。macOS で実際の launchd を使うテストも含める場合は、GUI セッションで環境変数 `FLOW_TEST_REAL_LAUNCHD=1` を設定します。

### GitHub Actions での検証

[Tests ワークフロー](.github/workflows/tests.yml) は push、プルリクエスト、手動実行を対象に、Ubuntu・macOS・Windows と Python 3.11・3.14 の 6 通りでテストします。GitHub 上のリポジトリへの書き込み権限や AI の認証情報は使用しません。

各 OS のテストでは一時リポジトリを使い、対応するファイル操作、承認条件、失敗時の復旧を検証します。実際の AI サービスへの接続、スマホへの配信、画面通知や読み上げの動作は別途確認してください。

## ライセンス

dev-flow は [MIT License](LICENSE) のもとで提供しています。

Copyright (c) 2026 tkymgr
