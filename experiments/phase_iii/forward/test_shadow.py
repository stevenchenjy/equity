"""Offline receipts and synthetic lifecycle tests. Fixtures never enter the installed ledger."""
from datetime import timedelta
import gzip
import json
from pathlib import Path
import shutil
import tempfile
import unittest
from unittest.mock import patch

import numpy as np
import pandas as pd

import shadow as sh


def fixture_sources(state, prev, day, i, observed):
    refs = {}
    for key,url in sh.source_urls(prev,day).items():
        if key=='H15':
            raw = ('Time Period,RIFLGFCM03_N.B\n'+str(day-timedelta(days=8))+',2.5\n').encode()
        else:
            daily = {'QQQ':.0011,'TQQQ':.0031,'SQQQ':-.0031,'SPY':.0005}[key]
            move = daily + (.003 if i%2 else -.003)
            marks = [100,100*(1+move)]
            quote = {'close':marks,'volume':[5000,6000]}
            chart = {'meta':dict(symbol=key,currency='USD',instrumentType='ETF',exchangeTimezoneName='America/New_York'),
                     'timestamp':[int(sh.at(d,9,30).timestamp()) for d in (prev,day)],
                     'indicators':{'quote':[quote],'adjclose':[{'adjclose':marks}]}}
            raw = sh.serialized({'chart':{'error':None,'result':[chart]}})
        h=sh.sha(raw)
        dest = state/'sources'/(h+'.gz')
        dest.parent.mkdir(parents=True,exist_ok=True)
        dest.write_bytes(gzip.compress(raw,mtime=0))
        refs[key]=dict(sha256=h,url=url,observed_utc=observed.isoformat())
    return refs


class ProspectiveTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.temp=tempfile.TemporaryDirectory()
        cls.state=Path(cls.temp.name)
        cls.dates=sh.schedule()
        cls.inputs=[]
        prev=sh.date(2026,11,30)
        for i,d in enumerate(cls.dates):
            seen = sh.at(d,23)
            sources=fixture_sources(cls.state,prev,d,i,seen)
            cls.inputs.append(dict(session=str(d),sources=sources,sealed_utc=seen.isoformat()))
            prev=d
        cls.entries=sh.compile_records(cls.state,cls.inputs)

    @classmethod
    def tearDownClass(cls):
        cls.temp.cleanup()

    def test_real_inception_receipt_and_official_checkpoint_calendar(self):
        sh.verify_registration()
        old=sh.read_chain(sh.HERE/'receipts/initial')
        self.assertEqual(len(old),1)
        first=old[0]['record']
        self.assertLess(sh.datetime.fromisoformat(first['sealed_utc']),sh.at(self.dates[1],9,30))
        self.assertEqual(first['accounts']['nasdaq_126']['executions'],[])
        self.assertEqual(first['accounts']['nasdaq_126']['state']['cash'],100_000)
        self.assertNotIn(sh.date(2026,12,25),self.dates)
        self.assertEqual(sh.earliest(sh.date(2026,12,24)).hour,14)
        self.assertEqual({n:str(self.dates[int(n)]) for n in ['20','60','126']},sh.SPEC['checkpoints'])
        self.assertTrue(sh.on_time(self.dates[0],sh.REGISTERED))

    def test_signal_parity_by_independent_scalar_formula_and_account_identity(self):
        prefix=pd.read_csv(sh.EXP/'phase_ii/data/prices.csv.gz',index_col='date',parse_dates=True).QQQ.tail(160)
        q=pd.concat([prefix,pd.Series([e['marks']['QQQ'] for e in self.entries],index=pd.DatetimeIndex(self.dates))])
        for i,item in enumerate(self.entries):
            acct=item['accounts']['nasdaq_126']
            signal=acct['signal']
            d=self.dates[i]
            if i==0:
                # Most recent first trading day of the week already observed at inception.
                weekday=q.index.to_series().dt.to_period('W-FRI')
                cutoff=weekday.index[(weekday.ne(weekday.shift())) & (weekday.index<=pd.Timestamp(d))][-1]
            elif d.isocalendar().week!=self.dates[i-1].isocalendar().week:
                cutoff=pd.Timestamp(d)
            else:
                self.assertIsNone(signal)
                continue
            s=q.loc[:cutoff]
            price,avg=s.iloc[-1],s.iloc[-126:].mean()
            mom=price/s.iloc[-64]-1
            vol=s.pct_change().tail(21).std()*np.sqrt(252)
            weights={'QQQ':0,'TQQQ':0,'SQQQ':0}
            if price>avg:
                weights['TQQQ' if mom>0 and vol<=.25 else 'QQQ']=sh.SPEC['allocation']
            elif price<avg and mom<0 and vol>.25:
                weights['SQQQ']=sh.SPEC['allocation']/3
            for k,v in weights.items(): self.assertAlmostEqual(signal[k],v)
        cash=100_000.
        units=dict.fromkeys(['QQQ','TQQQ','SQQQ'],0.)
        for i,item in enumerate(self.entries):
            acct=item['accounts']['nasdaq_126']
            if i:
                cash+=cash*.025*(self.dates[i]-self.dates[i-1]).days/365
            for fill in acct['executions']:
                side=1 if fill['side']=='buy' else -1
                symbol=fill['symbol']
                units[symbol]+=side*fill['units']
                cash-=side*fill['units']*item['marks'][symbol]+fill['notional']*.00025
                self.assertTrue(any(o['id']==fill['order_id'] for o in self.entries[i-1]['accounts']['nasdaq_126']['orders']))
            self.assertAlmostEqual(cash+sum(qty*item['marks'][s] for s,qty in units.items()),acct['state']['equity'],places=7)

    def test_checkpoints_and_prefix_invariance(self):
        for n in (20,60,126):
            checkpoint=self.entries[n]['accounts']['nasdaq_126']['checkpoint']
            states=[e['accounts']['nasdaq_126'] for e in self.entries[:n+1]]
            nav=pd.Series([x['state']['equity'] for x in states])
            self.assertAlmostEqual(checkpoint['drawdown'],(1-nav/nav.cummax()).max())
            self.assertAlmostEqual(checkpoint['net_return'],nav.iloc[-1]/100000-1)
            self.assertEqual(checkpoint['timely_sessions'],n)
            self.assertEqual(checkpoint['fills'],sum(len(x['executions']) for x in states))
            self.assertEqual(len(checkpoint['excess_total_return']),5)
        self.assertEqual(sh.compile_records(self.state,self.inputs[:7]),self.entries[:7])
        self.assertNotIn('orders_if_live',self.entries[-1])
        self.assertFalse(self.entries[-1]['accounts']['nasdaq_126']['orders'])

    def test_missed_deadline_disables_hindsight_orders_and_labels_committed_fill(self):
        inputs=[dict(row) for row in self.inputs[:9]]
        inputs[1]['sealed_utc'] = sh.at(self.dates[2],9,31).isoformat()
        monday=next(i for i,d in enumerate(self.dates[1:9],1) if d.weekday()==0)
        inputs[monday]['sealed_utc']=sh.at(self.dates[monday+1],9,31).isoformat()
        result=sh.compile_records(self.state,inputs)
        fills=result[1]['accounts']['nasdaq_126']['executions']
        self.assertTrue(fills)
        self.assertTrue(all(e['observation_quality']=='late_mark_of_precommitted_simulation' for e in fills))
        skipped=result[monday]['accounts']['nasdaq_126']
        self.assertIsNone(skipped['signal'])
        self.assertEqual(skipped['orders'],[])
        self.assertFalse(result[monday+1]['accounts']['nasdaq_126']['executions'])

    def test_atomic_restart_no_duplicated_fills_and_tamper_detection(self):
        with tempfile.TemporaryDirectory() as directory:
            d=Path(directory)
            shutil.copytree(self.state/'sources',d/'sources')
            now=sh.at(self.dates[1],23)
            def source(state,previous,day): return self.inputs[self.dates.index(day)]['sources']
            # A real late-processed anchor cannot retrospectively generate an order. Seal it independently before run.
            env=sh.envelope(self.entries[0],sh.SPEC_HASH)
            sh.atomic(d/'ledger'/(str(self.dates[0])+'.json'),sh.serialized(env),immutable=True)
            with patch.object(sh,'wall',return_value=now), patch.object(sh,'fetch',side_effect=source):
                a=sh.collect(d)
                self.assertEqual(a['completed_sessions'],1)
                self.assertEqual(sh.collect(d),a)
            old=sh.read_chain(d)
            self.assertEqual(len(old),2)
            self.assertTrue(old[1]['record']['accounts']['nasdaq_126']['executions'])
            path=d/'ledger'/(str(self.dates[1])+'.json')
            path.chmod(0o600)
            bogus=json.loads(path.read_text())
            bogus['record']['accounts']['nasdaq_126']['state']['equity']+=1
            path.write_text(json.dumps(bogus))
            with self.assertRaisesRegex(ValueError,'replay or hash'):
                sh.read_chain(d)
            path.unlink()
            with self.assertRaisesRegex(ValueError,'truncation'):
                sh.read_chain(d)

    def test_source_tampering_rejected_on_replay(self):
        with tempfile.TemporaryDirectory() as directory:
            d=Path(directory)
            shutil.copytree(sh.HERE/'receipts/initial',d,dirs_exist_ok=True)
            path=next((d/'sources').glob('*.gz'))
            path.chmod(0o600)
            path.write_bytes(gzip.compress(b'corrupt',mtime=0))
            with self.assertRaisesRegex(ValueError,'hash mismatch'):
                sh.read_chain(d)


if __name__=='__main__':
    unittest.main()
