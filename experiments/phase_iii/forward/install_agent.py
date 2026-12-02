"""Install or verify this one per-user, research-only launchd agent."""
import argparse
import json
import os
from pathlib import Path
import plistlib
import subprocess
import sys
import time

from shadow import COMMIT, SPEC, SPEC_HASH, HERE, EXP, atomic, sha, verify_registration, wall

LABEL = 'org.equity.research.nasdaq-shadow-v1'
DOMAIN = f'gui/{os.getuid()}'
ROOT = Path.home()/'Library/Application Support/EquityNasdaqShadow'
PLIST = Path.home()/'Library/LaunchAgents'/(LABEL+'.plist')


def launch(*args, check=True):
    return subprocess.run(['/bin/launchctl',*args],check=check,capture_output=True,text=True)


def install():
    verify_registration()
    # Persist immutable, content-addressed release bundles outside macOS-protected Documents.
    source = {name:(EXP/name).read_bytes() for name in SPEC['source_sha256']}
    source.update({'phase_iii/forward/'+n: (HERE/n).read_bytes() for n in ('specification.json','shadow.py')})
    package = sha(json.dumps({n:sha(b) for n,b in source.items()},sort_keys=True).encode())
    release = ROOT/'releases'/package/'experiments'
    for name,raw in source.items():
        atomic(release/name,raw,immutable=True)
    argv=[sys.executable,str(release/'phase_iii/forward/shadow.py'),'collect','--state',str(ROOT/'state')]
    logs=ROOT/'logs'
    logs.mkdir(parents=True,exist_ok=True)
    configuration={'Label':LABEL,'ProgramArguments':argv,'WorkingDirectory':str(ROOT),'RunAtLoad':True,
                   'StartInterval':900,'StandardOutPath':str(logs/'collector.log'),
                   'StandardErrorPath':str(logs/'collector.err'),'ProcessType':'Background',
                   'EnvironmentVariables':{'PYTHONDONTWRITEBYTECODE':'1','PYTHONUNBUFFERED':'1'}}
    desired=plistlib.dumps(configuration,sort_keys=True)
    if PLIST.exists():
        current=plistlib.loads(PLIST.read_bytes())
        if current.get('Label')!=LABEL or current.get('WorkingDirectory')!=str(ROOT):
            raise ValueError('existing LaunchAgent does not belong to this study')
        if desired!=PLIST.read_bytes() and launch('print',f'{DOMAIN}/{LABEL}',check=False).returncode==0:
            launch('bootout',f'{DOMAIN}/{LABEL}')
    atomic(PLIST,desired)
    if launch('print',f'{DOMAIN}/{LABEL}',check=False).returncode:
        launch('bootstrap',DOMAIN,str(PLIST))
    else:
        launch('kickstart',f'{DOMAIN}/{LABEL}')
    # Verify an independent launchd invocation, including imports and access to bundled snapshots.
    queried=''
    for _ in range(30):
        queried=launch('print',f'{DOMAIN}/{LABEL}').stdout
        if 'last exit code = 0' in queried and 'state = not running' in queried:
            break
        time.sleep(.3)
    else:
        raise RuntimeError('Agent failed to complete its first verification run: '+queried[:1500])
    result={'activated_at':wall().isoformat(),'label':LABEL,'registration':COMMIT,'spec_sha256':SPEC_HASH,
            'bundle_sha256':package,'program':argv,'state':str(ROOT/'state'),'schedule_interval_seconds':900,
            'plist_path':str(PLIST),'plist_sha256':sha(desired),'launchctl_query':f'launchctl print {DOMAIN}/{LABEL}',
            'loaded_and_first_invocation_exit_zero':True,'scheduler_summary':[line.strip() for line in queried.splitlines()
                     if any(key in line for key in ['state =','runs =','last exit code =','run interval =','program ='])],
            'initial_status':json.loads((ROOT/'state/status.json').read_text())}
    atomic(ROOT/'activation.json',(json.dumps(result,indent=2)+'\n').encode())
    return result


if __name__=='__main__':
    ap=argparse.ArgumentParser(description=__doc__)
    ap.add_argument('--receipt',type=Path)
    args=ap.parse_args()
    result=install()
    raw=(json.dumps(result,indent=2)+'\n').encode()
    if args.receipt:
        atomic(args.receipt,raw,immutable=True)
    print(raw.decode())
