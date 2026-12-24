# Yune bridge

**English** | [日本語 (README.ja.md)](README.ja.md)

[![License: MIT](https://img.shields.io/badge/License-MIT-black.svg)](LICENSE)
[![Python 3.11+](https://img.shields.io/badge/Python-3.11%2B-black.svg)](https://www.python.org/)
[![Transport: X25519MLKEM768](https://img.shields.io/badge/TLS-X25519MLKEM768-black.svg)](#security--daily-cve-audit)
[![Releases: SLH-DSA Signed](https://img.shields.io/badge/Releases-SLH--DSA%20FIPS%20205-black.svg)](#signed-releases-post-quantum)

Open-source lightweight bridge and orchestrator for running **Claude Code**, **Codex**, **Antigravity**, **Pi**, and ACP agents (**Gemini CLI**, **OpenCode**, **Cursor**, **GitHub Copilot**, **Qwen Code**, **Grok**, **Kiro**, **goose**) on your own macOS, Linux, or Windows machines — controlled from any browser or smartphone via [Yune](https://yune.jp).

This repository contains the complete source code of the bridge that Yune installs and updates. Nothing else runs on your machine.

- **Website:** [https://yune.jp](https://yune.jp) (¥0 connection fee for local agents, no monthly subscription required)
- **Quick Connect:** [https://yune.jp/claude-code](https://yune.jp/claude-code)
- **Feedback & Questions:** [GitHub Discussions](https://github.com/ronskii2/yune-bridge/discussions) · `support@yune.jp`

> **日本語:** 詳しい日本語ドキュメントは [README.ja.md](README.ja.md) をご覧ください。手元の Mac・Linux・Windows 上の **Claude Code / Codex / Antigravity / Gemini CLI / OpenCode / Cursor** 等を接続料 ¥0 でブラウザやスマートフォンから並列操作・差分レビュー・ライブ端末実行・マシン間引き継ぎまで行えるオープンソースブリッジです。

## Why Yune bridge

- **Multi-agent & multi-machine control room.** Connect multiple MacBooks, Linux servers, and Windows PCs under one workspace. Launch parallel tasks across repositories and switch between local agents and 100+ cloud models in the same UI.
- **Inline diff review & selective Git workflow.** Inspect line-by-line diffs from your phone or desktop, select single lines or ranges, queue review comments to the chat, stage/unstage per file, selectively commit, discard individual files (2-tap confirm), push, and open PRs.
- **Inline file editor & live streaming PTY terminal.** Browse project files, edit and save directly from the workspace sheet, or open an interactive PTY terminal with real-time streaming output, `Ctrl+C`, and quick command presets.
- **Web Push `Allow` / `Deny` actions.** Approve or deny tool calls directly from browser or mobile push notifications using one-time HMAC-SHA256 signed tokens.
- **Cross-machine session handoff.** Transfer an active session — including uncommitted `git diff` changes (automatically excluding `.env`, `*.pem`, `*.key`, and secret files) — to another connected machine and continue without losing context.
- **Auto-named branches & live branch sync.** Start tasks on fresh project branches with automatic branch naming and real-time branch tracking in the session header.
- **Subscription quota tracking & agent fallback.** Monitor 5-hour and weekly subscription limits for Claude Code / Codex and switch to another agent when a limit is reached.
- **Bidirectional MCP & isolated secrets (`request_secret`).** Expose 14 OAuth MCP connectors (`freee`, `Stripe`, `Notion`, `GitHub`, `Linear`, `Canva`, `Atlassian`, `Yune Browser`, and more) plus Yune media/slide/Excel tools to your CLI agents. When an agent needs an API key, `request_secret` writes it straight into your local `.env` file — never exposing the value to the model.

## Supported agents

| Agent | Protocol / Invocation | Access modes |
|---|---|---|
| **Claude Code** | Claude Agent SDK | Full, Auto, Ask (`PreToolUse`), Read only |
| **Codex** | `codex exec --json` | Full, Auto (`workspace-write`), Ask, Read only |
| **Antigravity** | Local CLI adapter | Full, Auto, Ask, Read only |
| **Pi** | `pi --mode rpc` (permission extension) | Full, Auto, Ask, Read only |
| **Gemini CLI, OpenCode, Cursor, GitHub Copilot, Qwen Code, Grok, Kiro, goose** | [Agent Client Protocol (ACP)](https://agentclientprotocol.com) over stdio | Full, Auto, Ask (`session/request_permission`), Read only |

## Install

macOS / Linux:

```sh
curl -fsSL https://raw.githubusercontent.com/ronskii2/yune-bridge/main/install.sh | sh
```

Windows (PowerShell):

```powershell
irm https://raw.githubusercontent.com/ronskii2/yune-bridge/main/install.ps1 | iex
```

Or via package managers (PyPI / npm):

```sh
uvx yune install        # or: pip install yune && yune install
npx yune-sh install     # or: npm i -g yune-sh && yune install
```

The installer downloads the signed release archive from this repository, **verifies its SHA-256 content hash** before installing, sets the bridge up in `~/.yune-bridge-app` with its own Python, pairs the machine with a one-time code, and enables autostart (`launchd`, `systemd --user`, or Windows Task Scheduler). No Python is needed on the machine. Every later self-update also requires a valid SLH-DSA release signature. Yune's one-liner (`curl -fsSL https://yune.jp/connect/install | sh`) runs the same script.

Manual run from a git checkout:

```sh
python3 -m venv .venv && .venv/bin/pip install -r requirements.txt
.venv/bin/python -m claude_bridge.remote pair https://yune.jp
.venv/bin/python -m claude_bridge.remote run
```

A bridge started from a git checkout never self-updates — `git pull` is up to you.

## How it works

- **Outbound connection only.** The bridge opens one WebSocket to Yune (`/api/connections/link`) and keeps it alive. It does not listen on any public port: its local HTTP server binds strictly to `127.0.0.1` on an ephemeral port and requires a random per-run token.
- **Agents stay yours.** The bridge drives the CLIs already installed and logged in on your machine. Your existing subscriptions, skills, and local settings are used as is. OpenCode is started with `OPENCODE_CONFIG_CONTENT` asking before edits and shell commands so the session access mode stays in control. Logging in to Gemini CLI from Yune sets `security.auth.selectedType` to `oauth-personal` in `~/.gemini/settings.json` only if no auth type is chosen yet.
- **Pairing & revocation.** `python -m claude_bridge.remote pair <site>` displays a one-time pairing code. The machine key is stored in `~/.yune-bridge/config.json` (mode `600`); Yune stores only its hash. Clicking **Disconnect machine** in Yune revokes the key immediately and stops the bridge.

## What is sent to Yune — and what is not

Sent (so you can view and control sessions in Yune):

- Session feed: your messages, agent replies, tool calls with truncated input/output, file paths edited, diffs you request in Workspace, and questions awaiting input.
- Files you upload to a session, files the agent explicitly sends (`send_file`), and files you explicitly open or save in Workspace.
- Project list metadata (folder name, path, active git branch, last commit subject/time, changed file count).
- Machine metadata (host name, OS), installed/logged-in agents, available models, and subscription usage limits.

Not sent:

- Your repository as a whole — only what appears in the session feed or files you explicitly open/diff.
- Your API keys, tokens, or CLI credentials (`~/.claude`, `~/.codex`, `~/.gemini` stay on the machine). With `request_secret`, the secret goes from your browser through Yune directly into the target `.env` file on your machine (`envfile.py`); it is not stored by Yune and never shown to the agent.
- Cross-machine handoff patches automatically skip `.env`, `.env.*`, `*.pem`, `*.key`, `*.p12`, `*.pfx`, `*.jks`, and `id_rsa`/`id_ed25519`.
- Anything outside configured project roots, unless an agent in a session reads it.

## Access modes

Switchable at any time from the icon under the message field:

- **Full access** (default) — Claude Code in `bypassPermissions`, Codex without sandbox, identical to running in your local terminal.
- **Auto** — Claude Code's `auto` mode (routine actions run, risky ones trigger an Allow / Deny card + optional Web Push); Codex in `workspace-write` sandbox with network.
- **Ask** — Claude Code asks Allow / Deny before edits or shell commands; reading and searching need no approval. Codex runs in `workspace-write` sandbox without network.
- **Read only** — Read and search only; Codex runs in `read-only` sandbox.

Only connect machines and projects you are comfortable an agent working in.

## Agent registry, per-agent permissions & scheduled runs

- **Project agent registry (`registry.py`).** Scans projects for `.yune/agents.json`, detects unregistered LLM/SDK/HTTP calls in code, and reads `systemd` timers / `cron` jobs so every AI agent and schedule on the machine is visible in one place.
- **Server-held agent permissions (`rules.py`).** Managed Claude Code agents receive explicit file (`read` / `write` / `deny`) and command (`self` / `ask` / `no`) rules enforced on every tool call inside the bridge `PreToolUse` hook. Default deny patterns block `.env`, `.env.*`, `**/*.key`, `**/*.pem`, `~/.ssh/**`, `~/.aws/**`, `~/.config/gcloud/**`, and `~/.yune-bridge/**`; the default `guarded` preset requires approval for `git push`, `git reset --hard`, `rm -rf`, `docker`, and `systemctl`, and denies `sudo`. Because rules live on Yune rather than inside the repository, an agent cannot modify or expand its own permissions. *(Per-action `PreToolUse` rules apply to Claude Code; Codex uses its built-in sandbox modes.)*
- **Scheduled execution.** Run managed agents on demand or on an hourly / daily / weekday / weekly schedule in your timezone, with an audit log of runs and denied actions.

## Security & daily CVE audit

- **Machine posture & CVE matching.** The bridge collects local package/Docker metadata and network exposure (open ports, SSH config, post-quantum TLS/SSH readiness) so Yune can match installed software daily against OSV, CISA KEV, Ubuntu USN, and `oss-security` advisories — alerting only when a newly published vulnerability affects software installed on your machine.
- **Hybrid post-quantum transport.** Outbound connections to `yune.jp` negotiate hybrid post-quantum TLS (`X25519MLKEM768`) on every machine: the bridge runs on its own Python with OpenSSL 3.5+ ([python-build-standalone](https://github.com/astral-sh/python-build-standalone)). If it finds itself on an older OpenSSL, it downloads that Python, checks the SHA-256 pinned in the signed release, builds and probes a new environment next to the old one, and switches when no session is running. If any step fails, the old environment stays in place (`claude_bridge/runtime.py`).
- **Pinned dependencies.** Python packages are pinned by version and hash in `requirements.txt`, which the release signature covers.

## Versions and verification

A build ID is the first 12 hex digits of SHA-256 over the bridge files (`claude_bridge/<module>.py` listed in `PACKAGE` in `claude_bridge/update.py`, plus `requirements.txt`), sorted by name, feeding `name + "\0" + sha256(content)`. Every release is tagged with its build ID and carries `yune-bridge.zip` containing those exact files plus `claude_bridge/build.txt`.

Verify a checkout or installed bridge locally:

```sh
git checkout <build>
python3 -m claude_bridge.update --build       # prints the build of these files
python3 -m claude_bridge.update --check       # installed bridge: files match claude_bridge/build.txt
```

After the first install or update from GitHub, the bridge pins this repository (`~/.yune-bridge/update-source`) and ignores any other source — the site cannot ship code not published here.

### Signed releases (post-quantum)

Releases are signed offline with **SLH-DSA-SHAKE-256s** (FIPS 205), a stateless hash-based post-quantum signature scheme. The secret key never touches any server — it is derived from an offline password on the owner's own device (`sign_release.py`). Each release carries `release.txt` (build, full SHA-256 of content, monotonic release sequence) and `release.sig`. Bridges refuse updates if the signature is invalid, the archive hash differs, or the release sequence is lower than the installed one (`~/.yune-bridge/release-seq`, rollback protection).

Verify any release independently:

```sh
python3 sign_release.py verify <build> --key <public key from RELEASE_KEYS>
```

## Configuration

`~/.yune-bridge/config.json`:

| Key | Meaning |
|---|---|
| `roots` | Folders searched for projects (default: `~/code`, `~/projects`, `~/Documents`, `~/dev`, `~`) |
| `folders` | Extra folders shown as projects even without git |
| `keep_awake` | Keep the machine awake while a session is running (default: `true`) |
| `resolve` | Connect to the site at this IP instead of DNS (TLS hostname verification still enforced) |
| `host_dir` | Optional folder with a local extension module `host.py` (see `claude_bridge/extension.py`) |

Logs: `~/.yune-bridge/bridge.log` (macOS), `journalctl --user -u yune-bridge` (Linux).

## Guides & documentation (yune.jp)

- [Operating Claude Code & Codex from a smartphone (JA)](https://yune.jp/blog/claude-code-smartphone)
- [Inline diff review, selective commit, live PTY terminal & cross-machine handoff (JA)](https://yune.jp/blog/claude-code-diff-review-terminal-handoff)
- [Remote Claude Code / Codex clients comparison: Official Remote Control, SSH/tmux, Happier & Yune (JA)](https://yune.jp/blog/claude-code-remote-clients-comparison)
- [Combining local agents (¥0) and 100+ cloud LLMs in one workspace (JA)](https://yune.jp/blog/yune-local-agents-cloud-llm)
- [Agent registry, PreToolUse permissions & scheduled runs (JA)](https://yune.jp/blog/claude-code-agents-registry-schedule)
- [Connecting freee, Notion, GitHub & media tools via Yune MCP (JA)](https://yune.jp/blog/claude-code-mcp)
- [Keeping API keys out of prompts with `request_secret` (JA)](https://yune.jp/blog/claude-code-prompt-safety)
- [Post-quantum TLS/SSH & daily CVE server audit (JA)](https://yune.jp/blog/post-quantum-server-audit)

## Feedback & discussions

- [GitHub Discussions](https://github.com/ronskii2/yune-bridge/discussions) (English or Japanese)
- [GitHub Issues](https://github.com/ronskii2/yune-bridge/issues)
- Email: `support@yune.jp`

## License

MIT — see [LICENSE](LICENSE).
