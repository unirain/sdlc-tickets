#!/usr/bin/env bash
# Export an Archify standalone HTML diagram to a static PNG (default) or SVG
# with consistent theme and visual preset via headless Chrome.
#
# Defaults follow the obsidian-note visual convention:
#   --format  png       Viewer-native 4x HD raster export (preserves rounded cards,
#                       dot/grid background, semantic colors, embedded JetBrains Mono
#                       and CJK glyphs consistently across GitHub, IDEs, and Obsidian).
#                       Use --format svg if your repository prefers text-diffable SVG.
#   --theme   light     Clear and legible on both dark and light Markdown viewers.
#                       Pass --theme dark when explicitly requested.
#   --preset  editorial Warm off-white paper canvas + brick-red accent; soft even inside
#                       dark-themed editors. Alternatives: classic, signal-flow, blueprint.
#   --width   (none)    Keep Archify native resolution; when set on PNG, downscale if wider
#                       (uses macOS sips when available).
#
# Usage:
#   bash <skills-root>/manage-tickets/scripts/export_archify_diagram.sh \
#        <diagram.html> <output.png|output.svg> \
#        [--format png|svg] \
#        [--theme light|dark|auto] \
#        [--preset editorial|classic|signal-flow|blueprint] \
#        [--width <max-px>] \
#        [--archify /path/to/archify-skill]
#
# Optional dependency: node (>=18), Chrome/Chromium (override via ARCHIFY_CHROME),
# and an installed Archify skill (auto-discovered or passed via --archify / ARCHIFY_DIR).
set -euo pipefail

FORMAT=""
THEME="light"
PRESET="editorial"
WIDTH=""
ARCHIFY="${ARCHIFY_DIR:-}"
IN_HTML=""
OUT_FILE=""

usage() {
  sed -n '2,28p' "$0" | sed 's/^# \{0,1\}//'
}

while [ $# -gt 0 ]; do
  case "$1" in
    --format)  FORMAT="${2:?--format requires png or svg}"; shift 2 ;;
    --theme)   THEME="${2:?--theme requires light, dark, or auto}"; shift 2 ;;
    --preset)  PRESET="${2:?--preset requires editorial, classic, signal-flow, or blueprint}"; shift 2 ;;
    --width)   WIDTH="${2:?--width requires a positive integer}"; shift 2 ;;
    --archify) ARCHIFY="${2:?--archify requires the Archify skill directory}"; shift 2 ;;
    -h|--help) usage; exit 0 ;;
    -*)        echo "error: unknown option: $1" >&2; exit 2 ;;
    *)
      if [ -z "$IN_HTML" ]; then
        IN_HTML="$1"
      elif [ -z "$OUT_FILE" ]; then
        OUT_FILE="$1"
      else
        echo "error: unexpected positional argument: $1" >&2
        exit 2
      fi
      shift
      ;;
  esac
done

if [ -z "$IN_HTML" ] || [ -z "$OUT_FILE" ]; then
  echo "error: expected <diagram.html> <output.png|output.svg>" >&2
  usage >&2
  exit 2
fi

if [ -z "$FORMAT" ]; then
  case "${OUT_FILE##*.}" in
    svg|SVG) FORMAT="svg" ;;
    png|PNG) FORMAT="png" ;;
    *)       FORMAT="png" ;;
  esac
fi

case "$FORMAT" in
  png|svg) ;;
  *) echo "error: --format must be png or svg (got: $FORMAT)" >&2; exit 2 ;;
esac

case "$THEME" in
  auto|light|dark) ;;
  *) echo "error: --theme must be light, dark, or auto (got: $THEME)" >&2; exit 2 ;;
esac

if [ "$FORMAT" = "png" ] && [ "$THEME" = "auto" ]; then
  THEME="light"
fi

case "$PRESET" in
  editorial|classic|signal-flow|blueprint) ;;
  *) echo "error: --preset must be editorial, classic, signal-flow, or blueprint (got: $PRESET)" >&2; exit 2 ;;
esac

if [ -n "$WIDTH" ]; then
  case "$WIDTH" in
    ''|*[!0-9]*) echo "error: --width must be a positive integer (got: $WIDTH)" >&2; exit 2 ;;
  esac
  if [ "$WIDTH" -le 0 ]; then
    echo "error: --width must be greater than 0" >&2
    exit 2
  fi
fi

if [ ! -f "$IN_HTML" ]; then
  echo "error: input HTML not found: $IN_HTML" >&2
  exit 2
fi

IN_HTML="$(cd "$(dirname "$IN_HTML")" && pwd)/$(basename "$IN_HTML")"
mkdir -p "$(dirname "$OUT_FILE")"
OUT_FILE="$(cd "$(dirname "$OUT_FILE")" && pwd)/$(basename "$OUT_FILE")"

if [ -z "$ARCHIFY" ]; then
  for candidate in \
    "$HOME/.agents/skills/archify" \
    "$HOME/.claude/skills/archify" \
    "$(pwd)/.agents/skills/archify" \
    "$(pwd)/.claude/skills/archify"; do
    if [ -f "$candidate/bin/visual-check.mjs" ]; then
      ARCHIFY="$candidate"
      break
    fi
  done
fi

if [ -z "$ARCHIFY" ] || [ ! -f "$ARCHIFY/bin/visual-check.mjs" ]; then
  echo "error: Archify skill not found (missing bin/visual-check.mjs); pass --archify or set ARCHIFY_DIR" >&2
  exit 2
fi

command -v node >/dev/null 2>&1 || {
  echo "error: node (>=18) is required to export Archify diagrams" >&2
  exit 2
}

node --input-type=module - "$ARCHIFY" "$IN_HTML" "$OUT_FILE" "$FORMAT" "$THEME" "$PRESET" <<'MJS'
import fs from 'node:fs';
import os from 'node:os';
import path from 'node:path';
import { pathToFileURL } from 'node:url';

const [archifyDir, inputHtml, outputPath, format, theme, preset] = process.argv.slice(2);
const visualCheckUrl = pathToFileURL(path.join(archifyDir, 'bin/visual-check.mjs')).href;
const { ChromeVisualBrowser, findChrome } = await import(visualCheckUrl);

const chrome = findChrome();
if (!chrome) {
  throw new Error('Chrome/Chromium not found; set ARCHIFY_CHROME to the browser executable');
}

const PNG_MAGIC = Buffer.from([0x89, 0x50, 0x4e, 0x47, 0x0d, 0x0a, 0x1a, 0x0a]);
const PNG_IEND = Buffer.from('IEND');

const viewerTheme = theme === 'auto' ? 'light' : theme;
const exportCommand = format === 'png'
  ? 'png'
  : (theme === 'auto' ? 'svg' : `svg-${theme}`);

const staging = fs.mkdtempSync(path.join(os.tmpdir(), 'archify-export-'));
let browser;
try {
  browser = new ChromeVisualBrowser(chrome);
  const session = await browser.sessionPromise;
  await browser.cdp.send('Browser.setDownloadBehavior', {
    behavior: 'allowAndName',
    downloadPath: staging,
    eventsEnabled: true,
  });

  const loaded = browser.cdp.waitFor('Page.loadEventFired', session);
  loaded.catch(() => {});
  const targetUrl = `${pathToFileURL(inputHtml).href}?theme=${encodeURIComponent(viewerTheme)}`;
  const nav = await browser.cdp.send('Page.navigate', { url: targetUrl }, session);
  if (nav.errorText) {
    throw new Error(`Chrome failed to open diagram HTML: ${nav.errorText}`);
  }
  await loaded;

  const ready = await browser.cdp.send('Runtime.evaluate', {
    expression: `(async () => {
      if (!window.Archify || !Archify.exportMenu || typeof Archify.exportMenu.run !== 'function') {
        throw new Error('Input HTML does not support Archify Viewer native export');
      }
      document.documentElement.setAttribute('data-theme', ${JSON.stringify(viewerTheme)});
      const desiredPreset = ${JSON.stringify(preset)};
      if (desiredPreset && Archify.preset && typeof Archify.preset.apply === 'function') {
        Archify.preset.apply(desiredPreset);
      }
      if (document.fonts && document.fonts.ready) await document.fonts.ready;
      await new Promise(r => requestAnimationFrame(() => requestAnimationFrame(r)));
      if (Archify.layoutStability && Archify.layoutStability.whenStable) {
        await Archify.layoutStability.whenStable();
      }
    })()`,
    awaitPromise: true,
    returnByValue: true,
  }, session);
  if (ready.exceptionDetails) {
    throw new Error(ready.exceptionDetails.exception?.description || ready.exceptionDetails.text);
  }

  const started = browser.cdp.waitFor('Browser.downloadWillBegin', undefined, 20000);
  const dialog = browser.cdp.waitFor('Page.javascriptDialogOpening', session, 20000);
  started.catch(() => {});
  dialog.catch(() => {});

  const launched = browser.cdp.send('Runtime.evaluate', {
    expression: `void Archify.exportMenu.run(${JSON.stringify(exportCommand)})`,
  }, session);
  const launchFailure = launched.then((result) => {
    if (result.exceptionDetails) {
      throw new Error(result.exceptionDetails.exception?.description || result.exceptionDetails.text);
    }
    return new Promise(() => {});
  });

  const event = await Promise.race([
    launchFailure,
    started.then((value) => ({ download: value })),
    dialog.then((value) => ({ dialog: value })),
  ]);

  if (event.dialog) {
    await browser.cdp.send('Page.handleJavaScriptDialog', { accept: true }, session);
    const detail = await browser.cdp.send('Runtime.evaluate', {
      expression: "document.documentElement.getAttribute('data-last-export-error')",
      returnByValue: true,
    }, session);
    throw new Error(`Viewer export failed: ${detail.result?.value || event.dialog.message}`);
  }

  const downloaded = path.join(staging, event.download.guid);
  let valid = false;
  for (let attempt = 0; attempt < 800; attempt++) {
    if (fs.existsSync(downloaded)) {
      const size = fs.statSync(downloaded).size;
      if (size > 32) {
        if (format === 'png') {
          const buf = fs.readFileSync(downloaded);
          if (buf.subarray(0, 8).equals(PNG_MAGIC) && buf.subarray(-12).includes(PNG_IEND)) {
            valid = true;
            break;
          }
        } else {
          const svg = fs.readFileSync(downloaded, 'utf8');
          if (/^\s*(?:<\?xml[^?]*\?>\s*)?<svg\b/.test(svg) && svg.trimEnd().endsWith('</svg>')) {
            valid = true;
            break;
          }
        }
      }
    }
    await new Promise((resolve) => setTimeout(resolve, 25));
  }
  if (!valid) {
    throw new Error(`Viewer did not finish downloading a valid ${format.toUpperCase()} before timeout`);
  }

  fs.copyFileSync(downloaded, outputPath);
} finally {
  try {
    if (browser) await browser.close();
  } finally {
    fs.rmSync(staging, { recursive: true, force: true });
  }
}
MJS

if [ "$FORMAT" = "png" ] && command -v sips >/dev/null 2>&1; then
  CUR_W="$(sips -g pixelWidth "$OUT_FILE" | awk '/pixelWidth/ {print $2}')"
  if [ -n "$WIDTH" ] && [ -n "$CUR_W" ] && [ "$CUR_W" -gt "$WIDTH" ]; then
    sips --resampleWidth "$WIDTH" "$OUT_FILE" >/dev/null
  fi
  W="$(sips -g pixelWidth "$OUT_FILE" | awk '/pixelWidth/ {print $2}')"
  H="$(sips -g pixelHeight "$OUT_FILE" | awk '/pixelHeight/ {print $2}')"
  echo "Exported PNG: $OUT_FILE (${W}x${H}) theme=$THEME preset=$PRESET"
elif [ "$FORMAT" = "png" ]; then
  if [ -n "$WIDTH" ]; then
    echo "warning: --width downscale skipped because 'sips' is unavailable on this platform" >&2
  fi
  echo "Exported PNG: $OUT_FILE theme=$THEME preset=$PRESET"
else
  echo "Exported SVG: $OUT_FILE theme=$THEME preset=$PRESET"
fi
