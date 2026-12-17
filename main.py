"""AgentGuard v3 CLI. Standard library only."""
import argparse, json, sys
from pathlib import Path
from agentguard import engine, claude_agent, dashboard, store

def save_run(out,report,draft,evaluation):
    out=Path(out); out.mkdir(parents=True,exist_ok=True)
    engine.export(report,out)
    (out/'draft_findings.json').write_text(json.dumps(draft,indent=2),encoding='utf-8')
    (out/'evaluation.json').write_text(json.dumps(evaluation,indent=2),encoding='utf-8')
    (out/'dashboard.html').write_text(dashboard.build(report,draft,evaluation),encoding='utf-8')
    ledger=out/'review.sqlite'; store.init(ledger); store.record_run(ledger,report,draft,evaluation)

def initial(out,count,seed,per_control,live=False):
    out=Path(out); out.mkdir(parents=True,exist_ok=True); db=out/'brokerage.sqlite'
    if db.exists(): raise ValueError('Output already contains a brokerage database. Use a new --output folder for a new run, or --serve to resume it.')
    truth=engine.generate(db,count,seed,per_control); report=engine.audit(db); ev=engine.evaluate(report,truth) if report['data_quality']['passed'] else None
    (out/'ground_truth.json').write_text(json.dumps(truth,indent=2),encoding='utf-8')
    draft=claude_agent.offline(report)
    if live and report['data_quality']['passed']:
        try: draft=claude_agent.run_agent(report)
        except Exception as e:
            # Never echo credentials, prompts or raw API errors.
            reason=f'Live Claude unavailable ({type(e).__name__})'+(f': HTTP {e.code}' if hasattr(e,'code') else '')
            if isinstance(e,RuntimeError): reason='Live Claude unavailable: set ANTHROPIC_API_KEY and CLAUDE_MODEL.'
            draft=claude_agent.offline(report,reason); print(reason)
    save_run(out,report,draft,ev); return dict(report=report,draft=draft,evaluation=ev)

def main(argv=None):
    p=argparse.ArgumentParser(description='AgentGuard: synthetic brokerage audit and monitoring')
    p.add_argument('--orders',type=int,default=10000); p.add_argument('--seed',type=int,default=42); p.add_argument('--exceptions-per-control',type=int,default=12); p.add_argument('--live-claude',action='store_true'); p.add_argument('--output','--out',default='output_v3'); p.add_argument('--serve',action='store_true',help='Start local dashboard and monitoring server'); p.add_argument('--port',type=int,default=8765)
    a=p.parse_args(argv); out=Path(a.output)
    try:
        if a.serve:
            from agentguard.server import serve
            if not (out/'brokerage.sqlite').exists(): initial(out,a.orders,a.seed,a.exceptions_per_control,a.live_claude)
            elif a.live_claude: print('Resuming existing run. Use AI agent tab to request a new live analysis.')
            serve(out,a.port); return 0
        x=initial(out,a.orders,a.seed,a.exceptions_per_control,a.live_claude); r=x['report']; d=x['draft']; print(f"{r['source_counts']['orders']:,} orders | {len(r['evidence'])} exception records | {d['mode']}")
        for c,m in zip(r['controls'],x['evaluation'] or [{}]*len(r['controls'])): print(f"{c['id']} {c['name']}: {c['exceptions']}/{c['tested']} {c['unit']} | FP={m.get('fp','n/a')} FN={m.get('fn','n/a')}")
        print(f"Open {(out/'dashboard.html').resolve()} or run python main.py --serve --output {out}")
        return 0 if r['data_quality']['passed'] and (not a.live_claude or d['mode']=='Claude API') else 2
    except (ValueError,OSError) as e: print(f'AgentGuard: {e}',file=sys.stderr); return 2
if __name__=='__main__': sys.exit(main())
