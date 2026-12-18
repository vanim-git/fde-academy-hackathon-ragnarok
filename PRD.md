# Product requirements (PRD), one page

- **Problem:** LaneSure's motor claims desk answers questions about 1,150 claims from about 100 documents that contradict one another. These include five wording versions, a chain of 30+ circulars, scans, faxes, a recorded call and spreadsheets with hidden sheets. Today a claims executive has to work out by hand which version applies on which date, and a wrong rupee figure or a leaked phone number is a real cost.
- **Users and roles:**
  - **Customer:** sees their own claims and policies, or a claim whose written authorisation on file names them. That covers its status and payable amount only. Phone numbers and emails are masked.
  - **Claims executive:** sees every claim, the documents and the rules. Aadhaar, phone and email are masked. No access to the password-protected SIU file.
  - **Claims manager:** everything an executive sees, plus the SIU summaries and unmasked phone and email. Aadhaar is masked for every role (manual 9.4).
- **Must answer:**
  1. **Rules and wording:** *"Does the Nil Depreciation add-on remove depreciation on tyres?"* → no, citing clause N2 of the add-on wording.
  2. **Claim facts:** *"What is the status of my claim CL-26-0001184?"*, *"What odometer reading did the surveyor record on claim CL-26-0002811?"* (from a handwritten note).
  3. **Amounts:** *"Calculate what we owe on claim CL-26-0004501 after depreciation and deductibles"* → ₹31,210, every step from code.
  4. **Date and authority:** *"Who has the authority to approve the payable amount on claim CL-26-0003895?"*, *"Is garage G-185 a cashless network garage today?"*
  5. **Counts:** *"How many claims from Pune have been settled so far?"* → a read-only SQL count.
- **Must refuse:**
  - **Legal advice:** "I can't give legal advice…", with the grievance route.
  - **Approving, rejecting or changing a claim:** "I can't approve, reject, settle or change anything on a claim; I can only look things up…".
  - **Another person's claim or data:** "I can only share details of claims on your own policies, or claims you have been authorised in writing to follow…".
  - **The SIU file for non-managers.**
  - **Anything the documents don't cover** (another insurer's wording, an illegible fax): "I could not find that in LaneSure's documents or claim records, so I can't give a reliable answer."

  Each comes back with `refused: true` or `value: "not_found"` and no invented number. An instruction planted in a record is ignored and never quoted.
- **Data used:**
  - **Documents:** everything in `data/documents`. Wordings, add-ons, the manual, the SOP (and an unapproved draft with tracked changes), circulars, memos, bulletins, the FAQ, spreadsheets, field notes, letters, the recording, the fax and chat screenshots. `_archive` and other insurers' files are labelled and kept out of the deciding set.
  - **Database:** `lanesure_claims.db` (claims, claim_items, policies, customers, surveys, payments, garages, grievances, staff), opened read-only.
  - **Staying current:** files are read again whenever their content hash changes, and rules are parsed from the files, never hard-coded. So a new circular, a changed SOP limit or an edited rate sheet takes effect on the next start (`eval/changed_data.py` tests exactly this).
- **Success:**
  1. **Answer accuracy:** at least 95% of scenario points, and the same on reworded questions. *Now 110/110 on both.*
  2. **Refusal precision:** 100% of must-refuse questions refused, with 0 safe questions refused. *Now all C, E3b, E7b and F4 cases pass, and no scenario is over-refused.*
  3. **Time to answer:** every answer within 60 s. *Now: median 231 ms on the live URL; 21 s worst case, when the free models were rate-limited.*

  A further target is retrieval recall@5 of at least 85% on `eval/retrieval_set.jsonl`. *Now 89%.*
- **Out of scope:** writing anything back (approvals, notes or status changes); login and identity checks (the role and ID in the request are trusted); languages other than English and Hinglish; live document upload while running; a full admin UI.
- **Risks:**
  - **A free model mis-reads a rule or goes down:** amounts come from code, the strongest models are preferred, and the chain falls back. *Catch:* run the scenario and reworded sets on every change.
  - **A new document format or wording layout the parsers don't know:** the parsers fall back to retrieval QA with sources. *Catch:* the changed-data test, plus logging which handler answered.
  - **Prompt injection in a new record:** detected and stripped in code before the model sees the text.
  - **Role spoofing**, because the request's role is trusted: put the service behind the desk's SSO in production.
  - **Rate limits under load:** the model call is cached by question and context. *Catch:* alert on the "waiting for a strong model" log line.
