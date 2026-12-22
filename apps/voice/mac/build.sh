#!/bin/sh
set -eu
app="${1:?provide an output directory outside the checkout}/Jarvis.app"
test ! -e "$app" || { echo "Choose an empty destination"; exit 1; }
mkdir -p "$app/Contents/MacOS" "$app/Contents/Resources"
install -m 600 "${2:-$(dirname "$0")/demo.py}" "$app/Contents/Resources/read.py"
cat > "$app/Contents/Info.plist" <<'XML'
<plist version="1.0"><dict><key>CFBundleIdentifier</key><string>local.home.voice.jarvispilot</string><key>CFBundleExecutable</key><string>Jarvis</string><key>CFBundleName</key><string>Jarvis</string><key>CFBundlePackageType</key><string>APPL</string></dict></plist>
XML
swiftc -parse-as-library -module-cache-path "${TMPDIR:-/tmp}/jarvis-swift-$(id -u)" "$(dirname "$0")/Jarvis.swift" -o "$app/Contents/MacOS/Jarvis"
xattr -d com.apple.FinderInfo "$app" 2>/dev/null || true
codesign --force --sign - --timestamp=none "$app"
