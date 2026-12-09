import json
import hashlib
import sqlite3
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest

from _support import SCRIPT_DIR
from account_reconstruction import account_reconstruction


class ArchiveTests(unittest.TestCase):
    def test_current_capture_and_source_integrity(self):
        with TemporaryDirectory() as d:
            path = Path(d) / 'archive.db'
            self.assertEqual(account_reconstruction(path)['status'], 'archive_unavailable')
            db = sqlite3.connect(path)
            self.addCleanup(db.close)
            db.executescript('''
                create table runs(id integer primary key, checked_utc text);
                create table published_account_views(run_id integer, digest text);
                create table blobs(hash text primary key, body blob);
                create table baseline(name text, hash text);
            ''')
            at = '2025-01-13T20:00:00+00:00'
            def store(raw):
                digest = hashlib.sha256(raw).hexdigest()
                db.execute('insert or ignore into blobs values(?,?)', (digest,raw))
                return digest
            inputs = []
            for name, raw in [('snapshots.csv',b'observed_at\n'), ('daily.csv',b'date\n'),
                              ('observed_intervals.csv',b'from_observed,to_observed\n')]:
                inputs.append(store(raw))
                db.execute('insert into baseline values(?,?)',(name,inputs[-1]))
            view = dict(schema='actual_account_reconstruction_v1', as_of=at, run_id=1, inputs=inputs,
                        observations=[dict(at=at, account='primary', nav=10, cash=1,net=9)], intervals=[], combined=[],
                        coverage={'unique_broker_observations':1})
            db.execute('insert into runs values(1,?)',(at,))
            db.execute('insert into published_account_views values(1,?)',(store(json.dumps(view).encode()),))
            db.commit()
            checked = account_reconstruction(path)
            self.assertEqual(checked['missing_marks'],[{'at':at,'missing':['secondary']}])
            db.execute('update blobs set body=? where hash=?',(b'edited source',inputs[0]))
            db.commit()
            self.assertEqual(account_reconstruction(path)['status'],'archive_unverified')
            db.execute('insert into runs values(2,?)',(at,))
            db.commit()
            self.assertEqual(account_reconstruction(path)['status'],'archive_unverified')
