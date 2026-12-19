#!/bin/sh
# Локальная облегчённая сборка из установленного python-build-standalone.
set -eu
cd "$(dirname "$0")/.."
: "${PYROOT:?Укажите каталог Python 3.11 arm64}"
: "${PDFROOT:?Укажите каталог c пакетом pypdf}"
scripts/mac.sh --host
d=dist/Samgai-lite
mkdir -p "$d/runtime/bin" "$d/runtime/lib"
cp "$PYROOT/bin/python3.11" "$d/runtime/bin/"
cp "$PYROOT/lib/libpython3.11.dylib" "$d/runtime/lib/"
rsync -a --exclude 'site-packages' --exclude '__pycache__' "$PYROOT/lib/python3.11" "$d/runtime/lib/"
cp -R "$PDFROOT"/pypdf* "$d/"
cp -R app.py ru.py engine.py materials.py session.py speech.py models.py index.html pronunciation.json demo templates dist/Host dist/LocalSpeech "$d/"
cat > "$d/Demo.command" <<'LAUNCH'
#!/bin/sh
cd "$(dirname "$0")"
exec ./runtime/bin/python3.11 -EsB app.py --demo "$@"
LAUNCH
chmod +x "$d/Demo.command"
