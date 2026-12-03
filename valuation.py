"""Чисти изчислителни функции за оценка на акции.

Няма мрежови заявки и няма зависимост от streamlit – за да може всичко да се тества отделно.
Всички суми са в една и съща валута (валутата на отчетите).
"""
from __future__ import annotations

import math
from typing import Optional, Sequence


def _ok(x) -> bool:
    return x is not None and not (isinstance(x, float) and math.isnan(x))


# ---------------------------------------------------------------------------
# 1) Дисконтирани парични потоци (DCF)
# ---------------------------------------------------------------------------
def dcf_fair_value(
    fcf: Optional[float],
    growth: float,
    terminal_growth: float,
    discount_rate: float,
    net_debt: Optional[float],
    shares: Optional[float],
    years: int = 10,
) -> Optional[float]:
    """Справедлива цена на акция по DCF.

    Растежът на FCF плавно намалява от `growth` (година 1) до `terminal_growth` (година `years`).
    След това се добавя крайна стойност (модел на Гордън). От стойността на предприятието
    се изважда нетният дълг, за да се получи стойност на капитала.
    """
    if not (_ok(fcf) and _ok(shares)) or shares <= 0 or fcf <= 0:
        return None
    if discount_rate <= terminal_growth:
        return None
    pv = 0.0
    cf = float(fcf)
    for t in range(1, years + 1):
        g = growth + (terminal_growth - growth) * (t - 1) / max(years - 1, 1)
        cf *= 1 + g
        pv += cf / (1 + discount_rate) ** t
    terminal_value = cf * (1 + terminal_growth) / (discount_rate - terminal_growth)
    pv += terminal_value / (1 + discount_rate) ** years
    equity = pv - (net_debt or 0.0)
    return max(equity, 0.0) / shares


# ---------------------------------------------------------------------------
# 2) EPS метод
# ---------------------------------------------------------------------------
def eps_fair_value(
    eps: Optional[float],
    growth: float,
    exit_pe: float,
    required_return: float,
    years: int = 5,
) -> Optional[float]:
    """EPS през година `years` × целеви P/E, дисконтирано до днес с желаната доходност."""
    if not _ok(eps) or eps <= 0:
        return None
    future_price = eps * (1 + growth) ** years * exit_pe
    return future_price / (1 + required_return) ** years


# ---------------------------------------------------------------------------
# 3) Шилър (CAPE) метод
# ---------------------------------------------------------------------------
def shiller_fair_value(
    eps_history: Sequence[float],
    inflation: float,
    target_pe: float,
) -> tuple[Optional[float], Optional[float], int]:
    """Нормализиран EPS (средно от наличните години, коригирано с инфлация) × целеви P/E.

    `eps_history` е подредена от най-старата към най-новата година.
    Връща (справедлива_цена, нормализиран_EPS, брой_използвани_години).
    """
    hist = [float(x) for x in eps_history if _ok(x)]
    n = len(hist)
    if n == 0:
        return None, None, 0
    real = [e * (1 + inflation) ** (n - 1 - i) for i, e in enumerate(hist)]
    avg = sum(real) / n
    if avg <= 0:
        return None, avg, n
    return avg * target_pe, avg, n


# ---------------------------------------------------------------------------
# 4) EBITDA мултипликатор
# ---------------------------------------------------------------------------
def ebitda_fair_value(
    ebitda: Optional[float],
    multiple: float,
    net_debt: Optional[float],
    shares: Optional[float],
) -> Optional[float]:
    """EV = EBITDA × мултипликатор; капитал = EV − нетен дълг; на акция = капитал / брой акции."""
    if not (_ok(ebitda) and _ok(shares)) or shares <= 0 or ebitda <= 0:
        return None
    equity = ebitda * multiple - (net_debt or 0.0)
    return max(equity, 0.0) / shares


# ---------------------------------------------------------------------------
# ROIC, дълг
# ---------------------------------------------------------------------------
def roic(
    ebit: Optional[float],
    tax_rate: Optional[float],
    total_debt: Optional[float],
    equity: Optional[float],
    cash: Optional[float],
) -> Optional[float]:
    """ROIC = EBIT × (1 − данък) / (дълг + собствен капитал − пари)."""
    if not (_ok(ebit) and _ok(equity)):
        return None
    t = tax_rate if _ok(tax_rate) else 0.21
    t = min(max(t, 0.0), 0.35)
    invested = (total_debt or 0.0) + equity - (cash or 0.0)
    if invested <= 0:
        return None
    return ebit * (1 - t) / invested


def debt_metrics(
    total_debt, cash, ebitda, ebit, interest_expense, equity, current_assets, current_liabilities
) -> dict:
    nd = None if total_debt is None else total_debt - (cash or 0.0)
    return {
        "total_debt": total_debt,
        "cash": cash,
        "net_debt": nd,
        "net_debt_ebitda": (nd / ebitda) if (nd is not None and _ok(ebitda) and ebitda > 0) else None,
        "debt_equity": (total_debt / equity) if (_ok(total_debt) and _ok(equity) and equity > 0) else None,
        "interest_coverage": (ebit / abs(interest_expense))
        if (_ok(ebit) and _ok(interest_expense) and abs(interest_expense) > 0)
        else None,
        "current_ratio": (current_assets / current_liabilities)
        if (_ok(current_assets) and _ok(current_liabilities) and current_liabilities > 0)
        else None,
    }


# ---------------------------------------------------------------------------
# Помощни
# ---------------------------------------------------------------------------
def cagr(values: Sequence[float]) -> Optional[float]:
    v = [float(x) for x in values if _ok(x)]
    if len(v) < 3 or v[0] <= 0 or v[-1] <= 0:
        return None
    return (v[-1] / v[0]) ** (1 / (len(v) - 1)) - 1


def upside(fair: Optional[float], price: Optional[float]) -> Optional[float]:
    if not (_ok(fair) and _ok(price)) or price <= 0:
        return None
    return fair / price - 1


def verdict(up: Optional[float], band: float = 0.15) -> str:
    if up is None:
        return "Няма достатъчно данни"
    if up >= band:
        return "Подценена"
    if up <= -band:
        return "Надценена"
    return "Около справедливата цена"


def capm_discount_rate(beta: Optional[float], rf: float = 0.043, erp: float = 0.05) -> float:
    """Приблизителна цена на капитала (CAPM), ограничена в разумни граници."""
    if not _ok(beta):
        return 0.09
    return min(max(rf + beta * erp, 0.07), 0.14)


# ---------------------------------------------------------------------------
# Риск и възможности (правила, не прогноза)
# ---------------------------------------------------------------------------
def assess(m: dict) -> tuple[list[dict], list[str]]:
    """Връща (рискове, възможности). Рисковете са {'level': 'високо|средно', 'text': ...}."""
    risks: list[dict] = []
    opps: list[str] = []

    def risk(level: str, text: str):
        risks.append({"level": level, "text": text})

    nde = m.get("net_debt_ebitda")
    if nde is not None:
        if nde > 4:
            risk("високо", f"Много висок нетен дълг спрямо EBITDA ({nde:.1f}x).")
        elif nde > 2.5:
            risk("средно", f"Повишен нетен дълг спрямо EBITDA ({nde:.1f}x).")
        elif nde <= 1:
            opps.append(f"Нисък нетен дълг ({nde:.1f}x EBITDA) – финансова гъвкавост.")

    ic = m.get("interest_coverage")
    if ic is not None:
        if ic < 2:
            risk("високо", f"Слабо покритие на лихвите ({ic:.1f}x EBIT).")
        elif ic < 4:
            risk("средно", f"Умерено покритие на лихвите ({ic:.1f}x EBIT).")
        elif ic >= 10:
            opps.append(f"Много добро покритие на лихвите ({ic:.0f}x EBIT).")

    cr = m.get("current_ratio")
    if cr is not None and cr < 1:
        risk("средно", f"Текущата ликвидност е под 1 ({cr:.2f}).")

    fcf = m.get("fcf_ttm")
    if fcf is not None and fcf <= 0:
        risk("високо", "Отрицателен свободен паричен поток – DCF моделът не е приложим.")

    trend = m.get("fcf_hist") or []
    if len(trend) >= 3 and trend[0] > 0:
        if trend[-1] < trend[0] * 0.7:
            risk("средно", "Свободният паричен поток намалява спрямо първата налична година.")
        elif trend[-1] > trend[0] * 1.3:
            opps.append("Свободният паричен поток расте спрямо първата налична година.")

    r, w = m.get("roic"), m.get("wacc")
    if r is not None and w is not None:
        if r < w:
            risk("средно", f"ROIC ({r:.1%}) е под цената на капитала ({w:.1%}) – бизнесът не създава стойност.")
        elif r >= max(w + 0.05, 0.15):
            opps.append(f"ROIC ({r:.1%}) значително над цената на капитала – признак за силно предимство.")

    up = m.get("blended_upside")
    if up is not None:
        if up <= -0.2:
            risk("средно", f"Цената е с {abs(up):.0%} над средната справедлива оценка на моделите.")
        elif up >= 0.2:
            opps.append(f"Средната справедлива оценка е {up:.0%} над текущата цена.")

    aup = m.get("analyst_upside")
    if aup is not None:
        if aup >= 0.15:
            opps.append(f"Целевата цена на анализаторите е {aup:.0%} над текущата.")
        elif aup <= -0.05:
            risk("средно", f"Целевата цена на анализаторите е под текущата ({aup:.0%}).")

    rec = m.get("recom")
    if rec is not None:
        if rec <= 2:
            opps.append(f"Консенсусът на анализаторите е за покупка (оценка {rec:.1f} от 5, 1 е най-добра).")
        elif rec >= 3.5:
            risk("средно", f"Консенсусът на анализаторите е негативен (оценка {rec:.1f} от 5).")

    beta = m.get("beta")
    if beta is not None and beta > 1.5:
        risk("средно", f"Висока волатилност спрямо пазара (бета {beta:.2f}).")

    g = m.get("growth")
    if g is not None:
        if g >= 0.10:
            opps.append(f"Очакван растеж на печалбата около {g:.0%} годишно.")
        elif g < 0:
            risk("средно", f"Очаква се спад на печалбата ({g:.0%} годишно).")

    spread = m.get("fair_spread")
    if spread is not None and spread > 2.5:
        risk("средно", "Много голям разброс между методите – оценката е ненадеждна.")

    cape = m.get("market_cape")
    if cape is not None and cape > 30:
        risk("средно", f"Пазарът като цяло е скъп (S&P 500 CAPE около {cape:.0f}).")

    return risks, opps


def risk_level(risks: list[dict]) -> str:
    score = sum(2 if r["level"] == "високо" else 1 for r in risks)
    if score >= 5:
        return "Висок"
    if score >= 2:
        return "Умерен"
    return "Нисък"


# ---------------------------------------------------------------------------
# Множители по сектор и бонус за лидери
# ---------------------------------------------------------------------------
# Ориентировъчни дългосрочни "нормални" стойности (P/E, EV/EBITDA) по сектори на Yahoo Finance.
# Това не са живи данни. Те са груба отправна точка и затова приложението позволява да посочите
# конкретни сравними компании, чиято медиана тогава замества тази таблица.
SECTOR_MULTIPLES: dict[str, tuple[float, float]] = {
    "Technology": (25.0, 17.0),
    "Communication Services": (18.0, 10.0),
    "Healthcare": (20.0, 13.0),
    "Financial Services": (12.0, 10.0),
    "Consumer Cyclical": (18.0, 11.0),
    "Consumer Defensive": (20.0, 13.0),
    "Industrials": (20.0, 13.0),
    "Energy": (12.0, 6.0),
    "Utilities": (18.0, 10.0),
    "Real Estate": (25.0, 16.0),
    "Basic Materials": (15.0, 8.0),
}
EBITDA_POOR_FIT = {"Financial Services", "Real Estate"}   # EBITDA не е добра мярка за банки и имотни фондове


def leader_premium(roic_: Optional[float], rev_growth: Optional[float], net_margin: Optional[float],
                   mcap_usd: Optional[float], cap: float = 0.30) -> tuple[float, list[str]]:
    """Бонус към множителите за лидери в сектора, до `cap` (30%). Точки по четири признака:
    качество на капитала (ROIC), растеж, рентабилност и мащаб. Връща (бонус, причини)."""
    prem, why = 0.0, []
    if _ok(roic_):
        if roic_ >= 0.25:
            prem += 0.12; why.append(f"ROIC {roic_:.0%} (много висок)")
        elif roic_ >= 0.15:
            prem += 0.07; why.append(f"ROIC {roic_:.0%} (висок)")
    if _ok(rev_growth):
        if rev_growth >= 0.20:
            prem += 0.08; why.append(f"растеж на приходите {rev_growth:.0%}")
        elif rev_growth >= 0.10:
            prem += 0.04; why.append(f"растеж на приходите {rev_growth:.0%}")
    if _ok(net_margin) and net_margin >= 0.20:
        prem += 0.05; why.append(f"нетна маржа {net_margin:.0%}")
    if _ok(mcap_usd):
        if mcap_usd >= 200e9:
            prem += 0.05; why.append("мега-компания (над 200 млрд долара)")
        elif mcap_usd >= 50e9:
            prem += 0.03; why.append("голяма компания (над 50 млрд долара)")
    return min(prem, cap), why
