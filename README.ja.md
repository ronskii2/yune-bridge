# Yune bridge

[English (README.md)](README.md) | **日本語**

[![License: MIT](https://img.shields.io/badge/License-MIT-black.svg)](LICENSE)
[![Python 3.11+](https://img.shields.io/badge/Python-3.11%2B-black.svg)](https://www.python.org/)
[![Transport: X25519MLKEM768](https://img.shields.io/badge/TLS-X25519MLKEM768-black.svg)](#セキュリティと日次-cve-監査)
[![Releases: SLH-DSA Signed](https://img.shields.io/badge/Releases-SLH--DSA%20FIPS%20205-black.svg)](#耐量子署名付きリリースslh-dsa)

手元の Mac・Linux・Windows 上で動く **Claude Code**、**Codex**、**Antigravity**、**Pi**、および ACP 対応エージェント（**Gemini CLI**、**OpenCode**、**Cursor**、**GitHub Copilot**、**Qwen Code**、**Grok**、**Kiro**、**goose**）を、ブラウザやスマートフォンから安全に統合操作するためのオープンソース軽量ブリッジです。

このリポジトリは [Yune](https://yune.jp) が導入・更新するブリッジの全ソースコードです。これ以外のプログラムはマシン上で動作しません。

- **公式サイト:** [https://yune.jp](https://yune.jp)（ローカル接続料 ¥0・月額契約不要）
- **クイック接続:** [https://yune.jp/claude-code](https://yune.jp/claude-code)
- **質問・不具合報告:** [GitHub Discussions](https://github.com/ronskii2/yune-bridge/discussions) · `support@yune.jp`

## 主な機能

- **複数マシン・複数エージェントの並列操作盤。** 自宅の MacBook Pro、Linux サーバー、Windows PC をひとつの操作盤にまとめ、ブラウザ・スマートフォンから複数リポジトリのタスクを並列実行できます。同じ画面で 100 以上のクラウド AI モデルへの切り替えも可能です。
- **インライン差分レビューと選択的 Git 操作。** 変更差分の行・複数行範囲を選択してチャットへレビューコメントをまとめて送信できます。ファイル単位のステージ／アンステージ、選択コミット、2 タップ確認付きの変更破棄、Push、PR 作成までブラウザ上で完結します。
- **インラインファイル編集とライブ PTY 端末。** ワークスペースからファイルを閲覧・直接編集して保存できます。リアルタイム出力・`Ctrl+C`・クイックコマンド対応のライブ PTY 端末も内蔵しています。
- **Web Push からの Allow / Deny 承認。** ツール実行の承認待ちが発生すると通知が届き、ワンタイム HMAC-SHA256 トークンにより通知上のボタンから直接「許可／拒否」を返せます。
- **マシン間セッション引き継ぎ（Handoff）。** 進行中のセッションと未コミットの `git diff`（`.env` や `*.pem`、`*.key` などの秘密ファイルは自動除外）を別の接続マシンへ引き継ぎ、そのまま作業を継続できます。
- **ブランチ自動作成とライブ同期。** 新規タスク開始時にプロジェクトごとの作業ブランチを自動作成・命名し、エージェントが作業中にブランチを切り替えた場合もヘッダー表示へ自動反映します。
- **5時間枠・週間枠の残量表示とフォールバック。** Claude Code / Codex のサブスクリプション利用枠を把握し、上限到達時に別エージェントへ切り替えられます。
- **双方向 MCP と隔離入力（`request_secret`）。** `freee`・`Stripe`・`Notion`・`GitHub`・`Linear`・`Canva`・`Atlassian`・`Yune Browser` など 14 種の OAuth 連携と、スライド／Excel／画像／動画生成ツールを CLI からそのまま利用できます。API キーが必要なときはチャットに貼らず、`request_secret` の専用入力欄から `.env` へ直接書き込みます（モデルには一切渡されません）。

## 対応エージェント

| エージェント | 接続方式 | アクセスモード |
|---|---|---|
| **Claude Code** | Claude Agent SDK | Full / Auto / Ask（`PreToolUse`）/ Read only |
| **Codex** | `codex exec --json` | Full / Auto（`workspace-write`）/ Ask / Read only |
| **Antigravity** | ローカル CLI アダプタ | Full / Auto / Ask / Read only |
| **Pi** | `pi --mode rpc`（権限拡張） | Full / Auto / Ask / Read only |
| **Gemini CLI / OpenCode / Cursor / GitHub Copilot / Qwen Code / Grok / Kiro / goose** | [Agent Client Protocol (ACP)](https://agentclientprotocol.com)（stdio） | Full / Auto / Ask（`session/request_permission`）/ Read only |

## 導入手順

macOS / Linux:

```sh
curl -fsSL https://raw.githubusercontent.com/ronskii2/yune-bridge/main/install.sh | sh
```

Windows（PowerShell）:

```powershell
irm https://raw.githubusercontent.com/ronskii2/yune-bridge/main/install.ps1 | iex
```

パッケージマネージャ（PyPI / npm）からの導入:

```sh
uvx yune install        # または: pip install yune && yune install
npx yune-sh install     # または: npm i -g yune-sh && yune install
```

インストーラーはこのリポジトリのリリースアーカイブを取得し、**内容の SHA-256 ハッシュを検証**したうえで、専用の Python とともに `~/.yune-bridge-app` に導入します。ワンタイムコードでマシンをペアリングし、自動起動（`launchd` / `systemd --user` / Windows タスクスケジューラ）を登録します。マシン側に Python は不要です。以降の自動更新には、SLH-DSA によるリリース署名も必須です。`curl -fsSL https://yune.jp/connect/install | sh` も同一スクリプトを実行します。

git チェックアウトからの手動起動:

```sh
python3 -m venv .venv && .venv/bin/pip install -r requirements.txt
.venv/bin/python -m claude_bridge.remote pair https://yune.jp
.venv/bin/python -m claude_bridge.remote run
```

git チェックアウトから起動したブリッジは自動更新を行いません（更新は `git pull` で管理します）。

## 仕組み

- **アウトバウンド接続のみ。** ブリッジは Yune（`/api/connections/link`）へ 1 本の WebSocket を張って維持します。外部向けの待ち受けポートは一切開きません。ローカル HTTP サーバーは `127.0.0.1` の一時ポートのみにバインドし、起動ごとのランダムトークンを必須とします。
- **既存の契約と設定をそのまま利用。** マシンに導入・ログイン済みの CLI をそのまま駆動します。自分のサブスクリプション、スキル、設定がそのまま使われます。OpenCode 起動時は `OPENCODE_CONFIG_CONTENT` により編集・コマンド実行前の確認を有効化し、セッションのアクセスモードに従います。
- **ペアリングと即時失効。** `python -m claude_bridge.remote pair <site>` でワンタイムコードを発行します。マシン鍵は `~/.yune-bridge/config.json`（パーミッション `600`）に保存され、Yune 側はハッシュのみを保持します。Yune 上で「マシンの接続を解除」を実行すると鍵が即時失効し、ブリッジは停止します。

## Yune へ送信される情報・送信されない情報

送信される情報（ブラウザ・スマートフォンでの表示と操作に必要）:

- セッションのやり取り：指示内容、エージェントの返答、ツール実行の入出力（長文は省略）、編集対象パス、ワークスペースで開いた差分、確認待ちの質問
- セッションにアップロードしたファイル、エージェントが明示的に提示したファイル（`send_file`）、ワークスペースで閲覧・保存したファイル
- プロジェクト一覧のメタデータ（フォルダ名、パス、現在のブランチ、最新コミット件名・時刻、変更ファイル数）
- マシン情報（ホスト名・OS）、導入・ログイン済みエージェント一覧、モデル一覧、サブスクリプション利用枠

送信されない情報:

- リポジトリ全体のソースコード（セッションに表示された内容、またはワークスペースで明示的に開いたファイルのみ）
- API キー、トークン、CLI 認証情報（`~/.claude`・`~/.codex`・`~/.gemini` はマシン外へ出ません）。`request_secret` 使用時はブラウザからブリッジ経由で対象 `.env` に直接書き込まれ、Yune に保存されずモデルにも渡されません
- マシン間引き継ぎパッチでは `.env`・`.env.*`・`*.pem`・`*.key`・`*.p12`・`*.pfx`・`*.jks`・`id_rsa` / `id_ed25519` を自動除外
- 設定したプロジェクトルート外のフォルダ（セッション内でエージェントが明示的に読んだ場合を除く）

## アクセスモード

入力欄下のアイコンからいつでも切り替えられます。

- **フルアクセス**（既定）— Claude Code は `bypassPermissions`、Codex はサンドボックスなし。ローカル端末での通常実行と同じ権限です。
- **オート** — Claude Code の `auto` モード（定型操作は自動実行し、リスクのある操作のみ Allow / Deny カードと Web Push で確認）。Codex はネットワーク許可の `workspace-write` サンドボックス。
- **確認（Ask）** — ファイル編集・コマンド実行のたびに Allow / Deny を確認（読み取り・検索は自動許可）。Codex はネットワーク遮断の `workspace-write` サンドボックス。
- **読み取り専用（Read only）** — 読み取り・検索のみ許可。Codex は `read-only` サンドボックス。

## エージェント台帳・権限ガード・定期実行

- **プロジェクト内エージェント台帳（`registry.py`）。** 各リポジトリの `.yune/agents.json` を走査し、コード内の未登録 LLM/SDK 呼び出しや `systemd` タイマー・`cron` ジョブを検出して一覧化します。
- **サーバー管理の `PreToolUse` 権限ルール（`rules.py`）。** 管理対象エージェントごとにファイル権限（`read` / `write` / `deny`）とコマンド権限（`self` / `ask` / `no`）を設定し、ブリッジ内の `PreToolUse` フックで強制します。既定の拒否パターンは `.env`、`.env.*`、`**/*.key`、`**/*.pem`、`~/.ssh/**`、`~/.aws/**`、`~/.config/gcloud/**`、`~/.yune-bridge/**` を保護します。ルールはリポジトリ内ではなく Yune 側で保持するため、エージェント自身が権限を書き換えることはできません。
- **定期実行と監査ログ。** 毎時・毎日・平日・毎週のスケジュール実行（タイムゾーン対応）と、実行履歴・拒否された操作の監査ログを記録します。

## セキュリティと日次 CVE 監査

- **マシン構成と CVE 照合。** 導入済みパッケージ・Docker メタデータ・公開ポート・SSH 設定・耐量子 TLS/SSH 対応状況を収集し、OSV・CISA KEV・Ubuntu USN・`oss-security` のアドバイザリと毎日照合します。実際に導入しているソフトウェアに影響する新規脆弱性だけを通知します。
- **ハイブリッド耐量子 TLS。** `yune.jp` へのアウトバウンド通信は、どのマシンでもハイブリッド耐量子鍵交換（`X25519MLKEM768`）を使用します。ブリッジは OpenSSL 3.5 以上を含む専用の Python（[python-build-standalone](https://github.com/astral-sh/python-build-standalone)）で動作します。古い OpenSSL を検出すると、この Python を取得して署名済みリリースに固定された SHA-256 と照合し、新しい環境を並行して構築・検証したうえで、実行中のセッションがないときに切り替えます。失敗した場合は従来の環境を維持します（`claude_bridge/runtime.py`）。
- **依存パッケージの固定。** Python パッケージは `requirements.txt` でバージョンとハッシュを固定しており、リリース署名の対象に含まれます。

## バージョン検証と署名

ビルド ID は、アーカイブに含まれるファイル群（`claude_bridge/update.py` の `PACKAGE` と `requirements.txt`）を名前順にソートし、`name + "\0" + sha256(content)` を SHA-256 計算した先頭 12 桁の 16 進数です。

手元での検証コマンド:

```sh
git checkout <build>
python3 -m claude_bridge.update --build       # チェックアウトのビルド ID を算出
python3 -m claude_bridge.update --check       # 導入済みブリッジの改ざんチェック
```

GitHub からの初回導入または更新後、ブリッジは更新元をこのリポジトリに固定（`~/.yune-bridge/update-source`）し、このリポジトリに公開されていないコードの適用を拒否します。

### 耐量子署名付きリリース（SLH-DSA）

リリースは米国標準 **SLH-DSA-SHAKE-256s**（FIPS 205、ハッシュベース耐量子署名）でオフライン署名されます。秘密鍵はサーバーに一切置かれず、オーナー端末上でのみパスワードから導出されます（`sign_release.py`）。各リリースには `release.txt`（ビルド ID・全 SHA-256・単調増加シーケンス番号）と `release.sig` が添付され、署名不正・ハッシュ不一致・ダウングレード（`~/.yune-bridge/release-seq` 未満）はいずれも更新を拒否します。

独立検証コマンド:

```sh
python3 sign_release.py verify <build> --key <RELEASE_KEYS の公開鍵>
```

## 設定ファイル

`~/.yune-bridge/config.json`:

| キー | 内容 |
|---|---|
| `roots` | プロジェクトを探索するフォルダ一覧（既定: `~/code`, `~/projects`, `~/Documents`, `~/dev`, `~`） |
| `folders` | git 管理外でもプロジェクトとして表示する追加フォルダ |
| `keep_awake` | セッション実行中にマシンのスリープを抑止（既定: `true`） |
| `resolve` | DNS の代わりに指定 IP へ接続（TLS ホスト名検証は維持） |
| `host_dir` | ローカル拡張モジュール `host.py` を置く任意フォルダ（`claude_bridge/extension.py` 参照） |

ログ出力先: `~/.yune-bridge/bridge.log`（macOS）、`journalctl --user -u yune-bridge`（Linux）。

## 関連ガイド（yune.jp）

- [Claude Code・Codex をスマホから操作する方法（切れない・スリープ抑止）](https://yune.jp/blog/claude-code-smartphone)
- [スマホから差分レビュー、選択コミット、ライブ端末、マシン間引き継ぎまで完結させる](https://yune.jp/blog/claude-code-diff-review-terminal-handoff)
- [Claude Code・Codex のリモート操作ツール比較：公式 Remote Control・SSH/tmux・Happier・Yune](https://yune.jp/blog/claude-code-remote-clients-comparison)
- [Claude Code・Codex（¥0 接続）と 100 以上のクラウド LLM をひとつの画面で使い分ける](https://yune.jp/blog/yune-local-agents-cloud-llm)
- [エージェント台帳・PreToolUse 権限ガード・スケジュール定期実行](https://yune.jp/blog/claude-code-agents-registry-schedule)
- [freee・Notion・GitHub・制作ツールを 1 コマンドで連携（Yune MCP）](https://yune.jp/blog/claude-code-mcp)
- [API キーをプロンプトに貼らない隔離入力（`request_secret`）](https://yune.jp/blog/claude-code-prompt-safety)
- [耐量子暗号とサーバー日次 CVE 監査](https://yune.jp/blog/post-quantum-server-audit)

## フィードバック・問い合わせ

- [GitHub Discussions](https://github.com/ronskii2/yune-bridge/discussions)（日本語・英語）
- [GitHub Issues](https://github.com/ronskii2/yune-bridge/issues)
- メール: `support@yune.jp`

## ライセンス

MIT — 詳細は [LICENSE](LICENSE) を参照。
