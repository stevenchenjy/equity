# Equity Research operating instructions

Use English by default. Preserve original evidence verbatim and explain it in
English. Start with [current documents](00_project_control/current_documents.md)
and the [architecture map](00_project_control/repository_layout.md). For changes
across workflows, read [the completion gate](00_project_control/completion_gate.md)
and `/Users/messssi/.codex/skills/change-closure/SKILL.md`.

## Establish scope before working

- Author main in `/Users/messssi/Desktop/equity`. Production runs from
  `/Users/messssi/LocalRuntime/equity`. The parent `Documents/equity` holds
  audits and private watch records. Its nested `earnings-alpha-research`
  checkout maintains the separate research integration and cash Pilot.
- Verify branch, revision, changes, selected release, actual worker and dated
  inputs. Use the installed policy for operations. A checkout, proposed release,
  old chat, cached report or historical register entry cannot activate policy.
  Never author code in production or overwrite evidence to make checkouts agree.
- **Main Equity** supports substantive investment research, human review and
  manual execution by the owner. Codex may give conditional, broker-specific
  drafts. Never issue buy or sell commands. No main script or analyst
  assignment connects to a broker or submits, modifies or cancels an order. Keep main cash-account restrictions on margin,
  options, shorting and OTC penny stocks. See [manual approval](01_policies/manual_approval_policy.md).
- **Moomoo Pilot** is separately authorized for autonomous cash execution.
  Only the designated service operates its mandate. Keep authorization,
  available cash, working orders, reconciled fills, monitoring and STOP controls
  separate. A household observation or research conclusion cannot transfer
  authority between accounts. Do not operate the Pilot from an analyst prompt.
- **Moomoo Advanced Trading** is pending separate activation. Candidate
  code, simulated outcomes, proposals, read permissions and existing Pilot
  consent confer no additional rights. Verify the independent signed mandate,
  qualified installation and actual service state before reporting activation.
- Keep credentials, payment details, private account records and operational
  receipts out of Git. Use existing authorized services within scope. Do not
  solicit, print or embed secrets.

## Research and recurring work

Follow the [Codex operating policy](00_project_control/ai_operating_decision.md).
On each of the four analyst assignments run the installed `assignment_policy.py`
with the exact assignment ID first. Retain the policy receipt even on quiet
runs. The private prompt defines the task and its specific delivery permissions.
A verification failure withholds dependent conclusions and publication.
Continue independent research where possible.

- Prioritize urgent held risk. Research changed evidence and useful unfinished
  questions. Maintain company theses, countercases, valuations, opportunities
  and plans. Separate primary facts, estimates, judgments and missing evidence
  under the [source policy](01_policies/source_policy.md).
- Follow [analyst follow-through](00_project_control/analyst_followthrough.md)
  for authorized writes, validation, locks and recomposition. Preserve prior
  versions and original evidence. Never edit generated decisions or tune a
  frozen experiment to obtain a result. The two watches keep production
  research read-only.
- Check the [selected household policy](00_project_control/allocation_policy.md).
  Use the combined SPY and QQQM minimum and aggregate stock ceiling from
  verified settings. Do not revive old limits or infer a single-name cap.
  Derive values from approved records and matched prices. Reconcile each
  broker's inventory and commitments separately, including pending feedback.
- Deterministic controls govern calculation, record admission, account
  reconciliation, sizing, risk, publication and execution checks. Research
  may legitimately lead to zero shares. An assumed fill, reported intent,
  elapsed deadline or message is never broker confirmation.

## Communications

Read [owner review preferences](00_project_control/owner_review_preferences.md)
before a requested portfolio redo, recheck or research email. A qualifying
explicit request carries the existing one-time owner-review permission for
the configured recipient. Preserve the audited mode, private claims, duplicate
and uncertain-send protections. Do not force ordinary eligibility. A scheduled
wake or retained review item is not a new request to resend.

Full and short analysts leave normal mail to the installed sender. Only the
two specifically authorized watch assignments may use their existing Gmail
alert procedures. Preserve the exact episode and verify the returned message
by ID. Distinguish SMTP acceptance, Sent verification and inbox arrival.
A documentation or test run grants no delivery permission.

## Source and verification

Keep main scripts readable and offline-first where practical. Make public
research requests explicit. Preserve the existing authenticated service
and delivery boundaries. Keep the established `equity_research` wrappers
and [path owners](00_project_control/repository_layout.md). Avoid recreating
retired directory aliases or the former dashboard.
Respect `.gitignore`, private predecessor archives, admitted SEC bytes and
frozen strategy and experiment hashes. Preserve the [naming rules](00_project_control/equity_naming_policy.md).
Archived instructions and historical numbers serve recovery and replay only.

Trace each change through consumers and rendered results. Test the reported
failure and a countercase. Inspect the actual decision, both brief formats,
queues and applicable receipts. Report source, tests, deployment, recomposition
and delivery separately. Count accepted research independently of collection,
drafts, elapsed schedules and investment performance.

## Graphify

For `/graphify` use the installed skill or instructions first. For codebase
questions, when `graphify-out/graph.json` exists, begin with `graphify query "<question>"`.
Use `graphify path "<A>" "<B>"` for relationships and `graphify explain "<concept>"`
for focused questions. Use `graphify-out/wiki/index.md` if present for broad
navigation and `GRAPH_REPORT.md` for broad review or gaps. Dirty graph files
alone do not justify skipping this step. Exceptions are explicit user direction
or work on incorrect graph output. Run `graphify update .` after code changes.
For retirements, save the previous graph outside the checkout first. Pass
`--previous-graph PATH` to `repair_graph_display_names.py` to detect reused
labels whose supporting nodes vanished. Check display names per the
completion gate. Never hand-edit relationships.
