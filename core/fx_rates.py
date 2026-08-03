"""
活汇率查询 + 港币联系汇率自洽校验。

教训（2026-06-11）：单源/镜像源会给错值（HKD 0.9158 vs 真实 0.8648，差6%）。
对策：多独立源取中位数 + 用港币联系汇率(USD/HKD∈[7.75,7.85])做内部校验，
任何源算出的隐含 USD/HKD 偏离锚区间即判为脏值剔除。

用法：
    python core/fx_rates.py          # 打印 HKD→CNY、USD→CNY 及校验
    from core.fx_rates import get_rates; r = get_rates()  # {'HKD':..,'USD':..}
"""
from __future__ import annotations

import statistics
import sys

import requests

# 真正独立的源（注意 fawazahmed0 的 .pages.dev 是同项目镜像，不重复计入）
USD_SOURCES = [
    ("open.er-api", "https://open.er-api.com/v6/latest/USD", ["rates", "CNY"]),
    ("floatrates", "https://www.floatrates.com/daily/usd.json", ["cny", "rate"]),
    ("fawazahmed0", "https://cdn.jsdelivr.net/npm/@fawazahmed0/currency-api@latest/v1/currencies/usd.json", ["usd", "cny"]),
    ("frankfurter", "https://api.frankfurter.app/latest?from=USD&to=CNY", ["rates", "CNY"]),
]
HKD_SOURCES = [
    ("open.er-api", "https://open.er-api.com/v6/latest/HKD", ["rates", "CNY"]),
    ("floatrates", "https://www.floatrates.com/daily/hkd.json", ["cny", "rate"]),
    ("fawazahmed0", "https://cdn.jsdelivr.net/npm/@fawazahmed0/currency-api@latest/v1/currencies/hkd.json", ["hkd", "cny"]),
]

PEG_LOW, PEG_HIGH = 7.70, 7.90  # 港币联系汇率锚区间(USD/HKD)


def _fetch(url, path):
    try:
        d = requests.get(url, timeout=25).json()
        for k in path:
            d = d[k]
        return float(d)
    except Exception:
        return None


def _poll(sources):
    out = {}
    for name, url, path in sources:
        v = _fetch(url, path)
        if v:
            out[name] = v
    return out


def get_rates(verbose: bool = False) -> dict:
    """返回 {'HKD': hkd_cny, 'USD': usd_cny, 'meta': {...}}。多源中位数 + 联系汇率剔脏。"""
    usd = _poll(USD_SOURCES)
    hkd = _poll(HKD_SOURCES)
    if not usd or not hkd:
        raise RuntimeError("汇率源全部不可达，检查代理(8118)")

    # 联系汇率校验：剔除隐含 USD/HKD 偏离锚区间的源
    clean_usd, clean_hkd = dict(usd), dict(hkd)
    for name in list(usd):
        if name in hkd and hkd[name]:
            implied = usd[name] / hkd[name]
            if not (PEG_LOW <= implied <= PEG_HIGH):
                clean_usd.pop(name, None)
                clean_hkd.pop(name, None)

    usd_rate = round(statistics.median(clean_usd.values()), 4)
    hkd_rate = round(statistics.median(clean_hkd.values()), 4)
    meta = {
        "usd_sources": usd, "hkd_sources": hkd,
        "implied_peg": round(usd_rate / hkd_rate, 3),
        "peg_ok": PEG_LOW <= usd_rate / hkd_rate <= PEG_HIGH,
    }
    if verbose:
        print("USD→CNY 各源:", {k: round(v, 4) for k, v in usd.items()})
        print("HKD→CNY 各源:", {k: round(v, 4) for k, v in hkd.items()})
        print(f"采用(中位数): USD={usd_rate}  HKD={hkd_rate}")
        print(f"隐含 USD/HKD={meta['implied_peg']}  联系汇率校验={'✓通过' if meta['peg_ok'] else '✗异常'}")
    return {"HKD": hkd_rate, "USD": usd_rate, "CNY": 1.0, "meta": meta}


if __name__ == "__main__":
    get_rates(verbose=True)
