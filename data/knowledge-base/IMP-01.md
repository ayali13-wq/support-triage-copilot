# CSV import errors

Document ID: IMP-01
Status: current

## IMP-01#missing-email-header Missing email header

IMPORT_101 means the CSV has no required email header. Add a column named email, use the first row for column names, and retry the import. The header must match the spelling shown here.

## IMP-01#duplicate-emails Duplicate emails

IMPORT_204 means at least one email address appears more than once. Deduplicate the email column, keep one row per address, and retry. A failed validation writes no new contact records. If the customer omits the error code, ask for the code in the import summary.
