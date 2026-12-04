#!/usr/bin/env bash
# Claim an issue before working on it, so parallel sessions never build the same thing twice.
# Usage: bash scripts/gh-claim-issue.sh <issue-number> [who]
# Refuses (exit 3) when the issue is closed, already In Progress / Review / Done / Not now on the board, blocked by
# an open issue (GitHub "blocked by"), gated in its title without CLAIM_GATED_OK=1, already has an
# open or merged PR, or has a same-titled twin issue that is being worked on or was fixed. Otherwise moves it
# to In Progress on board 2 and comments who claimed it.
set -euo pipefail
repo="nareshgudiganti/swingtrademl"
project_id="PVT_kwHOBawLdM4Brkzi"
status_field="PVTSSF_lAHOBawLdM4Brkzizhp256c"
in_progress="47fc9ee4"
n="${1:?issue number}"
who="${2:-a Claude session}"
[[ "$n" =~ ^[0-9]+$ ]] || { echo "issue number must be digits" >&2; exit 2; }

refuse() { echo "NOT CLAIMED: $*" >&2; exit 3; }

read -r state title < <(gh issue view "$n" --repo "$repo" --json state,title -q '.state + " " + .title')
[ "$state" = "OPEN" ] || refuse "#$n is $state."

board_status() {  # board 2 status of issue $1, empty if not on the board
  gh project item-list 2 --owner nareshgudiganti --limit 1000 --format json \
    -q ".items[] | select(.content.number==$1) | .status // \"\""
}
status=$(board_status "$n")
case "$status" in In\ Progress|Review|Done) refuse "#$n is already '$status' on the board." ;; esac
# "Not now" is the owner's call: only the owner moves an issue out of it on the board. No override here.
[ "$status" != "Not now" ] || refuse "#$n is 'Not now' on the board. Only the owner can move it back; pick another issue."

# Dependency-blocked: an OPEN issue in GitHub's "blocked by" list. Fails closed: if the list cannot be read,
# nothing is claimed.
if ! blockers=$(gh api --paginate "repos/$repo/issues/$n/dependencies/blocked_by" \
  -q '.[] | select(.state=="open") | "#\(.number)"'); then
  refuse "could not read the blocked-by list for #$n; try again."
fi
[ -z "$blockers" ] || refuse "#$n is blocked by open $(echo "$blockers" | tr '\n' ' ')- finish those first."

# Gated in its title, e.g. "Bug (Gated, post-h05)": the gate is not a GitHub link, so the title is the signal.
# Only this gate has an override: claim only with the owner's go-ahead,
# CLAIM_GATED_OK=1 bash scripts/gh-claim-issue.sh <n> "<who>". Not now and blocked-by have none.
if [[ "${title,,}" == *"(gated"* ]] && [ "${CLAIM_GATED_OK:-}" != "1" ]; then
  refuse "#$n is gated ('$title'). Claim it only with the owner's go-ahead (CLAIM_GATED_OK=1)."
fi

prs=$(gh api "repos/$repo/issues/$n/timeline" --paginate \
  -q '.[] | select(.event=="cross-referenced" and .source.issue.pull_request != null)
        | select(.source.issue.state=="open" or .source.issue.pull_request.merged_at != null)
        | "#\(.source.issue.number) \(.source.issue.state)"')
[ -z "$prs" ] || refuse "#$n already has a PR: $(echo "$prs" | tr '\n' ' ')"

# Same-titled twin (the same create command run twice): stop if it is closed as fixed or being worked on.
twins=$(gh issue list --repo "$repo" --state all --limit 50 --search "\"$title\" in:title" \
  --json number,title,state -q '.[] | "\(.number)\t\(.state)\t\(.title)"')
while IFS=$'\t' read -r tn tstate ttitle; do
  [ -n "${tn:-}" ] && [ "$tn" != "$n" ] && [ "$ttitle" = "$title" ] || continue
  tstatus=$(board_status "$tn")
  if [ "$tstate" = "CLOSED" ] || [[ "$tstatus" =~ ^(In\ Progress|Review|Done)$ ]]; then
    refuse "#$tn has the same title and is $tstate / '${tstatus:-not on board}'. Close #$n as its duplicate."
  fi
done <<< "$twins"

item=$(gh project item-add 2 --owner nareshgudiganti --url "https://github.com/$repo/issues/$n" --format json -q .id)
gh project item-edit --project-id "$project_id" --id "$item" --field-id "$status_field" \
  --single-select-option-id "$in_progress" >/dev/null
ist=$(date -u -d '+5 hours 30 minutes' '+%Y-%m-%d %H:%M IST')
gh issue comment "$n" --repo "$repo" --body "Claimed by $who at $ist. Board: In Progress. Other sessions: please pick another issue." >/dev/null
echo "CLAIMED #$n: $title"
