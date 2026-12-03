"""Събира данните и пуска всички оценки. Без streamlit – лесно за тест. Всички суми в резултата са в USD."""
from __future__ import annotations

from statistics import mean
from typing import Optional

import valuation as val

RECOM_LABELS = {1: "Силно купувай", 2: "Купувай", 3: "Дръж", 4: "Продавай", 5: "Силно продавай"}

DEFAULT_PARAMS = {
    "terminal_growth": 0.025,
    "growth_override": None,   # None = автоматично
    "growth_cap": 0.25,
    "exit_pe": 18.0,
    "required_return": 0.10,
    "ebitda_multiple": 12.0,
    "shiller_pe": 18.0,
    "inflation": 0.025,
    "fcf_basis": "ttm",        # "ttm" или "avg3"
    "discount_rate": None,     # None = от бета (CAPM)
    "use": {"DCF": True, "EPS": True, "Шилър": True, "EBITDA": True},
    "alpha_manual": None,
    "sector_mode": True,       # множители по сектор / сравними компании вместо фиксирани числа
    "leader_bonus": True,      # бонус до +30% за лидери
    "peer_multiples": None,    # {"pe", "ev_ebitda", "n", "rows"} от data_sources.fetch_peer_multiples
}


def _first(*vals):
    for v in vals:
        if v is not None:
            return v
    return None


def _mul(x, r):
    return None if x is None else x * r


def run_analysis(price_data: Optional[dict], fund: Optional[dict], market_cape: Optional[float],
                 alpha: Optional[dict], params: Optional[dict] = None, fx: Optional[dict] = None) -> dict:
    """`price_data` е {"price", "currency"} от Yahoo Finance; `fx` е речник валута -> USD курс, напр. {"EUR": 1.08}."""
    p = {**DEFAULT_PARAMS, **(params or {})}
    p["use"] = {**DEFAULT_PARAMS["use"], **(p.get("use") or {})}
    warnings: list[str] = []
    fx_notes: list[str] = []
    fx = fx or {}

    fund = fund if (fund and "error" not in fund) else {}
    info = fund.get("info", {})
    ann = fund.get("annual", {})
    ttm = fund.get("ttm", {})
    bal = fund.get("balance", {})
    est = fund.get("estimates", {})

    def rate(cur):
        return 1.0 if (not cur or cur == "USD") else fx.get(cur)

    # ---- валути ----
    px_ok = bool(price_data) and "error" not in price_data
    px_cur = (price_data or {}).get("currency") if px_ok else info.get("currency")
    fin_cur = info.get("financialCurrency") or px_cur
    for c in {fin_cur, px_cur}:
        if c and c != "USD" and rate(c) is None:
            warnings.append(f"Няма курс {c}→USD – сумите в {c} не са преобразувани.")
    r_px = rate(px_cur) or 1.0     # борсова цена, целеви цени
    r_fin = rate(fin_cur) or 1.0   # отчети
    if r_px != 1.0:
        fx_notes.append(f"Борсовата цена и целевите цени са преобразувани от {px_cur} в USD (1 {px_cur} = {r_px:.4f} USD).")
    if r_fin != 1.0:
        ttm = {k: _mul(v, r_fin) for k, v in ttm.items()}
        bal = {k: (v if k == "tax_rate" else _mul(v, r_fin)) for k, v in bal.items()}
        ann = {k: ([x * r_fin for x in v] if k in ("fcf", "eps", "revenue", "net_income", "ebitda") else v)
               for k, v in ann.items()}
        fx_notes.append(f"Отчетите са преобразувани от {fin_cur} в USD (1 {fin_cur} = {r_fin:.4f} USD).")
        warnings.append("Отчетите са в чужда валута. Ако акцията е ADR, съотношението ADR/обикновени акции "
                        "не се отчита автоматично – проверете го ръчно.")

    # ---- цена (винаги Yahoo Finance) ----
    if px_ok:
        price = price_data["price"] * r_px
        price_source = "Yahoo Finance"
    else:
        price = _mul(_first(info.get("currentPrice"), info.get("regularMarketPrice")), r_px)
        price_source = "Yahoo Finance (от кешираните данни)"
        warnings.append("Не успях да опресня цената: " + (price_data or {}).get("error", "няма отговор") +
                        (" Показана е последната налична." if price is not None else ""))

    shares = info.get("sharesOutstanding")
    beta = info.get("beta")

    # ---- дълг, пари ----
    total_debt, cash = bal.get("total_debt"), bal.get("cash")
    net_debt = (total_debt or 0.0) - (cash or 0.0) if (total_debt is not None or cash is not None) else None

    # ---- растеж ----
    fcf_hist = ann.get("fcf", [])
    g_ltg = est.get("ltg")
    g_next = est.get("eps_next_y")
    g_hist = val.cagr(fcf_hist)
    g_info = info.get("earningsGrowth")
    if p["growth_override"] is not None:
        growth, g_src = p["growth_override"], "ръчно зададен"
    elif g_ltg is not None:
        growth, g_src = g_ltg, "Yahoo Finance – очакван растеж на печалбата за 5 години"
    elif g_next is not None:
        growth, g_src = g_next, "Yahoo Finance – прогноза за EPS следващата година"
    elif g_hist is not None:
        growth, g_src = g_hist, "историческа средногодишна промяна на FCF"
    elif g_info is not None:
        growth, g_src = g_info, "Yahoo Finance – последен растеж на печалбата"
    else:
        growth, g_src = 0.05, "по подразбиране (няма данни)"
        warnings.append("Няма данни за растеж – използван е 5% по подразбиране.")
    growth = min(max(growth, -0.05), p["growth_cap"])

    discount = p["discount_rate"] if p["discount_rate"] is not None else val.capm_discount_rate(beta)

    ebitda_ttm = ttm.get("ebitda")
    my_roic = val.roic(ttm.get("ebit"), bal.get("tax_rate"), total_debt, bal.get("equity"), cash)

    # ---- множители: по сектор (или сравними компании) + бонус за лидери ----
    sector = info.get("sector")
    peers = p.get("peer_multiples") or {}
    sec_pe, sec_ev = val.SECTOR_MULTIPLES.get(sector, (None, None))
    if p["sector_mode"]:
        if peers.get("pe") or peers.get("ev_ebitda"):
            base_pe = peers.get("pe") or sec_pe or p["exit_pe"]
            base_ev = peers.get("ev_ebitda") or sec_ev or p["ebitda_multiple"]
            m_src = f"медиана на {peers.get('n')} сравними компании"
        elif sector in val.SECTOR_MULTIPLES:
            base_pe, base_ev = sec_pe, sec_ev
            m_src = f"ориентир за сектор „{sector}“ (приблизителен, не жив)"
        else:
            base_pe, base_ev = p["exit_pe"], p["ebitda_multiple"]
            m_src = "ръчно зададени (секторът не е известен)"
    else:
        base_pe, base_ev, m_src = p["exit_pe"], p["ebitda_multiple"], "ръчно зададени"
    prem, prem_why = 0.0, []
    if p["sector_mode"] and p["leader_bonus"]:
        prem, prem_why = val.leader_premium(my_roic, info.get("revenueGrowth"), info.get("profitMargins"),
                                            _mul(info.get("marketCap"), r_px))
    exit_pe, ev_mult = base_pe * (1 + prem), base_ev * (1 + prem)
    if p["sector_mode"] and sector in val.EBITDA_POOR_FIT:
        warnings.append(f"EBITDA не е подходяща мярка за сектор „{sector}“ (банки, имотни фондове) – "
                        f"изключете този метод от средната оценка.")
    multiples = {"sector": sector, "source": m_src, "base_pe": base_pe, "base_ev_ebitda": base_ev,
                 "premium": prem, "premium_why": prem_why, "pe_used": exit_pe, "ev_used": ev_mult,
                 "peers": peers.get("rows"), "sector_mode": p["sector_mode"]}

    # ---- 4-те метода ----
    fcf_ttm = ttm.get("fcf")
    fcf_base = fcf_ttm
    if p["fcf_basis"] == "avg3" and len(fcf_hist) >= 1:
        fcf_base = mean(fcf_hist[-3:])
    dcf = val.dcf_fair_value(fcf_base, growth, p["terminal_growth"], discount, net_debt, shares)

    eps_ttm = _first(_mul(info.get("trailingEps"), r_fin), ttm.get("eps"))
    eps_v = val.eps_fair_value(eps_ttm, growth, exit_pe, p["required_return"])

    eps_hist = ann.get("eps", [])
    shiller_v, norm_eps, n_years = val.shiller_fair_value(eps_hist, p["inflation"], p["shiller_pe"])
    if 0 < n_years < 8:
        warnings.append(f"Шилър методът използва само {n_years} г. история на EPS (класическият е 10 г.) – вземете го с резерва.")

    ebitda_v = val.ebitda_fair_value(ebitda_ttm, ev_mult, net_debt, shares)

    notes = {
        "DCF": f"FCF {_fmt(fcf_base)}, растеж {growth:.1%} → {p['terminal_growth']:.1%}, дисконт {discount:.1%}",
        "EPS": f"EPS {_fmt(eps_ttm, 2)}, растеж {growth:.1%}, P/E {exit_pe:.1f}, доходност {p['required_return']:.0%}, 5 г.",
        "Шилър": f"Нормализиран EPS {_fmt(norm_eps, 2)} ({n_years} г., инфлация {p['inflation']:.1%}) × P/E {p['shiller_pe']:.0f}",
        "EBITDA": f"EBITDA {_fmt(ebitda_ttm)} × {ev_mult:.1f}, нетен дълг {_fmt(net_debt)}",
    }
    values = {"DCF": dcf, "EPS": eps_v, "Шилър": shiller_v, "EBITDA": ebitda_v}
    methods = [
        {"method": m, "fair": v, "upside": val.upside(v, price), "used": p["use"].get(m, True), "note": notes[m]}
        for m, v in values.items()
    ]
    chosen = [r["fair"] for r in methods if r["used"] and r["fair"] is not None]
    blended = mean(chosen) if chosen else None
    blended_up = val.upside(blended, price)
    spread = (max(chosen) / min(chosen)) if len(chosen) >= 2 and min(chosen) > 0 else None

    # ---- дълг ----
    dm = val.debt_metrics(total_debt, cash, ebitda_ttm, ttm.get("ebit"), ttm.get("interest"),
                          bal.get("equity"), bal.get("current_assets"), bal.get("current_liabilities"))

    # ---- анализатори ----
    target = _mul(info.get("targetMeanPrice"), r_px)
    recom = info.get("recommendationMean")
    analysts = {
        "target": target,
        "upside": val.upside(target, price),
        "recom": recom,
        "recom_label": RECOM_LABELS.get(round(recom)) if recom is not None else None,
        "high": _mul(info.get("targetHighPrice"), r_px),
        "low": _mul(info.get("targetLowPrice"), r_px),
        "count": info.get("numberOfAnalystOpinions"),
    }

    # ---- прогнози ----
    forecasts = [
        {"name": "EPS – очакван растеж тази година", "value": est.get("eps_this_y")},
        {"name": "EPS – очакван растеж следващата година", "value": est.get("eps_next_y")},
        {"name": "EPS – очакван растеж за 5 години (годишно)", "value": est.get("ltg")},
        {"name": "Приходи – очакван растеж тази година", "value": est.get("rev_this_y")},
        {"name": "Приходи – очакван растеж следващата година", "value": est.get("rev_next_y")},
        {"name": "Печалба – последен растеж (тримесечие/година)", "value": info.get("earningsQuarterlyGrowth")},
        {"name": "Приходи – последен растеж", "value": info.get("revenueGrowth")},
    ]

    # ---- Alpha Spread ----
    a = alpha if (alpha and "error" not in alpha) else {}
    manual = bool(p["alpha_manual"])
    a_value = p["alpha_manual"] if manual else a.get("intrinsic")
    a_cur = None if manual else a.get("currency")
    a_price = None if manual else a.get("market_price")
    a_src = "ръчно въведена" if manual else (
        "публичен откъс от търсачка" if a.get("source") == "search"
        else ("страницата на Alpha Spread" if a.get("intrinsic") else None))
    r_a = rate(a_cur)
    comparable = manual or a_cur in (None, "USD") or r_a is not None
    a_orig, a_price_orig = a_value, a_price
    if a_value and a_cur and a_cur != "USD" and r_a is not None:
        a_value, a_price = a_value * r_a, _mul(a_price, r_a)
        fx_notes.append(f"Alpha Spread: {a_orig:,.2f} {a_cur} = {a_value:,.2f} USD (1 {a_cur} = {r_a:.4f} USD).")
    alpha_res = {
        "intrinsic": a_value, "currency": a_cur, "source": a_src, "exchange": a.get("exchange"),
        "market_price": a_price,
        "intrinsic_orig": a_orig, "market_price_orig": a_price_orig, "rate": r_a if (a_cur and a_cur != "USD") else None,
        "upside_own": val.upside(a_value, a_price),
        "upside": val.upside(a_value, price) if (a_value and comparable) else None,
        "comparable": bool(a_value and comparable),
        "page_pct": a.get("pct"),
        "error": (alpha or {}).get("error") if not a_value else None,
        "url": (alpha or {}).get("url") or a.get("url"),
    }
    if a_value and not comparable:
        warnings.append(f"Alpha Spread дава оценка в {a_cur}, а няма курс към USD – оценката не е сравнена с цената "
                        f"(показан е потенциалът спрямо цената в самия Alpha Spread).")

    # ---- риск и възможности ----
    risks, opps = val.assess({
        "net_debt_ebitda": dm["net_debt_ebitda"], "interest_coverage": dm["interest_coverage"],
        "current_ratio": dm["current_ratio"], "fcf_ttm": fcf_ttm, "fcf_hist": fcf_hist,
        "roic": my_roic, "wacc": discount, "blended_upside": blended_up,
        "analyst_upside": analysts["upside"], "recom": recom, "beta": beta, "growth": growth,
        "fair_spread": spread, "market_cape": market_cape,
    })

    return {
        "price": price, "price_source": price_source, "name": info.get("longName"),
        "shares": shares, "beta": beta, "net_debt": net_debt, "growth": growth, "growth_source": g_src,
        "discount_rate": discount, "methods": methods, "blended": blended, "blended_upside": blended_up,
        "verdict": val.verdict(blended_up), "spread": spread, "debt": dm, "roic": my_roic,
        "analysts": analysts, "forecasts": forecasts, "alpha": alpha_res,
        "risks": risks, "opportunities": opps, "risk_level": val.risk_level(risks),
        "warnings": warnings, "fx_notes": fx_notes, "market_cape": market_cape, "multiples": multiples,
    }


def _fmt(x, digits: int = 0) -> str:
    if x is None:
        return "н/д"
    a = abs(x)
    for div, suf in ((1e12, "T"), (1e9, "B"), (1e6, "M")):
        if a >= div:
            return f"{x / div:.2f}{suf}"
    return f"{x:,.{digits}f}"
