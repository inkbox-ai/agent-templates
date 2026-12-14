#!/bin/bash
# Build both iPhone apps, sign, install, launch:
#   Inkbox Remote  (normal app: tunnel, MCP, status screen, approval notifications;
#                   stays running in the background, no "Automation Running" banner)
#   Inkbox Engine  (plain WebDriverAgent runner; Inkbox Remote opens it only while
#                   AI control is ON and shuts it down when control goes OFF)
#
# Normally run through `uv run setup` / `uv run install`, which set these:
#   IPH_UDID        device identifier (xcrun devicectl list devices)
#   IPH_TEAM_ID     Apple developer team id used for signing
#   IPH_BUNDLE_ID   bundle id prefix that is unique to you, e.g. com.example.inkboxremote
#   IPH_WDA_PROJECT path to WebDriverAgent.xcodeproj
#   IPH_STATE_DIR   folder holding phonebridge.json; build output goes here too
#   IPH_PYTHON      python with Pillow (for the icon)
#   IPH_SKIP_INSTALL=1  build and sign only, leave the phone alone (apps end up in $IPH_STATE_DIR/apps)
#   IPH_MIN_IOS     iOS deployment target (default 15.0, the lowest current Xcode accepts)
set -euo pipefail
cd "$(dirname "$0")"
: "${IPH_UDID:?set IPH_UDID}" "${IPH_TEAM_ID:?set IPH_TEAM_ID}" "${IPH_BUNDLE_ID:?set IPH_BUNDLE_ID}"
: "${IPH_WDA_PROJECT:?set IPH_WDA_PROJECT}" "${IPH_STATE_DIR:?set IPH_STATE_DIR}"
UDID="$IPH_UDID"
TEAM="$IPH_TEAM_ID"
BUNDLE="$IPH_BUNDLE_ID.engine"            # Xcode appends .xctrunner for the engine app
REMOTE_BUNDLE="$IPH_BUNDLE_ID.remote"
STATE="$IPH_STATE_DIR"
WDA_PROJECT="$IPH_WDA_PROJECT"
D="$STATE/derived"
OUT="$STATE/apps"
E="$OUT/WebDriverAgentRunner-Runner.app"
R="$OUT/InkboxRemote.app"
LIB="$PWD/target/aarch64-apple-ios/release/libinkbox_ios_tunnel.a"
PB=/usr/libexec/PlistBuddy
LOG="$STATE/xcodebuild.log"
MIN_IOS="${IPH_MIN_IOS:-15.0}"
# Build for this phone so automatic signing registers it: a generic build can reuse
# a team profile that doesn't list the phone, and the install is then refused.
DEST="id=$UDID"; [ "${IPH_SKIP_INSTALL:-}" = 1 ] && DEST="generic/platform=iOS"
COMMON=(-destination "$DEST" -derivedDataPath "$D"
  -allowProvisioningUpdates -allowProvisioningDeviceRegistration
  DEVELOPMENT_TEAM="$TEAM" "CODE_SIGN_IDENTITY=Apple Development" CODE_SIGN_STYLE=Automatic
  GCC_TREAT_WARNINGS_AS_ERRORS=0 COMPILER_INDEX_STORE_ENABLE=NO
  IPHONEOS_DEPLOYMENT_TARGET="$MIN_IOS")

[ -f "$STATE/phonebridge.json" ] || { echo "missing $STATE/phonebridge.json (run: uv run setup)"; exit 1; }

echo "== rust lib"
IPHONEOS_DEPLOYMENT_TARGET="$MIN_IOS" cargo build --release --lib --target aarch64-apple-ios

echo "== Inkbox Engine (plain WebDriverAgent)"
xcodebuild build-for-testing -project "$WDA_PROJECT" -scheme WebDriverAgentRunner "${COMMON[@]}" \
  PRODUCT_BUNDLE_IDENTIFIER="$BUNDLE" > "$LOG" 2>&1 || { tail -30 "$LOG"; exit 1; }

echo "== Inkbox Remote (app + tunnel lib)"
xcodebuild build -project "$WDA_PROJECT" -scheme IntegrationApp "${COMMON[@]}" \
  PRODUCT_BUNDLE_IDENTIFIER="$REMOTE_BUNDLE" \
  "OTHER_LDFLAGS=\$(inherited) -force_load $LIB -liconv -framework UserNotifications -framework UIKit -framework AVFoundation -framework CoreLocation" \
  >> "$LOG" 2>&1 || { tail -30 "$LOG"; exit 1; }

echo "== icon"
PY="${IPH_PYTHON:-python3}"
ART="$STATE/art"; rm -rf "$ART" && "$PY" assets/make_icon.py "$ART" >/dev/null
mkdir -p "$ART/compiled"
xcrun actool "$ART/Assets.xcassets" --compile "$ART/compiled" --platform iphoneos \
  --minimum-deployment-target "$MIN_IOS" --app-icon AppIcon --target-device iphone \
  --output-partial-info-plist "$ART/partial.plist" >/dev/null

# name, icon, version, full-screen launch, URL scheme
dress() { # app name scheme
  local A="$1" P="$1/Info.plist"
  cp "$ART"/compiled/* "$A/"
  cp "$ART/mascot.png" "$A/mascot.png"
  $PB -c "Delete :CFBundleDisplayName" "$P" 2>/dev/null || true
  $PB -c "Add :CFBundleDisplayName string $2" "$P"
  $PB -c "Delete :CFBundleIcons" "$P" 2>/dev/null || true
  $PB -c "Delete :CFBundleIcons~ipad" "$P" 2>/dev/null || true
  $PB -c "Merge $ART/partial.plist" "$P"
  # fresh version every build, so iOS refreshes its cached icon (home screen + notifications)
  $PB -c "Set :CFBundleVersion $(date +%Y%m%d%H%M)" "$P"
  $PB -c "Set :CFBundleShortVersionString 1.$(date +%-m%d).$(date +%-H%M)" "$P" 2>/dev/null \
    || $PB -c "Add :CFBundleShortVersionString string 1.$(date +%-m%d).$(date +%-H%M)" "$P"
  $PB -c "Delete :UILaunchScreen" "$P" 2>/dev/null || true
  $PB -c "Delete :UILaunchStoryboardName" "$P" 2>/dev/null || true
  $PB -c "Add :UILaunchScreen dict" "$P"
  $PB -c "Delete :UIStatusBarStyle" "$P" 2>/dev/null || true
  $PB -c "Add :UIStatusBarStyle string UIStatusBarStyleLightContent" "$P"
  $PB -c "Delete :CFBundleURLTypes" "$P" 2>/dev/null || true
  $PB -c "Add :CFBundleURLTypes array" -c "Add :CFBundleURLTypes:0 dict" \
    -c "Add :CFBundleURLTypes:0:CFBundleURLName string inkbox.$3" \
    -c "Add :CFBundleURLTypes:0:CFBundleURLSchemes array" -c "Add :CFBundleURLTypes:0:CFBundleURLSchemes:0 string $3" "$P"
}

echo "== package + sign"
rm -rf "$OUT"; mkdir -p "$OUT"
cp -R "$D/Build/Products/Debug-iphoneos/WebDriverAgentRunner-Runner.app" "$E"
rm -rf "$E"/Frameworks/XC*
dress "$E" "${IPH_ENGINE_NAME:-Inkbox Engine}" inkboxengine

cp -R "$D/Build/Products/Debug-iphoneos/IntegrationApp.app" "$R"
# (plain cp: inside `uv run`, the name `install` is this project's own command)
cp "$STATE/phonebridge.json" "$R/phonebridge.json" && chmod 600 "$R/phonebridge.json"
dress "$R" "${IPH_APP_NAME:-Inkbox Remote}" inkboxremote
# Inkbox Remote may ask to open Inkbox Engine without a prompt
$PB -c "Delete :LSApplicationQueriesSchemes" "$R/Info.plist" 2>/dev/null || true
$PB -c "Add :LSApplicationQueriesSchemes array" -c "Add :LSApplicationQueriesSchemes:0 string inkboxengine" "$R/Info.plist"
# stay alive in the background (location + silent audio) so the tunnel + notifications keep working, also during calls
$PB -c "Delete :UIBackgroundModes" "$R/Info.plist" 2>/dev/null || true
$PB -c "Add :UIBackgroundModes array" -c "Add :UIBackgroundModes:0 string audio" \
  -c "Add :UIBackgroundModes:1 string location" "$R/Info.plist"
for K in NSLocationWhenInUseUsageDescription NSLocationAlwaysAndWhenInUseUsageDescription; do
  $PB -c "Delete :$K" "$R/Info.plist" 2>/dev/null || true
  $PB -c "Add :$K string Inkbox Remote uses location only to stay awake in the background (also during calls), so your AI agent can reach this iPhone and ask your permission. Your location is never stored or sent anywhere." "$R/Info.plist"
done

# "Apple Development" is ambiguous with certificates for several teams in the keychain:
# sign with the one whose OU is $TEAM.
SIGN_ID=""
while read -r HASH; do
  OU=$(security find-certificate -a -Z -p 2>/dev/null | awk -v h="$HASH" '
    /^SHA-1 hash:/ {keep = ($3 == h)} keep' | openssl x509 -noout -subject 2>/dev/null | sed -n 's/.*OU *= *\([A-Z0-9]*\).*/\1/p' || true)
  if [ "$OU" = "$TEAM" ]; then SIGN_ID="$HASH"; break; fi
done < <(security find-identity -v -p codesigning | sed -n 's/.*) \([0-9A-F]\{40\}\) "Apple Development.*/\1/p')
SIGN_ID="${SIGN_ID:-Apple Development}"
for A in "$E" "$R"; do
  codesign -f -s "$SIGN_ID" --preserve-metadata=identifier,entitlements,flags "$A"
done

if [ "${IPH_SKIP_INSTALL:-}" = 1 ]; then echo "== built (not installed): $OUT"; exit 0; fi

echo "== install + launch"
cd /tmp
xcrun devicectl device install app --device "$UDID" "$E" | tail -1
xcrun devicectl device install app --device "$UDID" "$R" | tail -1
xcrun devicectl device process launch --device "$UDID" --terminate-existing "$REMOTE_BUNDLE" | tail -1
