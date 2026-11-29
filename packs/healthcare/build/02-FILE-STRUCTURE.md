# Healthcare - file directory structure

Create this once, then every document has exactly one home. Numbered folders keep the order stable on Windows, macOS, Google Drive and a server, and the client can hand the whole folder to an auditor.

```
Healthcare-compliance/
  01-core-compliance/
    cipc-cor14-1/healthcare-cipc-cor14-1-YYYY-MM-DD.pdf
    moi/healthcare-moi-YYYY-MM-DD.pdf
    ... 16 more
  02-facility-licensing-and-premises/
    department-of-health-facility-licence-application/healthcare-department-of-health-facility-licence-application-YYYY-MM-DD.pdf
    premises-compliance-file-for-health-establishments/healthcare-premises-compliance-file-for-health-establishments-YYYY-MM-DD.pdf
    ... 8 more
  03-practitioner-registration/
    hpcsa-registration-certificate/healthcare-hpcsa-registration-certificate-YYYY-MM-DD.pdf
    sanc-registration-certificate/healthcare-sanc-registration-certificate-YYYY-MM-DD.pdf
    ... 7 more
  04-clinical-governance/
    clinical-protocols-and-standard-operating-procedures/healthcare-clinical-protocols-and-standard-operating-procedures-YYYY-MM-DD.pdf
    clinical-governance-committee-terms-of-reference/healthcare-clinical-governance-committee-terms-of-reference-YYYY-MM-DD.pdf
    ... 7 more
  05-patient-records-and-popia/
    patient-records-management-policy/healthcare-patient-records-management-policy-YYYY-MM-DD.pdf
    records-retention-and-disposal-schedule/healthcare-records-retention-and-disposal-schedule-YYYY-MM-DD.pdf
    ... 6 more
  06-medication-management/
    licence-to-possess-medicines/healthcare-licence-to-possess-medicines-YYYY-MM-DD.pdf
    schedule-5-and-6-register/healthcare-schedule-5-and-6-register-YYYY-MM-DD.pdf
    ... 6 more
  07-infection-prevention-and-control/
    infection-prevention-and-control-policy/healthcare-infection-prevention-and-control-policy-YYYY-MM-DD.pdf
    hand-hygiene-compliance-audit/healthcare-hand-hygiene-compliance-audit-YYYY-MM-DD.pdf
    ... 6 more
  08-equipment-emergency-and-safety/
    medical-equipment-asset-register/healthcare-medical-equipment-asset-register-YYYY-MM-DD.pdf
    calibration-and-maintenance-schedule/healthcare-calibration-and-maintenance-schedule-YYYY-MM-DD.pdf
    ... 5 more
  09-people-and-complaints/
    induction-and-competency-record/healthcare-induction-and-competency-record-YYYY-MM-DD.pdf
    staff-training-matrix/healthcare-staff-training-matrix-YYYY-MM-DD.pdf
    ... 6 more
  10-finance-and-billing/
    medical-scheme-provider-contracts/healthcare-medical-scheme-provider-contracts-YYYY-MM-DD.pdf
    patient-billing-and-receipt-template/healthcare-patient-billing-and-receipt-template-YYYY-MM-DD.pdf
    ... 5 more
  99-archive/
  _INDEX/
    document-register.csv
```

## Naming convention

```
<industry>-<document>-<YYYY-MM-DD>-<version>.<ext>
healthcare-health-and-safety-policy-2026-03-10-v1.pdf
healthcare-site-diary-2026-03-10-v1.xlsx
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

