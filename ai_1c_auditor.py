import os
import json
import uuid
from decimal import Decimal, InvalidOperation
import requests

from dotenv import load_dotenv


load_dotenv()
AUTH_KEY = os.getenv("GIGACHAT_AUTH_KEY")

EXPENSE_CATEGORIES = [
    "Банковские комиссии",
    "Страхование",
    "Охрана",
    "Коммунальные услуги и энергия",
    "Связь и телеком",
    "Аренда земли",
    "Закупка товаров и ТМЦ",
    "Обслуживание, ремонт и сервисы",
    "Прочие расходы",
]

INCOME_CATEGORIES = [
    "Выручка от аренды",
    "Внутренний перевод (не выручка)",
    "Прочие поступления",
]


def parse_money(value_str, field_name):
    try:
        return Decimal(value_str.strip())
    except InvalidOperation as exc:
        raise ValueError(f"Некорректная сумма в поле '{field_name}': {value_str!r}") from exc


def get_access_token(auth_key):
    url = "https://ngw.devices." + "sberbank.ru:9443/api/v2/oauth"
    headers = {
        "Content-Type": "application/x-www-form-urlencoded",
        "Accept": "application/json",
        "RqUID": str(uuid.uuid4()),
        "Authorization": f"Basic {auth_key}",
    }
    response = requests.post(url, headers=headers, data={"scope": "GIGACHAT_API_PERS"}, verify="Russian_Trusted_Root_CA.cer", timeout=10)
    response.raise_for_status()
    return response.json()["access_token"]


def classify_with_gigachat(purpose_text, is_expense, token, cache):
    cache_key = (is_expense, purpose_text)
    if cache_key in cache:
        return cache[cache_key]

    allowed_list = EXPENSE_CATEGORIES if is_expense else INCOME_CATEGORIES
    categories_str = "\n".join(f"- {c}" for c in allowed_list)

    url = "https://gigachat.devices." + "sberbank.ru/api/v1/chat/completions"
    headers = {
        "Content-Type": "application/json",
        "Accept": "application/json",
        "Authorization": f"Bearer {token}",
    }
    payload = {
        "model": "GigaChat",
        "temperature": 0.0,
        "messages": [
            {
                "role": "system",
                "content": (
                    "Ты главный бухгалтер и финансовый аналитик. Классифицируй платёж, выбрав "
                    "РОВНО ОДНУ статью строго из списка ниже:\n"
                    f"{categories_str}\n\n"
                    "Правила:\n"
                    "1. 'Плата за землю' в адрес УЗ и ИО / УФК — это 'Аренда земли'.\n"
                    "2. Перевод на собственный счёт в другом банке (VO60071) — это 'Внутренний перевод (не выручка)'.\n"
                    "3. Ответь ТОЛЬКО точным названием выбранной статьи из списка, без кавычек и точек."
                ),
            },
            {"role": "user", "content": purpose_text},
        ],
    }
    response = requests.post(url, headers=headers, json=payload, verify="Russian_Trusted_Root_CA.cer", timeout=15)
    response.raise_for_status()
    category = response.json()["choices"][0]["message"]["content"].strip()

    if category not in allowed_list:
        category = "Прочие расходы" if is_expense else "Прочие поступления"

    cache[cache_key] = category
    return category


def parse_1c_statement(filename, expected_account):
    with open(filename, mode="r", encoding="utf-8") as file:
        lines = [line.strip() for line in file if line.strip()]

    if not lines or not lines[0].startswith("1CClientBankExchange"):
        raise ValueError("Ошибка формата: файл не начинается с заголовка 1CClientBankExchange.")
    if lines[-1] != "КонецФайла":
        raise ValueError("Ошибка целостности: файл повреждён или обрезан (нет метки 'КонецФайла').")

    account_sections = []
    current_acc_section = None
    documents = []
    current_doc = None

    for line in lines[1:-1]:
        if line == "СекцияРасчСчет":
            if current_acc_section is not None or current_doc is not None:
                raise ValueError("Ошибка структуры: вложенная или незакрытая секция перед СекцияРасчСчет.")
            current_acc_section = {}
            continue

        if line == "КонецРасчСчет":
            if current_acc_section is None:
                raise ValueError("Ошибка структуры: найден тег КонецРасчСчет без открытия секции.")
            account_sections.append(current_acc_section)
            current_acc_section = None
            continue

        if line == "КонецДокумента":
            if current_doc is None:
                raise ValueError("Ошибка структуры: найден тег КонецДокумента без открытия документа.")
            documents.append(current_doc)
            current_doc = None
            continue

        if "=" not in line:
            continue

        key, value = line.split("=", maxsplit=1)

        if key == "СекцияДокумент":
            if current_doc is not None or current_acc_section is not None:
                raise ValueError("Ошибка структуры: незакрытая секция перед СекцияДокумент.")
            current_doc = {"ТипДокумента": value}
        elif current_acc_section is not None:
            current_acc_section[key] = value
        elif current_doc is not None:
            current_doc[key] = value

    if current_acc_section is not None or current_doc is not None:
        raise ValueError("Ошибка целостности: в файле осталась незакрытая секция документа или счёта.")

    if len(account_sections) != 1:
        raise ValueError(f"Ожидалась ровно 1 секция расчётного счёта, найдено: {len(account_sections)}.")

    raw_summary = account_sections[0]
    section_account = raw_summary.get("РасчСчет", "")
    if section_account and section_account != expected_account:
        raise ValueError(f"Счёт в выписке ({section_account}) не совпадает с целевым ({expected_account}).")

    summary = {}
    for field in ("НачальныйОстаток", "ВсегоПоступило", "ВсегоСписано", "КонечныйОстаток"):
        if field in raw_summary:
            summary[field] = parse_money(raw_summary[field], field)

    return summary, documents


def build_ai_audit_report(summary, documents, our_account, token, out_filename):
    expenses_by_cat = {}
    incomes_by_cat = {}
    calc_income = Decimal("0.00")
    calc_expense = Decimal("0.00")
    ai_cache = {}

    for idx, doc in enumerate(documents, start=1):
        amount = parse_money(doc.get("Сумма", ""), f"Сумма (документ №{idx})")
        payer_acc = doc.get("ПлательщикСчет", "").strip()
        receiver_acc = doc.get("ПолучательСчет", "").strip()
        purpose = doc.get("НазначениеПлатежа", "")

        if payer_acc == our_account and receiver_acc == our_account:
            raise ValueError(f"Документ №{idx}: плательщик и получатель совпадают ({our_account}).")

        if payer_acc == our_account:
            calc_expense += amount
            cat = classify_with_gigachat(purpose, True, token, ai_cache)
            expenses_by_cat[cat] = expenses_by_cat.get(cat, Decimal("0.00")) + amount
        elif receiver_acc == our_account:
            calc_income += amount
            cat = classify_with_gigachat(purpose, False, token, ai_cache)
            incomes_by_cat[cat] = incomes_by_cat.get(cat, Decimal("0.00")) + amount
        else:
            raise ValueError(f"Документ №{idx} не относится к счёту {our_account}.")

    reconciliation = {}
    if "ВсегоПоступило" in summary:
        diff = calc_income - summary["ВсегоПоступило"]
        reconciliation["income_status"] = "ok" if diff == Decimal("0.00") else "mismatch"
        reconciliation["income_diff"] = str(diff)
    else:
        reconciliation["income_status"] = "not_performed"

    if "ВсегоСписано" in summary:
        diff = calc_expense - summary["ВсегоСписано"]
        reconciliation["expense_status"] = "ok" if diff == Decimal("0.00") else "mismatch"
        reconciliation["expense_diff"] = str(diff)
    else:
        reconciliation["expense_status"] = "not_performed"

    required_balance_fields = ("НачальныйОстаток", "ВсегоПоступило", "ВсегоСписано", "КонечныйОстаток")
    if all(f in summary for f in required_balance_fields):
        expected_closing = summary["НачальныйОстаток"] + summary["ВсегоПоступило"] - summary["ВсегоСписано"]
        balance_diff = expected_closing - summary["КонечныйОстаток"]
        reconciliation["closing_balance_status"] = "ok" if balance_diff == Decimal("0.00") else "mismatch"
        reconciliation["closing_balance_diff"] = str(balance_diff)
    else:
        reconciliation["closing_balance_status"] = "not_performed"

    sorted_expenses = dict(sorted(expenses_by_cat.items(), key=lambda x: x[1], reverse=True))
    shares = (
        {cat: float(round((amt / calc_expense) * Decimal("100"), 1)) for cat, amt in sorted_expenses.items()}
        if calc_expense > Decimal("0.00")
        else {}
    )

    report = {
        "account": our_account,
        "bank_summary": {k: str(v) for k, v in summary.items()},
        "reconciliation": reconciliation,
        "incomes_by_category": {k: str(v) for k, v in incomes_by_cat.items()},
        "expenses_by_category": {k: str(v) for k, v in sorted_expenses.items()},
        "expense_shares_percent": shares,
        "documents_count": len(documents),
        "unique_ai_requests": len(ai_cache),
    }

    with open(out_filename, mode="w", encoding="utf-8") as out_file:
        json.dump(report, out_file, ensure_ascii=False, indent=4)

    return report


if __name__ == "__main__":
    OUR_ACCOUNT = "40807810123200000001"
    token = get_access_token(AUTH_KEY)
    bank_summary, docs = parse_1c_statement("sample_statement_1c.txt", OUR_ACCOUNT)
    res = build_ai_audit_report(bank_summary, docs, OUR_ACCOUNT, token, "ai_audit_report.json")

    print(f"Обработано документов: {res['documents_count']} (запросов к GigaChat: {res['unique_ai_requests']})")
    print("Статус сверки:", res["reconciliation"])
    print("Поступления (AI):", res["incomes_by_category"])
    print("Расходы (AI):", res["expenses_by_category"])