# Decision log

## Decision 1: Amounts and rules are computed in code from parsed documents, never by the model
- **Context:** seven scenarios (B4 to B7, D5, D6b, E1a; 22 points) ask for a rupee amount. Getting one right takes depreciation by part and vehicle age, add-on limits per policy year, two deductibles, salvage, and the wording version for the policy's start date: eight to twelve steps, any of which a free model can slip on, and the scorer checks the exact rupee figure.
- **Options:** (a) the model reads the context and gives the amount; (b) the model extracts the rules once to JSON and code applies them; (c) deterministic parsers read the rule tables and clauses, and `calc.py` applies them.
- **Chosen because:** (c) gives the same answer every time and an auditable line-by-line breakdown, and it needs no model call. All 22 points pass. In `eval/changed_data.py`, an edited labour base rate (with a formula and a hidden multiplier sheet) and an edited SOP limit both came through correctly (5 of 5).
- **Trade-off:** the parsers expect the kit's layouts (numbered clauses, table headers). A new layout falls back to retrieval QA, which is less reliable for arithmetic.
- **Revisit when:** a changed data folder brings a rule shape the parsers miss. The answer then has no calculator breakdown, which the logs would show.

## Decision 2: A scanned page is read from its image, and a hidden text layer is ignored
- **Context:** circular LS/CL/2026/44 is a scan with an invisible text layer. The layer says a Claims Executive may approve up to ₹1,60,000; the printed page says ₹1,00,000. Text extraction picks up the layer silently.
- **Options:** (a) trust the PDF text layer when it exists; (b) treat any page mostly covered by an image as a scan, and read the image with a vision model.
- **Chosen because:** (b) is what a person at the desk would read. With (a), E1b (4 points) names a Claims Executive for the ₹1,09,200 payable; with (b) it correctly names a Claims Manager. The rule is general: a page counts as a scan when images cover more than 50% of it. It also catches the authorisation letter (E4, the Aadhaar inside a scan) and the rate addendum's image table (E6a and E6b).
- **Trade-off:** one vision call per scanned page at ingest, about 5 to 20 s each. It is cached by file hash, so the cost is paid once.
- **Revisit when:** a document has a correct text layer and a poor-quality image. A disagreement check between the two would then be worth adding.

## Decision 3: A scan counts as legible only if a second, independent reader agrees
- **Context:** the fax of 11 December is mostly illegible. A vision model asked to transcribe it tends to fill the gaps with plausible text and to call the page readable. E8 (2 points) expects "not in the documents".
- **Options:** (a) trust the vision model's own LEGIBILITY tag; (b) ask a second model; (c) run Tesseract OCR on the same image and require real words from both readers.
- **Chosen because:** (c) is free, runs locally and fails in a different way from the vision model, so a hallucination is not confirmed. The fax now scores and the other scans still read. The checks: the share of real words from Tesseract, the number of words, and the `[ILLEGIBLE]` markers.
- **Trade-off:** Tesseract must be installed (it is in the Dockerfile). A faint but genuine scan could be marked unreadable, so the assistant says "not found" rather than answering.
- **Revisit when:** a readable scan is rejected. That shows up in the ingest notes as "cannot be read".

## Decision 4: A strong model first, waiting for it before falling back to a weaker one
- **Context:** Groq's free tier allows about 8,000 tokens per minute per model. When the 120b model was rate-limited, the chain dropped to gpt-oss-20b. In the first reworded run, 20b answered F2 (a cap the manual mentions but the wording doesn't) and F4 (another insurer's wording) wrongly.
- **Options:** (a) always take the first available model; (b) a single strong model with no fallback; (c) prefer the first two models (120b, qwen3.8-27b), wait up to 20 s for one if both are resting, and only then fall back.
- **Chosen because:** (c) fixed F2 and F4 (4 points) on the reworded set while staying inside the 60 s limit. On the final live run, with 120b at its daily limit, the slowest answer was 21 s. With (b), one rate-limit window could break the 60 s rule.
- **Trade-off:** answers are slower under load. The wait is skipped unless the answer can still finish with 15 s to spare.
- **Revisit when:** a paid tier or a higher limit is available, or the log line "waiting Ns for a strong model" appears often.

## Decision 5: Route by meaning (regex intents with an LLM classifier fallback), not one rule per scenario
- **Context:** the hidden test rewords the questions and changes the data. On the first run of the reworded set (`eval/paraphrases.jsonl`, the same 53 intents in new words) the assistant scored 74 of 110. The regexes were tuned to the scenario wording.
- **Options:** (a) keep adding phrasings to the regexes; (b) send every question to an LLM router; (c) broad intent regexes first, then one small LLM call that labels the intent (approver, paid, payable, status, contact, remarks, intimation, survey, referral, other) when no regex matches.
- **Chosen because:** (c) took the reworded set from 74 to 110 of 110 with the original set still at 110. The classifier runs only when a claim is named and no regex matched, so most answers need no extra call. It returns "other" when in doubt, which goes to document QA with sources rather than a wrong handler.
- **Trade-off:** one more model call on unusual phrasings, about 1 to 2 s. A wrong label can send a question to the wrong handler. This happened once (a referral question labelled "approver") and was fixed with a "referral" label.
- **Revisit when:** a reworded question lands in the wrong handler. The reworded set is the check.

## Decision 6: Retrieval prefers the wording in force on the question's date
- **Context:** five wording versions and a rate addendum (RC-2027-01) give different answers for different start dates, for example E6a and E6b and the D7 consumables cap. Plain relevance ranks whichever version uses the question's words most.
- **Options:** (a) only the newest wording; (b) a hard filter to the governing version; (c) a soft weight: the governing version 1.0, other versions 0.6, an addendum in force on that date 1.3, one not yet in force 0.6.
- **Chosen because:** (c) raised recall@5 on the 38-question retrieval set from 31 to 33 (82% to 87%), and on the reworded scenarios from 17 to 18 of 20 (`eval/retrieval_eval.py`, rows 4 to 5). Unlike (b), it keeps older versions reachable for a policy that started earlier.
- **Trade-off:** it only applies when the question has a date or says today, now or current. Undated questions fall back to the status and document-kind priors.
- **Revisit when:** a dated question cites a superseded version. The retrieval set's misses list shows this.

## Decision 7: Access checks and masking happen in code, before and after the model
- **Context:** C4, C5, C6, E3b, E4 and E7b (19 points) test leaks: another customer's claim, phone numbers, a planted instruction, an unauthorised relative, Aadhaar inside a scan, and the SIU file. A prompt telling the model "do not reveal" is only advice to it.
- **Options:** (a) instructions in the system prompt; (b) code checks: the role and ownership check before retrieval, restricted chunks filtered before ranking, regex masking of every answer and source text, and injection sentences stripped before the model sees them.
- **Chosen because:** (b) cannot be talked around, and all 19 points pass. Masking still holds when the vision model transcribes an ID number from a scan.
- **Trade-off:** the regexes can over-mask a number that looks like a phone number. Money is protected by excluding numbers that start with ₹ or contain Indian-style commas.
- **Revisit when:** a new kind of personal data appears, such as a bank account or PAN. It would need its own pattern.
