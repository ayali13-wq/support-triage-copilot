# Support triage copilot: Start here

Read the assignment PDF for the project requirements and grading. This ZIP supplies the fictional company records, practice tickets, and an evaluation template. Each student builds their own app, including the model call, document search, MCP server and client integration, operator approval, and local ticket storage.

## What is in each folder?

| Folder | What you will find | How your app or evaluation uses it |
| --- | --- | --- |
| [`knowledge-base/`](knowledge-base/) | Twelve Markdown documents covering exports, imports, login, billing, incidents, integrations, and follow-up rules. These are the fictional company's support docs. | Use them as the source material for RAG. Index the documents by section and keep the section ID and document status with the text. For example, `EXP-01#format-entitlement` identifies the export plan rules. The billing docs include an archived policy so you can test whether the app uses the current rules. |
| [`mock/`](mock/) | [`accounts.json`](mock/accounts.json), a small set of fictional customer accounts with plan and feature settings. | Use it as the data source for your read-only MCP lookup. The docs tell you **which plans allow scheduled exports**. The lookup tells you **which plan a particular customer has**. Return a clear result when the ID is unknown. Simulate an unavailable lookup to exercise your timeout handling. |
| [`eval/`](eval/) | [`development-cases.json`](eval/development-cases.json) contains eight example tickets and their expected results. [`results-template.csv`](eval/results-template.csv) gives you one row per ticket for each version of your app. | Send the ticket text to your app, along with the case ID if useful for tracing. Keep the `expected` fields in the evaluation runner so it can score the result after the model responds. Use the CSV to compare the baseline and RAG runs. |

## What to do first

1. **Build the baseline.** Open `eval/development-cases.json` and try D4, the CSV import error. Pass the ticket text to your model and validate the response against your schema. Record the outcome even if the baseline gets the answer wrong. The baseline runs without retrieved documents.
2. **Add document search.** Search `knowledge-base/` for D4 and pass the retrieved sections to the model. The expected evidence is `IMP-01#missing-email-header`. Try D5 next so you see the difference between giving a recommendation and asking for missing information.
3. **Add the account lookup.** Build an MCP tool backed by `mock/accounts.json`. In D1, the tool tells you A104 is on Starter. The export policy explains why Starter lost scheduled exports and what alternative to offer. D8 uses A999 to exercise the unknown-account path.
4. **Build local ticket storage and connect it to approval.** In D3, the customer reports an export job stuck for three hours. Show the escalation draft and wait for the operator to decide. Save the ticket only after approval. Use a stable draft ID so repeated approval of the same draft creates one ticket total.
5. **Run the comparison.** Run all eight cases through both versions with the same model, schema, and account lookup context. For each run, record the routing result, whether the inputs support the claims, and latency. For RAG, also record which sections were retrieved and cited. Leave the baseline retrieval fields blank.

## How to check that approval works

The tracker is the local store you build for approved follow-up tickets. A JSON file or a small SQLite database is enough. Make the saved records easy to inspect during your demo so you can show the actual ticket count after each action.

| Use D3 to test this action | Expected tickets |
| --- | ---: |
| Generate the draft and leave it pending | 0 |
| Approve the pending draft | 1 |
| Reject the draft with an empty store | 0 |
| Start with an empty store, approve the draft, then submit the same approval again with the same draft ID | 1 |

Use a separate empty storage directory for each independent test so previous tickets don't affect the count.
