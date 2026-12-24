#!/bin/sh
# Run once on your own computer, signed in to GitHub as skarion-dev:
#   gh auth login --web --git-protocol https --scopes workflow
# It creates the private repository, gives GitHub Actions a key that can only deploy the notetaker,
# and pushes the code, which starts the first deploy. Safe to run again.
set -eu
cd "$(dirname "$0")/.."
repo=skarion-dev/teams-notetaker
server=ubuntu@40.160.139.188
helper=rianul-amin # the everyday account, given push access

dir=$(mktemp -d)
trap 'rm -rf "$dir"; gh auth switch --user "$helper" >/dev/null 2>&1 || true' EXIT # leave gh as it was
gh auth switch --user skarion-dev >/dev/null 2>&1 || true
[ "$(gh api user --jq .login)" = skarion-dev ] || {
  echo "Sign in as skarion-dev first: gh auth login --web --git-protocol https --scopes workflow" >&2
  exit 1
}

gh repo view "$repo" >/dev/null 2>&1 || gh repo create "$repo" --private
gh api -X PUT "repos/$repo/collaborators/$helper" >/dev/null

ssh-keygen -q -t ed25519 -N '' -C github-actions-notetaker -f "$dir/key"
printf 'restrict,command="sh /home/ubuntu/teams-notetaker/deploy/ci-deploy.sh" %s\n' "$(cat "$dir/key.pub")" |
  ssh "$server" 'set -e
    keys=$HOME/.ssh/authorized_keys
    cp -p "$keys" "$keys.before-ci"
    sed -i "/ github-actions-notetaker$/d" "$keys"
    [ -z "$(tail -c1 "$keys")" ] || echo >>"$keys" # never glue the new key onto the line before it
    cat >>"$keys"'
gh secret set DEPLOY_SSH_KEY --repo "$repo" <"$dir/key"

git remote get-url origin >/dev/null 2>&1 || git remote add origin "https://github.com/$repo.git"
before=$(gh api "repos/$repo/commits/main" --jq .sha 2>/dev/null || true)
git -c credential.helper= -c credential.helper='!gh auth git-credential' push -u origin main
[ "$before" != "$(git rev-parse HEAD)" ] || gh workflow run ci-cd.yml --repo "$repo" # nothing new to push

if gh auth switch --user "$helper" >/dev/null 2>&1; then
  invite=$(gh api user/repository_invitations --jq ".[] | select(.repository.full_name == \"$repo\") | .id")
  [ -z "$invite" ] || gh api -X PATCH "user/repository_invitations/$invite" >/dev/null
fi
echo "Done. Watch the first deploy: https://github.com/$repo/actions"
