#!/bin/zsh
set -euo pipefail

SCRIPT_DIR=${0:A:h}
REPOSITORY_DIR=${SCRIPT_DIR:h}
APP_DIR="$HOME/Applications/Portfolio.app"
SUPPORT_DIR="$HOME/Library/Application Support/Portfolio"

cd "$REPOSITORY_DIR/frontend"
npm run build

cd "$SCRIPT_DIR"
swift build -c release --product PortfolioMenuBarApp

pkill -x PortfolioMenuBarApp 2>/dev/null || true
rm -rf "$APP_DIR"
mkdir -p "$APP_DIR/Contents/MacOS" "$APP_DIR/Contents/Resources" "$SUPPORT_DIR"
cp "$SCRIPT_DIR/.build/release/PortfolioMenuBarApp" "$APP_DIR/Contents/MacOS/"
cp "$SCRIPT_DIR/Info.plist" "$APP_DIR/Contents/"

cat > "$SUPPORT_DIR/runtime.json" <<EOF
{
  "repository_path": "$REPOSITORY_DIR",
  "base_url": "http://127.0.0.1:8000",
  "api_version": "v1"
}
EOF

codesign --force --deep --sign - "$APP_DIR"
echo "Installed $APP_DIR"
open "$APP_DIR"