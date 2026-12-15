# Yune bridge

The bridge is a small program you run on your own computer (macOS, Linux or Windows) so that you can work with
**Claude Code**, **Codex** and ACP agents (**Gemini CLI**, **OpenCode**, **Cursor**, **GitHub Copilot**, **Qwen Code**,
**Grok**, **Kiro**, **goose**) on that machine from [Yune](https://yune.jp) → *Connections*: start sessions in your
projects, watch the agent's replies and steps, answer its questions, send files, talk to it by voice — from the browser
or your phone.

This repository is the complete source of the bridge that Yune installs and updates. Nothing else runs on your machine.

- **Website:** [https://yune.jp](https://yune.jp) (¥0 connection fee, no monthly subscription)
- **Feedback & Questions:** [GitHub Discussions](https://github.com/ronskii2/yune-bridge/discussions) · `support@yune.jp`

> **日本語概要:** `yune-bridge` は、手元の Mac・Linux・Windows で動く **Claude Code / Codex / ACP エージェント** を、ブラウザやスマートフォン（[Yune](https://yune.jp)）から安全に操作・管理するためのオープンソース軽量ブリッジです。接続料 ¥0・アウトバウンド接続のみ・ハイブリッド耐量子 TLS（`X25519MLKEM768`）・SLH-DSA（FIPS 205）署名付きリリース・`.yune/agents.json` 台帳＆権限フック（`PreToolUse`）・日次脆弱性チェックに対応しています。ご意見・バグ報告は [GitHub Discussions](https://github.com/ronskii2/yune-bridge/discussions) または `support@yune.jp` までお寄せください。

## How it works

- **Outgoing connection only.** The bridge opens one WebSocket to Yune (`/api/connections/link`) and keeps it alive.
  It does not listen on any public port: its local HTTP server binds to `127.0.0.1` on a random port and requires a
  random per-run token. Yune sends requests through that WebSocket; the bridge answers them.
- **Agents are yours.** The bridge drives the agent CLIs that are already installed and logged in on your machine
  (Claude Agent SDK, `codex exec --json`, and the [Agent Client Protocol](https://agentclientprotocol.com) over stdio
  for `gemini --acp`, `opencode acp`, `cursor-agent acp`, `copilot --acp` and others). Your subscription, settings and
  skills are used as is. OpenCode is started with `OPENCODE_CONFIG_CONTENT` asking before edits and shell commands, so
  that the session's access mode below can decide. Logging in to Gemini CLI from Yune sets `security.auth.selectedType` to `oauth-personal` in
  `~/.gemini/settings.json` only if no auth type is chosen yet.
- **Pairing.** `python -m claude_bridge.remote pair <site>` shows a one-time code; you enter it in Yune. The machine
  key is stored in `~/.yune-bridge/config.json` (mode 600); Yune keeps only its hash. "Disconnect machine" in Yune
  revokes the key and the bridge stops.

## What is sent to Yune — and what is not

Sent (so that you can see it in Yune):

- the session feed: your messages, the agent's replies, tool calls with their (truncated) input and output — e.g. the
  commands it runs and their results, file paths it edits, the questions it asks;
- files you upload to a session, and files the agent explicitly shows you (`send_file`);
- the list of projects (folder name, path, branch, last commit subject and time, number of changed files);
- machine info (host name, OS), which agents are installed and logged in, their models and subscription limits.

Not sent:

- your source code as a whole — only what appears in the session feed (the agent's tool output, which you see too);
- your API keys, tokens or agent credentials (`~/.claude`, `~/.codex`, `~/.gemini` stay on the machine; login links and codes are
  only relayed to your browser while you log in). One exception you trigger yourself: when an agent asks for a key (`request_secret`), the value you type into
  the closed field goes from your browser through Yune to this bridge, which writes it into the env file shown on the
  card (`envfile.py`); it is not stored by Yune and never shown to the agent;
- anything from folders outside the configured project roots, unless an agent in a session reads it.

Each session has an access mode, switchable at any time from the icon under the message field:

- **Full access** (default) — Claude Code in `bypassPermissions`, Codex without a sandbox, exactly as if you ran them
  in a terminal yourself.
- **Auto** — Claude Code's own `auto` permission mode: routine actions run, risky ones are checked by Claude Code and,
  when it is unsure, you get an Allow / Deny card in Yune. Codex runs like `codex --full-auto` (`workspace-write`
  sandbox, network allowed).
- **Ask** — Claude Code asks you in Yune (Allow / Deny) before editing files or running commands; reading and searching
  need no approval. Codex runs in the `workspace-write` sandbox (edits only inside the project, no network), since
  `codex exec` cannot ask per action.
- **Read only** — Claude Code may only read and search; Codex runs in the `read-only` sandbox.

Pi (`pi --mode rpc`) runs with a small extension that asks the bridge before every non-read tool, the same way.
ACP agents ask the bridge before edits and commands (`session/request_permission`); the bridge answers by the access
mode: Full — allow, Auto — allow edits, ask you for commands and deletions, Ask — ask you, Read only — reject.

Only connect machines and projects you are comfortable an agent working in.

## Agent registry, per-agent permissions & scheduled runs

- **Project agent registry (`registry.py`).** Scans projects for `.yune/agents.json`, detects unregistered LLM/SDK/HTTP calls in code, and reads `systemd` timers / `cron` jobs so you can see every AI agent and schedule on the machine in one place.
- **Server-held agent permissions (`rules.py`).** Managed Claude Code agents created in Yune receive explicit file (`read` / `write` / `deny`) and command (`self` / `ask` / `no`) rules enforced on every tool call inside the bridge `PreToolUse` hook. Default deny patterns block `.env`, `.env.*`, `**/*.key`, `**/*.pem`, `~/.ssh/**`, `~/.aws/**`, `~/.config/gcloud/**`, and `~/.yune-bridge/**`; the default `guarded` preset requires approval for `git push`, `git reset --hard`, `rm -rf`, `docker`, and `systemctl`, and denies `sudo`. Because rules live on Yune rather than inside the repository, an agent cannot edit or expand its own permissions. *(Note: per-action `PreToolUse` rules apply to Claude Code; Codex uses its built-in sandbox modes.)*
- **Scheduled execution.** Managed agents can run on demand or on an hourly / daily / weekday / weekly schedule in your timezone, with an audit log of runs and denied actions.

## Security & daily CVE audit

- **Machine posture & CVE matching.** The bridge collects local package/Docker metadata and network exposure (open ports, SSH config, post-quantum TLS/SSH readiness) so Yune can match installed software against OSV, CISA KEV, Ubuntu USN, and `oss-security` advisories daily — alerting only when a newly published vulnerability affects software actually installed on your machine.
- **Hybrid post-quantum transport.** Outbound connections to `yune.jp` negotiate hybrid post-quantum TLS (`X25519MLKEM768`) where supported by the system OpenSSL.

## Install

macOS / Linux:

```sh
curl -fsSL https://raw.githubusercontent.com/ronskii2/yune-bridge/main/install.sh | sh
```

Windows (PowerShell):

```powershell
irm https://raw.githubusercontent.com/ronskii2/yune-bridge/main/install.ps1 | iex
```

The installer downloads the release archive from this repository, **checks its content hash against the build**
before installing (see below), creates a virtualenv in `~/.yune-bridge-app`, pairs the machine and enables autostart
(launchd, `systemd --user`, Task Scheduler). Python 3.11+ is required. Yune's own one-liner
(`curl -fsSL https://yune.jp/connect/install | sh`) runs the same script.

Manual run from a checkout:

```sh
python3 -m venv .venv && .venv/bin/pip install -r requirements.txt
.venv/bin/python -m claude_bridge.remote pair https://yune.jp
.venv/bin/python -m claude_bridge.remote run
```

A bridge started from a git checkout never updates itself — `git pull` is up to you.

## Versions and verification

A build is the first 12 hex digits of SHA-256 over the bridge files: for every file of the archive layout
(`claude_bridge/<module>.py` from the list `PACKAGE` in `claude_bridge/update.py`, and `requirements.txt`), sorted by
name, the hash is fed `name + "\0" + sha256(content)`. Every release is tagged with its build and carries
`yune-bridge.zip` with exactly these files plus `claude_bridge/build.txt`.

Check a checkout or an installed bridge yourself:

```sh
git checkout <build>
python3 -m claude_bridge.update --build       # prints the build of these files
python3 -m claude_bridge.update --check       # installed bridge: files match claude_bridge/build.txt
```

Yune shows the bridge build of each machine. When Yune has a newer build it asks the bridge to update; the bridge
waits until no session is running, downloads **the release of this repository tagged with that build**, recomputes
the hash of the archive content and refuses the update if it does not match. After the first install or update from
GitHub the bridge pins this source (`~/.yune-bridge/update-source`) and ignores any other source the site might
suggest — so the site cannot ship code that is not published here. (Delete that file to go back to updates from the
site.) A bridge running from a git checkout does not self-update at all.

### Signed releases (post-quantum)

Releases are also signed by the owner with **SLH-DSA-SHAKE-256s** (FIPS 205): a signature that rests only on the
hash function, so it survives a break of elliptic curves or lattices. The secret key never touches a server — it is
derived from a password kept offline and used only on the owner's own device (`sign_release.py`, plain Python, runs
in a Mac terminal or in a-Shell on a phone). Each release carries `release.txt` (build, full SHA-256 of the content,
a release number) and `release.sig`. Once `RELEASE_KEYS` in `claude_bridge/update.py` is set, a bridge installs an
update only if the signature is valid, the signed content is exactly the archive, and the release number is not lower
than the installed one (no rollback to an old signed release; state in `~/.yune-bridge/release-seq`). So neither the
site nor this GitHub account alone can push code to bridges. Check a release yourself:

```
python3 sign_release.py verify <build> --key <public key from RELEASE_KEYS>
```

The installer script itself is served by Yune at `/connect/install`; if you want to trust only this repository, run
it from `raw.githubusercontent.com` as shown above.

## Configuration

`~/.yune-bridge/config.json`:

| key          | meaning                                                                             |
|--------------|-------------------------------------------------------------------------------------|
| `roots`      | folders searched for projects (default `~/code`, `~/projects`, `~/Documents`, `~/dev`, `~`) |
| `folders`    | extra folders shown as projects even without git                                    |
| `keep_awake` | keep the machine awake while a session is running (default `true`)                  |
| `resolve`    | connect to the site at this IP instead of DNS (TLS is still checked by name)        |
| `host_dir`   | optional folder with a local extension module `host.py` (see `claude_bridge/extension.py`) |

Logs: `~/.yune-bridge/bridge.log` (macOS), `journalctl --user -u yune-bridge` (Linux).

## Feedback & Discussions

Have feedback, a bug report, a security review, or a feature request?

- Open a thread in [GitHub Discussions](https://github.com/ronskii2/yune-bridge/discussions) (English or Japanese)
- File an issue in [Issues](https://github.com/ronskii2/yune-bridge/issues)
- Email `support@yune.jp`

## License

MIT — see [LICENSE](LICENSE).
