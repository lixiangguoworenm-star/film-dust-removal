#!/bin/zsh
# run_v4.sh [nofinal] LETTERS...   masks -> v4.npy (-> TIFF replacing the delivered file unless nofinal)
S=${0:A:h}; P=${DUST_PY:?set DUST_PY}; W=${DUST_WORK:?set DUST_WORK}; D=${DUST_ROOT:?set DUST_ROOT}
NOFINAL=0; FINALONLY=0; if [[ "$1" == nofinal ]]; then NOFINAL=1; shift; fi; if [[ "$1" == finalonly ]]; then FINALONLY=1; shift; fi
for L in "$@"; do
  name=$(grep "^$L " $W/map.txt | cut -d' ' -f2); base=${name%_除尘.tiff}
  export NF_ORIG=$D/成片/$name
  export V3TIFF="$D/成片_精修/${base}_除尘精修.tiff"
  if [[ $FINALONLY == 0 ]]; then
  { $P -I $S/mask4.py $L && $P -I $S/apply4.py $W/wk_$L $W/wk_$L/v4.npy base=$W/wk_$L/final.npy valid=$W/wk_$L/gate_full.npy sky=$W/wk_$L/mask4_sky.npy smo=$W/wk_$L/mask4_smo.npy gen=$W/wk_$L/mask4_gen.npy lf=$W/wk_$L/lf_force.npy && $P -I $S/dirfill.py $L && $P -I $S/lffill.py $L } > $W/logs_v4_$L.txt 2>&1 || { echo "$L FAILED apply"; continue }
  fi
  if [[ $NOFINAL == 1 ]]; then echo "$L applied: $(tail -1 $W/logs_v4_$L.txt)"; continue; fi
  rm -f $D/成片_精修/.v4_$L.tiff
  [[ $FINALONLY == 1 ]] && grep -E "region at|no clear" $W/logs_v4_$L.txt > $W/logs_dir_$L.txt; [[ $FINALONLY == 1 ]] && : > $W/logs_v4_$L.txt
  $P -I $S/finalize_v4.py $W/wk_$L $D/成片_精修/.v4_$L.tiff >> $W/logs_v4_$L.txt 2>&1
  if grep -q "verified identical: True" $W/logs_v4_$L.txt && grep -q "outside new masks 0 " $W/logs_v4_$L.txt && { grep -q "outside all masks 0" $W/logs_v4_$L.txt || grep -q "v3 base identical to delivered: True" $W/logs_v4_$L.txt }; then mv -f $D/成片_精修/.v4_$L.tiff "$D/成片_精修/${base}_除尘精修.tiff" && echo "$L OK: $(grep 'v4 vs v3' $W/logs_v4_$L.txt)"; else echo "$L FAILED verify"; tail -3 $W/logs_v4_$L.txt; fi
done
