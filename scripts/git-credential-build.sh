#!/bin/sh
# Git credential protocol, builder only. Never store a token or put one in a URL.
set -eu

[ "${1:-}" = get ] || exit 0
protocol= host= path=
while IFS= read -r line && [ -n "$line" ]; do
    case "$line" in
        protocol=*) protocol=${line#protocol=} ;;
        host=*) host=${line#host=} ;;
        path=*) path=${line#path=} ;;
    esac
done
[ "$protocol" = https ] && [ "$host" = github.com ] || exit 0
path=${path%/}
case "$path" in
    # The reviewer package and the review packer's inputs (scripts/fetch-review-inputs.sh).
    abhirupghosh/neura-review|abhirupghosh/neura-review.git) kind=reviewer ;;
    abhirupghosh/codebase-knowledge|abhirupghosh/codebase-knowledge.git) kind=reviewer ;;
    abhirupghosh/review-corpus|abhirupghosh/review-corpus.git) kind=reviewer ;;
    abhirupghosh/neura-harness|abhirupghosh/neura-harness.git) kind=harness ;;
    *) exit 0 ;;
esac

# CI supplies BuildKit mounts; Railway supplies builder ARGs. Mounts win.
secret_dir=${NEURA_BUILD_SECRET_DIR:-/run/secrets}
token=${GH_TOKEN:-}
if [ -s "$secret_dir/GH_TOKEN" ]; then
    token=$(cat "$secret_dir/GH_TOKEN")
fi
if [ "$kind" = reviewer ]; then
    reviewer=${NEURA_REVIEW_REPO_TOKEN:-}
    if [ -s "$secret_dir/NEURA_REVIEW_REPO_TOKEN" ]; then
        reviewer=$(cat "$secret_dir/NEURA_REVIEW_REPO_TOKEN")
    fi
    # Without a reviewer token, fall back to GH_TOKEN (older builds whose GH_TOKEN reads these).
    token=${reviewer:-$token}
fi
[ -n "$token" ] || exit 0
printf 'username=x-access-token\npassword=%s\n\n' "$token"
