import os
import json
import uuid
import requests
import urllib3
from dotenv import load_dotenv

urllib3.disable_warnings(urllib3.exceptions.InsecureRequestWarning)
load_dotenv()
AUTH_KEY = os.getenv("GIGACHAT_AUTH_KEY")

# Фиксированный справочник управленческих статей компании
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


# 1. Получение временного токена GigaChat
def get_access_token(auth_key):
    url = "https://ngw.devices." + "sberbank.ru:9443/api/v2/oauth"
    headers = {
        "Content-Type": "application/x-www-form-urlencoded",
        "Accept": "application/json",
        "RqUID": str(uuid.uuid4()),
        "Authorization": f"Basic {auth_key}",
    }
    response = requests.post(url, headers=headers, data={"scope": "GIGACHAT_API_PERS"}, verify=False, timeout=10)
    response.raise_for_status()
    return response.json()["access_token"]


# 2. AI-классификатор с жёстким справочником и кэшем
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
        "temperature": 0.0,  # нулевая случайность для строгой воспроизводимости отчёта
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

    response = requests.post(url, headers=headers, json=payload, verify=False, timeout=15)
    response.raise_for_status()
    category = response.json()["choices"][0]["message"]["content"].strip()

    # Защита от отклонений: если модель написала что-то вне списка, отправляем в "Прочие"
    if category not in allowed_list:
        category = "Прочие расходы" if is_expense else "Прочие поступления"

    cache[cache_key] = category
    return category


# 3. Парсер выписки формата 1CClientBankExchange
def parse_1c_statement(filename):
    summary = {}
    documents = []
    current_doc = {}
    inside_doc = False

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
            elif key in ("НачальныйОстаток", "ВсегоПоступило", "ВсегоСписано", "КонечныйОстаток"):
                summary[key] = float(value)

    return summary, documents


# 4. Сборка итогового AI-отчёта
def build_ai_audit_report(summary, documents, our_account, token, out_filename):
    expenses_by_cat = {}
    incomes_by_cat = {}
    total_expense = 0.0
    total_income = 0.0
    ai_cache = {}

    for doc in documents:
        amount = float(doc.get("Сумма", 0))
        purpose = doc.get("НазначениеПлатежа", "")
        is_expense = doc.get("ПлательщикСчет", "") == our_account

        category = classify_with_gigachat(purpose, is_expense, token, ai_cache)

        if is_expense:
            total_expense += amount
            expenses_by_cat[category] = round(expenses_by_cat.get(category, 0.0) + amount, 2)
        else:
            total_income += amount
            incomes_by_cat[category] = round(incomes_by_cat.get(category, 0.0) + amount, 2)

    sorted_expenses = dict(sorted(expenses_by_cat.items(), key=lambda x: x[1], reverse=True))
    shares = {cat: round((amt / total_expense) * 100, 1) for cat, amt in sorted_expenses.items()}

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
        "unique_ai_requests": len(ai_cache),
    }

    with open(out_filename, mode="w", encoding="utf-8") as out_file:
        json.dump(report, out_file, ensure_ascii=False, indent=4)

    return report


# --- Запуск AI-аудитора ---
OUR_ACCOUNT = "40807810123200000001"
token = get_access_token(AUTH_KEY)
bank_summary, docs = parse_1c_statement("sample_statement_1c.txt")
res = build_ai_audit_report(bank_summary, docs, OUR_ACCOUNT, token, "ai_audit_report.json")

print(f"Обработано документов: {res['documents_count']} (запросов к GigaChat: {res['unique_ai_requests']})")
print(f"Сверка с банком (расходы / поступления): {res['reconciliation']['expense_diff']} / {res['reconciliation']['income_diff']} руб.")
print("\nПоступления (AI-классификация):", res["incomes_by_category"])
print("\nРасходы по статьям (AI-классификация):")
for cat, amt in res["expenses_by_category"].items():
    print(f"  - {cat}: {amt:.2f} руб. ({res['expense_shares_percent'][cat]}%)")
