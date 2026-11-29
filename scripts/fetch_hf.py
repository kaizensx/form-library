from huggingface_hub import snapshot_download
import os
R=os.path.expanduser('~/FORM-library/raw/study_only')
snapshot_download('CADCODER/GenCAD-Code',repo_type='dataset',local_dir=R+'/gencad_code',allow_patterns=['README.md','data/*'],max_workers=4)
print('gencad done',flush=True)
snapshot_download('filapro/cad-recode-v1.5',repo_type='dataset',local_dir=R+'/cad_recode',allow_patterns=['README.md','LICENSE*']+[f'train/batch_{i:02d}/*' for i in range(20)]+['val/*'],max_workers=16)
print('recode done',flush=True)
