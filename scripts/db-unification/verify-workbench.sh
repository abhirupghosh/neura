#!/usr/bin/env bash
# NEURA-703 — probe the consolidated agent-workbench MCP after cutover.
#
# Usage:  NEURA_BEARER=<per-user token> ./verify-workbench.sh [base-url]
#
# Asserts on the JSON-RPC result shape, not just the absence of the string
# "internal_error" (adversarial review: a 401, 404, proxy HTML page, or
# empty body must FAIL, not pass). Ends with a write→read round trip.
set -euo pipefail

BASE="${1:-https://api.neura.abhirupghosh.com}"
: "${NEURA_BEARER:?set NEURA_BEARER}"

fail=0
call() { # toolname argsjson -> prints body, returns curl/http status via $?
  curl -sf -m 45 -X POST "$BASE/mcp/agent-workbench/" \
    -H "Authorization: Bearer $NEURA_BEARER" \
    -H "Content-Type: application/json" \
    -H "Accept: application/json, text/event-stream" \
    -d "{\"jsonrpc\":\"2.0\",\"id\":1,\"method\":\"tools/call\",\"params\":{\"name\":\"$1\",\"arguments\":$2}}"
}

# Validate a tool response: HTTP ok (curl -f), parseable JSON, has .result,
# no JSON-RPC .error, and no error envelope in structuredContent.
check() { # name argsjson [jq-extra-assertion]
  local name="$1" args="$2" extra="${3:-true}" body
  if ! body=$(call "$name" "$args"); then
    echo "  FAIL $name: HTTP/transport error"; fail=1; return
  fi
  if echo "$body" | python3 -c '
import json, sys
spec_extra = sys.argv[1]
try:
    d = json.load(sys.stdin)
except Exception:
    sys.exit(1)  # not JSON (proxy HTML, empty body)
if "error" in d: sys.exit(2)                       # JSON-RPC error
r = d.get("result") or {}
sc = r.get("structuredContent") or {}
if isinstance(sc, dict) and "error" in sc: sys.exit(3)   # tool error envelope
if r.get("isError") is True: sys.exit(4)
if spec_extra == "needs_id" and not sc.get("id"): sys.exit(5)
if spec_extra == "needs_items" and "items" not in sc and "total" not in sc: sys.exit(6)
' "$extra"; then
    echo "  ok   $name"
  else
    rc=$?
    echo "  FAIL $name: assertion rc=$rc body=$(echo "$body" | head -c 200)"
    fail=1
  fi
}

echo "== probing $BASE/mcp/agent-workbench/ =="
check search_learnings '{"repo":"abhirupghosh/neura","limit":1}' needs_items
check get_context      '{"repo":"abhirupghosh/neura","pr_number":292}'
check list_evidence    '{"repo":"abhirupghosh/neura","pr_number":292}' needs_items
check record_learning  '{"repo":"abhirupghosh/neura","agent_id":"neura-703-cutover-verify","kind":"reference","title":"NEURA-703 cutover verification probe","body":"Post-unification write probe; safe to delete.","tags":["neura-703","cutover-probe"]}' needs_id

echo "== write -> read round trip =="
if body=$(call search_learnings '{"tags_any":["cutover-probe"],"limit":5}'); then
  total=$(echo "$body" | python3 -c 'import json,sys; d=json.load(sys.stdin); print((d.get("result") or {}).get("structuredContent", {}).get("total", 0))' 2>/dev/null || echo 0)
  if [ "${total:-0}" -ge 1 ]; then
    echo "  ok   round-trip (total=$total)"
  else
    echo "  FAIL round-trip: probe learning not found (total=$total)"; fail=1
  fi
else
  echo "  FAIL round-trip: transport error"; fail=1
fi

[ "$fail" = 0 ] && echo "ALL PROBES PASSED" || { echo "PROBES FAILED"; exit 1; }
