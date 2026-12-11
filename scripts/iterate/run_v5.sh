#!/bin/zsh
# run_v5.sh LETTERS...  masks+apply -> patch self-check -> patchy sky/smooth repairs redone as generic -> still patchy ones dropped -> finalize + replace delivered file
S=${0:A:h}; P=${DUST_PY:?set DUST_PY}; W=${DUST_WORK:?set DUST_WORK}
for L in "$@"; do
  rm -f $W/wk_$L/mask5_togen.npy $W/wk_$L/mask5_drop.npy
  r=$(zsh $S/run_v4.sh nofinal $L); if [[ "$r" == *FAILED* ]]; then echo "$L BUILD FAILED: $(tail -2 $W/logs_v4_$L.txt)"; continue; fi
  a=$($P -I $S/qa_patch.py $L flag=togen)
  zsh $S/run_v4.sh nofinal $L > /dev/null
  b=$($P -I $S/qa_patch.py $L flag=drop)
  zsh $S/run_v4.sh nofinal $L > /dev/null
  c=$($P -I $S/qa_patch.py $L)
  echo "$L | $a | $b | $c"
  zsh $S/run_v4.sh finalonly $L | cut -c1-200
done
