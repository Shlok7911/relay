# Relay — Conversational Answer Quality & Citation UX

**Verdict: PASS WITH LIMITATIONS**

Evaluated: 2026-12-15  
Workspace: Northstar Systems Group (`6b01b8ce-4ed0-4831-8199-881be1f1093a`)  
Path exercised: `POST /api/v1/assistant/query` through the existing LangGraph workflow, retrieval, synthesis, citation validation, and the assistant transcript.

Evidence validation, abstention, and the Document Sources viewer were kept. Citation markers are still how a claim is tied to a chunk. They are removed from the user-facing sentence only after that association has been stored on the citation.

---

## 1. Root causes

The fragmented reply was not only a frontend problem.

| Layer | What it was doing |
| --- | --- |
| Synthesis prompt | Asked for short cited statements, told the model to explain missing retrieval, and treated a cut-off excerpt as something the user should be warned about. |
| Claim validation | Keeps a sentence only when its wording overlaps the cited excerpt. Natural paraphrases were dropped, so the surviving text looked like extracted lines with `[1]` put back on the end. |
| Document fallback | When synthesis was unavailable or every claim was dropped, the fallback picked one overlapping sentence per chunk, stripped the period, and appended coverage and truncation notes. |
| Status | Any long chunk that did not end with punctuation forced `partial`, even when the question was answered. |
| Limitations | Draft warnings, missing-evidence boilerplate, coverage gaps, and truncation notes were all shown. Phrases such as “retrieved excerpts” and “does not prove a policy does not exist” came from that mix. |
| Frontend | `partial` rendered a large “Partial answer” heading and a warning box. Inline `[1]` markers were replaced with underlined document titles, so citations competed with the answer even though Document Sources was already underneath. |
| Routing | “What happens when an invoice is disputed?” and “Can the undisputed portion of an invoice be paid?” were sent to invoice totals, so the procurement sentence never reached synthesis. |

---

## 2. Backend synthesis changes

The hybrid instructions now ask for a direct answer in complete sentences, with headings and bullets when the evidence has several items, amounts, or steps. Facts, figures, dates, and conditions still have to come from the pack. Each document fact still ends with its marker so validation can bind it. Filenames and section titles stay out of the prose.

After validation succeeds, markers are detached from the displayed answer. The citation objects, including chunk id and excerpt, stay on the response.

The document fallback now:

- Renders a matching markdown table as titled bullets, using only the cells in the excerpt.
- Keeps complete sentences instead of clipped fragments.
- States a real coverage gap in plain language (“The available documents do not establish the procurement requirement.”).
- Does not append “excerpt stops before the passage ends” or “retrieved passages”.

A disputed-invoice question is routed to documents unless it asks for a total, sum, or count. “What are the invoice totals?” still uses structured data.

---

## 3. Frontend presentation changes

The assistant reply now reads in this order:

1. The answer, including headings and lists when the text has them.
2. A short muted note only when a limitation still says something the answer has not already said.
3. Collapsible Document Sources, with the same source viewer as before.

`partial` no longer uses an H2. The caption “part of this question is not covered” appears only when a visible limitation explains the gap. Generic retrieval warnings are not shown. A citation in the prose is a small source number that still opens the viewer. The document title stays in Document Sources.

Colours stay on the existing semantic tokens (`text-foreground`, `text-muted-foreground`, `bg-surface-secondary`), which are defined for both light and dark.

---

## 4. Citation and source preservation

`validate_synthesis` still drops invented markers, unknown numbers, and claims that do not overlap the cited excerpt. `used_document_markers` still adds those chunks to the citation list. `confirm_answer_citations` is unchanged.

The live leave answer for “How many annual leave days do employees receive?” cited three chunks of `leave_and_time_off_policy.md` (entitlement matrix, twice, and accrual). The displayed sentence did not contain `[1]`. The excerpts still hold “25 working days per full year, pro-rated” and “25 ÷ 12 = 2.0833”.

---

## 5. Limitation handling

| Situation | Behaviour |
| --- | --- |
| Question answered from the retrieved text | No limitations list. Generic truncation does not force `partial`. |
| A requested part is missing | Status stays `partial`. The gap is written in plain language. If that sentence is already in the answer, it is not repeated in a warning box. |
| Nothing relevant was retrieved | “The available documents do not establish that.” No invented rule, and no “does not prove a policy does not exist.” |
| Model warning names a missing subject | “No workplace misconduct policy evidence was supplied…” becomes “The available documents do not establish the workplace misconduct policy.” |
| A procurement chunk is cut off, but another chunk already contains “three written bids” | No extra procurement warning. |

Status is not rewritten from `partial` to `answered` just to tidy the screen. If the model marks an answer partial and the remaining text has no concrete gap, the API status stays `partial` and the UI does not add an empty warning.

---

## 6. Real-document results

All seven questions were run against Northstar through the graph. Figures below were checked against the indexed policy text.

| Question | Result | Evidence check |
| --- | --- | --- |
| What is our leave policy? | `partial`, documents. Structured answer: annual leave 25 working days, sick leave up to 10, maternity 16 weeks, paternity/partner 3 weeks, carry-forward of 5 days until 31 March, parental notice, probation and public holidays. | Matches `leave_and_time_off_policy.md` sections 2, 4, 7, and 8. The limitation correctly says other leave rules were not in the retrieved sections. Accrual and the request timetable were not cited, and they were not invented. |
| How many annual leave days do employees receive? | `answered`. “25 working days … pro-rated”, monthly accrual `25 ÷ 12 = 2.0833`, plus part-time, fixed-term, and intern pro-rating. No limitations. | Matches the entitlement matrix and section 3. |
| What is the sick leave approval process? | `partial`, with an empty limitations list. The answer covers HRIS recording, manager notification, a medical certificate after 2 consecutive days, People Ops for extended absence, and a return-to-work plan after 5 days. | Those points are in section 6, the matrix, and `sop-002_reporting_sick_leave.md`. One bullet says “People Ops validates it” as well as “validates extended absence”. The SOP line is the narrower one. |
| What happens when an invoice is disputed? | `answered`, documents. “A disputed invoice is held. The undisputed portion may be paid only if the contract permits it.” | Matches `procurement_and_purchasing_policy.md` (“Disputed invoices are held; undisputed portion may be paid if contract permits.”) and `ops-sop-005_invoice_processing.md` (“Disputed invoice held; undisputed portion only if contract permits.”). No invoice total was returned. |
| Can the undisputed portion of an invoice be paid? | `answered`, documents. Same rule, same two sources. | The condition is the contract permission. No amount was added. |
| What is our workplace misconduct policy? | `partial`, documents. Prohibits harassment, discrimination, bullying, intimidation, sexual harassment, retaliation, and abuse of authority. Reporting routes, safety escalation, anonymity, and disciplinary outcomes are included. Document PC-010, version 1.0, effective 1 January 2026. | Matches `workplace_conduct_anti_harassment_policy.md`, the misconduct SOP purpose, and the disciplinary policy. The investigation timetable in section 3 of the conduct policy was not in the citations and was not invented. The API status is `partial` without a separate limitation sentence. |
| Summarise the procurement approval process. | `answered`. Request-before-commitment, sourcing bands (USD 5,000 / 25,000 / 100,000), single-source conditions, the approval matrix through the Board Finance Committee, and PO contents. | Matches `ops-sop-003_procurement_approvals.md` and `procurement_and_purchasing_policy.md`. No false “full procurement requirement” warning. |

Before the routing change, the two invoice questions returned structured invoice totals (about USD 3.0m and USD 0.50m) and no policy citation. That path is no longer used for those wordings.

---

## 7. Regression tests

| Check | Result |
| --- | --- |
| New conversational tests plus R3.17 conversation tests | 25 passed |
| Citation validation, hybrid reconciliation, and answer reliability | 65 passed (run before the invoice-routing tweak; those tests do not use that gate) |
| Graph, assistant API, and governance tests | 49 passed |
| Frontend assistant tests, including the new presentation tests | 29 passed |
| Full frontend suite earlier in the change | 145 passed, then the assistant files were re-run after the caption change |
| `npx tsc --noEmit` | Passed |
| `npx eslint` on `src/lib/assistant` and `src/components/assistant` | Passed |

Existing tests still reject an invented amount (`QAR 900000`) and an invented marker (`[99]`). A grounded heading such as “Annual leave” can remain when the excerpt uses those words. An uncited number still cannot.

The assistant page was opened at `http://127.0.0.1:3000/assistant` after the backend was restarted on port 8000 so it loaded this code. The automated browser click did not submit the composer (the Send control stayed disabled), so the on-screen conversation was not clicked through. The seven Northstar questions above were executed through the same API the page calls, and the transcript markup was checked with the frontend render tests, including light and dark token values in `globals.css`.

---

## 8. Remaining limitations

- Lexical overlap can still reject a fluent paraphrase and fall back to excerpt sentences. It can also let a short sentence slightly widen a source line, as with “People Ops validates it” beside “validates extended absence”.
- The model sometimes sets `partial` without a concrete leftover gap. The status is preserved. The screen does not add a warning that does not say what is missing.
- A broad leave question only covers the chunks retrieval returned. Sections that were not retrieved are called out, not filled in.
- Document titles are no longer repeated in the answer. A reader uses Document Sources, or the small source number when a marker is still present, to open the passage.
- The composer was not successfully submitted from the automated browser session.

---

## 9. Verdict

**PASS WITH LIMITATIONS**

Northstar policy questions now come back as direct, structured answers. Numbers and conditions that were checked match the cited passages. Unsupported questions are not filled in. Citations still point at the chunks, and Document Sources remains the place to read them. The remaining limits are lexical grounding, retrieval coverage, and the occasional `partial` status that no longer has a separate user-facing sentence.
