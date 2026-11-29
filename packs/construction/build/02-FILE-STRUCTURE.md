# Construction - file directory structure

Create this once, then every document has exactly one home. Numbered folders keep the order stable on Windows, macOS, Google Drive and a server, and the client can hand the whole folder to an auditor.

```
Construction-compliance/
  01-core-compliance/
    cipc-cor14-1/construction-cipc-cor14-1-YYYY-MM-DD.pdf
    moi/construction-moi-YYYY-MM-DD.pdf
    ... 16 more
  02-cidb-tenders-and-capability/
    cidb-registration-certificate/construction-cidb-registration-certificate-YYYY-MM-DD.pdf
    cidb-grading-report/construction-cidb-grading-report-YYYY-MM-DD.pdf
    ... 6 more
  03-contracts-and-commercial/
    main-contract-selection-sheet-jbcc-saice-gcc/construction-main-contract-selection-sheet-jbcc-saice-gcc-YYYY-MM-DD.pdf
    scope-of-works-and-specifications/construction-scope-of-works-and-specifications-YYYY-MM-DD.pdf
    ... 7 more
  04-health-and-safety/
    health-and-safety-policy/construction-health-and-safety-policy-YYYY-MM-DD.pdf
    baseline-risk-assessment/construction-baseline-risk-assessment-YYYY-MM-DD.pdf
    ... 13 more
  05-site-operations-and-quality/
    site-diary/construction-site-diary-YYYY-MM-DD.pdf
    daily-labour-and-plant-return/construction-daily-labour-and-plant-return-YYYY-MM-DD.pdf
    ... 10 more
  06-environmental-and-municipal/
    environmental-management-plan/construction-environmental-management-plan-YYYY-MM-DD.pdf
    waste-and-rubble-disposal-register/construction-waste-and-rubble-disposal-register-YYYY-MM-DD.pdf
    ... 5 more
  07-labour-and-people/
    induction-and-training-register/construction-induction-and-training-register-YYYY-MM-DD.pdf
    subcontractor-labour-compliance-pack/construction-subcontractor-labour-compliance-pack-YYYY-MM-DD.pdf
    ... 6 more
  08-plant-equipment-and-vehicles/
    plant-and-equipment-register/construction-plant-and-equipment-register-YYYY-MM-DD.pdf
    maintenance-and-inspection-log/construction-maintenance-and-inspection-log-YYYY-MM-DD.pdf
    ... 2 more
  09-finance-and-close-out/
    credit-application-and-terms-of-trade/construction-credit-application-and-terms-of-trade-YYYY-MM-DD.pdf
    debtors-and-retention-ledger/construction-debtors-and-retention-ledger-YYYY-MM-DD.pdf
    ... 1 more
  99-archive/
  _INDEX/
    document-register.csv
```

## Naming convention

```
<industry>-<document>-<YYYY-MM-DD>-<version>.<ext>
construction-health-and-safety-policy-2026-03-10-v1.pdf
construction-site-diary-2026-03-10-v1.xlsx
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

