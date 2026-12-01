"""Запис на обобщен ред във обща Google таблица (gspread + служебен акаунт).

Настройката е в README.md. Всичко за мрежата е в `write_row`; останалото е чисто и се тества офлайн.
"""
from __future__ import annotations

import datetime as dt
from typing import Optional

SHEET_NAME = "Анализи"   # отделен раздел – не пипа другите ви раздели

HEADER = [
    "Дата", "Тикер", "Компания", "Цена (USD)",
    "DCF (USD)", "EPS метод (USD)", "Шилър (USD)", "EBITDA (USD)",
    "Средна справедлива (USD)", "Потенциал", "Заключение",
    "Нетен дълг (USD)", "Нетен дълг/EBITDA", "ROIC",
    "Целева цена анализатори (USD)", "Потенциал по анализатори", "Препоръка анализатори",
    "Alpha Spread (USD)", "Потенциал по Alpha Spread", "Ниво на риск",
]


def _r(x, d=2):
    return "" if x is None else round(float(x), d)


def build_row(R: dict, ticker: str, today: Optional[dt.date] = None) -> list:
    """Един обобщен ред по резултата от analysis.run_analysis (всичко в USD)."""
    today = today or dt.date.today()
    fair = {m["method"]: m["fair"] for m in R["methods"]}
    an, al, dm = R["analysts"], R["alpha"], R["debt"]
    a_up = al["upside"] if al["upside"] is not None else al["upside_own"]
    return [
        today.isoformat(), ticker, R.get("name") or ticker, _r(R["price"]),
        _r(fair.get("DCF")), _r(fair.get("EPS")), _r(fair.get("Шилър")), _r(fair.get("EBITDA")),
        _r(R["blended"]), _r(R["blended_upside"], 4), R["verdict"],
        _r(R["net_debt"], 0), _r(dm["net_debt_ebitda"]), _r(R["roic"], 4),
        _r(an["target"]), _r(an["upside"], 4), an["recom_label"] or "",
        _r(al["intrinsic"]), _r(a_up, 4), R["risk_level"],
    ]


def find_row(values: list[list], date_str: str, ticker: str) -> Optional[int]:
    """1-базиран номер на реда с тази дата и тикер, иначе None. values[0] е заглавният ред."""
    for i, row in enumerate(values[1:], start=2):
        if len(row) >= 2 and row[0] == date_str and row[1].upper() == ticker.upper():
            return i
    return None


def is_blank(values) -> bool:
    """Истина за напълно празен раздел – Google връща [] или един празен ред ([[]], [['']])."""
    return not any(str(c).strip() for row in (values or []) for c in row)


def _col_letter(n: int) -> str:
    s = ""
    while n:
        n, rem = divmod(n - 1, 26)
        s = chr(65 + rem) + s
    return s


def write_row(secrets, row: list) -> str:
    """Добавя или обновява реда. Връща "добавен" или "обновен". Хвърля изключение при грешка."""
    import gspread

    creds = dict(secrets["gcp_service_account"])
    gc = gspread.service_account_from_dict(creds)
    sh = gc.open_by_key(secrets["sheet_id"])
    try:
        ws = sh.worksheet(SHEET_NAME)
    except gspread.WorksheetNotFound:
        ws = sh.add_worksheet(title=SHEET_NAME, rows=1000, cols=len(HEADER))
    values = ws.get_all_values()
    if is_blank(values):
        ws.update(range_name="A1", values=[HEADER])
        values = [HEADER]
    elif values[0][: len(HEADER)] != HEADER:
        raise RuntimeError(f"В раздела „{SHEET_NAME}“ има други данни в първия ред. "
                           f"Преименувайте или изтрийте този раздел и опитайте пак.")
    n = find_row(values, row[0], row[1])
    if n:
        ws.update(range_name=f"A{n}:{_col_letter(len(row))}{n}", values=[row], value_input_option="USER_ENTERED")
        return "обновен"
    ws.append_row(row, value_input_option="USER_ENTERED")
    return "добавен"


def configured(secrets) -> bool:
    try:
        return "gcp_service_account" in secrets and "sheet_id" in secrets
    except Exception:  # няма файл със secrets
        return False
