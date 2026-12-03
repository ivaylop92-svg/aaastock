"""Streamlit интерфейс: streamlit run app.py"""
import datetime as dt
import time

import pandas as pd
import streamlit as st

import analysis
import data_sources as ds
import valuation as val

st.set_page_config(page_title="Оценка на акции", page_icon="📈", layout="wide")

# Проверка, че всички файлове са от една и съща версия (често се качва само част от тях в GitHub)
_missing = [n for n, ok in (
    ("valuation.py", hasattr(val, "SECTOR_MULTIPLES") and hasattr(val, "leader_premium")),
    ("data_sources.py", hasattr(ds, "fetch_peer_multiples")),
) if not ok]
if _missing:
    st.error("Файловете в GitHub не са от една и съща версия. Качете наново: " + ", ".join(_missing)
             + " (заедно с app.py и analysis.py), после рестартирайте приложението.")
    st.stop()

PRICE_MAX_AGE = 60  # секунди – по-стара цена от Yahoo Finance се опреснява автоматично


# ---------------------------------------------------------------------------
# Кеширани заявки (цената от Yahoo Finance се държи в session_state, не тук)
# ---------------------------------------------------------------------------
@st.cache_data(ttl=3600, show_spinner=False)
def load_fundamentals(t: str):
    return ds.fetch_fundamentals(t)


@st.cache_data(ttl=6 * 3600, show_spinner=False)
def load_market_cape():
    return ds.fetch_market_shiller()


@st.cache_data(ttl=3600, show_spinner=False)
def load_alpha(t: str):
    return ds.fetch_alphaspread(t)


@st.cache_data(ttl=3600, show_spinner=False)
def load_peers(tickers: tuple):
    return ds.fetch_peer_multiples(list(tickers))


@st.cache_data(ttl=3600, show_spinner=False)
def load_fx(cur: str):
    return ds.fetch_fx_rate(cur)


def get_price(t: str, force: bool = False) -> dict:
    store = st.session_state.setdefault("prices", {})
    entry = store.get(t)
    if force or entry is None or time.time() - entry["ts"] > PRICE_MAX_AGE:
        res = ds.fetch_price(t)
        res["ts"] = time.time()
        if "error" in res and entry is not None and "error" not in entry:
            res = {**entry, "stale_error": res["error"]}
        store[t] = res
        return res
    return entry


def money(x, d=2):
    return "н/д" if x is None else f"{x:,.{d}f}"


def big(x):
    if x is None:
        return "н/д"
    for div, suf in ((1e12, " трлн"), (1e9, " млрд"), (1e6, " млн")):
        if abs(x) >= div:
            return f"{x / div:,.2f}{suf}"
    return f"{x:,.0f}"


def pct(x, d=1):
    return "н/д" if x is None else f"{x:+.{d}%}"


def plain_pct(x, d=1):
    return "н/д" if x is None else f"{x:.{d}%}"


# ---------------------------------------------------------------------------
# Заглавие и избор на тикер
# ---------------------------------------------------------------------------
st.title("📈 Фундаментална оценка на акции")
c1, c2, c3 = st.columns([2, 1, 1])
ticker_in = c1.text_input("Тикер (напр. AAPL, MSFT, KO)", value=st.session_state.get("ticker", "AAPL")).strip().upper()
if c2.button("Анализирай", type="primary", use_container_width=True):
    st.session_state["ticker"] = ticker_in
    st.session_state["do_export"] = True
    st.session_state.get("prices", {}).pop(ticker_in, None)
refresh = c3.button("Обнови цената", use_container_width=True)

ticker = st.session_state.get("ticker")
if not ticker:
    st.info("Въведете тикер и натиснете „Анализирай“.")
    st.stop()

with st.spinner(f"Взимам данни за {ticker}…"):
    pricedata = get_price(ticker, force=refresh)
    fund = load_fundamentals(ticker)
    market = load_market_cape()
    alpha = load_alpha(ticker)

market_cape = market.get("cape") if market and "error" not in market else None

# ---------------------------------------------------------------------------
# Странична лента с допускания
# ---------------------------------------------------------------------------
sb = st.sidebar
sb.header("Допускания")
beta_guess = None
if fund and "error" not in fund:
    beta_guess = fund["info"].get("beta")
auto_dr = val.capm_discount_rate(beta_guess)

sb.subheader("DCF")
discount = sb.slider("Норма на дисконтиране", 0.05, 0.15, float(round(auto_dr, 3)), 0.005, format="%.3f",
                     key=f"dr_{ticker}", help="По подразбиране е от CAPM (бета на акцията).")
terminal = sb.slider("Дългосрочен растеж", 0.0, 0.04, 0.025, 0.005, format="%.3f")
fcf_basis = sb.radio("Базов FCF", ["Последните 12 месеца", "Средно за 3 години"])
sb.subheader("Растеж")
manual_g = sb.checkbox("Задай растежа ръчно")
g_val = sb.slider("Годишен растеж на печалбата/FCF", -0.05, 0.30, 0.08, 0.005, format="%.3f") if manual_g else None
sb.subheader("Множители (EPS и EBITDA)")
sector_mode = sb.checkbox("По сектор, не фиксирани числа", value=True,
                          help="P/E и EV/EBITDA се вземат от ориентир за сектора на компанията или от медиана на сравнимите компании, които посочите.")
leader_bonus = sb.checkbox("Бонус за лидери (до +30%)", value=True, disabled=not sector_mode,
                           help="По ROIC, растеж на приходите, нетна маржа и размер.")
peers_in = sb.text_input("Сравними компании (тикери със запетая, по желание)", disabled=not sector_mode,
                         help="Напр. за AMD: NVDA, INTC, AVGO. Ако са посочени, медианата им замества ориентира за сектора.")
if sector_mode:
    exit_pe, ebitda_mult = 18.0, 12.0   # резервни, ако секторът е неизвестен
else:
    exit_pe = sb.slider("Целеви P/E след 5 години", 8.0, 35.0, 18.0, 0.5)
    ebitda_mult = sb.slider("EV/EBITDA мултипликатор", 5.0, 25.0, 12.0, 0.5)
sb.subheader("EPS метод")
req_ret = sb.slider("Желана годишна доходност", 0.06, 0.20, 0.10, 0.005, format="%.3f")
sb.subheader("Шилър")
sh_pe = sb.slider("Целеви P/E (CAPE)", 10.0, 35.0, 18.0, 0.5)
infl = sb.slider("Инфлация за корекция на EPS", 0.0, 0.06, 0.025, 0.005, format="%.3f")
sb.subheader("Кои методи да влизат в средната оценка")
use = {m: sb.checkbox(m, value=True, key=f"use_{m}") for m in ("DCF", "EPS", "Шилър", "EBITDA")}
sb.subheader("Alpha Spread (ръчно, ако не се чете автоматично)")
alpha_manual = sb.number_input("Вътрешна стойност на акция", min_value=0.0, value=0.0, step=1.0) or None

peer_tickers = tuple(dict.fromkeys(
    t.strip().upper() for t in peers_in.replace(";", ",").split(",") if t.strip() and t.strip().upper() != ticker))[:8]
peer_data = None
if sector_mode and peer_tickers:
    with st.spinner("Взимам множители на сравнимите компании…"):
        pm = load_peers(peer_tickers)
    if "error" in pm:
        sb.warning(pm["error"])
    else:
        peer_data = pm

params = {
    "discount_rate": discount, "terminal_growth": terminal,
    "fcf_basis": "avg3" if fcf_basis.startswith("Средно") else "ttm",
    "growth_override": g_val, "exit_pe": exit_pe, "required_return": req_ret,
    "shiller_pe": sh_pe, "inflation": infl, "ebitda_multiple": ebitda_mult,
    "use": use, "alpha_manual": alpha_manual,
    "sector_mode": sector_mode, "leader_bonus": leader_bonus, "peer_multiples": peer_data,
}
# Курсове към USD за валутите, които се срещат в данните (отчети, борсова цена, Alpha Spread)
currencies = set()
if pricedata and "error" not in pricedata:
    currencies.add(pricedata.get("currency"))
if fund and "error" not in fund:
    currencies |= {fund["info"].get("financialCurrency"), fund["info"].get("currency")}
if alpha and "error" not in alpha:
    currencies.add(alpha.get("currency"))
fx, fx_errors = {}, []
for c in sorted(x for x in currencies if x and x != "USD"):
    res = load_fx(c)
    if "rate" in res:
        fx[c] = res["rate"]
    else:
        fx_errors.append(res["error"])

R = analysis.run_analysis(pricedata, fund, market_cape, alpha, params, fx)
if "multiples" not in R:
    st.error("Файлът analysis.py в GitHub е от по-стара версия. Качете го наново (заедно с app.py, "
             "valuation.py и data_sources.py), после рестартирайте приложението.")
    st.stop()

# ---------------------------------------------------------------------------
# Горна лента
# ---------------------------------------------------------------------------
if pricedata and pricedata.get("stale_error"):
    st.warning(f"Не успях да опресня цената ({pricedata['stale_error']}). Показвам последната успешна.")
if fund and "error" in fund:
    st.error(f"Отчети: {fund['error']}")
for e in fx_errors:
    st.warning(e)
for w in R["warnings"]:
    st.warning(w)
for n in R["fx_notes"]:
    st.info(n)

if R["price"] is None:
    st.stop()

st.subheader(f"{R['name'] or ticker} ({ticker})")
st.caption("Всички суми са в USD. Данните в други валути се преобразуват по текущия курс.")
m1, m2, m3, m4, m5 = st.columns(5)
m1.metric("Текуща цена", money(R["price"]), help=f"Източник: {R['price_source']}")
m2.metric("Средна справедлива цена", money(R["blended"]), pct(R["blended_upside"]))
m3.metric("Заключение", R["verdict"])
m4.metric("Ниво на риск", R["risk_level"])
m5.metric("ROIC", plain_pct(R["roic"]))
if pricedata and "ts" in pricedata and "error" not in pricedata:
    st.caption(f"Цена от Yahoo Finance, взета в {dt.datetime.fromtimestamp(pricedata['ts']):%H:%M:%S} "
               f"(безплатните данни на Yahoo може да са със забавяне до ~15 мин). Опреснява се автоматично на всяка минута при действие.")

# ---- запис в общата Google таблица ----
import sheets_export as sx

sheet_on = sx.configured(st.secrets)
row = sx.build_row(R, ticker)
if sheet_on and st.session_state.pop("do_export", False):
    try:
        st.session_state["export_msg"] = ("ok", f"Редът за {ticker} е {sx.write_row(st.secrets, row)} в Google таблицата.")
    except Exception as e:
        st.session_state["export_msg"] = ("err", f"Не успях да запиша в таблицата: {e}")
if sheet_on:
    kind, msg = st.session_state.get("export_msg", (None, None))
    if kind == "ok":
        st.success(msg)
    elif kind == "err":
        st.error(msg)
    if st.button("Запиши отново в таблицата"):
        st.session_state["do_export"] = True
        st.rerun()
else:
    st.caption("Google таблицата не е настроена – вижте стъпките в README.md, раздел „Обща Google таблица“.")

tabs = st.tabs(["Оценка", "Дълг и ROIC", "Прогнози и анализатори", "Alpha Spread", "Риск и възможности", "Данни"])

# ---- Оценка ----
with tabs[0]:
    rows = [{
        "Метод": r["method"],
        "В средната": "да" if r["used"] else "не",
        "Справедлива цена": money(r["fair"]),
        "Потенциал": pct(r["upside"]),
        "Допускания": r["note"],
    } for r in R["methods"]]
    st.dataframe(pd.DataFrame(rows), hide_index=True, use_container_width=True)
    mu = R["multiples"]
    if mu["sector_mode"]:
        line = (f"**Множители за EPS и EBITDA:** {mu['source']}. Базови: P/E {mu['base_pe']:.1f}, "
                f"EV/EBITDA {mu['base_ev_ebitda']:.1f}.")
        if mu["premium"] > 0:
            line += (f" Бонус за лидер **+{mu['premium']:.0%}** ({'; '.join(mu['premium_why'])}) → "
                     f"използвани P/E {mu['pe_used']:.1f}, EV/EBITDA {mu['ev_used']:.1f}.")
        else:
            line += " Няма бонус за лидер."
        st.markdown(line)
        if mu["peers"]:
            st.dataframe(pd.DataFrame([{"Тикер": r["ticker"], "Компания": r["name"],
                                        "P/E": None if r["pe"] is None else round(r["pe"], 1),
                                        "EV/EBITDA": None if r["ev_ebitda"] is None else round(r["ev_ebitda"], 1)}
                                       for r in mu["peers"]]), hide_index=True, use_container_width=True)
    chart = {r["method"]: r["fair"] for r in R["methods"] if r["fair"] is not None}
    chart["Анализатори"] = R["analysts"]["target"]
    chart["Alpha Spread"] = R["alpha"]["intrinsic"] if R["alpha"]["comparable"] else None
    chart["Текуща цена"] = R["price"]
    chart = {k: v for k, v in chart.items() if v is not None}
    st.bar_chart(pd.Series(chart, name="Цена"))
    st.caption(f"Растеж, използван в моделите: {plain_pct(R['growth'])} ({R['growth_source']}). "
               f"Дисконт: {plain_pct(R['discount_rate'])}. "
               + (f"S&P 500 CAPE сега: {market_cape:.1f}." if market_cape else ""))
    if R["spread"] and R["spread"] > 2.5:
        st.warning("Методите дават много различни резултати – оценката е ненадеждна. Прегледайте допусканията.")

# ---- Дълг и ROIC ----
with tabs[1]:
    d = R["debt"]
    a, b, c = st.columns(3)
    a.metric("Общ дълг", big(d["total_debt"]))
    b.metric("Пари и краткосрочни инвестиции", big(d["cash"]))
    c.metric("Нетен дълг", big(d["net_debt"]))
    a, b, c, e = st.columns(4)
    a.metric("Нетен дълг / EBITDA", "н/д" if d["net_debt_ebitda"] is None else f"{d['net_debt_ebitda']:.2f}x")
    b.metric("Дълг / собствен капитал", "н/д" if d["debt_equity"] is None else f"{d['debt_equity']:.2f}x")
    c.metric("Покритие на лихвите (EBIT/лихви)", "н/д" if d["interest_coverage"] is None else f"{d['interest_coverage']:.1f}x")
    e.metric("Текуща ликвидност", "н/д" if d["current_ratio"] is None else f"{d['current_ratio']:.2f}")
    a, b = st.columns(2)
    a.metric("ROIC", plain_pct(R["roic"]))
    b.metric("Цена на капитала (дисконт)", plain_pct(R["discount_rate"]))
    st.caption("ROIC = EBIT × (1 − данък) / (дълг + собствен капитал − пари). Над цената на капитала означава, че бизнесът създава стойност.")

# ---- Прогнози и анализатори ----
with tabs[2]:
    left, right = st.columns(2)
    with left:
        st.markdown("**Прогнози за развитие**")
        st.dataframe(pd.DataFrame([{"Показател": f["name"], "Стойност": plain_pct(f["value"])} for f in R["forecasts"]]),
                     hide_index=True, use_container_width=True)
    with right:
        an = R["analysts"]
        st.markdown("**Оценка от анализаторите**")
        x, y = st.columns(2)
        x.metric("Средна целева цена", money(an["target"]), pct(an["upside"]))
        y.metric("Препоръка", an["recom_label"] or "н/д",
                 help="Скала 1–5: 1 = силно купувай, 5 = силно продавай" if an["recom"] else None)
        st.write(f"Диапазон на целите: {money(an['low'])} – {money(an['high'])}"
                 + (f" · брой анализатори: {an['count']}" if an["count"] else ""))

# ---- Alpha Spread ----
with tabs[3]:
    al = R["alpha"]
    if al["intrinsic"]:
        cur = " USD" if al["comparable"] else (f" {al['currency']}" if al["currency"] else "")
        up = al["upside"] if al["upside"] is not None else al["upside_own"]
        x, y, z = st.columns(3)
        x.metric("Вътрешна стойност (Alpha Spread)", f"{money(al['intrinsic'])}{cur}", pct(up))
        y.metric("Цена в Alpha Spread", "н/д" if al["market_price"] is None else f"{money(al['market_price'])}{cur}")
        z.metric("Заключение", val.verdict(up))
        st.caption(f"Източник: {al['source']}"
                   + (f", листинг: {al['exchange'].upper()}" if al["exchange"] else "")
                   + ". Откъсът в търсачката е снимка от момента на последното индексиране, затова цената в Alpha Spread "
                     "може да се различава от текущата. Потенциалът е спрямо "
                   + ("текущата цена от Yahoo Finance." if al["upside"] is not None else "цената в самия Alpha Spread (валутите се различават)."))
        if al["rate"]:
            st.caption(f"Оригинал: {money(al['intrinsic_orig'])} {al['currency']}"
                       + (f", цена {money(al['market_price_orig'])} {al['currency']}" if al["market_price_orig"] else "")
                       + f". Курс: 1 {al['currency']} = {al['rate']:.4f} USD.")
    else:
        st.info("Не успях да прочета оценката на Alpha Spread автоматично"
                + (f" ({al['error']})" if al["error"] else "")
                + ". Потърсете в Google „alphaspread ТИКЕР“, вземете вътрешната стойност от откъса и я въведете в страничната лента.")
    st.link_button("Отвори Alpha Spread", al["url"] or ds.alphaspread_url(ticker))

# ---- Риск и възможности ----
with tabs[4]:
    left, right = st.columns(2)
    with left:
        st.markdown(f"**Рискове (общо ниво: {R['risk_level']})**")
        if R["risks"]:
            for r in R["risks"]:
                st.markdown(f"- {'🔴' if r['level'] == 'високо' else '🟠'} {r['text']}")
        else:
            st.write("Не са открити значими рискове по тези правила.")
    with right:
        st.markdown("**Възможности**")
        if R["opportunities"]:
            for o in R["opportunities"]:
                st.markdown(f"- 🟢 {o}")
        else:
            st.write("Не са открити ясно изразени възможности по тези правила.")
    st.caption("Оценката на риска е по прости правила върху числата по-горе. Не включва новини, конкуренция, регулации и други качествени фактори.")

# ---- Данни ----
with tabs[5]:
    if fund and "error" not in fund:
        an_ = fund["annual"]
        df = pd.DataFrame({"Година": an_["years_eps"], "Diluted EPS": an_["eps"]}) if an_["eps"] else None
        if df is not None:
            st.markdown("**Годишен EPS (за Шилър метода)**")
            st.dataframe(df, hide_index=True)
        if an_["fcf"]:
            st.markdown("**Годишен свободен паричен поток**")
            st.dataframe(pd.DataFrame({"Година": an_["years_fcf"], "FCF": an_["fcf"]}), hide_index=True)
    if fund and "error" not in fund:
        with st.expander("Суровите данни от Yahoo Finance"):
            st.json({"info": fund["info"], "прогнози": fund["estimates"]})

st.divider()
st.caption("Образователен инструмент, не е инвестиционен съвет. Оценките зависят изцяло от допусканията и от качеството на безплатните източници на данни.")
