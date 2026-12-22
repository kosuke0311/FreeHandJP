# Windows フォークに本家の更新を取り込む

このチェックアウトでは `origin` が本家の `microsoft/FreeHand`、`fork` が
`kosuke0311/FreeHandJP`。この環境の `main` は `fork/main` を追跡する。未送信のコミットがあるときはローカルの `main` を起点にする。

## 1. 更新と競合を確認する

作業ツリーが空であることとリモートの向きは、毎回確認する。

```powershell
git status --short --branch
git remote -v
git fetch --no-tags origin main
git fetch --no-tags fork main
git log --oneline main..origin/main
```

ログが空なら取り込みは完了している。更新がある場合、次のコマンドで作業ツリーを変更せずに
マージ結果を確認できる。終了コード 0 は競合なし、1 は競合ありを示す。

```powershell
git merge-tree --write-tree --name-only main origin/main
```

## 2. フォークを起点にマージする

毎回新しいブランチ名を使う。以下は本家のコミット ID を使う例。

```powershell
$revision = git rev-parse --short origin/main
git switch --no-track -c "codex/sync-$revision" main
git merge --no-ff --no-commit origin/main
git diff --name-only --diff-filter=U
```

競合はファイル単位で確認し、解消したファイルだけを `git add -- <path>` で登録する。
本家が同等の機能を実装した場合は、フォークのテストで挙動を確認してから重複する処理を取り除く。

| 本家側で変更された場所 | フォーク側で確認する場所と動作 |
| --- | --- |
| `copilot_bridge.py` | `windows/copilot.py` が資格情報マネージャーを使い、平文保存を拒否する |
| `server.py`、`web/workbench.js` | `windows/accounts.py` が現在のログインで提示したアカウントだけを受け付ける |
| `terminals.py`、`workbench.py` | `winpty.py` の ConPTY が Git Bash を起動し、`SHELL` の指定を尊重する |
| `runtime/agent.py` | `runtime/osutil.py` が Git Bash を選び、タイムアウト時に子プロセスも終了する |
| `runtime/auth.py`、`snapshots.py` | `runtime/osutil.py` で排他制御し、Windows で POSIX 専用 API を呼ばない |
| `desktop/bundle_entry.py` | 同梱 CLI の `__copilot__`、`__terminal__`、`__acp_mcp__` の分岐を維持する |

Python のパスは `src/freehand/` からの相対パス。コンテナには `runtime/` だけがコピーされるので、
そこから `windows/` や SDK を直接インポートしない。SDK や ConPTY が必要な処理はプロセス境界の外に置く。

## 3. 検証して反映する

差分は両方の親と比較する。最初は取り込む更新、次は本家に対して残るフォークの差分。

```powershell
git diff --cached --stat HEAD
git diff --cached --stat origin/main
git diff --cached --check origin/main
uv sync --locked --extra dev --python 3.12
uv run --no-sync pyflakes src tests .github/scripts
uv run --no-sync pytest -q tests/test_windows_desktop.py tests/test_windows_copilot.py
```

変更箇所に応じて [AGENTS.md](../AGENTS.md) の追加チェックと
[Windows のビルド手順](../.github/workflows/windows-desktop.yml) も確認する。
ブラウザでのログインは `tests/test_web_copilot.py` で模擬できる。

```powershell
git commit -m "Merge microsoft/FreeHand main through $revision"
git merge-base --is-ancestor origin/main HEAD
git merge-base --is-ancestor fork/main HEAD
```

両方の終了コードが 0 なら、両方の履歴が残っている。push の依頼がある場合に限り、
`git push fork HEAD:refs/heads/main` で反映する。拒否された場合は `fork/main` を再取得し、
追加された変更を確認してから再度マージと検証を行う。
