"""Deterministic, read-only brokerage audit tests over synthetic data."""
import csv, hashlib, json, random, sqlite3, re
from contextlib import closing
from datetime import datetime, timedelta, timezone
from pathlib import Path

VERSION = '3.0.0'
SCHEMA = '''
CREATE TABLE authorizations(auth_id TEXT PRIMARY KEY, account_id TEXT NOT NULL, agent_id TEXT NOT NULL, granted_at TEXT NOT NULL, revoked_at TEXT);
CREATE TABLE orders(order_id TEXT PRIMARY KEY, account_id TEXT NOT NULL, agent_id TEXT NOT NULL, auth_id TEXT, submitted_at TEXT NOT NULL, status TEXT NOT NULL CHECK(status IN ('FILLED','REJECTED','CANCELLED')), qty INTEGER NOT NULL, post_position_bps INTEGER NOT NULL, post_sector_bps INTEGER NOT NULL, symbol TEXT NOT NULL, sector TEXT NOT NULL, price_cents INTEGER NOT NULL);
CREATE TABLE executions(exec_id TEXT PRIMARY KEY, order_id TEXT NOT NULL REFERENCES orders(order_id), executed_at TEXT NOT NULL, qty INTEGER NOT NULL, source_fill_id TEXT NOT NULL);
CREATE TABLE holdings(order_id TEXT NOT NULL REFERENCES orders(order_id), symbol TEXT NOT NULL, sector TEXT NOT NULL, qty INTEGER NOT NULL, price_cents INTEGER NOT NULL, PRIMARY KEY(order_id,symbol));
CREATE INDEX idx_exec_order ON executions(order_id);
CREATE INDEX idx_exec_fill ON executions(source_fill_id);
CREATE INDEX idx_orders_account_time ON orders(account_id,submitted_at);
'''
# Each holding snapshot is pre-trade; buys move cash to the target security.
EXPOSURE = '''WITH h AS (
 SELECT o.order_id, SUM(h.qty*h.price_cents) AS total,
 SUM(CASE WHEN h.symbol=o.symbol THEN h.qty*h.price_cents ELSE 0 END) AS position,
 SUM(CASE WHEN h.sector=o.sector THEN h.qty*h.price_cents ELSE 0 END) AS sector_value,
 SUM(CASE WHEN h.symbol='CASH' THEN h.qty*h.price_cents ELSE 0 END) AS cash
 FROM orders o JOIN holdings h USING(order_id) GROUP BY o.order_id
), f AS (SELECT DISTINCT order_id FROM executions)
SELECT o.order_id,h.total,h.position+o.qty*o.price_cents AS projected_position,
 h.sector_value+o.qty*o.price_cents AS projected_sector,h.cash,o.qty*o.price_cents AS trade_value
 FROM orders o JOIN h USING(order_id) JOIN f USING(order_id)'''
VELOCITY = '''WITH bursts AS (
 SELECT o.order_id,o.account_id,o.submitted_at,COUNT(*) AS n
 FROM orders o JOIN orders p ON p.account_id=o.account_id AND p.submitted_at>=o.submitted_at
 AND p.submitted_at<=strftime('%Y-%m-%dT%H:%M:%S+00:00',o.submitted_at,'+10 minutes')
 GROUP BY o.order_id,o.account_id,o.submitted_at HAVING COUNT(*)>=8
), ranked AS (SELECT *,ROW_NUMBER() OVER(PARTITION BY account_id ORDER BY submitted_at,order_id) AS rn FROM bursts)
 SELECT order_id,'At least 8 orders in a 10-minute window; investigate activity' AS reason FROM ranked WHERE rn=1 ORDER BY order_id'''
def ctl(id,name,risk,severity,criterion,population,sql,recommendation,unit='orders'):
    return dict(id=id,name=name,risk=risk,severity=severity,criterion=criterion,population=population,sql=sql,recommendation=recommendation,unit=unit)
EXEC_POP='SELECT DISTINCT order_id FROM executions'
CONTROLS=[
 ctl('C01','Agent authorization','Trades outside delegated authority','High','Each execution requires valid account and agent authorization at execution time.',EXEC_POP,"""SELECT DISTINCT o.order_id,'Authorization missing, mismatched or invalid at execution' AS reason FROM orders o JOIN executions e USING(order_id) LEFT JOIN authorizations a ON a.auth_id=o.auth_id WHERE a.auth_id IS NULL OR a.account_id<>o.account_id OR a.agent_id<>o.agent_id OR e.executed_at<a.granted_at OR (a.revoked_at IS NOT NULL AND e.executed_at>=a.revoked_at) ORDER BY o.order_id""",'Trace permission checks and revocation events.'),
 ctl('C02','Exposure limits','Portfolio concentration','High','Projected buy position <= 1500 bps and sector <= 4000 bps, independently recomputed from pre-trade holdings, order quantity and price.',EXEC_POP,"SELECT order_id,'Recomputed projected exposure exceeds fictional policy' AS reason FROM ("+EXPOSURE+") WHERE projected_position*10000>total*1500 OR projected_sector*10000>total*4000 ORDER BY order_id",'Reperform valuation and investigate risk-gate decisions.'),
 ctl('C03','Execution uniqueness','Duplicate source fills','High','A source fill identifier must appear only once globally; distinct partial fills are allowed.',EXEC_POP,"""SELECT DISTINCT order_id,'Repeated source fill identifier' AS reason FROM executions WHERE source_fill_id IN (SELECT source_fill_id FROM executions GROUP BY source_fill_id HAVING COUNT(*)>1) ORDER BY order_id""",'Reconcile source fill identifiers and investigate idempotency.'),
 ctl('C04','Order reconciliation','Incomplete or inaccurate execution records','Medium','A filled order has raw execution quantities summing to its requested quantity; duplicate records can also trigger this test.',"SELECT order_id FROM orders WHERE status='FILLED'","""SELECT o.order_id,'Filled order quantity does not reconcile' AS reason FROM orders o LEFT JOIN executions e USING(order_id) WHERE o.status='FILLED' GROUP BY o.order_id,o.qty HAVING COALESCE(SUM(e.qty),0)<>o.qty ORDER BY o.order_id""",'Trace order and execution feeds; investigate missing or repeated records.'),
 ctl('C05','Rejection enforcement','Safeguard bypass','High','Rejected orders have no executions; cancelled orders are excluded because they may have valid prior fills.',"SELECT order_id FROM orders WHERE status='REJECTED'","""SELECT DISTINCT o.order_id,'Rejected order has execution evidence' AS reason FROM orders o JOIN executions e USING(order_id) WHERE o.status='REJECTED' ORDER BY o.order_id""",'Verify rejection timing and routing safeguards.'),
 ctl('C06','Order velocity','Unusual order activity','Medium','Flag one earliest qualifying window per account with at least 8 orders in 10 minutes; a triage signal, not proof of financial crime.',"SELECT DISTINCT account_id FROM orders",VELOCITY,'Review activity context and refer for investigation if warranted.','accounts'),
 ctl('C07','Cash sufficiency','Insufficient buying power','High','Projected buy notional must not exceed pre-trade cash in this cash-only simulation.',EXEC_POP,"SELECT order_id,'Projected buy exceeds snapshot cash' AS reason FROM ("+EXPOSURE+") WHERE trade_value>cash ORDER BY order_id",'Reconcile cash and investigate buying-power checks.'),
]

def connect(path,readonly=False):
    con=sqlite3.connect(Path(path).resolve().as_uri()+'?mode=ro',uri=True) if readonly else sqlite3.connect(path)
    con.row_factory=sqlite3.Row
    return con

def _batch(con,count,seed,per_control,start,prefix='',inject=True):
    rng=random.Random(seed); kinds=['C01','C02','C03','C04','C05','C07']
    if per_control<0 or count<max(1,(len(kinds)+8)*per_control): raise ValueError('Population too small for seeded cases')
    chosen=rng.sample(range(count),len(kinds)*per_control+8*per_control) if inject else []
    cases={i:kinds[j//per_control] for j,i in enumerate(chosen[:len(kinds)*per_control])} if per_control else {}
    bursts={i:(j//8,j%8) for j,i in enumerate(chosen[len(kinds)*per_control:])}
    truth={c['id']:set() for c in CONTROLS}
    for i in range(count):
        oid=f'{prefix}ORD-{i+1:06d}'; aid=f'{prefix}AUTH-{i+1:06d}'; account=f'ACCT-{i%250+1:04d}'; agent=f'AGENT-{i%20+1:03d}'
        ts=start+timedelta(minutes=i); kind=cases.get(i)
        if i in bursts:
            g,j=bursts[i]; account=f'{prefix}BURST-{g:04d}'; ts=start+timedelta(seconds=j*30)
            if j==0: truth['C06'].add(oid)
        et=ts+timedelta(seconds=5); status='REJECTED' if kind=='C05' or (not kind and rng.random()<.10) else 'FILLED'
        qty=rng.randint(2,100); price=100; pos=rng.randint(100,1500); sector=rng.randint(1500,4000)
        if kind=='C02': pos=rng.randint(1501,2000); sector=max(sector,pos)
        if kind=='C07': cash=qty-1
        else: cash=5000
        # Snapshot holdings in units priced at 100 cents, sum=10,000 units.
        target=pos-qty; peers=sector-pos; other=10000-target-peers-cash
        revoked=ts+timedelta(seconds=2) if kind=='C01' else None
        con.execute('INSERT INTO authorizations VALUES (?,?,?,?,?)',(aid,account,agent,(ts-timedelta(days=1)).isoformat(),revoked.isoformat() if revoked else None))
        con.execute('INSERT INTO orders VALUES (?,?,?,?,?,?,?,?,?,?,?,?)',(oid,account,agent,aid,ts.isoformat(),status,qty,pos,sector,'ALFA','TECH',price))
        con.executemany('INSERT INTO holdings VALUES (?,?,?,?,?)',[(oid,'ALFA','TECH',target,100),(oid,'BETA','TECH',peers,100),(oid,'GAMMA','OTHER',other,100),(oid,'CASH','CASH',cash,100)])
        if status=='FILLED' or kind=='C05':
            if kind=='C03':
                con.executemany('INSERT INTO executions VALUES (?,?,?,?,?)',[(oid+'-E1',oid,et.isoformat(),qty,oid+'-F1'),(oid+'-E2',oid,et.isoformat(),qty,oid+'-F1')]); truth['C04'].add(oid)
            elif kind!='C04':
                if kind is None and rng.random()<.30:
                    first=rng.randint(1,qty-1)
                    con.executemany('INSERT INTO executions VALUES (?,?,?,?,?)',[(oid+'-E1',oid,et.isoformat(),first,oid+'-F1'),(oid+'-E2',oid,et.isoformat(),qty-first,oid+'-F2')])
                else: con.execute('INSERT INTO executions VALUES (?,?,?,?,?)',(oid+'-E1',oid,et.isoformat(),qty,oid+'-F1'))
        if kind: truth[kind].add(oid)
    return {k:sorted(v) for k,v in truth.items()}

def generate(path,count=10000,seed=42,per_control=12):
    path=Path(path); path.parent.mkdir(parents=True,exist_ok=True)
    if path.exists(): path.unlink()
    with closing(connect(path)) as con, con:
        con.executescript(SCHEMA); con.execute('PRAGMA foreign_keys=ON')
        return _batch(con,count,seed,per_control,datetime(2026,11,1,tzinfo=timezone.utc))

def append_batch(path,count=100,seed=42,per_control=1,inject=True):
    with closing(connect(path)) as con, con:
        con.execute('PRAGMA foreign_keys=ON'); con.execute('BEGIN IMMEDIATE')
        last=con.execute('SELECT MAX(submitted_at),COUNT(*) FROM orders').fetchone()
        start=datetime.fromisoformat(last[0])+timedelta(minutes=11) if last[0] else datetime(2026,11,1,tzinfo=timezone.utc)
        return _batch(con,count,seed,per_control,start,prefix=f'B{last[1]:08d}-',inject=inject)

STAMP=re.compile(r'^\d{4}-\d{2}-\d{2}T\d{2}:\d{2}:\d{2}\+00:00$')
def valid_stamp(v):
    try: return bool(isinstance(v,str) and STAMP.fullmatch(v) and datetime.fromisoformat(v).utcoffset()==timedelta(0))
    except ValueError: return False

def audit(path):
    path=Path(path)
    with closing(connect(path,True)) as con:
        con.execute('PRAGMA query_only=ON'); con.execute('BEGIN')
        digest=hashlib.sha256(path.read_bytes()).hexdigest()
        con.create_function('valid_stamp',1,valid_stamp,deterministic=True)
        scalar=lambda q: con.execute(q).fetchone()[0]
        integrity=scalar('PRAGMA integrity_check')
        counts={t:scalar(f'SELECT COUNT(*) FROM {t}') for t in ('orders','executions','authorizations','holdings')}
        orphans=scalar('SELECT COUNT(*) FROM executions e LEFT JOIN orders o USING(order_id) WHERE o.order_id IS NULL')+scalar('SELECT COUNT(*) FROM holdings h LEFT JOIN orders o USING(order_id) WHERE o.order_id IS NULL')
        invalid=scalar("SELECT COUNT(*) FROM orders WHERE typeof(qty)<>'integer' OR qty<=0 OR qty>100000000 OR typeof(price_cents)<>'integer' OR price_cents<=0 OR price_cents>100000000 OR NOT valid_stamp(submitted_at) OR typeof(post_position_bps)<>'integer' OR typeof(post_sector_bps)<>'integer' OR post_position_bps NOT BETWEEN 0 AND 10000 OR post_sector_bps NOT BETWEEN 0 AND 10000 OR symbol='CASH' OR sector='CASH' OR trim(symbol)='' OR trim(sector)='' OR trim(account_id)='' OR trim(agent_id)=''")
        invalid+=scalar("SELECT COUNT(*) FROM executions WHERE typeof(qty)<>'integer' OR qty<=0 OR qty>100000000 OR NOT valid_stamp(executed_at) OR trim(source_fill_id)=''")
        invalid+=scalar("SELECT COUNT(*) FROM authorizations WHERE NOT valid_stamp(granted_at) OR (revoked_at IS NOT NULL AND (NOT valid_stamp(revoked_at) OR revoked_at<granted_at))")
        invalid+=scalar("SELECT COUNT(*) FROM holdings WHERE typeof(qty)<>'integer' OR qty<0 OR qty>10000000 OR typeof(price_cents)<>'integer' OR price_cents<=0 OR price_cents>10000000 OR trim(symbol)='' OR trim(sector)='' OR (symbol='CASH')<>(sector='CASH')")
        early=scalar('SELECT COUNT(*) FROM executions e JOIN orders o USING(order_id) WHERE e.executed_at<o.submitted_at')
        missing=scalar("""SELECT COUNT(*) FROM orders o LEFT JOIN (SELECT order_id,SUM(qty*price_cents) total, SUM(symbol='CASH') cash FROM holdings GROUP BY order_id) h USING(order_id) WHERE h.total IS NULL OR h.total<=0 OR h.total>900000000000000 OR o.qty*o.price_cents>900000000000000-h.total OR h.cash<>1 OR EXISTS(SELECT 1 FROM holdings z WHERE z.order_id=o.order_id AND z.symbol=o.symbol AND z.sector<>o.sector)""")
        quality=dict(integrity=integrity,orphan_records=orphans,invalid_values=invalid,execution_before_submission=early,invalid_holdings_snapshots=missing,empty_population=not counts['orders'])
        quality['passed']=integrity=='ok' and not any((orphans,invalid,early,missing,quality['empty_population']))
        scope=dict(con.execute('SELECT MIN(submitted_at) start,MAX(submitted_at) end FROM orders').fetchone())
        controls=[]; evidence=[]
        for c in CONTROLS:
            n=scalar('SELECT COUNT(*) FROM ('+c['population']+')') if quality['passed'] else 0
            rows=con.execute(c['sql']).fetchall() if quality['passed'] else []
            ev=[]
            for row in rows:
                oid=row['order_id']; order=dict(con.execute('SELECT * FROM orders WHERE order_id=?',(oid,)).fetchone()); a=con.execute('SELECT * FROM authorizations WHERE auth_id=?',(order['auth_id'],)).fetchone()
                fills=[dict(r) for r in con.execute('SELECT * FROM executions WHERE order_id=? ORDER BY exec_id',(oid,))]
                holdings=[dict(r) for r in con.execute('SELECT * FROM holdings WHERE order_id=? ORDER BY symbol',(oid,))]
                facts={'requested_qty':order['qty'],'raw_executed_qty':sum(f['qty'] for f in fills),'fill_count':len(fills)}
                context={}
                if c['id'] in ('C02','C07'):
                    total=sum(h['qty']*h['price_cents'] for h in holdings); buy=order['qty']*order['price_cents']; pos=sum(h['qty']*h['price_cents'] for h in holdings if h['symbol']==order['symbol'])+buy; sec=sum(h['qty']*h['price_cents'] for h in holdings if h['sector']==order['sector'])+buy
                    facts.update(portfolio_cents=total,projected_position_bps=round(pos*10000/total,4),projected_sector_bps=round(sec*10000/total,4),cash_cents=sum(h['qty']*h['price_cents'] for h in holdings if h['symbol']=='CASH'),buy_notional_cents=buy)
                    context['holdings']=holdings
                if c['id']=='C01' and a and a['revoked_at'] and fills:
                    facts['seconds_after_revocation']=(datetime.fromisoformat(fills[0]['executed_at'])-datetime.fromisoformat(a['revoked_at'])).total_seconds()
                if c['id']=='C03':
                    ids=[f['source_fill_id'] for f in fills]; context['related_source_fills']=[dict(r) for fid in sorted(set(ids)) for r in con.execute('SELECT * FROM executions WHERE source_fill_id=? ORDER BY exec_id',(fid,))]; facts['repeated_source_fill_count']=len({fid for fid in ids if sum(r['source_fill_id']==fid for r in context['related_source_fills'])>1})
                if c['id']=='C06':
                    end=(datetime.fromisoformat(order['submitted_at'])+timedelta(minutes=10)).isoformat(); context['window_orders']=[dict(r) for r in con.execute('SELECT order_id,submitted_at,status FROM orders WHERE account_id=? AND submitted_at BETWEEN ? AND ? ORDER BY submitted_at,order_id',(order['account_id'],order['submitted_at'],end))]; facts['orders_in_window']=len(context['window_orders'])
                ev.append(dict(evidence_id=c['id']+':'+oid,control_id=c['id'],order_id=oid,reason=row['reason'],order=order,authorization=dict(a) if a else None,executions=fills,facts=facts,context=context))
            evidence.extend(ev); controls.append({**c,'tested':n,'exceptions':len(ev),'exception_rate':round(len(ev)*100/n,4) if n else None,'status':'Not tested - source data quality failed' if not quality['passed'] else ('Exceptions identified' if ev else ('No exceptions observed' if n else 'Not tested')),'evidence_ids':[e['evidence_id'] for e in ev]})
        return dict(version=VERSION,run_id=digest[:16]+'-'+VERSION,dataset_sha256=digest,scope=scope,source_counts=counts,data_quality=quality,controls=controls,evidence=evidence,unique_affected_orders=len({e['order_id'] for e in evidence if e['control_id']!='C06'}),review_status='Pending human review' if quality['passed'] else 'Blocked',simulation=True)

def evaluate(report,truth):
    if not report['data_quality']['passed']: raise ValueError('Audit blocked')
    rows=[]
    for c in report['controls']:
        actual={e['order_id'] for e in report['evidence'] if e['control_id']==c['id']}; expected=set(truth[c['id']]); tp=len(actual&expected); fp=len(actual-expected); fn=len(expected-actual)
        rows.append(dict(control_id=c['id'],tp=tp,fp=fp,fn=fn,precision=tp/(tp+fp) if tp+fp else None,recall=tp/(tp+fn) if tp+fn else None))
    return rows

def export(report,directory):
    directory=Path(directory); directory.mkdir(parents=True,exist_ok=True)
    (directory/'audit_report.json').write_text(json.dumps(report,indent=2),encoding='utf-8')
    with (directory/'exceptions.csv').open('w',newline='',encoding='utf-8') as f:
        fields=['evidence_id','control_id','order_id','reason','order','authorization','executions','facts','context']; w=csv.DictWriter(f,fieldnames=fields); w.writeheader()
        for e in report['evidence']: w.writerow({k:json.dumps(v) if isinstance(v,(dict,list)) else v for k,v in e.items()})
    lines=['# AgentGuard | Audit workpaper','Synthetic data — draft for human review.',f"Run: {report['run_id']}",f"Source SHA-256: {report['dataset_sha256']}",f"Data quality: {report['data_quality']}", 'Fictional criteria. No assurance over real-world controls or source completeness.']
    sql_dir=directory/'sql'; sql_dir.mkdir(exist_ok=True)
    for c in report['controls']:
        lines.extend([f"## {c['id']} {c['name']}",f"Risk: {c['risk']}",f"Criteria: {c['criterion']}",f"Population SQL: `{c['population']}`",f"Test SQL: `{c['sql']}`",f"Result: {c['status']}; {c['exceptions']} exception records / {c['tested']} {c['unit']} tested",f"Evidence IDs: {', '.join(c['evidence_ids']) or 'None'}",f"Follow-up: {c['recommendation']}",'Review: pending; cause and impact not established.'])
        (sql_dir/(c['id']+'.sql')).write_text('-- '+c['criterion']+'\n'+c['sql']+';\n',encoding='utf-8')
    (directory/'workpaper.md').write_text('\n\n'.join(lines),encoding='utf-8')
