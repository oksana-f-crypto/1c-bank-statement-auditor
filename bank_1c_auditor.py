import json


# 1. Классификатор расходов по назначению платежа
def detect_expense_category(purpose):
    text = purpose.lower()
    if "плата за прием" in text or "комисси" in text:
        return "Банковские комиссии"
    elif "страхов" in text:
        return "Страхование"
    elif "охран" in text:
        return "Охрана"
    elif "газ " in text or "эл.эн" in text or "водоснабж" in text:
        return "Коммунальные услуги и энергия"
    elif "связи" in text or "абонентская плата" in text:
        return "Связь и телеком"
    elif "плата за землю" in text:
        return "Аренда земли (УФК)"
    elif "за товары" in text or "оплата за товары" in text or "хоз.товары" in text:
        return "Закупка товаров и ТМЦ"
    elif "ремонт" in text or "техобслужив" in text or "обслуживание" in text or "дератизац" in text or "лицензи" in text or "медосмотр" in text or "шиномонтаж" in text:
        return "Обслуживание, ремонт и сервисы"
    else:
        return "Прочие расходы"


# 2. Классификатор поступлений (отделяем выручку от внутренних переводов)
def detect_income_category(purpose):
    text = purpose.lower()
    if "на собственный счет" in text or "vo60071" in text:
        return "Внутренний перевод (не выручка)"
    elif "ар.пл" in text or "арендн" in text:
        return "Доходы от аренды"
    else:
        return "Прочие поступления"


# 3. Парсер формата 1CClientBankExchange
def parse_1c_statement(filename):
    summary = {}
    documents = []
    current_doc = {}
    inside_doc = False

    # Если при запуске появится ошибка кодировки, замените "utf-8" на "windows-1251"
    with open(filename, mode="r", encoding="utf-8") as file:
        for raw_line in file:
            line = raw_line.strip()
            if not line or "=" not in line:
                if line == "КонецДокумента" and inside_doc:
                    documents.append(current_doc)
                    current_doc = {}
                    inside_doc = False
                continue

            key, value = line.split("=", maxsplit=1)

            if key == "СекцияДокумент":
                inside_doc = True
                current_doc = {"ТипДокумента": value}
            elif inside_doc:
                current_doc[key] = value
            else:
                if key in ("НачальныйОстаток", "ВсегоПоступило", "ВсегоСписано", "КонечныйОстаток"):
                    summary[key] = float(value)

    return summary, documents


# 4. Расчёт сводки, проверка с банком и сохранение в JSON
def build_audit_report(summary, documents, our_account, out_filename):
    expenses_by_cat = {}
    incomes_by_cat = {}
    total_expense = 0.0
    total_income = 0.0

    for doc in documents:
        amount = float(doc.get("Сумма", 0))
        purpose = doc.get("НазначениеПлатежа", "")
        payer_acc = doc.get("ПлательщикСчет", "")

        if payer_acc == our_account:
            total_expense += amount
            cat = detect_expense_category(purpose)
            expenses_by_cat[cat] = round(expenses_by_cat.get(cat, 0.0) + amount, 2)
        else:
            total_income += amount
            cat = detect_income_category(purpose)
            incomes_by_cat[cat] = round(incomes_by_cat.get(cat, 0.0) + amount, 2)

    # Сортируем расходы от самой крупной статьи к самой мелкой
    sorted_expenses = dict(sorted(expenses_by_cat.items(), key=lambda x: x[1], reverse=True))

    shares = {
        cat: round((amt / total_expense) * 100, 1)
        for cat, amt in sorted_expenses.items()
    }

    report = {
        "bank_summary": summary,
        "reconciliation": {
            "income_diff": round(total_income - summary.get("ВсегоПоступило", 0), 2),
            "expense_diff": round(total_expense - summary.get("ВсегоСписано", 0), 2),
        },
        "incomes_by_category": incomes_by_cat,
        "expenses_by_category": sorted_expenses,
        "expense_shares_percent": shares,
        "documents_count": len(documents),
    }

    with open(out_filename, mode="w", encoding="utf-8") as out_file:
        json.dump(report, out_file, ensure_ascii=False, indent=4)

    return report


# --- Запуск ---
OUR_ACCOUNT = "40807810123200000001"
bank_summary, docs = parse_1c_statement("Projects/sample_statement_1c.txt")
res = build_audit_report(bank_summary, docs, OUR_ACCOUNT, "Projects/november_audit.json")

print(f"Всего документов: {res['documents_count']}")
print(f"Сверка с банком (расхождение по расходам): {res['reconciliation']['expense_diff']} руб.")
print(f"Сверка с банком (расхождение по поступлениям): {res['reconciliation']['income_diff']} руб.")
print("\nПоступления по видам:", res["incomes_by_category"])
print("\nТОП статей расходов:")
for cat, amt in res["expenses_by_category"].items():
    print(f"  - {cat}: {amt:.2f} руб. ({res['expense_shares_percent'][cat]}%)")