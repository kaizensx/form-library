#!/bin/zsh
# args: class repo
cls=$1; r=$2; d=~/FORM-library/raw/gh/$cls/${r//\//__}
[ -d "$d" ] && exit 0
mkdir -p ${d:h}
timeout 120 git clone -q --depth 1 --filter=blob:none --sparse https://github.com/$r "$d" 2>/dev/null || { rm -rf "$d"; exit 0; }
cd "$d" && timeout 180 git sparse-checkout set --no-cone '*.py' '*.scad' '*.FCMacro' '/LICENSE*' '/LICENCE*' '/COPYING*' '/README*' 2>/dev/null
rm -rf .git
