#!/usr/bin/env bash
# Hits the LIVE API with curl (like Postman would) and checks every permission rule.
# Usage:  bash tests/live_check.sh https://two2je0156-mcaffeine-fde.onrender.com 'SEED_PASSWORD'
set -u
BASE="${1:?base url}"; PASS="${2:?seed password}"
TMP=$(mktemp -d); RUN=$(date +%s)
ok=0; bad=0

login() { curl -s -c "$TMP/$1" -H 'Content-Type: application/json' \
  -d "{\"username\":\"$1\",\"password\":\"$PASS\"}" "$BASE/api/login" -o /dev/null -w '%{http_code}'; }
call() { # user method path [json]
  local jar="$TMP/$1"; shift
  if [ $# -ge 3 ]; then curl -s -b "$jar" -X "$1" -H 'Content-Type: application/json' -d "$3" "$BASE$2" -o "$TMP/out" -w '%{http_code}'
  else curl -s -b "$jar" -X "$1" "$BASE$2" -o "$TMP/out" -w '%{http_code}'; fi; }
expect() { # name expected actual
  if [ "$2" = "$3" ]; then echo "  PASS  $1 ($3)"; ok=$((ok+1)); else echo "  FAIL  $1: expected $2, got $3 -> $(head -c 200 "$TMP/out")"; bad=$((bad+1)); fi; }
po_json() { echo "{\"po_number\":\"$1\",\"po_date\":\"15-11-2026\",\"vendor_name\":\"Live Test Vendor\",\"document_total\":\"₹1,24,500.00\",\"line_items\":[{\"sku\":\"MC-001\",\"description\":\"Body Wash\",\"quantity\":\"500\",\"unit_price\":\"120\",\"line_total\":\"60000\"},{\"sku\":\"MC-014\",\"description\":\"Scrub\",\"quantity\":\"300\",\"unit_price\":\"95\",\"line_total\":\"28500\"},{\"sku\":\"HY-203\",\"description\":\"Sunscreen\",\"quantity\":\"200\",\"unit_price\":\"180\",\"line_total\":\"36000\"}]}"; }
new_po() { call "$1" POST /api/pos "$(po_json "$2")" >/dev/null; python3 -c "import json;print(json.load(open('$TMP/out'))['po']['id'])"; }

echo "== health";  expect "/health" 200 "$(curl -s -o "$TMP/out" -w '%{http_code}' "$BASE/health")"
echo "== 401";     expect "no login -> /api/pos" 401 "$(curl -s -o "$TMP/out" -w '%{http_code}' "$BASE/api/pos")"
                   expect "wrong password" 401 "$(curl -s -o "$TMP/out" -w '%{http_code}' -H 'Content-Type: application/json' -d '{"username":"creator1","password":"wrong"}' "$BASE/api/login")"
for u in creator1 creator2 approver1 lead1; do expect "login $u" 200 "$(login $u)"; done

echo "== creator isolation + roles"
P=$(new_po creator1 "LIVE-$RUN-A")
expect "creator2 opens creator1 PO" 404 "$(call creator2 GET /api/pos/$P)"
expect "creator2 edits creator1 PO" 404 "$(call creator2 PUT /api/pos/$P "$(po_json LIVE-$RUN-A)")"
expect "approver opens a DRAFT" 404 "$(call approver1 GET /api/pos/$P)"
expect "creator1 approves" 403 "$(call creator1 POST /api/pos/$P/approve)"
expect "approver creates PO" 403 "$(call approver1 POST /api/pos "$(po_json LIVE-$RUN-X)")"
expect "approve a DRAFT" 409 "$(call approver1 POST /api/pos/$P/approve)"

echo "== flow: submit -> reject -> resubmit -> approve"
expect "submit" 200 "$(call creator1 POST /api/pos/$P/submit)"
expect "edit while SUBMITTED" 409 "$(call creator1 PUT /api/pos/$P "$(po_json LIVE-$RUN-A)")"
expect "reject, empty reason" 400 "$(call approver1 POST /api/pos/$P/reject '{"reason":"  "}')"
expect "reject with reason" 200 "$(call approver1 POST /api/pos/$P/reject '{"reason":"Rate for MC-014 looks wrong"}')"
expect "edit after reject" 200 "$(call creator1 PUT /api/pos/$P "$(po_json LIVE-$RUN-A)")"
expect "resubmit" 200 "$(call creator1 POST /api/pos/$P/submit)"
expect "approve" 200 "$(call approver1 POST /api/pos/$P/approve)"
expect "second approve" 409 "$(call approver1 POST /api/pos/$P/approve)"
expect "edit APPROVED" 409 "$(call creator1 PUT /api/pos/$P "$(po_json LIVE-$RUN-A)")"
call creator1 GET /api/pos/$P >/dev/null
echo "  history: $(python3 -c "import json;print(' -> '.join(h['action'] for h in json.load(open('$TMP/out'))['history']))")"

echo "== lead1 cannot decide own PO"
L=$(new_po lead1 "LIVE-$RUN-L")
expect "lead1 submit" 200 "$(call lead1 POST /api/pos/$L/submit)"
expect "lead1 approves own" 403 "$(call lead1 POST /api/pos/$L/approve)"
expect "lead1 rejects own" 403 "$(call lead1 POST /api/pos/$L/reject '{"reason":"x"}')"

echo "== duplicate PO number (other creator)"
expect "creator2 reuses number" 409 "$(call creator2 POST /api/pos "$(po_json LIVE-$RUN-A)")"

echo; echo "Result: $ok passed, $bad failed"; rm -rf "$TMP"; [ $bad -eq 0 ]
