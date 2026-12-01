"""CLI and atomic session persistence. One writer per session."""
import argparse
import json
import os
from pathlib import Path
import sys
import tempfile
from .engine import full, lite, new_session, SOURCES
from .provider import ChatModel

def read_context(args):
    return {key: Path(getattr(args,key)).read_text(encoding='utf-8') for key in SOURCES if getattr(args,key,None)}

def save(path, data, *, exclusive=False):
    path=Path(path)
    path.parent.mkdir(parents=True,exist_ok=True)
    tmp=None
    try:
        with tempfile.NamedTemporaryFile(mode='w',encoding='utf-8',dir=path.parent,delete=False) as f:
            tmp=Path(f.name); json.dump(data,f,ensure_ascii=False,indent=2); f.write('\n'); f.flush(); os.fsync(f.fileno())
        if exclusive:
            os.link(tmp,path)
        else:
            os.replace(tmp,path)
    finally:
        if tmp and tmp.exists(): tmp.unlink()

def parser():
    p=argparse.ArgumentParser(prog='get-qad',description="Get QA'd — exploratory QA intelligence")
    sub=p.add_subparsers(dest='command',required=True)
    def inputs(q, required=False):
        for key in SOURCES: q.add_argument('--'+key,required=required,help='UTF-8 text file')
        q.add_argument('--language',default='es')
    f=sub.add_parser('full'); inputs(f,True); f.add_argument('--rounds',type=int,default=5); f.add_argument('--limit',type=int,default=8); f.add_argument('--out')
    start=sub.add_parser('start'); inputs(start); start.add_argument('--session',required=True); start.add_argument('--goal',required=True)
    o=sub.add_parser('observe'); o.add_argument('--session',required=True); o.add_argument('--observation',required=True); o.add_argument('--suggestion'); o.add_argument('--outcome',choices=['observed','passed','failed','inconclusive','skipped'],default='observed'); o.add_argument('--limit',type=int,default=3)
    live_parser=sub.add_parser('live',help='Interactive Lite session'); live_parser.add_argument('--session',required=True); live_parser.add_argument('--limit',type=int,default=3)
    r=sub.add_parser('report'); r.add_argument('--session',required=True); r.add_argument('--out')
    return p

def interactive(model, session, path, limit):
    print("Get QA'd Lite | Enter observations; /feedback ID OUTCOME observation; /quit", file=sys.stderr)
    while True:
        try:
            line=input('qa> ').strip()
        except (EOFError, KeyboardInterrupt):
            print(file=sys.stderr); return 0
        if line=='/quit': return 0
        if not line: continue
        try:
            if line.startswith('/feedback '):
                parts=line.split(maxsplit=3)
                if len(parts)!=4: raise ValueError('Use /feedback ID OUTCOME observation')
                _, suggestion_id, outcome, observation=parts
            elif line.startswith('/'):
                raise ValueError('Unknown command; use /feedback or /quit')
            else:
                suggestion_id=None; outcome='observed'; observation=line
            result=lite(model,session,observation,outcome=outcome,suggestion_id=suggestion_id,limit=limit)
            save(path,session)
            print(json.dumps(result,ensure_ascii=False,indent=2))
        except (ValueError, RuntimeError, KeyError, TypeError, OSError) as exc:
            # Reload the last durable state, including after a failed write.
            session=json.loads(Path(path).read_text(encoding='utf-8'))
            print(f'Get QA\'d: {exc}',file=sys.stderr)

def main(argv=None):
    args=parser().parse_args(argv)
    try:
        if args.command=='full':
            result=full(ChatModel(),read_context(args),rounds=args.rounds,limit=args.limit,language=args.language)
        elif args.command=='start':
            result=new_session(args.goal,read_context(args),args.language); save(args.session,result,exclusive=True)
            result={'session':args.session,'status':'started'}
        else:
            session=json.loads(Path(args.session).read_text(encoding='utf-8'))
            if args.command=='live':
                return interactive(ChatModel(),session,args.session,args.limit)
            if args.command=='observe':
                result=lite(ChatModel(),session,args.observation,outcome=args.outcome,suggestion_id=args.suggestion,limit=args.limit); save(args.session,session)
            else: result=session
        if getattr(args,'out',None): save(args.out,result,exclusive=True)
        print(json.dumps(result,ensure_ascii=False,indent=2)); return 0
    except (ValueError, OSError, RuntimeError, KeyError, TypeError) as exc:
        print(f'Get QA\'d: {exc}',file=sys.stderr); return 1

if __name__=='__main__': raise SystemExit(main())
