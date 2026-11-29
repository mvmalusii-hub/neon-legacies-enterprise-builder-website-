# Retail - file directory structure

Create this once, then every document has exactly one home. Numbered folders keep the order stable on Windows, macOS, Google Drive and a server, and the client can hand the whole folder to an auditor.

```
Retail-compliance/
  01-core-compliance/
    cipc-cor14-1/retail-cipc-cor14-1-YYYY-MM-DD.pdf
    moi/retail-moi-YYYY-MM-DD.pdf
    ... 16 more
  02-trading-and-licensing/
    municipal-trading-licence-application/retail-municipal-trading-licence-application-YYYY-MM-DD.pdf
    zoning-and-land-use-confirmation/retail-zoning-and-land-use-confirmation-YYYY-MM-DD.pdf
    ... 8 more
  03-consumer-protection/
    consumer-protection-act-compliance-checklist/retail-consumer-protection-act-compliance-checklist-YYYY-MM-DD.pdf
    returns-and-refunds-policy/retail-returns-and-refunds-policy-YYYY-MM-DD.pdf
    ... 8 more
  04-store-operations/
    opening-and-closing-checklist/retail-opening-and-closing-checklist-YYYY-MM-DD.pdf
    cash-handling-and-banking-procedure/retail-cash-handling-and-banking-procedure-YYYY-MM-DD.pdf
    ... 9 more
  05-supply-chain/
    supplier-agreement-template/retail-supplier-agreement-template-YYYY-MM-DD.pdf
    credit-application-and-terms-of-trade/retail-credit-application-and-terms-of-trade-YYYY-MM-DD.pdf
    ... 4 more
  06-employment/
    job-descriptions-and-organogram/retail-job-descriptions-and-organogram-YYYY-MM-DD.pdf
    employee-handbook/retail-employee-handbook-YYYY-MM-DD.pdf
    ... 7 more
  07-health-safety-and-security/
    health-and-safety-policy/retail-health-and-safety-policy-YYYY-MM-DD.pdf
    general-risk-assessment/retail-general-risk-assessment-YYYY-MM-DD.pdf
    ... 7 more
  08-popia-and-customer-data/
    privacy-notice-for-customers/retail-privacy-notice-for-customers-YYYY-MM-DD.pdf
    customer-database-consent-record/retail-customer-database-consent-record-YYYY-MM-DD.pdf
    ... 1 more
  99-archive/
  _INDEX/
    document-register.csv
```

## Naming convention

```
<industry>-<document>-<YYYY-MM-DD>-<version>.<ext>
retail-health-and-safety-policy-2026-03-10-v1.pdf
retail-site-diary-2026-03-10-v1.xlsx
```

- **lowercase, hyphens, no spaces** - survives email, Drive and every script
- **date is the issue date, not the upload date**
- **bump the version, never overwrite** a signed document
- one document = one file; a scan and its original live in the same folder

## Register

Keep `_INDEX/document-register.csv` updated - it is the file an auditor asks for first, and the same list is supplied as `03-INDEX.csv`.

> **Scope.** Neon Legacies Enterprise Builder provides administrative and
> documentation support only. This pack is a document roadmap, a filing structure
> and drafting support - it is not legal, accounting, tax, engineering or clinical
> advice. Items marked **PRO** must be completed or reviewed by a registered
> professional. Government filing fees, licences and registrations are paid
> directly by the client. Regulations and municipal requirements change: confirm
> the current version of any Act, regulation or by-law before relying on it.
> Nothing is submitted on the client's behalf without written approval.

