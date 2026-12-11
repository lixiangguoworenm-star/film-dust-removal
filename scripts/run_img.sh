#!/bin/bash
# usage: run_img.sh <python> <original.tif> <work dir> <review sheet dir> <PREFIX letter> [LEVEL]
# Stage 1 of the skill: smooth-zone detection + first repair (+ candidate collection + review sheets from level 2 up).
# LEVEL = strength level 1-4 (default: $NF_LEVEL, else 2). Level 1 stops after the smooth-zone repair: no candidates, no sheets.
set -e
PY="$1"; export NF_ORIG="$2"; WK="$3"; RV="$4"; PRE="$5"; LEVEL="${6:-${NF_LEVEL:-2}}"; D="$(cd "$(dirname "$0")" && pwd)"
mkdir -p "$WK"
[ -f "$WK/stage0.npy" ] || "$PY" -I "$D/to_npy.py" "$WK/stage0.npy"
[ -f "$WK/mask_smooth.npy" ] || "$PY" -I "$D/scan_gate.py" "$WK" "$WK/stage0.npy" 1.35
"$PY" -I "$D/apply2.py" "$WK" "$WK/stage1.npy" "valid=$WK/gate_full.npy" "sky=$WK/mask_smooth.npy"
if [ "$LEVEL" -le 1 ]; then echo "level 1: smooth-zone repair only, no candidates collected. Next: finalize.py $WK $PRE none OUT.tiff"; exit 0; fi
mkdir -p "$RV"
"$PY" -I "$D/scan_t2g.py" "$WK" "$WK/stage1.npy"
"$PY" -I "$D/build_review2.py" "$WK" "$WK/stage1.npy" "$RV" "$PRE"
