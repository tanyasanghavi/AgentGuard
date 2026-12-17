"""Local demonstration review ledger; separate from immutable source data."""
import json, sqlite3, hashlib
from contextlib import closing
from datetime import datetime, timezone
from pathlib import Path
STATES={'Pending','Investigating','Confirmed','Dismissed','Escalated','Resolved'}
TRANSITIONS={'Pending':{'Investigating','Confirmed','Dismissed','Escalated'},'Investigating':{'Confirmed','Dismissed','Escalated'},'Confirmed':{'Escalated','Resolved'},'Escalated':{'Investigating','Confirmed','Resolved'},'Dismissed':{'Investigating'},'Resolved':{'Investigating'}}
def now(): return datetime.now(timezone.utc).isoformat()
def connect(path):
    con=sqlite3.connect(path); con.row_factory=sqlite3.Row; return con

def init(path):
    with closing(connect(path)) as c,c:
        c.executescript('''CREATE TABLE IF NOT EXISTS runs(run_id TEXT PRIMARY KEY,created TEXT NOT NULL,report TEXT NOT NULL,draft TEXT NOT NULL,evaluation TEXT);
        CREATE TABLE IF NOT EXISTS reviews(id INTEGER PRIMARY KEY AUTOINCREMENT,run_id TEXT NOT NULL,evidence_id TEXT NOT NULL,status TEXT NOT NULL,reviewer TEXT NOT NULL,note TEXT NOT NULL,created TEXT NOT NULL,previous_hash TEXT NOT NULL,event_hash TEXT NOT NULL);
        CREATE INDEX IF NOT EXISTS idx_reviews ON reviews(run_id,evidence_id,id);''')

def record_run(path,report,draft,evaluation=None):
    with closing(connect(path)) as c,c:
        c.execute('INSERT INTO runs VALUES(?,?,?,?,?) ON CONFLICT(run_id) DO UPDATE SET draft=excluded.draft,evaluation=COALESCE(excluded.evaluation,runs.evaluation)',(report['run_id'],now(),json.dumps(report),json.dumps(draft),json.dumps(evaluation) if evaluation is not None else None))

def get_run(path,run_id=None):
    with closing(connect(path)) as c:
        row=c.execute('SELECT * FROM runs WHERE run_id=?',(run_id,)).fetchone() if run_id else c.execute('SELECT * FROM runs ORDER BY rowid DESC LIMIT 1').fetchone()
        if not row: raise ValueError('No matching run')
        return dict(report=json.loads(row['report']),draft=json.loads(row['draft']),evaluation=json.loads(row['evaluation'] or 'null'),created=row['created'])

def history(path):
    with closing(connect(path)) as c:
        result=[]; prev=set()
        for row in c.execute('SELECT * FROM runs ORDER BY rowid'):
            r=json.loads(row['report']); ids={e['evidence_id'] for e in r['evidence']}; passed=r['data_quality']['passed']; new=ids-prev if passed else set()
            result.append(dict(run_id=r['run_id'],created=row['created'],orders=r['source_counts']['orders'],exceptions=len(ids) if passed else None,new_exceptions=len(new) if passed else None,passed=passed,controls={x['id']:x['exceptions'] for x in r['controls']}))
            if passed: prev=ids
        return result

def events(path,run_id):
    with closing(connect(path)) as c: return [dict(r) for r in c.execute('SELECT * FROM reviews WHERE run_id=? ORDER BY id',(run_id,))]

def review(path,run_id,evidence_id,status,reviewer,note):
    if not all(isinstance(x,str) for x in (run_id,evidence_id,status,reviewer,note)): raise ValueError('Review fields must be text')
    reviewer=reviewer.strip(); note=note.strip()
    if status not in STATES or not reviewer or len(reviewer)>100 or not note or len(note)>2000: raise ValueError('Provide valid status, reviewer and review rationale')
    with closing(connect(path)) as c,c:
        c.execute('BEGIN IMMEDIATE'); row=c.execute('SELECT report FROM runs WHERE run_id=?',(run_id,)).fetchone()
        if not row or evidence_id not in {e['evidence_id'] for e in json.loads(row['report'])['evidence']}: raise ValueError('Unknown evidence for run')
        prior=c.execute('SELECT status FROM reviews WHERE run_id=? AND evidence_id=? ORDER BY id DESC LIMIT 1',(run_id,evidence_id)).fetchone(); old=prior[0] if prior else 'Pending'
        if status not in TRANSITIONS[old]: raise ValueError(f'Invalid transition: {old} to {status}')
        tail=c.execute('SELECT event_hash FROM reviews ORDER BY id DESC LIMIT 1').fetchone(); prev=tail[0] if tail else 'GENESIS'
        vals=(run_id,evidence_id,status,reviewer,note,now(),prev); digest=hashlib.sha256(json.dumps(vals,ensure_ascii=False,separators=(',',':')).encode()).hexdigest()
        c.execute('INSERT INTO reviews(run_id,evidence_id,status,reviewer,note,created,previous_hash,event_hash) VALUES(?,?,?,?,?,?,?,?)',(*vals,digest))
        return digest

def verify(path):
    with closing(connect(path)) as c:
        prev='GENESIS'
        for row in c.execute('SELECT * FROM reviews ORDER BY id'):
            vals=tuple(row[k] for k in ('run_id','evidence_id','status','reviewer','note','created','previous_hash'))
            if vals[-1]!=prev or hashlib.sha256(json.dumps(vals,ensure_ascii=False,separators=(',',':')).encode()).hexdigest()!=row['event_hash']: return False
            prev=row['event_hash']
        return True
