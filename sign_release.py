#!/usr/bin/env python3
"""Sign a Yune bridge release with the owner's offline key — SLH-DSA-SHAKE-256s (FIPS 205, hash-based, post-quantum).

Plain Python 3.9+, nothing else to install. The secret key is never stored anywhere: it is derived from a long random
password that lives in your Bitwarden vault (item "Yune bridge release key").

Mac (or Linux) — everything through the Bitwarden CLI, you type only your Bitwarden master password:
  python3 yune-sign.py setup             once: installs itself and the Bitwarden CLI into ~/.yune-signer, creates
                                         the key password in your vault, prints the public key (copied to clipboard)
  python3 ~/.yune-signer/yune-sign.py sign
                                         find the newest unsigned release on GitHub, check it and sign it; the
                                         signature goes to the site (only a valid signature is accepted there)
  python3 ~/.yune-signer/yune-sign.py upload BUILD
                                         the signature was saved but did not reach the site — send it again

Phone (a-Shell) or any device without the CLI — paste the password from your password manager yourself:
  python3 sign_release.py key            print the public key for a password
  python3 sign.py sign                   (the same; asks you to paste the password)

Anyone:
  python3 sign_release.py verify BUILD   check the signature of a published release

Keep your copy of this script and do not re-download it before each signing — a copy you already have cannot be
swapped under you. Before asking for any password `sign` checks: the archive's content hash equals the manifest,
the manifest names this build, and the release still trusts your key (a release that drops your key is a key
rotation — you must confirm it explicitly).
"""
from __future__ import annotations

import argparse
import base64
import getpass
import hashlib
import io
import json
import math
import os
import platform
import re
import secrets
import shutil
import stat
import string
import subprocess
import sys
import time
import http.client as http_client
import urllib.error
import urllib.request
import zipfile

HERE = os.path.dirname(os.path.abspath(__file__))
if "slhdsa" not in globals():                  # yune-sign.py (single file) carries slhdsa inside
    try:
        from claude_bridge import slhdsa       # repository checkout
    except ImportError:
        sys.path.insert(0, HERE)
        import slhdsa                          # slhdsa.py next to this file (phone, standalone copy)

REPO = "ronskii2/yune-bridge"
ASSET = "https://github.com/" + REPO + "/releases/download/{build}/{name}"
SITE = "https://yune.jp"
CTX = b"yune-bridge/release/v1"
KEY_LABEL = b"yune-bridge/release-key/v1\x00"
MANIFEST_RE = re.compile(rb"\Ayune-bridge release v1\nbuild ([0-9a-f]{12})\ncontent ([0-9a-f]{64})\nseq ([0-9]{1,15})\n\Z")
MIN_BITS = 256
UA = {"User-Agent": "yune-bridge-signer"}

HOME = os.path.expanduser("~/.yune-signer")
ITEM = "Yune bridge release key"
ALPHABET = string.ascii_letters + string.digits + "!#$%&()*+,-./:;<=>?@[]^_{|}~"
BW_API = "https://api.github.com/repos/bitwarden/clients/releases"
BW_OLD_MAC = "cli-v2026.6.0"       # the last CLI on Node 22: newer builds need macOS 13.5+


def http(url: str, data: bytes | None = None, headers: dict | None = None) -> bytes:
    """GET/POST with retries. A network hiccup (the site's CDN closing a connection without a response, a reset,
    a timeout) is retried, then the system curl is tried; Python without trusted CA certificates (python.org
    installer on a Mac) goes to curl at once. HTTPError (the server answered) is never retried."""
    h = {**UA, **(headers or {})}
    last: Exception | None = None
    for attempt in range(3):
        try:
            req = urllib.request.Request(url, data=data, headers=h, method="POST" if data is not None else "GET")
            with urllib.request.urlopen(req, timeout=120) as r:
                return r.read()
        except urllib.error.HTTPError:
            raise
        except urllib.error.URLError as e:
            last = e
            if "CERTIFICATE" in str(e.reason).upper():
                break
        except (ConnectionError, TimeoutError, http_client.HTTPException, OSError) as e:
            last = e                                  # RemoteDisconnected, reset, read timeout…
        print(f"  network: {last} — retry {attempt + 1}/2" if attempt < 2 else f"  network: {last}", flush=True)
        if attempt < 2:
            time.sleep(3 * (attempt + 1))
    if not shutil.which("curl"):
        raise RuntimeError(f"{url}: {last}")
    cmd = ["curl", "-fsSL", "--retry", "2", "--max-time", "300", url] + [x for k, v in h.items() for x in ("-H", f"{k}: {v}")]
    if data is not None:
        cmd += ["--data-binary", "@-"]
    p = subprocess.run(cmd, input=data, capture_output=True)
    if p.returncode:
        raise RuntimeError(f"curl {url}: {p.stderr.decode(errors='replace').strip()[:200]}")
    return p.stdout


def get(url: str, headers: dict | None = None) -> bytes:
    return http(url, headers=headers)


# ── key from a password ─────────────────────────────────────────────────────────────────────────────────────────

def strength(pw: str) -> float:
    pool = 0
    for chars in (string.ascii_lowercase, string.ascii_uppercase, string.digits):
        if any(c in chars for c in pw):
            pool += len(chars)
    if any(not c.isalnum() for c in pw):
        pool += 32
    return len(pw) * math.log2(pool) if pool else 0.0


def derive(pw: str) -> tuple[bytes, bytes]:
    bits = strength(pw)
    if bits < MIN_BITS:
        sys.exit(f"Too weak: ~{bits:.0f} bits, need {MIN_BITS}. Use 64 random characters.")
    print("deriving key…", flush=True)
    return slhdsa.keygen(hashlib.shake_256(KEY_LABEL + pw.encode("utf-8")).digest(96))


# ── Bitwarden CLI ───────────────────────────────────────────────────────────────────────────────────────────────

def _mac_old() -> bool:
    ver = platform.mac_ver()[0]
    try:
        major, minor = (list(map(int, ver.split(".")[:2])) + [0])[:2]
    except ValueError:
        return False
    return (major, minor) < (13, 5)


def install_bw() -> str:
    """Bitwarden CLI from its official GitHub release into ~/.yune-signer/bw; SHA-256 checked against GitHub."""
    if sys.platform == "darwin":
        plat = "macos-arm64" if platform.machine() == "arm64" else "macos"
        url = f"{BW_API}/tags/{BW_OLD_MAC}" if _mac_old() else f"{BW_API}/latest"
    elif sys.platform.startswith("linux"):
        plat = "linux-arm64" if platform.machine() in ("aarch64", "arm64") else "linux"
        url = f"{BW_API}/latest"
    else:
        sys.exit("Install the Bitwarden CLI (bw) yourself, then run again.")
    rel = json.loads(get(url, {"Accept": "application/vnd.github+json"}))
    if not rel.get("tag_name", "").startswith("cli-"):          # /latest may be a desktop/web release
        rels = json.loads(get(BW_API + "?per_page=50", {"Accept": "application/vnd.github+json"}))
        rel = next(r for r in rels if r["tag_name"].startswith("cli-") and not r.get("prerelease"))
    ver = rel["tag_name"][len("cli-v"):]
    asset = next((a for a in rel["assets"] if a["name"] == f"bw-oss-{plat}-{ver}.zip"), None)
    if not asset or not str(asset.get("digest", "")).startswith("sha256:"):
        sys.exit(f"Bitwarden CLI {ver}: no bw-oss-{plat} build with a checksum on GitHub")
    print(f"downloading Bitwarden CLI {ver} ({plat}) from github.com/bitwarden …", flush=True)
    data = get(asset["browser_download_url"])
    if hashlib.sha256(data).hexdigest() != asset["digest"].split(":", 1)[1]:
        sys.exit("Bitwarden CLI download: checksum mismatch — stopped")
    os.makedirs(HOME, exist_ok=True)
    with zipfile.ZipFile(io.BytesIO(data)) as z:
        name = next(n for n in z.namelist() if os.path.basename(n) == "bw")
        path = os.path.join(HOME, "bw")
        with open(path, "wb") as f:
            f.write(z.read(name))
    os.chmod(path, 0o755)
    return path


def find_bw(install: bool) -> str | None:
    for c in (os.path.join(HOME, "bw"), shutil.which("bw")):
        if c and os.access(c, os.X_OK):
            return c
    return install_bw() if install else None


def bw(cli: str, *args: str, session: str = "", stdin: str | None = None, env: dict | None = None) -> str:
    e = {**os.environ, **(env or {}), "BITWARDENCLI_APPDATA_DIR": os.path.join(HOME, "bw-data")}
    if session:
        e["BW_SESSION"] = session
    p = subprocess.run([cli, *args, "--nointeraction"], input=stdin, capture_output=True, text=True, env=e, timeout=180)
    if p.returncode:
        raise RuntimeError(f"bw {args[0]}: {(p.stderr or p.stdout).strip()[:300]}")
    return p.stdout.strip()


def bw_unlock(cli: str) -> str:
    """Session key; asks only the master password (and, the very first time, logs in: email + two-step code)."""
    try:
        state = json.loads(bw(cli, "status")).get("status")
    except (RuntimeError, ValueError) as e:
        sys.exit(f"Bitwarden CLI does not start on this machine: {e}")
    if state == "unauthenticated":
        server = input("Bitwarden server — Enter for bitwarden.com, 'eu' for bitwarden.eu, or your server URL: ").strip()
        if server:
            bw(cli, "config", "server", "https://vault.bitwarden.eu" if server.lower() == "eu" else server)
        print("First time: log in to Bitwarden (email, master password, two-step code if you have one).")
        e = {**os.environ, "BITWARDENCLI_APPDATA_DIR": os.path.join(HOME, "bw-data")}
        if subprocess.run([cli, "login"], env=e).returncode:
            sys.exit("Bitwarden login failed")
    pw = getpass.getpass("Bitwarden master password: ")
    try:
        # through a pipe (stdin): not in the environment, not in `ps`, never on disk
        return bw(cli, "unlock", "--passwordfile", "/dev/stdin", "--raw", stdin=pw + "\n")
    except RuntimeError as e:
        if "password" in str(e).lower() and "invalid" in str(e).lower():
            sys.exit("Wrong Bitwarden master password.")
        try:                                    # a CLI that cannot read the pipe — the documented env variable
            return bw(cli, "unlock", "--passwordenv", "YUNE_SIGNER_BW", "--raw", env={"YUNE_SIGNER_BW": pw})
        except RuntimeError as e2:
            sys.exit(f"Bitwarden unlock failed: {e2}")
    finally:
        del pw


def bw_item(cli: str, session: str) -> dict | None:
    bw(cli, "sync", session=session)
    items = [i for i in json.loads(bw(cli, "list", "items", "--search", ITEM, session=session)) if i.get("name") == ITEM]
    if len(items) > 1:
        sys.exit(f'Several items named "{ITEM}" in Bitwarden — keep one and run again.')
    return items[0] if items else None


def bw_password(create: bool) -> str:
    cli = find_bw(install=True)
    session = bw_unlock(cli)
    try:
        item = bw_item(cli, session)
        if item:
            pw = (item.get("login") or {}).get("password") or ""
            print(f'using "{ITEM}" from your vault')
            return pw
        if not create:
            sys.exit(f'No "{ITEM}" in your vault — run setup first.')
        pw = "".join(secrets.choice(ALPHABET) for _ in range(64))
        tmpl = json.loads(bw(cli, "get", "template", "item", session=session))
        login = json.loads(bw(cli, "get", "template", "item.login", session=session))
        login.update(username=None, password=pw, uris=[], totp=None)
        tmpl.update(type=1, name=ITEM, login=login, favorite=False, fields=[], folderId=None, organizationId=None,
                    notes="Yune bridge release signing key (SLH-DSA). The key is derived from this password by "
                          "yune-sign.py. Do not change or share it; losing it means rotating the key.")
        encoded = base64.b64encode(json.dumps(tmpl).encode()).decode()
        bw(cli, "create", "item", session=session, stdin=encoded)
        saved = bw_item(cli, session)
        if not saved or (saved.get("login") or {}).get("password") != pw:
            sys.exit("Could not confirm the new item in Bitwarden — nothing derived, run setup again.")
        print(f'created "{ITEM}" in your vault (64 random characters)')
        return pw
    finally:
        try:
            bw(cli, "lock")
        except RuntimeError:
            pass


# ── release ─────────────────────────────────────────────────────────────────────────────────────────────────────

def content_hash(zip_bytes: bytes) -> tuple[str, str, dict]:
    """(build, full content hash, files) — the same algorithm as claude_bridge.update.content_of."""
    files = {}
    with zipfile.ZipFile(io.BytesIO(zip_bytes)) as z:
        for info in z.infolist():
            if info.is_dir() or info.filename == "claude_bridge/build.txt":
                continue
            files[info.filename] = z.read(info)
    h = hashlib.sha256()
    for name in sorted(files):
        h.update(name.encode() + b"\0" + hashlib.sha256(files[name]).digest())
    full = h.hexdigest()
    return full[:12], full, files


def release_keys(update_py: bytes) -> list[str]:
    m = re.search(rb"^RELEASE_KEYS\b[^=\n]*=\s*\(([^)]*)\)", update_py, re.M)
    return [k.decode() for k in re.findall(rb'"([0-9a-f]{128})"', m.group(1))] if m else []


def parse(text: bytes) -> dict:
    m = MANIFEST_RE.match(text)
    if not m:
        sys.exit("release.txt: bad format")
    return {"build": m.group(1).decode(), "content": m.group(2).decode(), "seq": int(m.group(3))}


def show_public(pk: bytes) -> None:
    os.makedirs(HOME, exist_ok=True)
    with open(os.path.join(HOME, "public-key.txt"), "w", encoding="utf-8") as f:
        f.write(pk.hex() + "\n")
    copied = False
    if shutil.which("pbcopy"):
        copied = subprocess.run(["pbcopy"], input=pk.hex(), text=True).returncode == 0
    print("\nPublic key (not a secret — send it to Yune to put into the bridge)"
          + (", already copied to the clipboard" if copied else "") + ":\n" + pk.hex())


def cmd_setup(_args) -> None:
    os.makedirs(HOME, exist_ok=True)
    me = os.path.abspath(__file__)
    home_copy = os.path.join(HOME, "yune-sign.py")
    if me != home_copy:
        shutil.copy2(me, home_copy)
        os.chmod(home_copy, os.stat(home_copy).st_mode | stat.S_IXUSR)
    pw = bw_password(create=True)
    sk, pk = derive(pw)
    del pw, sk
    show_public(pk)
    print(f"\nTo sign a release later:\n  python3 {home_copy} sign")


def cmd_key(_args) -> None:
    pw = getpass.getpass("Release key password (not shown): ")
    if getpass.getpass("Same password again: ") != pw:
        sys.exit("The two passwords differ.")
    sk, pk = derive(pw)
    del pw, sk
    show_public(pk)


def unsigned_release() -> str | None:
    """The newest published release that has an archive and a manifest but no signature yet."""
    rels = json.loads(get(f"https://api.github.com/repos/{REPO}/releases?per_page=10",
                          {"Accept": "application/vnd.github+json"}))
    for r in rels:
        names = {a["name"] for a in r.get("assets", [])}
        if r.get("draft") or not {"yune-bridge.zip", "release.txt"} <= names:
            continue
        return None if "release.sig" in names else r["tag_name"]
    return None


def cmd_sign(args) -> None:
    build = args.build
    if not build:
        build = unsigned_release()
        if not build:
            print("Nothing to sign: the latest release is already signed.")
            return
    if not re.fullmatch(r"[0-9a-f]{12}", build):
        sys.exit("BUILD is 12 hex characters")
    print(f"downloading release {build} from github.com/{REPO} …", flush=True)
    zip_bytes = get(ASSET.format(build=build, name="yune-bridge.zip"))
    text = get(ASSET.format(build=build, name="release.txt"))
    rel = parse(text)
    zb, full, files = content_hash(zip_bytes)
    if rel["build"] != build or zb != build or rel["content"] != full:
        sys.exit(f"MISMATCH: archive {zb} / {full[:16]}…, manifest {rel['build']} / {rel['content'][:16]}… — do not sign")
    keys = release_keys(files.get("claude_bridge/update.py", b""))
    when = time.strftime("%Y-%m-%d %H:%M UTC", time.gmtime(rel["seq"])) if rel["seq"] > 10 ** 9 else str(rel["seq"])
    print(f"\nrelease  {build}\ncontent  {full}\nnumber   {rel['seq']} ({when})\nfiles    {len(files)}\n"
          f"keys in this release: {len(keys)}")
    manual = args.manual or not find_bw(install=False)
    pw = getpass.getpass("Release key password (not shown): ") if manual else bw_password(create=False)
    sk, pk = derive(pw)
    del pw
    if pk.hex() not in keys:
        print("\n!!! This release does NOT trust your key. After it, bridges accept only releases signed by "
              f"{'nobody (signatures off)' if not keys else 'another key'}.")
        if input("Type ROTATE to sign anyway: ").strip() != "ROTATE":
            sys.exit("not signed")
    print("signing (5–60 s)…", flush=True)
    sig = slhdsa.sign(text, sk, CTX)
    del sk
    if not slhdsa.verify(text, sig, pk, CTX):
        sys.exit("self-check failed — not sent")
    out = os.path.join(os.getcwd(), f"release-{build}.sig")
    with open(out, "wb") as f:
        f.write(sig)
    print(f"signature saved: {out}")
    if args.no_upload:
        return
    upload(args.site, build, text, sig, out)


def upload(site: str, build: str, text: bytes, sig: bytes, sig_path: str) -> None:
    """Send a signature to the site; a failure keeps the saved file and says how to resend it — no re-signing."""
    body = json.dumps({"manifest": text.decode(), "sig": base64.b64encode(sig).decode()}).encode()
    try:
        print("site:", http(site.rstrip("/") + "/connect/bridge-signature", body,
                            {"Content-Type": "application/json"}).decode()[:200])
    except urllib.error.HTTPError as e:
        sys.exit(f"site refused: HTTP {e.code} {e.read().decode(errors='replace')[:200]}")
    except Exception as e:
        me = os.path.abspath(sys.argv[0])
        sys.exit(f"\nThe signature is saved, but it did not reach the site: {e}\n"
                 f"Send the same signature again (no password, no re-signing):\n"
                 f"  python3 {me} upload {build} --sig {sig_path}")


def cmd_upload(args) -> None:
    """Resend a saved signature: release.txt from GitHub + the .sig file; checked by the site (and here, by key)."""
    path = args.sig or os.path.join(os.getcwd(), f"release-{args.build}.sig")
    with open(path, "rb") as f:
        sig = f.read()
    text = get(ASSET.format(build=args.build, name="release.txt"))
    if parse(text)["build"] != args.build:
        sys.exit("release.txt names another build — not sent")
    upload(args.site, args.build, text, sig, path)


def cmd_verify(args) -> None:
    build = args.build
    zip_bytes = get(ASSET.format(build=build, name="yune-bridge.zip"))
    text = get(ASSET.format(build=build, name="release.txt"))
    sig = get(ASSET.format(build=build, name="release.sig"))
    rel = parse(text)
    zb, full, files = content_hash(zip_bytes)
    keys = [bytes.fromhex(k) for k in (args.key or release_keys(files.get("claude_bridge/update.py", b"")))]
    ok = rel["build"] == zb == build and rel["content"] == full and any(slhdsa.verify(text, sig, k, CTX) for k in keys)
    print(f"{build} #{rel['seq']}: {'signature OK' if ok else 'NOT VALID'}"
          + ("" if args.key else " (key taken from the release itself — pass --key to check against yours)"))
    sys.exit(0 if ok else 1)


def main() -> None:
    p = argparse.ArgumentParser(description="Yune bridge release signing (SLH-DSA-SHAKE-256s)")
    sub = p.add_subparsers(dest="cmd", required=True)
    sub.add_parser("setup", help="Mac/Linux: Bitwarden CLI + key password in your vault + public key")
    sub.add_parser("key", help="print the public key for a password you paste")
    s = sub.add_parser("sign", help="check and sign release BUILD")
    s.add_argument("build", nargs="?", help="default: the newest release that is not signed yet")
    s.add_argument("--manual", action="store_true", help="paste the password instead of reading it from Bitwarden")
    s.add_argument("--site", default=SITE, help=f"where to send the signature ({SITE})")
    s.add_argument("--no-upload", action="store_true", help="only save the signature file")
    u = sub.add_parser("upload", help="send a saved signature again (after a network failure)")
    u.add_argument("build")
    u.add_argument("--sig", help="signature file (default: ./release-BUILD.sig)")
    u.add_argument("--site", default=SITE, help=f"where to send the signature ({SITE})")
    v = sub.add_parser("verify", help="check a published release")
    v.add_argument("build")
    v.add_argument("--key", action="append", help="expected public key (hex); repeatable")
    args = p.parse_args()
    {"setup": cmd_setup, "key": cmd_key, "sign": cmd_sign, "upload": cmd_upload,
     "verify": cmd_verify}[args.cmd](args)


if __name__ == "__main__":
    main()
