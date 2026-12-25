#!/bin/bash
# Take this app's icon from digontodev/digonto-brand (the source of truth for every Digonto logo).
#   tools/sync-brand.sh            - uses ../digonto-brand next to this repo, else clones it (needs access)
# In the release workflow it runs before the build; without access (no BRAND_TOKEN secret) it keeps assets/ as is.
set -uo pipefail
APP=$(cd "$(dirname "$0")/.." && pwd)
SLUG=$(basename "$APP")
[ -f "$APP/digonto-app.json" ] && SLUG=$(python3 -c "import json,sys;print(json.load(open(sys.argv[1])).get('slug') or sys.argv[2])" "$APP/digonto-app.json" "$SLUG" 2>/dev/null || echo "$SLUG")
PACK=exports/app-assets/$SLUG
BR=${BRAND_DIR:-$APP/../digonto-brand}
if [ ! -d "$BR/$PACK" ]; then
  BR=$(mktemp -d)/digonto-brand
  URL=https://github.com/digontodev/digonto-brand
  [ -n "${BRAND_TOKEN:-}" ] && URL=https://x-access-token:${BRAND_TOKEN}@github.com/digontodev/digonto-brand
  if ! git clone -q --depth 1 --filter=blob:none --sparse "$URL" "$BR" 2>/dev/null \
     || ! git -C "$BR" sparse-checkout set "$PACK" 2>/dev/null || [ ! -d "$BR/$PACK" ]; then
    echo "digonto-brand not reachable - keeping the icons in assets/ (add the BRAND_TOKEN secret to sync in CI)"
    exit 0
  fi
fi
n=0
mkdir -p "$APP/assets"
for f in "$BR/$PACK"/*; do
  t="$APP/assets/$(basename "$f")"
  if ! cmp -s "$f" "$t"; then cp "$f" "$t"; echo "  updated assets/$(basename "$f")"; n=$((n+1)); fi
done
echo "icons from digonto-brand: $n file(s) changed"
