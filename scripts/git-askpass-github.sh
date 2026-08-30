#!/bin/sh
# GIT_ASKPASS helper for GitHub App installation tokens.
# Username is always x-access-token; password is GITNEXUS_INSTALLATION_TOKEN.
# Git invokes this with a prompt like "Username for 'https://github.com': ".
case "$1" in
  *[Uu]sername*) echo "x-access-token" ;;
  *) echo "${GITNEXUS_INSTALLATION_TOKEN-}" ;;
esac
