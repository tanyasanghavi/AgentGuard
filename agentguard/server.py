"""Loopback-only demonstration server; no real identity or production security claims."""
import json, threading, time
from http.server import ThreadingHTTPServer, BaseHTTPRequestHandler
from pathlib import Path
from urllib.parse import urlsplit, parse_qs
from . import engine, store, claude_agent, dashboard

class Monitor:
    def __init__(self,out):
        self.out=Path(out); self.db=self.out/'brokerage.sqlite'; self.ledger=self.out/'review.sqlite'; self.lock=threading.RLock(); self.enabled=False; self.remaining=0; self.last=time.monotonic(); self.stop=threading.Event(); store.init(self.ledger)
        # Resume a complete audit even if prior execution was interrupted between append and export.
        with self.lock:
            r=engine.audit(self.db)
            try: x=store.get_run(self.ledger,r['run_id'])
            except ValueError:
                self.save(r,claude_agent.offline(r,'Recovered source snapshot'),None)
    def save(self,r,d,e=None):
        from main import save_run
        save_run(self.out,r,d,e)
    def state(self,run=None):
        with self.lock:
            x=store.get_run(self.ledger,run); return dict(data=x,history=store.history(self.ledger),reviews=store.events(self.ledger,x['report']['run_id']),monitor=self.enabled,ledger_ok=store.verify(self.ledger))
    def batch(self):
        with self.lock:
            latest=store.get_run(self.ledger)['report']; n=latest['source_counts']['orders']
            if not latest['data_quality']['passed']: raise ValueError('Source blocked; cannot append monitoring data')
            if n+100>100000: raise ValueError('Demo cap: 100,000 source orders')
            batch_truth=engine.append_batch(self.db,100,seed=n+42,per_control=1,inject=True); r=engine.audit(self.db)
            # No evaluation for accumulating runs: truth for all historic batches is not used.
            d=claude_agent.offline(r,'Monitoring batch: Claude is opt-in'); self.save(r,d,None); return r['run_id']
    def set_monitor(self,enabled):
        with self.lock:
            self.enabled=enabled; self.remaining=10 if enabled else 0; self.last=time.monotonic()
    def loop(self):
        while not self.stop.wait(1):
            with self.lock:
                if self.enabled and time.monotonic()-self.last>=20:
                    try: self.batch(); self.remaining-=1
                    except Exception as e: print('Monitoring stopped:',type(e).__name__); self.remaining=0
                    self.last=time.monotonic(); self.enabled=self.remaining>0
    def ai(self,run_id):
        with self.lock: x=store.get_run(self.ledger,run_id)
        try: d=claude_agent.run_agent(x['report'])
        except Exception as e: raise ValueError(f'Claude request failed ({type(e).__name__}); check API key, model and credits') from None
        with self.lock:
            store.record_run(self.ledger,x['report'],d,x['evaluation'])
            # Only update latest static snapshot if selected run is still latest.
            if store.get_run(self.ledger)['report']['run_id']==run_id: self.save(x['report'],d,x['evaluation'])
        return d['mode']

def handler_for(monitor,port):
    host=f'127.0.0.1:{port}'
    class Handler(BaseHTTPRequestHandler):
        def log_message(self,*args): pass
        def send(self,status,body,content_type='application/json; charset=utf-8'):
            data=body.encode('utf-8') if isinstance(body,str) else json.dumps(body,ensure_ascii=True).encode()
            self.send_response(status); self.send_header('Content-Type',content_type); self.send_header('Content-Length',str(len(data))); self.send_header('Cache-Control','no-store'); self.send_header('X-Content-Type-Options','nosniff'); self.send_header('X-Frame-Options','DENY'); self.send_header('Referrer-Policy','no-referrer'); self.end_headers(); self.wfile.write(data)
        def safe_host(self): return self.headers.get('Host')==host
        def do_GET(self):
            if not self.safe_host(): self.send(403,{'error':'Loopback host required'}); return
            try:
                u=urlsplit(self.path)
                if u.path=='/':
                    x=monitor.state()['data']; self.send(200,dashboard.build(x['report'],x['draft'],x['evaluation']),'text/html; charset=utf-8')
                elif u.path=='/api/state': self.send(200,monitor.state(parse_qs(u.query).get('run',[None])[0]))
                else: self.send(404,{'error':'Unknown route'})
            except ValueError as e: self.send(400,{'error':str(e)})
            except Exception: self.send(500,{'error':'Internal error; check server'})
        def do_POST(self):
            if not self.safe_host() or self.headers.get('X-AgentGuard')!='local-demo' or self.headers.get('Origin',f'http://{host}')!=f'http://{host}': self.send(403,{'error':'Local same-origin request required'}); return
            try:
                n=int(self.headers.get('Content-Length',0))
                if n<1 or n>32000: raise ValueError('Invalid request size')
                d=json.loads(self.rfile.read(n)); route=urlsplit(self.path).path
                if not isinstance(d,dict): raise ValueError('Expected object')
                if route=='/api/batch': self.send(200,{'run_id':monitor.batch()})
                elif route=='/api/monitor':
                    if type(d.get('enabled')) is not bool: raise ValueError('Expected boolean enabled')
                    monitor.set_monitor(d['enabled']); self.send(200,{'enabled':monitor.enabled})
                elif route=='/api/review':
                    with monitor.lock: digest=store.review(monitor.ledger,**{k:d.get(k) for k in ('run_id','evidence_id','status','reviewer','note')})
                    self.send(200,{'event_hash':digest})
                elif route=='/api/ai': self.send(200,{'mode':monitor.ai(d.get('run_id'))})
                else: self.send(404,{'error':'Unknown route'})
            except (ValueError,TypeError,KeyError) as e: self.send(400,{'error':str(e)})
            except Exception: self.send(500,{'error':'Internal error; check server'})
    return Handler

def serve(out,port=8765):
    monitor=Monitor(out); server=ThreadingHTTPServer(('127.0.0.1',port),handler_for(monitor,port)); thread=threading.Thread(target=monitor.loop,daemon=True); thread.start()
    print(f'AgentGuard local dashboard: http://127.0.0.1:{port}',flush=True); print('Monitoring is off by default. Press Ctrl+C to stop.',flush=True)
    try: server.serve_forever()
    except KeyboardInterrupt: pass
    finally: monitor.stop.set(); server.server_close(); thread.join(timeout=3)
