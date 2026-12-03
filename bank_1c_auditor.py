import json
from decimal import Decimal, InvalidOperation


def parse_money(value_str, field_name):
    """Безопасный перевод строки в точный денежный тип Decimal."""
    try:
        return Decimal(value_str.strip())
    except InvalidOperation as exc:
        raise ValueError(f"Некорректная сумма в поле '{field_name}': {value_str!r}") from exc


def parse_1c_statement(filename, expected_account):
    """Строгий парсер формата 1CClientBankExchange с проверкой целостности."""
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
        raise ValueError(
            f"Ожидалась ровно 1 секция расчётного счёта, найдено: {len(account_sections)}. "
            "Многосчётовые выписки не поддерживаются в v1."
        )

    raw_summary = account_sections[0]
    section_account = raw_summary.get("РасчСчет", "")
    if section_account and section_account != expected_account:
        raise ValueError(f"Счёт в выписке ({section_account}) не совпадает с целевым ({expected_account}).")

    summary = {}
    for field in ("НачальныйОстаток", "ВсегоПоступило", "ВсегоСписано", "КонечныйОстаток"):
        if field in raw_summary:
            summary[field] = parse_money(raw_summary[field], field)

    return summary, documents


def classify_expense(purpose_text):
    text = purpose_text.lower()
    if "комиссия" in text:
        return "Банковские комиссии"
    if "страхован" in text:
        return "Страхование"
    if "охран" in text:
        return "Охрана"
    if "плата за землю" in text:
        return "Аренда земли"
    if "техобслуживан" in text or "работ" in text:
        return "Обслуживание и работы"
    if "товар" in text:
        return "Закупка товаров"
    return "Прочие расходы"


def build_audit_report(summary, documents, our_account, out_filename):
    expenses_by_cat = {}
    operating_revenue = Decimal("0.00")
    internal_transfers = Decimal("0.00")
    calc_income = Decimal("0.00")
    calc_expense = Decimal("0.00")

    for idx, doc in enumerate(documents, start=1):
        amount = parse_money(doc.get("Сумма", ""), f"Сумма (документ №{idx})")
        payer_acc = doc.get("ПлательщикСчет", "").strip()
        receiver_acc = doc.get("ПолучательСчет", "").strip()
        purpose = doc.get("НазначениеПлатежа", "")

        if payer_acc == our_account and receiver_acc == our_account:
            raise ValueError(f"Документ №{idx}: плательщик и получатель совпадают ({our_account}).")

        if payer_acc == our_account:
            calc_expense += amount
            cat = classify_expense(purpose)
            expenses_by_cat[cat] = expenses_by_cat.get(cat, Decimal("0.00")) + amount
        elif receiver_acc == our_account:
            calc_income += amount
            if "vo60071" in purpose.lower() or "собствен" in purpose.lower():
                internal_transfers += amount
            else:
                operating_revenue += amount
        else:
            raise ValueError(
                f"Документ №{idx} не относится к счёту {our_account} "
                f"(плательщик: {payer_acc}, получатель: {receiver_acc})."
            )

    # 1. Проверка контрольных оборотов (если присутствуют в шапке)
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

    # 2. Проверка формулы конечного остатка: НачОстаток + Поступления - Списания == КонОстаток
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
        "income_breakdown": {
            "total_inflow": str(calc_income),
            "operating_revenue": str(operating_revenue),
            "internal_transfers": str(internal_transfers),
        },
        "expenses_by_category": {k: str(v) for k, v in sorted_expenses.items()},
        "expense_shares_percent": shares,
        "documents_count": len(documents),
    }

    with open(out_filename, mode="w", encoding="utf-8") as out_file:
        json.dump(report, out_file, ensure_ascii=False, indent=4)

    return report


if __name__ == "__main__":
    OUR_ACCOUNT = "40807810123200000001"
    bank_summary, docs = parse_1c_statement("sample_statement_1c.txt", OUR_ACCOUNT)
    res = build_audit_report(bank_summary, docs, OUR_ACCOUNT, "november_audit.json")

    print(f"Обработано документов: {res['documents_count']}")
    print("Статус сверки:", res["reconciliation"])
    print("Выручка и переводы:", res["income_breakdown"])
    print("Расходы по статьям:", res["expenses_by_category"])