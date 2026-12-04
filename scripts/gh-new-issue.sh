#!/usr/bin/env bash
# Create an issue only if no issue with the same title exists yet (open, or closed in the last 30 days),
# then optionally link it under a parent and put it on board 2 as Ready.
# Usage: bash scripts/gh-new-issue.sh "<title>" <body-file> [parent-issue-number]
# Exit 3 (and creates nothing) when a same-titled issue exists: running the same create command twice, or
# from two sessions, made duplicate issues #592 and #594 on 2026-12-03.
set -euo pipefail
repo="nareshgudiganti/swingtrademl"
project_id="PVT_kwHOBawLdM4Brkzi"
status_field="PVTSSF_lAHOBawLdM4Brkzizhp256c"
ready="f75ad846"
title="${1:?title}"
body="${2:?body file}"
parent="${3:-}"
[ -f "$body" ] || { echo "body file not found: $body" >&2; exit 2; }
[ -z "$parent" ] || [[ "$parent" =~ ^[0-9]+$ ]] || { echo "parent must be an issue number" >&2; exit 2; }

since=$(date -u -d '30 days ago' '+%Y-%m-%d')
existing=$(gh issue list --repo "$repo" --state all --limit 50 --search "\"$title\" in:title" \
  --json number,title,state,createdAt -q '.[] | "\(.number)\t\(.state)\t\(.createdAt[0:10])\t\(.title)"')
while IFS=$'\t' read -r en estate edate etitle; do
  [ -n "${en:-}" ] && [ "$etitle" = "$title" ] || continue
  if [ "$estate" = "OPEN" ] || [[ "$edate" > "$since" ]] || [ "$edate" = "$since" ]; then
    echo "NOT CREATED: #$en already has this title ($estate, created $edate)." >&2
    echo "https://github.com/$repo/issues/$en"
    exit 3
  fi
done <<< "$existing"

url=$(gh issue create --repo "$repo" --title "$title" --body-file "$body")
n=${url##*/}
echo "$url"
if [ -n "$parent" ]; then
  bash "$(dirname "$0")/gh-link-sub-issue.sh" "$parent" "$n"
fi
item=$(gh project item-add 2 --owner nareshgudiganti --url "$url" --format json -q .id)
gh project item-edit --project-id "$project_id" --id "$item" --field-id "$status_field" \
  --single-select-option-id "$ready" >/dev/null
echo "board Ready"
