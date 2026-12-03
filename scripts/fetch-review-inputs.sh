#!/bin/sh
# Builder only. Bake the review packer's knowledge inputs into the image at pinned commits.
#
# The review worker builds every context pack in-process (neura.reviews.runner_bridge), and the
# packer reads two private abhirupghosh repositories:
#   * codebase-knowledge: <codebase>/**/*.md and <codebase>/_meta.json (packer/kb.py). It stays a
#     git checkout, so the pack manifest records `inputs.kb.commit`. The fetch is shallow,
#     blobless and sparse: only the files the packer reads are downloaded, and the remote is
#     removed afterwards so nothing can fetch at runtime.
#   * review-corpus: taxonomy/taxonomy.json only (schema/taxonomy.py). Class names, definitions and
#     reviewer checks; it holds no bug or PR text.
# Nothing else from review-corpus is copied. bugs_tagged.jsonl is not committed there, and the
# packer filters history and themes-report bug examples by the date split's dev units, which
# contain golden-v1 val gold bugs, so the bugs file, split.json and the themes report stay out of
# the image and the worker packs with --no-corpus --no-themes (neura.reviews.runner_bridge).
#
# Credentials come from scripts/git-credential-build.sh over Git's helper protocol (BuildKit secret
# mounts in CI, builder ARGs on Railway). No token is written to a URL, a git config or this stage's
# output, and the runtime stage copies only /app. Any failure fails the build: a worker image
# without these inputs would fail every review at pack time.
set -eu

KB_REPO=https://github.com/abhirupghosh/codebase-knowledge.git
KB_COMMIT=25277e684dc57836b7c95716f72cca0deeadfda6
CORPUS_REPO=https://github.com/abhirupghosh/review-corpus.git
CORPUS_COMMIT=d6c8ae65dd42d80ad0b71434fae3e75b69fa616d
TAXONOMY=taxonomy/taxonomy.json

out=${1:?usage: fetch-review-inputs.sh OUT_DIR}
[ ! -e "$out" ] || { echo "fetch-review-inputs: $out already exists" >&2; exit 1; }
mkdir -p "$out"

# The inputs live in private repositories and only feed the optional PR-review engine.
# Without a reviewer credential, leave the directory empty and the review feature off.
secret_dir=${NEURA_BUILD_SECRET_DIR:-/run/secrets}
if [ -z "${GH_TOKEN:-}${NEURA_REVIEW_REPO_TOKEN:-}" ] \
    && [ ! -s "$secret_dir/GH_TOKEN" ] && [ ! -s "$secret_dir/NEURA_REVIEW_REPO_TOKEN" ]; then
    echo "fetch-review-inputs: no reviewer credential; skipping" >&2
    exit 0
fi

# Clone without blobs or a checkout, then fetch exactly the pinned commit.
pinned_clone() { # repo commit dir
    git clone -q --filter=blob:none --no-checkout --depth 1 "$1" "$3"
    git -C "$3" fetch -q --depth 1 origin "$2"
}

kb=$out/codebase-knowledge
pinned_clone "$KB_REPO" "$KB_COMMIT" "$kb"
git -C "$kb" config core.sparseCheckout true
printf '%s\n' '/*/**/*.md' '/*/_meta.json' > "$kb/.git/info/sparse-checkout"
git -C "$kb" -c advice.detachedHead=false checkout -q --detach "$KB_COMMIT"
git -C "$kb" remote remove origin
[ "$(git -C "$kb" rev-parse HEAD)" = "$KB_COMMIT" ]
[ -z "$(find "$kb" -path "$kb/.git" -prune -o -type f ! -name '*.md' ! -name _meta.json -print)" ]
[ -n "$(find "$kb" -path "$kb/.git" -prune -o -name '*.md' -print)" ] \
    || { echo "fetch-review-inputs: the KB checkout has no docs" >&2; exit 1; }

corpus=$(mktemp -d)
pinned_clone "$CORPUS_REPO" "$CORPUS_COMMIT" "$corpus/repo"
mkdir -p "$out/review-corpus/taxonomy"
git -C "$corpus/repo" show "$CORPUS_COMMIT:$TAXONOMY" > "$out/review-corpus/$TAXONOMY"
rm -rf "$corpus"
[ -s "$out/review-corpus/$TAXONOMY" ]

printf '{"codebase-knowledge": "%s", "review-corpus": "%s"}\n' "$KB_COMMIT" "$CORPUS_COMMIT" \
    > "$out/pins.json"
