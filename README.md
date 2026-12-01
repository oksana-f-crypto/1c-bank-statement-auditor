# 1C Bank Statement Auditor

[English](README.md) | [Русский](README.ru.md)

A Python CLI tool for parsing bank statements in the standard 1C exchange format (`1CClientBankExchange`), performing balance reconciliation, and generating structured financial analytics in JSON.

## Features
- Parses raw bank statement files in `1CClientBankExchange` format
- Performs automated control reconciliation (`reconciliation`) against bank summary totals
- Separates operating revenue from internal transfers between company accounts
- Automatically categorizes expenses by payment purpose and calculates category shares (%)
- Exports a structured management report to `november_audit.json`

## Project Structure
- `bank_1c_auditor.py` — core parser and financial audit script
- `sample_statement_1c.txt` — anonymized sample bank statement in 1C format
- `november_audit.json` — sample output report with analytics

## Quick Start
1. Place your 1C statement file in the project directory and update the file path and `OUR_ACCOUNT` in `bank_1c_auditor.py`.
2. Run the script: `python bank_1c_auditor.py`