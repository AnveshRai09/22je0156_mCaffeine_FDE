# PEP Brands — PO Approval Tool

**Admission number:** 22JE0156 · **Name:** Anvesh Rai

Small internal web app that replaces the inbox-and-spreadsheet Purchase Order process:
login with roles, a server-enforced approval workflow, action history, and PDF reading.

> Work in progress — full README (live URL, logins, architecture, request journey,
> permission choices, limitations) will be completed before submission.

## Run locally
```bash
python -m venv .venv && source .venv/bin/activate
pip install -r requirements.txt
cp .env.example .env   # fill in values
uvicorn app.main:app --reload
```
