import unittest

import numpy as np
import pandas as pd

from inputs import TAGS, annual_rows, combine_facts, verify
from study import BANKS, HERE, lookup_facts, neutral_weights


class EquityTests(unittest.TestCase):
    def test_restatements_duplicate_and_interim_facts(self):
        common = {"end":"2014-12-31","filed":"2015-02-27","accn":"original","form":"10-K","val":100}
        original = {**common,"start":"2014-01-01"}
        revised = {**original,"filed":"2016-02-27","accn":"later","val":900}
        quarter = {**original,"start":"2014-10-01","val":5}
        amended = {**original,"form":"10-K/A","accn":"amendment","val":999}
        def source(tag,rows):
            return {"tag":tag,"cik":1,"taxonomy":"us-gaap","units":{"USD":rows}}
        i = annual_rows(source(TAGS[0],[original,revised,quarter,amended]),TAGS[0],1)
        e = annual_rows(source(TAGS[1],[{**common,"val":1000}]),TAGS[1],1)
        data = combine_facts(i,e)
        self.assertEqual(len(data),1)
        self.assertEqual(data.iloc[0].profit_to_equity,0.1)
        self.assertTrue(combine_facts(i,e.assign(accession="different")).empty)

    def test_filing_lag_and_expiration(self):
        dates = pd.bdate_range("2020-01-02","2022-07-29")
        raw = pd.DataFrame([{"symbol":symbol,"filed":"2020-02-28","fiscal_end":"2019-12-31",
                             "accession":"sample","profit_to_equity":0.1} for symbol in BANKS])
        scored = lookup_facts(raw,dates)[BANKS[0]]
        self.assertTrue(pd.isna(scored.loc["2020-03-02","profit_to_equity"]))
        self.assertEqual(scored.loc["2020-03-03","profit_to_equity"],0.1)
        self.assertTrue(pd.isna(scored.loc["2022-01-07","profit_to_equity"]))

    def test_projected_factor_exposure(self):
        gen = np.random.default_rng(32)
        dates = pd.bdate_range("2012-01-02",periods=252)
        factors = pd.DataFrame(gen.normal(0,.01,(252,3)),columns=["Mkt-RF","SMB","HML"],index=dates)
        factors["RF"] = 0.0001
        beta = gen.normal(size=(3,8))
        stocks = pd.DataFrame(np.einsum("ij,jk->ik",factors.iloc[:,:3],beta) + .0001,
                              index=dates,columns=BANKS)
        weights, constraints = neutral_weights(pd.Series(range(8)),stocks,factors)
        self.assertAlmostEqual(sum(abs(weights)),1)
        self.assertAlmostEqual(sum(weights),0)
        np.testing.assert_allclose(np.einsum("ij,j->i",beta,weights),0,atol=1e-8)
        np.testing.assert_allclose(constraints,0,atol=1e-8)

    def test_all_original_members_and_sources(self):
        journal = verify(HERE/"data")
        self.assertEqual(len(journal["price_checks"]),8)
        self.assertEqual(journal["frozen_files"]["fundamentals.csv.gz"]["rows"],104)


if __name__ == "__main__":
    unittest.main()
