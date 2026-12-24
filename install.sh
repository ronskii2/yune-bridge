#!/bin/sh
# Мост Yune на Mac или Linux одной командой (сайт отдаёт этот файл по /connect/install с подставленным адресом):
#   curl -fsSL https://yune.jp/connect/install | sh
# или прямо из открытого репозитория (последний релиз):
#   curl -fsSL https://raw.githubusercontent.com/ronskii2/yune-bridge/main/install.sh | sh
# Ставит мост в ~/.yune-bridge-app (со своим Python — на машине он не нужен), привязывает машину кодом (ввести в «Подключениях») и включает
# автозапуск: launchd на Mac, systemd --user на Linux. Повторный запуск обновляет мост и не просит код заново.
# Архив — релиз GitHub (тег = сборка) или с сайта; хеш содержимого сверяется со сборкой (python -m claude_bridge.update).
set -e
SITE="${YUNE_SITE:-__YUNE_SITE__}"
case "$SITE" in __*__) SITE="https://yune.jp" ;; esac
SOURCE="${YUNE_BRIDGE_SOURCE:-__BRIDGE_SOURCE__}"
case "$SOURCE" in __*__) SOURCE="github" ;; esac
BUILD="__BRIDGE_BUILD__"
case "$BUILD" in __*__) BUILD="" ;; esac
UI="${YUNE_LANG:-__YUNE_LANG__}"        # язык сообщений: подставляет сайт (язык витрины); из репозитория — локаль машины
case "$UI" in __*__|"") case "${LC_ALL:-${LANG:-}}" in ja*) UI=ja ;; ru*) UI=ru ;; *) UI=en ;; esac ;; esac
case "$UI" in ja|en|ru) ;; *) UI=en ;; esac
export YUNE_LANG="$UI"                  # и мосту: код привязки — на том же языке
msg() {
  case "$UI:$1" in
    ja:python) echo "Python 3.11 以上が必要です。Mac: brew install python、Linux: python3.11 以上のパッケージをインストールしてください" ;;
    en:python) echo "Python 3.11 or newer is required. Mac: brew install python, Linux: a python3.11+ package" ;;
    ru:python) echo "Нужен Python 3.11 или новее. Mac: brew install python, Linux: пакет python3.11+" ;;
    ja:noagent) echo "注意: Claude Code も Codex も見つかりません。どちらかをインストールすれば、ブリッジが自動で認識します。" ;;
    en:noagent) echo "Note: neither Claude Code nor Codex was found — install at least one, the bridge will pick it up." ;;
    ru:noagent) echo "Внимание: ни Claude Code, ни Codex не найдены — поставьте хотя бы один, мост увидит его сам." ;;
    ja:badpython) echo "Python のアーカイブがハッシュの検証に通りませんでした" ;;
    en:badpython) echo "The Python archive failed the hash check" ;;
    ru:badpython) echo "Архив Python не прошёл проверку хеша" ;;
    ja:download) echo "ダウンロード中: $2" ;;
    en:download) echo "Downloading: $2" ;;
    ru:download) echo "Скачиваю: $2" ;;
    ja:done_mac) echo "完了: ブリッジを起動しました。ログイン時に自動で起動します。ログ: ~/.yune-bridge/bridge.log" ;;
    en:done_mac) echo "Done: the bridge is running and starts at login. Log: ~/.yune-bridge/bridge.log" ;;
    ru:done_mac) echo "Готово: мост запущен и стартует сам при входе. Журнал: ~/.yune-bridge/bridge.log" ;;
    ja:done_linux) echo "完了: ブリッジを起動しました（systemctl --user status yune-bridge）。" ;;
    en:done_linux) echo "Done: the bridge is running (systemctl --user status yune-bridge)." ;;
    ru:done_linux) echo "Готово: мост запущен (systemctl --user status yune-bridge)." ;;
    ja:done_other) echo "完了。ブリッジを起動してください: $2" ;;
    en:done_other) echo "Done. Start the bridge: $2" ;;
    ru:done_other) echo "Готово. Запустите мост: $2" ;;
  esac
}
REPO="https://github.com/ronskii2/yune-bridge"
APP="$HOME/.yune-bridge-app"
# На Apple Silicon после переноса с Intel в PATH раньше /usr/bin может лежать x86_64-бинарь (/opt/local/bin/curl и т. п.):
# zsh пропускает его при Bad CPU type, а /bin/sh падает. Ищем первый реально запускаемый python3 и curl.
py_ok() { ( "$1" -c 'import sys; sys.exit(0 if sys.version_info >= (3, 11) else 1)' ) >/dev/null 2>&1; }
find_python() {
  if [ -n "${PYTHON:-}" ]; then
    PY="$PYTHON"
  else
    PY=""
    if py_ok python3; then
      PY="python3"
    else
      _oldifs="$IFS"; IFS=:
      for _d in $PATH /opt/homebrew/bin /usr/local/bin /usr/bin /Library/Frameworks/Python.framework/Versions/Current/bin; do
        [ -n "$_d" ] || continue
        if [ -x "$_d/python3" ] && py_ok "$_d/python3"; then
          PY="$_d/python3"
          break
        fi
      done
      IFS="$_oldifs"
    fi
  fi
  [ -n "$PY" ] && py_ok "$PY"
}
command -v claude >/dev/null 2>&1 || command -v codex >/dev/null 2>&1 || \
  msg noagent

CURL=""
if ( curl --version ) >/dev/null 2>&1; then
  CURL="curl"
else
  _oldifs="$IFS"; IFS=:
  for _d in $PATH /usr/bin /bin /opt/homebrew/bin /usr/local/bin; do
    [ -n "$_d" ] || continue
    if [ -x "$_d/curl" ] && ( "$_d/curl" --version ) >/dev/null 2>&1; then
      CURL="$_d/curl"
      break
    fi
  done
  IFS="$_oldifs"
fi

mkdir -p "$APP"
cd "$APP"
TMP="$(mktemp -d)"
trap 'rm -rf "$TMP"' EXIT

# Свой Python моста: сборка с OpenSSL 3.5+ под процессор машины (python-build-standalone), sha256 — в этом файле.
# Нет сборки под эту систему или не скачалась — Python машины, мост заменит его сам, когда сможет (runtime.py)
# pins:begin (scripts/bridge/pins.py)
PY_VERSION="3.13.18"
PY_RELEASE="20261215"
py_sha256() {
  case "$1" in
    aarch64-apple-darwin) echo d48c41b0e03bb060c3a87e18b00e4b1947671fb0286fa6c9066e1637f40c82c8 ;;
    x86_64-apple-darwin) echo f42a1c210e73a27dcbecb5bafc0ef6733b5d9f2606c73fc714ecef3e3428cfc0 ;;
    x86_64-unknown-linux-gnu) echo ff74eb4cbfedf13968cb04545b4626bbcd1c05bf976f7dbaa625cb5143ef44b7 ;;
    aarch64-unknown-linux-gnu) echo 6ba18019c976442543df14609e3c8d32943a85dff417900cea3fc9290a61748d ;;
    x86_64-unknown-linux-musl) echo f093e613b828749f8c2bfc7eee4196a0bb1f45604f505d98a48ebe1d4d536f1d ;;
    aarch64-unknown-linux-musl) echo 4e693dc43ad086c61369faea8cb04d71fd146bf0b1b886a65f74ad26910046a8 ;;
    armv7-unknown-linux-gnueabihf) echo 09432f6361955c30a31d7c2b0444f5c521f521721f1d4b78aa7de35729a6c392 ;;
  esac
}
# pins:end
OS="$(uname -s)"
ARCH="$(uname -m)"
# терминал под Rosetta видит Intel — спрашиваем сам процессор
[ "$OS" = Darwin ] && [ "$(/usr/sbin/sysctl -n hw.optional.arm64 2>/dev/null)" = 1 ] && ARCH=arm64
case "$ARCH" in arm64) ARCH=aarch64 ;; amd64) ARCH=x86_64 ;; armv7l) ARCH=armv7 ;; esac
case "$OS" in
  Darwin) TRIPLE="$ARCH-apple-darwin" ;;
  Linux)
    LIBC=gnu; if (ldd --version 2>&1 || true) | grep -qi musl; then LIBC=musl; fi
    [ "$ARCH" = armv7 ] && LIBC="${LIBC}eabihf"
    TRIPLE="$ARCH-unknown-linux-$LIBC" ;;
  *) TRIPLE="" ;;
esac
sha256_of() {
  if command -v sha256sum >/dev/null 2>&1; then sha256sum "$1" | cut -d' ' -f1
  else shasum -a 256 "$1" | cut -d' ' -f1; fi
}
SHA="$(py_sha256 "$TRIPLE")"
OWN="python-$PY_VERSION-$PY_RELEASE-$TRIPLE"
PY=""
if [ -z "${PYTHON:-}" ] && [ -n "$SHA" ]; then
  if ! py_ok "$APP/$OWN/bin/python3" && [ -n "$CURL" ]; then
    PY_TAR="https://github.com/astral-sh/python-build-standalone/releases/download/$PY_RELEASE/cpython-$PY_VERSION%2B$PY_RELEASE-$TRIPLE-install_only_stripped.tar.gz"
    msg download "$PY_TAR"
    if "$CURL" -fsSL --retry 2 "$PY_TAR" -o "$TMP/python.tar.gz"; then
      if [ "$(sha256_of "$TMP/python.tar.gz")" != "$SHA" ]; then msg badpython >&2; exit 1; fi
      tar -xzf "$TMP/python.tar.gz" -C "$TMP"
      rm -rf "$OWN"
      mv "$TMP/python" "$OWN"
    fi
  fi
  if py_ok "$APP/$OWN/bin/python3"; then PY="$APP/$OWN/bin/python3"; fi
fi
if [ -z "$PY" ] && ! find_python; then
  msg python >&2
  exit 1
fi

if [ "$SOURCE" = "github" ]; then
  if [ -n "$BUILD" ]; then ZIP="$REPO/releases/download/$BUILD/yune-bridge.zip"
  else ZIP="$REPO/releases/latest/download/yune-bridge.zip"; fi
else
  ZIP="$SITE/connect/bridge.zip"
fi

msg download "$ZIP"
if [ -n "$CURL" ]; then
  "$CURL" -fsSL "$ZIP" -o "$TMP/bridge.zip"
else
  "$PY" - "$ZIP" "$TMP/bridge.zip" <<'PY'
import sys, urllib.request
urllib.request.urlretrieve(sys.argv[1], sys.argv[2])
PY
fi
# хеш содержимого считает сам установщик (тот же алгоритм, что update.build_of) — не код из архива; не сошлось — стоп
"$PY" - "$TMP/bridge.zip" "$TMP/x" "$BUILD" <<'PY'
import hashlib, sys, zipfile
zpath, dest = sys.argv[1], sys.argv[2]
want = sys.argv[3] if len(sys.argv) > 3 else ''
z = zipfile.ZipFile(zpath)
h, declared = hashlib.sha256(), ''
for n in sorted(n for n in z.namelist() if not n.endswith('/')):
    if n == 'claude_bridge/build.txt':
        declared = z.read(n).decode().strip()
        continue
    if n != 'requirements.txt' and not (n.startswith('claude_bridge/') and n.count('/') == 1 and '..' not in n):
        sys.exit('unexpected file in archive: ' + n)
    h.update(n.encode() + b'\0' + hashlib.sha256(z.read(n)).digest())
build = h.hexdigest()[:12]
if build != declared or (want and build != want):
    sys.exit('build mismatch: archive ' + build + ', build.txt ' + (declared or '-') + ', expected ' + (want or '-'))
z.extractall(dest)
print('build ' + build + ' ok')
PY
rm -rf claude_bridge requirements.txt      # прежняя сборка целиком: старые модули не подхватятся
mv "$TMP/x/claude_bridge" "$TMP/x/requirements.txt" .
if [ "$SOURCE" = "github" ]; then          # дальше мост обновляется только релизами GitHub (update.pinned)
  mkdir -p "$HOME/.yune-bridge" && echo github > "$HOME/.yune-bridge/update-source"
fi
# Окружение годится, если запускается (перенос с Intel на Apple Silicon, удалённый Python после brew upgrade) и его OpenSSL —
# 3.5+: иначе связь с Yune без постквантовой защиты. Новое собираем рядом и ставим на место готовым.
venv_ok() { ( .venv/bin/python -c 'import ssl, sys; sys.exit(0 if sys.version_info >= (3, 11) and ssl.OPENSSL_VERSION_INFO[:2] >= (3, 5) else 1)' \
  && .venv/bin/python -m pip --version ) >/dev/null 2>&1; }
ENV=.venv
if ! venv_ok; then
  ENV=.venv-next
  rm -rf "$ENV"
  "$PY" -m venv "$ENV"
fi
# Пакеты — с PyPI без настроек pip человека: чужой индекс в pip.conf (pypi.ngc.nvidia.com и т. п.), который не открывается,
# вешал установку на повторах. Не вышло — ещё раз по его настройкам (своё зеркало, прокси). Версии и хеши — в requirements.txt
pipi() { "$ENV/bin/python" -m pip install -q --disable-pip-version-check --isolated --index-url https://pypi.org/simple --retries 2 --timeout 20 "$@" || "$ENV/bin/python" -m pip install -q --disable-pip-version-check "$@"; }
pipi -r requirements.txt
if [ "$ENV" != .venv ]; then
  rm -rf .venv
  mv "$ENV" .venv
fi

if [ ! -f "$HOME/.yune-bridge/config.json" ]; then
  .venv/bin/python -m claude_bridge.remote pair "$SITE" --no-wait   # ввода кода ждёт мост: команда не висит
fi

RUN="$APP/.venv/bin/python -m claude_bridge.remote run"
case "$(uname -s)" in
  Darwin)
    PLIST="$HOME/Library/LaunchAgents/jp.yune.bridge.plist"
    mkdir -p "$(dirname "$PLIST")"
    cat > "$PLIST" <<PLIST
<?xml version="1.0" encoding="UTF-8"?>
<!DOCTYPE plist PUBLIC "-//Apple//DTD PLIST 1.0//EN" "http://www.apple.com/DTDs/PropertyList-1.0.dtd">
<plist version="1.0"><dict>
  <key>Label</key><string>jp.yune.bridge</string>
  <key>ProgramArguments</key><array><string>$APP/.venv/bin/python</string><string>-m</string><string>claude_bridge.remote</string><string>run</string></array>
  <key>WorkingDirectory</key><string>$APP</string>
  <key>EnvironmentVariables</key><dict><key>PATH</key><string>$PATH</string><key>YUNE_LANG</key><string>$UI</string></dict>
  <key>RunAtLoad</key><true/><key>KeepAlive</key><true/>
  <key>StandardOutPath</key><string>$HOME/.yune-bridge/bridge.log</string>
  <key>StandardErrorPath</key><string>$HOME/.yune-bridge/bridge.log</string>
</dict></plist>
PLIST
    launchctl unload "$PLIST" 2>/dev/null || true
    launchctl load "$PLIST"
    msg done_mac
    ;;
  Linux)
    UNIT="$HOME/.config/systemd/user/yune-bridge.service"
    mkdir -p "$(dirname "$UNIT")"
    cat > "$UNIT" <<UNIT
[Unit]
Description=Yune bridge (claude_bridge.remote)
After=network-online.target

[Service]
WorkingDirectory=$APP
ExecStart=$RUN
Environment=PATH=$PATH
Environment=YUNE_LANG=$UI
Restart=always
RestartSec=10
# OOM одного дочернего процесса агента (например, Playwright/Chromium или тестов) не должен валить весь мост и остальные сессии
OOMPolicy=continue

[Install]
WantedBy=default.target
UNIT
    systemctl --user daemon-reload
    systemctl --user enable yune-bridge
    systemctl --user restart yune-bridge   # уже работал (повторная установка) — с новым мостом и новым кодом
    msg done_linux
    ;;
  *)
    msg done_other "$RUN"
    ;;
esac
