"""Self-contained Skill launcher; business implementation is bundled at build time."""
import argparse
import importlib.util
import json
from pathlib import Path
import shutil
import sys

sys.dont_write_bytecode = True
HERE = Path(__file__).resolve().parent


def main():
    parser = argparse.ArgumentParser(description='Job-fit bundled tools: doctor, schema, setup, call', add_help=False)
    if len(sys.argv)==1 or sys.argv[1] in ('-h','--help'):
        print('jobfit.py {doctor,schema,setup,call}; use ACTION --help for arguments'); return 0
    parser.add_argument('action', choices=['doctor', 'schema', 'setup', 'call'])
    args, rest = parser.parse_known_args()
    if args.action == 'doctor':
        modules = {m: importlib.util.find_spec(m) is not None for m in ('jsonschema','pypdf','docx','PIL')}
        tools = {m: shutil.which(m) is not None for m in ('xelatex','pdftoppm','pdftotext','pdfinfo')}
        print(json.dumps(dict(ok=all(modules.values()) and all(tools.values()), python=sys.version.split()[0], modules=modules, tools=tools,
                              limitations=['Fonts/packages require an actual build; no installation performed'])))
        return 0 if all(modules.values()) and all(tools.values()) else 1
    if args.action == 'schema':
        # Static contract inspection must work before runtime dependencies exist.
        contracts=HERE/'jobfit_cli/contracts/v1/contract.schema.json'
        if not contracts.is_file(): contracts=HERE.parents[2]/'schemas/v1/contract.schema.json'
        SCHEMA=json.loads(contracts.read_text(encoding='utf8'))
        p=argparse.ArgumentParser(); p.add_argument('definition'); d=p.parse_args(rest).definition
        if d not in SCHEMA['$defs']:
            print(json.dumps(dict(ok=False,error='Unknown schema definition'))); return 2
        found={}
        def collect(name):
            if name in found: return
            value=SCHEMA['$defs'][name]; found[name]=value
            def walk(v):
                if isinstance(v,dict):
                    if '$ref' in v: collect(v['$ref'].split('/')[-1])
                    for child in v.values(): walk(child)
                elif isinstance(v,list):
                    for child in v: walk(child)
            walk(value)
        collect(d)
        print(json.dumps({'$schema':SCHEMA['$schema'],'$ref':'#/$defs/'+d,'$defs':found},ensure_ascii=False)); return 0
    from jobfit_cli.protocol import Fault
    from jobfit_cli.app import execute, PUBLIC_SUPPORTED
    if args.action == 'call':
        if '--help' in rest or not rest:
            print('call --project-root ABSOLUTE --input ROOT_RELATIVE_JSON [--workspace .data/workspace] COMMAND\n'+ '\n'.join(sorted(PUBLIC_SUPPORTED))); return 0
        if '--project-root' not in rest:
            print(json.dumps(dict(ok=False,error='Explicit --project-root required'))); return 2
        from jobfit_cli.__main__ import main as call_main
        sys.argv=[sys.argv[0],*rest]; return call_main()
    p=argparse.ArgumentParser(); p.add_argument('--project-root',required=True); a=p.parse_args(rest)
    from jobfit_cli.workspace import Workspace
    from jobfit_cli.paths import lock
    root=Path(a.project_root)
    if not root.is_absolute() or not root.is_dir():
        raise Fault('INVALID_INPUT','Project root must be an existing absolute directory')
    ws=Workspace(root,'.data/workspace')
    with lock(ws.paths,'.data/setup.lock'):
        journal=ws.paths.checked('.data/skill-setup.json')
        if not journal.exists():
            if ws.directory.exists() and any(p.is_file() for p in ws.paths.walk(ws.relative)):
                ws.identity()
                if ws.identity()['schema_version'] != 6:
                    raise Fault('SCHEMA_INCOMPATIBLE','Existing workspace is not adopted or upgraded by setup')
                # Existing current schema is usable; do not claim a new setup ownership journal.
                print(json.dumps(dict(ok=True,existing=True,workspace=ws.status()))); return 0
            journal.parent.mkdir(parents=True,exist_ok=True)
            with open(journal,'x',encoding='utf8') as f: json.dump(dict(version=1,root=str(ws.paths.root)),f)
        saved=json.loads(journal.read_text(encoding='utf8'))
        if saved.get('version') != 1 or Path(saved.get('root','')).resolve() != ws.paths.root:
            raise Fault('WORKSPACE_MISMATCH','Setup ownership differs')
        def invoke(command,data,rid):
            req=dict(api_version='1',command=command,request_id=rid,data=data)
            if command!='workspace init': req['workspace_id']=ws.identity(allow_upgrade=command=='workspace upgrade')['workspace_id']
            result,code=execute(root,ws.relative,req)
            if code: raise Fault(result['error']['code'],result['error']['message'])
            return result['data']
        pending=ws.path('.staging/upgrade.json')
        if not pending.exists():
            invoke('workspace init',dict(data_root=ws.relative),'skill_setup_init')
        if pending.exists():
            req=json.loads(pending.read_text(encoding='utf8'))
            if not req['request_id'].startswith('skill_setup_upgrade_'): raise Fault('RECOVERY_REQUIRED','Unrelated maintenance operation')
            invoke(req['command'],req['data'],req['request_id'])
        while ws.identity()['schema_version']<6:
            n=ws.identity()['schema_version']
            backup=invoke('backup create',{},'skill_setup_backup_'+str(n))
            invoke('workspace upgrade',dict(expected_schema_version=n,target_schema_version=n+1,backup_id=backup['backup_id']),'skill_setup_upgrade_'+str(n))
        config=json.loads((HERE.parent/'assets/template-config.json').read_text(encoding='utf8'))
        dest='template/bundled-verso-v2'
        for name in config['source_files']:
            raw=(HERE.parent/'assets/template'/name).read_bytes()
            target=ws.paths.checked(dest+'/'+name);target.parent.mkdir(parents=True,exist_ok=True)
            if target.exists():
                if target.read_bytes()!=raw: raise Fault('SOURCE_CHANGED','Existing template changed; preserved')
            else:
                with open(target,'xb') as f: f.write(raw)
        config['root']=dest
        ws.write_json('.staging/template-config.json',config)
        print(json.dumps(dict(ok=True,workspace=ws.status(),template_config=ws.relative+'/.staging/template-config.json',template_registered=False))); return 0


if __name__=='__main__':
    try:
        raise SystemExit(main())
    except Exception as exc:
        print(json.dumps(dict(ok=False,error=getattr(exc,'code',type(exc).__name__),message=str(exc),exception_type=type(exc).__name__)))
        raise SystemExit(1)
