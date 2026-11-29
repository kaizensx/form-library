#!/bin/zsh
set -u
cd ~/FORM-library/raw
mkdir -p ship copyleft
for r in gumyr/cq_warehouse gumyr/bd_warehouse gumyr/build123d CadQuery/cadquery CadQuery/cadquery-contrib CadQuery/cadquery-plugins meadiode/cq_gears cqparts/cqparts BelfrySCAD/BOSL2 rcolyer/threads-scad adrianschlatter/threadlib; do
  d=ship/$(echo $r|tr / __); [ -d $d ] || git clone -q --depth 1 https://github.com/$r $d; done
for r in nophead/NopSCADlib openscad/MCAD; do
  d=copyleft/$(echo $r|tr / __); [ -d $d ] || git clone -q --depth 1 https://github.com/$r $d; done
d=ship/FreeCAD__FreeCAD-library
[ -d $d ] || { git clone -q --depth 1 --filter=blob:none --sparse https://github.com/FreeCAD/FreeCAD-library $d && cd $d && git sparse-checkout set --no-cone '/LICENSE*' '/Mechanical Parts/**/*.step' '/Mechanical Parts/**/*.stp' '/Mechanical Parts/**/*.STEP' '/Robotics/**/*.step' '/Robotics/**/*.stp' && cd -; }
echo GITDONE
