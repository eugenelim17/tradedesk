"""Supplemental public event records for the challenger batch only."""

from datetime import date
from math import isfinite

# Newly confirmed missing observations eligible for one transparent retry.
REPAIRS = {"2015-03-12 PETM-201503 missing or unusable bar"}


def supplement(market):
    # PetSmart https://www.sec.gov/Archives/edgar/data/863157/000119312515087596/d887827dex991.htm
    # Kraft https://www.sec.gov/Archives/edgar/data/1637459/000163745915000023/exhibit991krftq262715.htm
    # RAI https://www.sec.gov/Archives/edgar/data/1275283/000119312517234492/d424478dsc13e3a.htm
    # BTI https://query1.finance.yahoo.com/v8/finance/chart/BTI?period1=1500854400&period2=1501200000&interval=1d&events=div%2Csplits
    # FLIR https://www.sec.gov/Archives/edgar/data/1094285/000119312521161542/d494339d8k.htm
    exchanges = (
        (date(2015, 3, 12), "PETM-201503", "", 83.0, 0.0, None),
        (date(2015, 7, 6), "KRFT-201507", "KHC", 16.50, 1.0, None),
        (date(2017, 7, 25), "RAI-201707", "BTI", 29.44, 0.526, 69.17),
        (date(2021, 5, 14), "FLIR", "TDY", 28.0, 0.0718, None),
    )
    for day, symbol, buyer, cash, ratio, quote in exchanges:
        if day not in market.dates:
            continue
        t = market.dates.index(day)
        if (t, symbol) in market.events or isfinite(market.stocks[symbol].opening[t]):
            raise ValueError(f"Acquisition record conflict for {symbol}")
        market.events[t, symbol] = dict(
            reason="acquisition", successor=buyer, cash=cash, ratio=ratio, successor_open=quote
        )
    # CELG https://www.sec.gov/Archives/edgar/data/14272/000114036119021048/ex99_1.htm
    # CVR first trade https://www.sec.gov/Archives/edgar/data/14272/000001427221000066/R15.htm
    if date(2019, 11, 21) not in market.dates:
        return
    t = market.dates.index(date(2019, 11, 21))
    if isfinite(market.stocks["CELG"].opening[t]) or (t, "CELG") in market.events:
        raise ValueError("Acquisition record conflict for CELG")
    price = market.stocks["BMY"].opening[t]
    if not isfinite(price) or price <= 0:
        raise ValueError("Missing BMY open")
    # Model a sale of both non-cash legs at their first tradable prices.
    # The simulator charges friction on this combined amount, never on the $50 cash.
    market.events[t, "CELG"] = dict(
        reason="acquisition", successor="BMY", cash=50.0, ratio=1.0, successor_open=price + 2.30
    )
