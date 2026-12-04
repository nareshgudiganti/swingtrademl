#!/usr/bin/env bash
# Link an existing issue as a sub-issue of a parent issue.
# Usage: bash scripts/gh-link-sub-issue.sh <parent-number> <child-number>
# Exists so this one write needs no prompt while raw `gh api -X ...` stays guarded.
set -euo pipefail
repo="nareshgudiganti/swingtrademl"
parent="${1:?parent issue number}"
child="${2:?child issue number}"
[[ "$parent" =~ ^[0-9]+$ && "$child" =~ ^[0-9]+$ ]] || { echo "issue numbers must be digits" >&2; exit 2; }
child_id=$(gh api "repos/$repo/issues/$child" -q .id)
gh api -X POST "repos/$repo/issues/$parent/sub_issues" -F "sub_issue_id=$child_id" -q .number >/dev/null
echo "linked #$child to #$parent"
