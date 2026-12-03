"""Взимане на данни: всичко от Yahoo Finance (yfinance), плюс multpl (CAPE) и Alpha Spread.

Функциите за мрежата връщат речник; при грешка в него има ключ "error" с обяснение,
вместо да хвърлят изключение – така приложението може да покаже ясно съобщение.
"""
from __future__ import annotations

import math
import re
import time
from typing import Optional
from urllib.parse import parse_qs, unquote, urlparse

import requests
from bs4 import BeautifulSoup

HEADERS = {
    "User-Agent": (
        "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
        "(KHTML, like Gecko) Chrome/124.0 Safari/537.36"
    ),
    "Accept-Language": "en-US,en;q=0.9",
}
TIMEOUT = 15


def _num(v) -> Optional[float]:
    try:
        f = float(v)
    except (TypeError, ValueError):
        return None
    return None if math.isnan(f) else f


# ---------------------------------------------------------------------------
# Цена от Yahoo Finance (не се кешира – приложението я опреснява на всяка минута)
# ---------------------------------------------------------------------------
def fetch_price(ticker: str) -> dict:
    try:
        import yfinance as yf
    except ImportError:
        return {"error": "Липсва пакетът yfinance."}
    price, cur = None, None
    try:
        t = yf.Ticker(ticker)
        fi = t.fast_info
        price = _num(fi["last_price"])
        cur = fi["currency"]
    except Exception:
        pass
    if price is None:
        try:
            hist = yf.Ticker(ticker).history(period="5d")["Close"].dropna()
            if len(hist):
                price = float(hist.iloc[-1])
        except Exception as e:
            return {"error": f"Yahoo Finance не върна цена: {e}"}
    if price is None:
        return {"error": f"Yahoo Finance не върна цена за „{ticker}“ (грешен тикер или временно ограничение)."}
    if cur is None:
        try:
            cur = yf.Ticker(ticker).info.get("currency")
        except Exception:
            cur = None
    return {"ticker": ticker, "price": price, "currency": cur or "USD"}


# ---------------------------------------------------------------------------
# Отчети, прогнози и анализатори от yfinance
# ---------------------------------------------------------------------------
def _row(df, names):
    if df is None or getattr(df, "empty", True):
        return None
    for n in names:
        if n in df.index:
            s = df.loc[n].dropna()
            if len(s):
                return s.sort_index()
    return None


def _annual(df, names):
    s = _row(df, names)
    if s is None:
        return [], []
    return [int(c.year) for c in s.index], [float(x) for x in s.values]


def _ttm(qdf, names):
    s = _row(qdf, names)
    if s is None or len(s) < 4:
        return None
    return float(s.iloc[-4:].sum())


def _latest(df, names):
    s = _row(df, names)
    return None if s is None else float(s.iloc[-1])


def _cell(df, idxs, cols):
    if df is None or getattr(df, "empty", True):
        return None
    for i in idxs:
        if i in df.index:
            for c in cols:
                if c in df.columns:
                    v = _num(df.loc[i, c])
                    if v is not None:
                        return v
    return None


def _safe(fn):
    try:
        return fn()
    except Exception:
        return None


INFO_KEYS = (
    "longName", "sector", "industry", "currency", "financialCurrency", "beta", "sharesOutstanding",
    "trailingEps", "forwardEps", "currentPrice", "regularMarketPrice", "targetMeanPrice",
    "targetHighPrice", "targetLowPrice", "recommendationMean", "recommendationKey",
    "numberOfAnalystOpinions", "earningsGrowth", "earningsQuarterlyGrowth", "revenueGrowth", "marketCap",
    "profitMargins", "operatingMargins", "trailingPE", "enterpriseToEbitda",
)


def fetch_fundamentals(ticker: str) -> dict:
    try:
        import yfinance as yf
    except ImportError:
        return {"error": "Липсва пакетът yfinance."}
    try:
        t = yf.Ticker(ticker)
        info = t.info or {}
        fin, cf, bs = t.financials, t.cashflow, t.balance_sheet
        qfin, qcf, qbs = t.quarterly_financials, t.quarterly_cashflow, t.quarterly_balance_sheet
    except Exception as e:  # yfinance хвърля най-различни грешки
        return {"error": f"Yahoo Finance не върна данните: {e}"}
    if not info and (fin is None or getattr(fin, "empty", True)):
        return {"error": f"Няма данни за „{ticker}“ в Yahoo Finance (грешен тикер или временно ограничение)."}

    # --- годишни редове (история, Шилър) ---
    years_fcf, fcf_hist = _annual(cf, ["Free Cash Flow"])
    if not fcf_hist:
        years_o, ocf = _annual(cf, ["Operating Cash Flow", "Cash Flow From Continuing Operating Activities"])
        _, capex = _annual(cf, ["Capital Expenditure"])
        if ocf and capex and len(ocf) == len(capex):
            years_fcf, fcf_hist = years_o, [a + b for a, b in zip(ocf, capex)]
    years_eps, eps_hist = _annual(fin, ["Diluted EPS", "Basic EPS"])
    _, ebitda_hist = _annual(fin, ["EBITDA", "Normalized EBITDA"])
    years_rev, rev_hist = _annual(fin, ["Total Revenue"])
    _, ni_hist = _annual(fin, ["Net Income"])

    # --- TTM от тримесечията, при липса – последната година ---
    fcf_ttm = _ttm(qcf, ["Free Cash Flow"])
    if fcf_ttm is None:
        ocf_q = _ttm(qcf, ["Operating Cash Flow", "Cash Flow From Continuing Operating Activities"])
        capex_q = _ttm(qcf, ["Capital Expenditure"])
        if ocf_q is not None and capex_q is not None:
            fcf_ttm = ocf_q + capex_q
    if fcf_ttm is None and fcf_hist:
        fcf_ttm = fcf_hist[-1]
    if fcf_ttm is None:
        fcf_ttm = info.get("freeCashflow")

    ebitda_ttm = _ttm(qfin, ["EBITDA", "Normalized EBITDA"])
    if ebitda_ttm is None and ebitda_hist:
        ebitda_ttm = ebitda_hist[-1]
    if ebitda_ttm is None:
        ebitda_ttm = info.get("ebitda")

    ebit_ttm = _ttm(qfin, ["EBIT", "Operating Income"])
    if ebit_ttm is None:
        ebit_ttm = _latest(fin, ["EBIT", "Operating Income"])

    interest_ttm = _ttm(qfin, ["Interest Expense"])
    if interest_ttm is None:
        interest_ttm = _latest(fin, ["Interest Expense"])

    eps_ttm = _ttm(qfin, ["Diluted EPS", "Basic EPS"])
    if eps_ttm is None and eps_hist:
        eps_ttm = eps_hist[-1]

    bal_src = qbs if (qbs is not None and not getattr(qbs, "empty", True)) else bs

    def bal(names):
        return _latest(bal_src, names)

    cash = bal(["Cash Cash Equivalents And Short Term Investments", "Cash And Cash Equivalents"])
    if cash is None:
        cash = info.get("totalCash")
    total_debt = bal(["Total Debt"])
    if total_debt is None:
        total_debt = info.get("totalDebt")

    # --- прогнози на анализаторите ---
    ge = _safe(lambda: t.growth_estimates)
    ee = _safe(lambda: t.earnings_estimate)
    re_ = _safe(lambda: t.revenue_estimate)
    estimates = {
        "ltg": _cell(ge, ["LTG", "+5y"], ["stockTrend", "stock"]),
        "eps_this_y": _cell(ee, ["0y"], ["growth"]),
        "eps_next_y": _cell(ee, ["+1y"], ["growth"]),
        "rev_this_y": _cell(re_, ["0y"], ["growth"]),
        "rev_next_y": _cell(re_, ["+1y"], ["growth"]),
    }

    return {
        "info": {k: info.get(k) for k in INFO_KEYS},
        "annual": {
            "years_fcf": years_fcf, "fcf": fcf_hist,
            "years_eps": years_eps, "eps": eps_hist,
            "years_rev": years_rev, "revenue": rev_hist,
            "net_income": ni_hist, "ebitda": ebitda_hist,
        },
        "ttm": {"fcf": fcf_ttm, "ebitda": ebitda_ttm, "ebit": ebit_ttm, "interest": interest_ttm, "eps": eps_ttm},
        "balance": {
            "total_debt": total_debt,
            "cash": cash,
            "equity": bal(["Stockholders Equity", "Common Stock Equity"]),
            "current_assets": bal(["Current Assets"]),
            "current_liabilities": bal(["Current Liabilities"]),
            "tax_rate": _latest(fin, ["Tax Rate For Calcs"]),
        },
        "estimates": estimates,
    }


# ---------------------------------------------------------------------------
# Сравними компании: медиана на P/E и EV/EBITDA
# ---------------------------------------------------------------------------
def fetch_peer_multiples(tickers: list[str]) -> dict:
    """Медиана на текущия P/E и EV/EBITDA на посочените компании (само положителни стойности)."""
    from statistics import median
    try:
        import yfinance as yf
    except ImportError:
        return {"error": "Липсва пакетът yfinance."}
    rows = []
    for t in tickers:
        try:
            info = yf.Ticker(t).info or {}
        except Exception:
            info = {}
        pe, ev = _num(info.get("trailingPE")), _num(info.get("enterpriseToEbitda"))
        rows.append({"ticker": t, "name": info.get("shortName") or t,
                     "pe": pe if (pe and pe > 0) else None, "ev_ebitda": ev if (ev and ev > 0) else None})
    pes = [r["pe"] for r in rows if r["pe"]]
    evs = [r["ev_ebitda"] for r in rows if r["ev_ebitda"]]
    if not pes and not evs:
        return {"error": "Не успях да взема множители за посочените компании.", "rows": rows}
    return {"pe": median(pes) if pes else None, "ev_ebitda": median(evs) if evs else None,
            "n": max(len(pes), len(evs)), "rows": rows}


# ---------------------------------------------------------------------------
# Валутни курсове към USD (yfinance, двойки като EURUSD=X)
# ---------------------------------------------------------------------------
def fetch_fx_rate(currency: str) -> dict:
    """Колко USD струва 1 единица от валутата. Връща {"rate": float} или {"error": ...}."""
    cur, scale = currency, 1.0
    if cur in ("GBp", "GBX"):      # британски пенсове
        cur, scale = "GBP", 0.01
    if cur == "USD":
        return {"rate": 1.0}
    try:
        import yfinance as yf
        hist = yf.Ticker(f"{cur}USD=X").history(period="5d")["Close"].dropna()
    except Exception as e:
        return {"error": f"Не успях да взема курс {cur}/USD: {e}"}
    if len(hist) == 0:
        return {"error": f"Няма курс за {cur}/USD."}
    return {"rate": float(hist.iloc[-1]) * scale}


# ---------------------------------------------------------------------------
# Пазарен CAPE (S&P 500) – само контекст за Шилър метода
# ---------------------------------------------------------------------------
def fetch_market_shiller() -> dict:
    try:
        r = requests.get("https://www.multpl.com/shiller-pe", headers=HEADERS, timeout=TIMEOUT)
        if r.status_code != 200:
            return {"error": f"multpl.com върна HTTP {r.status_code}."}
        soup = BeautifulSoup(r.text, "lxml")
        node = soup.find(id="current")
        text = node.get_text(" ", strip=True) if node else soup.get_text(" ", strip=True)
        m = re.search(r"Shiller PE Ratio:?\s*([\d.]+)", text) or re.search(r"([\d]{2}\.\d{1,2})", text)
        if not m:
            return {"error": "Не успях да прочета CAPE от multpl.com."}
        return {"cape": float(m.group(1))}
    except requests.RequestException as e:
        return {"error": f"Няма връзка с multpl.com: {e}"}


# ---------------------------------------------------------------------------
# Alpha Spread – няма официално API. Чете се публичният откъс в търсачка.
# ---------------------------------------------------------------------------
def alphaspread_url(ticker: str, exchange: str = "nasdaq") -> str:
    return f"https://www.alphaspread.com/security/{exchange}/{ticker.lower()}/summary"


_NUM = r"([\d][\d\s,  ]*(?:\.\d+)?)"


def _clean_amount(s: str) -> Optional[float]:
    """'1 181.82' / '1,181.82' / '1 227' -> число. Запетаята е разделител за хилядите."""
    s = re.sub(r"[\s  ]", "", s).replace(",", "")
    try:
        return float(s)
    except ValueError:
        return None


def parse_alpha_snippet(text: str) -> dict:
    """Чете откъс като: 'The intrinsic value of ASML Holding NV (ASML) under the Base Case is
    1 181.82 EUR per share. Compared with the current market price of 1 227 EUR, ...'"""
    out = {}
    m = re.search(r"Base Case is\s+" + _NUM + r"\s*([A-Z]{3})\b", text)
    if not m:
        m = re.search(r"intrinsic value[^.]{0,120}?\bis\s+" + _NUM + r"\s*([A-Z]{3})\b", text, flags=re.I)
    if m:
        v = _clean_amount(m.group(1))
        if v is not None:
            out["intrinsic"], out["currency"] = v, m.group(2)
    m = re.search(r"market price of\s+" + _NUM + r"\s*([A-Z]{3})\b", text, flags=re.I)
    if m:
        v = _clean_amount(m.group(1))
        if v is not None:
            out["market_price"] = v
            out.setdefault("currency", m.group(2).upper())
    return out if "intrinsic" in out else {}


def parse_alphaspread_text(text: str) -> dict:
    """Резервно: търси вътрешната стойност и процента в текста на самата страница."""
    out = {}
    m = re.search(r"Intrinsic Value[^0-9$]{0,80}\$?\s?([\d,]+(?:\.\d+)?)", text, flags=re.I)
    if m:
        out["intrinsic"] = float(m.group(1).replace(",", ""))
    m = re.search(r"([\d.]+)\s?%\s*(Undervalued|Overvalued)", text, flags=re.I)
    if m:
        pct = float(m.group(1)) / 100
        out["pct"] = pct if m.group(2).lower() == "undervalued" else -pct
    return out


_US_EXCHANGES = ["nasdaq", "nyse", "amex", "nysearca", "bats"]


def _ddg_target(href: str) -> str:
    if "uddg=" in href:
        q = parse_qs(urlparse(href if href.startswith("http") else "https:" + href).query)
        return unquote(q.get("uddg", [href])[0])
    return href


def parse_search_results(html: str) -> list[dict]:
    """Резултати от HTML търсенето (DuckDuckGo): само страници на alphaspread с разпознат откъс."""
    soup = BeautifulSoup(html, "lxml")
    found = []
    for div in soup.select("div.result"):
        a = div.select_one("a.result__a")
        sn = div.select_one(".result__snippet")
        if not a or not sn:
            continue
        url = _ddg_target(a.get("href", ""))
        if "alphaspread.com/security/" not in url:
            continue
        parsed = parse_alpha_snippet(sn.get_text(" ", strip=True))
        if parsed:
            m = re.search(r"/security/([^/]+)/", url)
            parsed.update({"url": url, "exchange": (m.group(1).lower() if m else None)})
            found.append(parsed)
    return found


def fetch_alphaspread_search(ticker: str) -> dict:
    try:
        r = requests.post("https://html.duckduckgo.com/html/", data={"q": f"alphaspread {ticker} intrinsic value"},
                          headers=HEADERS, timeout=TIMEOUT)
    except requests.RequestException as e:
        return {"error": f"Няма връзка с търсачката: {e}", "url": alphaspread_url(ticker)}
    if r.status_code != 200:
        return {"error": f"Търсачката върна HTTP {r.status_code}.", "url": alphaspread_url(ticker)}
    found = parse_search_results(r.text)
    if not found:
        return {"error": "В резултатите няма откъс на Alpha Spread с вътрешна стойност.", "url": alphaspread_url(ticker)}
    pick = next((f for ex in _US_EXCHANGES for f in found if f["exchange"] == ex), found[0])
    pick["source"] = "search"
    return pick


def _fetch_alphaspread_page(ticker: str) -> dict:
    last_err = "Alpha Spread не върна разпознаваеми данни."
    for ex in _US_EXCHANGES:
        url = alphaspread_url(ticker, ex)
        try:
            r = requests.get(url, headers=HEADERS, timeout=TIMEOUT)
        except requests.RequestException as e:
            last_err = f"Няма връзка с Alpha Spread: {e}"
            break
        if r.status_code != 200:
            last_err = f"Alpha Spread върна HTTP {r.status_code}."
            continue
        parsed = parse_alphaspread_text(BeautifulSoup(r.text, "lxml").get_text(" ", strip=True))
        if parsed:
            parsed["url"] = url
            return parsed
        time.sleep(0.3)
    return {"error": last_err, "url": alphaspread_url(ticker)}


def fetch_alphaspread(ticker: str) -> dict:
    """Първо откъс от търсачката, после (резервно) директно четене на страницата."""
    res = fetch_alphaspread_search(ticker)
    if "error" not in res:
        return res
    page = _fetch_alphaspread_page(ticker)
    if "error" not in page:
        page["source"] = "page"
        return page
    return {"error": res["error"] + " " + page["error"], "url": res.get("url")}
