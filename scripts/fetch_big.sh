#!/bin/zsh
set -u
cd ~/FORM-library/raw; mkdir -p study_only/abc study_only/f360_joint study_only/text2cadquery study_only/cad_recode ship/nist
curl -sL -o ship/nist/page.html https://www.nist.gov/ctl/smart-connected-systems-division/smart-connected-manufacturing-systems-group/mbe-pmi-0
curl -sL -C - -o study_only/f360_joint/j1.0.0.7z https://fusion-360-gallery-dataset.s3.us-west-2.amazonaws.com/assembly/j1.0.0/j1.0.0.7z
curl -sL -C - -o study_only/abc/abc_0000_step_v00.7z https://archive.nyu.edu/rest/bitstreams/88598/retrieve
curl -sL -o study_only/text2cadquery/CadQuery.zip https://huggingface.co/datasets/ricemonster/Text-to-CadQuery/resolve/main/CadQuery.zip
echo BIGDONE
