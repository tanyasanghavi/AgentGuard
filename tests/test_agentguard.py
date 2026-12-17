import hashlib,json,sqlite3,tempfile,unittest
from contextlib import closing
from pathlib import Path
from agentguard import engine as e,claude_agent as ca,store,dashboard
from agentguard.server import Monitor
from main import initial

class AuditTests(unittest.TestCase):
    def setUp(self):
        self.temp=tempfile.TemporaryDirectory(); self.addCleanup(self.temp.cleanup); self.path=Path(self.temp.name)/'test.sqlite'; self.truth=e.generate(self.path,1000,42,3); self.r=e.audit(self.path)
    def edit(self,sql,args=()):
        with closing(sqlite3.connect(self.path)) as c,c: c.execute(sql,args)
    def test_all_seeded_exceptions(self):
        rows=e.evaluate(self.r,self.truth); self.assertEqual(sum(x['tp'] for x in rows),24); self.assertTrue(all(x['fp']==x['fn']==0 for x in rows))
    def test_other_seeds(self):
        for seed in (1,2,99):
            truth=e.generate(self.path,1000,seed,3); self.assertTrue(all(m['fp']==m['fn']==0 for m in e.evaluate(e.audit(self.path),truth)))
    def test_partial_fills_allowed(self):
        with closing(e.connect(self.path,True)) as c:
            rows=c.execute('SELECT order_id FROM executions GROUP BY order_id HAVING COUNT(*)=2 AND COUNT(DISTINCT source_fill_id)=2').fetchall()
        self.assertGreater(len(rows),0); self.assertTrue(set(x[0] for x in rows).isdisjoint(self.truth['C03'])); self.assertTrue(set(x[0] for x in rows).isdisjoint(self.truth['C04']))
    def test_duplicate_and_reconciliation_overlap(self):
        self.assertTrue(set(self.truth['C03'])<=set(self.truth['C04'])); self.assertEqual(len(self.truth['C04']),6)
    def test_boundary_is_allowed_and_above_is_not(self):
        # Change independent holdings while preserving the denominator.
        with closing(e.connect(self.path)) as c,c:
            oid=c.execute("SELECT order_id FROM orders WHERE status='FILLED' AND post_position_bps<=1500 AND order_id IN (SELECT order_id FROM executions) LIMIT 1").fetchone()[0]
            qty=c.execute('SELECT qty FROM orders WHERE order_id=?',(oid,)).fetchone()[0]
            c.execute("UPDATE holdings SET qty=CASE symbol WHEN 'ALFA' THEN ? WHEN 'BETA' THEN 2500 WHEN 'GAMMA' THEN ? ELSE 5000 END WHERE order_id=?",(1500-qty,1000+qty,oid))
        self.assertNotIn(oid,[x['order_id'] for x in e.audit(self.path)['evidence'] if x['control_id']=='C02'])
        with closing(e.connect(self.path)) as c,c:
            c.execute("UPDATE holdings SET qty=qty+1 WHERE order_id=? AND symbol='ALFA'",(oid,)); c.execute("UPDATE holdings SET qty=qty-1 WHERE order_id=? AND symbol='GAMMA'",(oid,))
        self.assertIn(oid,[x['order_id'] for x in e.audit(self.path)['evidence'] if x['control_id']=='C02'])
    def test_supplied_exposure_not_trusted(self):
        before=self.truth['C02']; self.edit('UPDATE orders SET post_position_bps=0,post_sector_bps=0'); self.assertEqual(before,[x['order_id'] for x in e.audit(self.path)['evidence'] if x['control_id']=='C02'])
    def assert_blocked(self):
        r=e.audit(self.path); self.assertFalse(r['data_quality']['passed']); self.assertEqual(r['evidence'],[]); self.assertTrue(all(c['tested']==0 and c['exception_rate'] is None for c in r['controls']))
        with self.assertRaises(ValueError): e.evaluate(r,self.truth)
        with self.assertRaises(ValueError): ca.run_agent(r,lambda _:self.fail('AI must not be called'))
    def test_bad_source_quality_blocks_agent(self):
        self.edit('UPDATE orders SET qty=0 WHERE order_id=(SELECT MIN(order_id) FROM orders)'); self.assert_blocked()
    def test_bad_timestamp(self):
        self.edit("UPDATE orders SET submitted_at='2026-11-01T00:00:00-05:00' WHERE order_id=(SELECT MIN(order_id) FROM orders)"); self.assert_blocked()
    def test_impossible_timestamp(self):
        self.edit("UPDATE orders SET submitted_at='2026-02-30T00:00:00+00:00' WHERE order_id=(SELECT MIN(order_id) FROM orders)"); self.assert_blocked()
    def test_missing_holdings(self):
        self.edit("DELETE FROM holdings WHERE order_id=(SELECT MIN(order_id) FROM orders) AND symbol='CASH'"); self.assert_blocked()
    def test_orphan(self):
        self.edit("INSERT INTO executions VALUES('bad','missing','2026-11-01T00:00:05+00:00',1,'bad')"); self.assert_blocked()
    def test_source_unchanged(self):
        before=self.path.read_bytes(); e.audit(self.path); self.assertEqual(before,self.path.read_bytes()); self.assertEqual(hashlib.sha256(before).hexdigest(),self.r['dataset_sha256'])
    def test_index_exists(self):
        with closing(e.connect(self.path,True)) as c: self.assertTrue({'idx_exec_fill','idx_exec_order','idx_orders_account_time'}<={x[0] for x in c.execute("SELECT name FROM sqlite_master WHERE type='index'")})
    def test_velocity_evidence(self):
        for x in self.r['evidence']:
            if x['control_id']=='C06': self.assertGreaterEqual(x['facts']['orders_in_window'],8); self.assertEqual(len(x['context']['window_orders']),x['facts']['orders_in_window'])
    def test_exports_and_dashboard(self):
        p=Path(self.temp.name)/'out'; e.export(self.r,p); html=dashboard.build(self.r,ca.offline(self.r),e.evaluate(self.r,self.truth)); self.assertIn('Synthetic transaction feed',html); self.assertIn('Review ledger',html); self.assertTrue((p/'sql/C07.sql').exists()); self.assertTrue((p/'workpaper.md').exists())
    def good_findings(self):
        seen={c['id']:set(c['evidence_ids']) for c in self.r['controls']}; findings=[]
        for c in self.r['controls']:
            ev=next(x for x in self.r['evidence'] if x['control_id']==c['id']); k=next(iter(ev['facts'])); findings.append(dict(control_id=c['id'],exception_count=c['exceptions'],evidence_ids=[ev['evidence_id']],claims=[dict(evidence_id=ev['evidence_id'],fact=k,value=ev['facts'][k])],hypothesis='Tentative cause unverified.',recommendation='Human reviewer should inspect source records.'))
        return findings,seen
    def test_validator_rejects_hallucinated_counts_ids_claims(self):
        f,s=self.good_findings(); self.assertEqual(ca.validate(f,self.r,s),[]); f[0]['exception_count']+=1; f[1]['evidence_ids']=['fake']; f[2]['claims'][0]['value']+=1; self.assertGreaterEqual(len(ca.validate(f,self.r,s)),3)
    def test_validator_requires_complete_coverage_and_retrieval(self):
        f,s=self.good_findings(); self.assertTrue(ca.validate(f[:-1],self.r,s)); s.pop('C01'); self.assertTrue(ca.validate(f,self.r,s))
    def test_mock_tool_loop_with_correction(self):
        f,s=self.good_findings(); step=0
        def post(body):
            nonlocal step; step+=1
            def call(name,args,i): return dict(type='tool_use',id=f't{step}-{i}',name=name,input=args)
            if step==1: return dict(content=[call('list_controls',{},0),*[call('get_evidence',{'control_id':c['id']},i+1) for i,c in enumerate(self.r['controls'])]])
            bad=json.loads(json.dumps(f)); bad[0]['claims'][0]['value']+=1
            return dict(content=[call('submit_findings',{'findings':bad if step==2 else f},0)])
        r=ca.run_agent(self.r,post); self.assertTrue(r['validated']); self.assertEqual(r['mode'],'Mock Claude transport'); self.assertEqual(step,3); self.assertTrue(any(x['status']=='Rejected' for x in r['trace']))
    def test_unapproved_tool(self):
        r=ca.run_agent(self.r,lambda _:dict(content=[dict(type='tool_use',id='t',name='execute_sql',input={})]),rounds=1); self.assertFalse(r['validated']); self.assertEqual(r['trace'][0]['status'],'Rejected')
    def test_clean_no_exception_run(self):
        t=e.generate(self.path,1000,12,0); r=e.audit(self.path); self.assertEqual(r['evidence'],[]); self.assertTrue(r['data_quality']['passed']); self.assertTrue(all(x['fp']==x['fn']==0 for x in e.evaluate(r,t)))

class MonitoringReviewTests(unittest.TestCase):
    def setUp(self):
        self.temp=tempfile.TemporaryDirectory(); self.addCleanup(self.temp.cleanup); self.out=Path(self.temp.name); initial(self.out,1000,42,3); self.m=Monitor(self.out)
    def test_append_monitoring_and_history(self):
        first=self.m.state()['data']['report']; self.m.batch(); x=self.m.state(); r=x['data']['report']; self.assertEqual(r['source_counts']['orders'],1100); self.assertEqual(len(r['evidence']),32); self.assertEqual(x['history'][-1]['new_exceptions'],8); self.assertEqual(len(x['history']),2); self.assertEqual(self.m.state(first['run_id'])['data']['report']['source_counts']['orders'],1000); self.assertEqual(x['data']['draft']['mode'],'Offline deterministic template (not Claude)')
    def test_persistent_reviews_and_unchanged_source(self):
        r=self.m.state()['data']['report']; eid=r['evidence'][0]['evidence_id']; before=self.m.db.read_bytes(); store.review(self.m.ledger,r['run_id'],eid,'Investigating','Test reviewer','Investigate timing'); store.review(self.m.ledger,r['run_id'],eid,'Confirmed','Test reviewer','Synthetic exception verified'); self.assertEqual(before,self.m.db.read_bytes()); self.assertEqual(len(Monitor(self.out).state()['reviews']),2); self.assertTrue(store.verify(self.m.ledger))
    def test_invalid_review_transition(self):
        r=self.m.state()['data']['report']; eid=r['evidence'][0]['evidence_id'];
        with self.assertRaises(ValueError): store.review(self.m.ledger,r['run_id'],eid,'Resolved','Tester','Cannot resolve from pending')
    def test_review_ledger_tamper_detected(self):
        r=self.m.state()['data']['report']; store.review(self.m.ledger,r['run_id'],r['evidence'][0]['evidence_id'],'Confirmed','Tester','Evidence confirmed');
        with closing(sqlite3.connect(self.m.ledger)) as c,c: c.execute("UPDATE reviews SET note='changed'")
        self.assertFalse(store.verify(self.m.ledger))
    def test_monitor_toggle(self):
        self.m.set_monitor(True); self.assertTrue(self.m.state()['monitor']); self.m.set_monitor(False); self.assertFalse(self.m.state()['monitor'])

if __name__=='__main__': unittest.main()
