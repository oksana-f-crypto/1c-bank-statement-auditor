# 1C Bank Statement Auditor

[English](README.md) | [Русский](README.ru.md)

# 1C Bank Statement Auditor (Rule-Based & GigaChat LLM)

[English](README.md) | [Русский](README.ru.md)

A Python CLI tool for parsing Russian bank statements in the standard 1C exchange format (`1CClientBankExchange`), performing automated balance reconciliation, and categorizing cash flows using both deterministic rules and **GigaChat LLM API**.

## Features
- Parses raw bank statement files in `1CClientBankExchange` format
- Performs automated control reconciliation (`reconciliation`) against bank summary totals
- Separates operating revenue from internal transfers between company accounts
- **AI-powered categorization (`ai_1c_auditor.py`)** via GigaChat API using closed-set taxonomy, in-memory caching, and response validation (`temperature=0.0`)
- Exports structured management reports to JSON (`november_audit.json`, `ai_audit_report.json`)

## Project Structure
- `bank_1c_auditor.py` — rule-based parser and financial audit script
- `ai_1c_auditor.py` — LLM-powered auditor integrating GigaChat API
- `sample_statement_1c.txt` — anonymized sample bank statement in 1C format
- `ai_audit_report.json` — sample AI-generated management report

## Quick Start
1. Install dependencies: `pip install requests python-dotenv`
2. Create a `.env` file in the project root with your GigaChat authorization key:
   ```text
   GIGACHAT_AUTH_KEY=your_authorization_key
   ```
3. Run the AI auditor: `python ai_1c_auditor.py`
