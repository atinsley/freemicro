#!/bin/sh
# Build FreeMicro.app with Briefcase, sign it, and install it to ~/Applications.
#
# Signing: uses a code-signing identity named "FreeMicro Local" from your login
# keychain when one exists (create it once in Keychain Access → Certificate
# Assistant → Create a Certificate…, type Code Signing). A stable identity keeps
# your Accessibility / Input Monitoring grants across rebuilds; without it the
# app is ad-hoc signed and macOS may ask again after each build.
set -eu
cd "$(dirname "$0")/.."

BRIEFCASE="${BRIEFCASE:-./.venv/bin/briefcase}"
IDENTITY="${FREEMICRO_SIGN_IDENTITY:-FreeMicro Local}"
DEST="${FREEMICRO_APP_DIR:-$HOME/Applications}"

LSREGISTER=/System/Library/Frameworks/CoreServices.framework/Frameworks/LaunchServices.framework/Support/lsregister

# Build from a clean scaffold every time. The build copy is sent to the Trash
# after install (below), so only one FreeMicro.app exists for macOS to find -
# a second copy shows up in Spotlight and the privacy panes' + picker.
[ -d build/app/macos/app ] && /usr/bin/trash build/app/macos/app
"$BRIEFCASE" create macOS app --no-input
"$BRIEFCASE" build macOS app --no-input

APP="$(find build/app/macos/app -maxdepth 1 -name 'FreeMicro.app' | head -1)"
[ -n "$APP" ] || { echo "build did not produce FreeMicro.app" >&2; exit 1; }

# Briefcase has already ad-hoc signed the bundle with the entitlements the
# embedded Python needs. Re-sign only with a stable identity, keeping them.
SIGN="ad-hoc"
if security find-identity -p codesigning | grep -q "\"$IDENTITY\""; then
  codesign --force --deep --preserve-metadata=entitlements --sign "$IDENTITY" "$APP"
  SIGN="$IDENTITY"
else
  echo "note: no \"$IDENTITY\" signing identity; keeping Briefcase's ad-hoc signature" >&2
fi

mkdir -p "$DEST"
# The previous build goes to the Trash rather than being deleted outright.
if [ -d "$DEST/FreeMicro.app" ]; then
  "$LSREGISTER" -u "$DEST/FreeMicro.app" 2>/dev/null || true
  /usr/bin/trash "$DEST/FreeMicro.app"
fi
ditto "$APP" "$DEST/FreeMicro.app"
"$LSREGISTER" -u "$APP" 2>/dev/null || true
/usr/bin/trash build/app/macos/app
"$LSREGISTER" -f "$DEST/FreeMicro.app" 2>/dev/null || true
echo "installed $DEST/FreeMicro.app (signed: $SIGN)"
