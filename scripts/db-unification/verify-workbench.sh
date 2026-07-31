#!/usr/bin/env bash
# NEURA-703 — probe the consolidated agent-workbench MCP after cutover.
#
# Usage:  NEURA_BEARER=<per-user token> ./verify-workbench.sh [base-url]
# Exits non-zero if any probe returns internal_error.
set -euo pipefail

BASE="${1:-https://api.neura.abhirupghosh.com}"
: "${NEURA_BEARER:?set NEURA_BEARER}"

fail=0
probe() { # name argsjson
  local out
  out=$(curl -s -m 45 -X POST "$BASE/mcp/agent-workbench/" \
    -H "Authorization: Bearer $NEURA_BEARER" \
    -H "Content-Type: application/json" \
    -H "Accept: application/json, text/event-stream" \
    -d "{\"jsonrpc\":\"2.0\",\"id\":1,\"method\":\"tools/call\",\"params\":{\"name\":\"$1\",\"arguments\":$2}}")
  if echo "$out" | grep -q "internal_error"; then
    echo "  FAIL $1: $(echo "$out" | grep -o 'correlation_id[^,}]*' | head -1)"
    fail=1
  else
    echo "  ok   $1"
  fi
}

echo "== probing $BASE/mcp/agent-workbench/ =="
probe search_learnings '{"repo":"abhirupghosh/neura","limit":1}'
probe get_context      '{"repo":"abhirupghosh/neura","pr_number":292}'
probe list_evidence    '{"repo":"abhirupghosh/neura","pr_number":292}'
probe record_learning  '{"repo":"abhirupghosh/neura","agent_id":"neura-703-cutover-verify","kind":"reference","title":"NEURA-703 cutover verification probe","body":"Post-unification write probe; safe to delete.","tags":["neura-703","cutover-probe"]}'

[ "$fail" = 0 ] && echo "ALL PROBES PASSED" || { echo "PROBES FAILED"; exit 1; }
