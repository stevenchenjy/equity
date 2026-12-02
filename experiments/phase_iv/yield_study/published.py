"""Read original portfolio releases privately and publish derived tests and regressions."""

import argparse
from common import restore_or_verify
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timezone
import io
import json
from pathlib import Path
import re
import zipfile

import numpy as np
import pandas as pd
from common import (
    CACHE,
    DATA,
    RESULTS,
    P3,
    monthly,
    panel,
    read_manifest,
    regression,
    save,
    sha,
    trial,
)

BASE = "https://mba.tuck.dartmouth.edu/pages/faculty/ken.french/ftp/"
FF = {
    "us_dp": "Portfolios_Formed_on_D-P_CSV",
    "us5": "F-F_Research_Data_5_Factors_2x3_CSV",
    "us_mom": "F-F_Momentum_Factor_CSV",
    "international": "F-F_International_Indices",
    "countries": "F-F_International_Countries",
    "exus5": "Developed_ex_US_5_Factors_CSV",
    "exus_mom": "Developed_ex_US_MOM_Factor_CSV",
    "jp5": "Japan_5_Factors_CSV",
    "jp_mom": "Japan_Mom_Factor_CSV",
}
AQR = "https://www.aqr.com/-/media/AQR/Documents/Insights/Data-Sets/Quality-Minus-Junk-Factors-Monthly.xlsx"
PORTCOLS = [
    "market",
    "bm_high",
    "bm_low",
    "ep_high",
    "ep_low",
    "cep_high",
    "cep_low",
    "yield_high",
    "yield_low",
    "zero",
]


def fetch(item):
    import requests

    name, url = item
    r = requests.get(url, timeout=40)
    r.raise_for_status()
    if r.content[:2] != b"PK":
        raise ValueError(name)
    file = name + (".xlsx" if name == "qmj" else ".zip")
    (CACHE / file).write_bytes(r.content)
    return file, {"url": url, "raw_sha256": sha(r.content)}


def pin():
    CACHE.mkdir(parents=True, exist_ok=True)
    urls = {n: BASE + slug + ".zip" for n, slug in FF.items()}
    urls["qmj"] = AQR
    with ThreadPoolExecutor(max_workers=4) as pool:
        receipts = dict(pool.map(fetch, urls.items()))
    (DATA / "published_manifest.json").write_text(
        json.dumps(
            {
                "timestamp": datetime.now(timezone.utc).isoformat(),
                "receipts": receipts,
                "files": {n: rec["raw_sha256"] for n, rec in receipts.items()},
            },
            indent=2,
        )
        + "\n"
    )


def lines(name, member=None):
    with zipfile.ZipFile(CACHE / (name + ".zip")) as z:
        return z.read(member or z.namelist()[0]).decode("latin1").splitlines()


def dateindex(x):
    return pd.PeriodIndex(x.astype(str), freq="M").to_timestamp("M")


def csv_months(lines, header):
    text = [lines[header].strip()]
    for ln in lines[header + 1 :]:
        if not re.match(r"^\s*\d{6}\s*,", ln):
            break
        text.append(ln.strip())
    df = pd.read_csv(io.StringIO("\n".join(text)), index_col=0)
    df.index = dateindex(df.index)
    df.columns = df.columns.str.strip()
    df = df.replace([-99.99, -999.0], np.nan) / 100
    if df.index.has_duplicates or len(df) < 60:
        raise ValueError("invalid monthly extract")
    return df


def country(name, member):
    # First block only: value-weight USD, individual ratio available. Other blocks duplicate dates and/or use local currency.
    ls = lines(name, member)
    if "Dollar Returns" not in ls[1] or "Not Reqd" not in ls[1]:
        raise ValueError(member)
    vals = []
    for row in ls[4:]:
        if not re.match(r"^\s*\d{6}\s", row):
            break
        x = row.split()
        if len(x) not in (11, 12):
            raise ValueError((member, row))
        # Country files can include the firm count immediately after the market column.
        if len(x) == 12:
            x = [x[0], x[1], *x[3:]] if "Firms" in ls[3].split()[:3] else x[:11]
        vals.append(x)
    df = (
        pd.DataFrame(vals, columns=["date", *PORTCOLS])
        .set_index("date")
        .astype(float)
        .replace([-99.99, -999.0], np.nan)
        / 100
    )
    df.index = dateindex(df.index)
    return df


def factors(region):
    f = lines(region + "5")
    m = lines(region + "_mom")

    def first(ls):
        return csv_months(
            ls, next(i for i, row in enumerate(ls) if row.strip().startswith(","))
        )

    return first(f).join(first(m).iloc[:, 0].rename("Mom"), how="inner")


def quality():
    from xml.etree import ElementTree as ET
    from datetime import timedelta

    # The first worksheet is the named QMJ Factors sheet. Use standard-library XLSX
    # parsing so the fixed research environment does not need an Excel engine.
    ns = {"s": "http://schemas.openxmlformats.org/spreadsheetml/2006/main"}
    with zipfile.ZipFile(CACHE / "qmj.xlsx") as z:
        workbook = ET.fromstring(z.read("xl/workbook.xml"))
        if workbook.find("s:sheets/s:sheet", ns).attrib["name"] != "QMJ Factors":
            raise ValueError("wrong QMJ sheet")
        strings = ET.fromstring(z.read("xl/sharedStrings.xml"))
        shared = [
            "".join(t.text or "" for t in si.findall(".//s:t", ns))
            for si in strings.findall("s:si", ns)
        ]
        sheet = ET.fromstring(z.read("xl/worksheets/sheet1.xml"))
    header = None
    rows = []
    for row in sheet.findall(".//s:row", ns):
        cells = {}
        for cell in row.findall("s:c", ns):
            v = cell.find("s:v", ns)
            if v is None:
                continue
            key = re.match("[A-Z]+", cell.attrib["r"]).group()
            cells[key] = shared[int(v.text)] if cell.get("t") == "s" else v.text
        if "DATE" in cells.values():
            header = {
                k: v
                for k, v in cells.items()
                if v in ["DATE", "USA", "Global Ex USA", "JPN"]
            }
            continue
        if header and "A" in cells:
            try:
                date = (
                    pd.to_datetime(cells["A"], format="%m/%d/%Y")
                    if "/" in cells["A"]
                    else pd.Timestamp("1899-12-30")
                    + pd.Timedelta(days=float(cells["A"]))
                )
                rows.append(
                    {
                        v: float(cells.get(k, np.nan))
                        for k, v in header.items()
                        if v != "DATE"
                    }
                    | {"date": date + pd.offsets.MonthEnd(0)}
                )
            except (TypeError, ValueError):
                continue
    return pd.DataFrame(rows).set_index("date").dropna(how="all").sort_index()


def holm(p):
    vals = np.asarray(p)
    order = np.argsort(vals, kind="stable")
    adjusted = np.maximum.accumulate(vals[order] * np.arange(len(vals), 0, -1)).clip(
        max=1
    )
    out = np.empty(len(vals))
    out[order] = adjusted
    return out


def run(out):
    read_manifest("published_manifest.json")
    ls = lines("us_dp")
    v = csv_months(
        ls,
        next(
            i + 1
            for i, x in enumerate(ls)
            if x.strip() == "Value Weight Returns -- Monthly"
        ),
    )
    e = csv_months(
        ls,
        next(
            i + 1
            for i, x in enumerate(ls)
            if x.strip() == "Equal Weight Returns -- Monthly"
        ),
    )
    glob = country("international", "Ind_all.Dat")
    jp = panel(out / "japan_monthly.csv")
    f = {k: factors(k) for k in ["us", "exus", "jp"]}
    q = quality()
    broad = {
        "us_vw": v["Hi 30"] - v["Lo 30"],
        "ex_us_vw": glob.yield_high - glob.yield_low,
        "japan_six": jp.jp_six - jp.jp_equal,
    }
    tests = pd.DataFrame([dict(hypothesis=k, **trial(x)) for k, x in broad.items()])
    tests["holm_three"] = holm(tests.p)
    save(tests, out / "primary_tests.csv")
    checks = []
    for n in [3, 6, 12, 18]:
        checks.append(
            dict(
                diagnostic="block_length",
                omitted_year=None,
                block=n,
                **trial(broad["japan_six"], n)
            )
        )
    # Deleting a calendar year leaves two separated pieces. Report point estimates only
    # so the bootstrap cannot create false neighbors across that missing calendar gap.
    for year in sorted(set(jp.index.year)):
        keep = broad["japan_six"].loc[jp.index.year != year].dropna()
        checks.append(
            dict(
                diagnostic="leave_year_out",
                omitted_year=year,
                block=None,
                first=keep.index[0],
                last=keep.index[-1],
                months=len(keep),
                annual_mean=12 * keep.mean(),
            )
        )
    save(pd.DataFrame(checks), out / "japan_time_sensitivity.csv")
    save(
        pd.concat(broad, axis=1).rename_axis("date"),
        out / "paired_monthly.csv.gz",
        True,
    )
    stats = []
    regions = []
    descriptive = {
        **broad,
        "us_equal_weight": e["Hi 30"] - e["Lo 30"],
        "us_high_minus_zero": v["Hi 30"] - v["<= 0"],
        "exus_high_minus_zero": glob.yield_high - glob.zero,
        "exus_ep_spread": glob.ep_high - glob.ep_low,
        "exus_bm_spread": glob.bm_high - glob.bm_low,
        "jp_vs_sector": jp.jp_six - jp.jp_sector_match,
    }
    for name, x in descriptive.items():
        for period, a, b in [
            ("all", "1900", "2099"),
            ("through_2020", "1900", "2020-12-31"),
            ("from_2021", "2021", "2099"),
            ("pre_1970", "1900", "1969-12-31"),
            ("1970_1999", "1970", "1999-12-31"),
            ("2000_2020", "2000", "2020-12-31"),
        ]:
            loc = x.loc[a:b].dropna()
            if len(loc) >= 24:
                stats.append(dict(series=name, period=period, **trial(loc)))
    save(pd.DataFrame(stats), out / "environment.csv")
    for source in ["international", "countries"]:
        with zipfile.ZipFile(CACHE / (source + ".zip")) as z:
            for member in z.namelist():
                d = country(source, member)
                y = d.yield_high - d.yield_low
                if y.count() >= 24:
                    regions.append(dict(source=source, series=member, **trial(y)))
    save(pd.DataFrame(regions), out / "countries_regions.csv")
    details = []
    original = panel(P3 / "results/returns.csv.gz")
    dow = monthly(original)
    data = [
        ("us_vw", broad["us_vw"], "us", "USA"),
        ("ex_us_vw", broad["ex_us_vw"], "exus", "Global Ex USA"),
        ("japan_six", jp.jp_spread_usd, "jp", "JPN"),
        ("japan_sector_control", jp.jp_sector_spread_usd, "jp", "JPN"),
        (
            "dow_yield_minus_equal",
            dow.stock_distribution_yield - dow.stock_equal,
            "us",
            "USA",
        ),
    ]
    for name, target, region, qmj in data:
        features = f[region][["Mkt-RF", "SMB", "HML", "RMW", "CMA", "Mom"]]
        for spec, ff in [
            ("market", features[["Mkt-RF"]]),
            ("FF5+Mom", features),
            ("FF5+Mom+QMJ", features.join(q[qmj].rename("QMJ"), how="inner")),
        ]:
            details.append(dict(series=name, spec=spec, **regression(target, ff)))
        if name == "ex_us_vw":
            comparable = pd.DataFrame(
                {
                    "EP": glob.ep_high - glob.ep_low,
                    "BM": glob.bm_high - glob.bm_low,
                    "CEP": glob.cep_high - glob.cep_low,
                }
            )
            details.append(
                dict(
                    series=name,
                    spec="same_source_EP_BM_CEP",
                    **regression(target, comparable)
                )
            )
    save(pd.DataFrame(details), out / "factor_attribution.csv")
    # Per-leg summaries are not a distribution of vendor portfolios or constituent histories.
    legs = {
        "US high": v["Hi 30"],
        "US low": v["Lo 30"],
        "US zero": v["<= 0"],
        "ex US high": glob.yield_high,
        "ex US low": glob.yield_low,
        "ex US zero": glob.zero,
    }
    summary = []
    for name, returns in legs.items():
        s = returns.dropna()
        w = (1 + s).cumprod()
        summary.append(
            dict(
                series=name,
                months=len(s),
                first=s.index[0],
                last=s.index[-1],
                cagr=w.iloc[-1] ** (12 / len(s)) - 1,
                vol=s.std() * np.sqrt(12),
                max_drawdown=(1 - w / w.cummax().clip(lower=1)).max(),
            )
        )
    save(pd.DataFrame(summary), out / "published_legs.csv")


if __name__ == "__main__":
    p = argparse.ArgumentParser()
    p.add_argument("--download", action="store_true")
    p.add_argument("--output", type=Path, default=RESULTS)
    args = p.parse_args()
    if args.download:
        restore_or_verify("published_manifest.json", pin, globals())
    else:
        run(args.output)
