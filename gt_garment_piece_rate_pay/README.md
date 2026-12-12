# Garment Piece-Rate Pay - Phase 4

Golok Technology | Odoo 20 Community | 20.0.4.0.0 | OPL-1 | USD 179

Phase 4 adds earnings sheets, whole-source reservations, confidential production
review, independent financial approval, corrections and an internal dispute desk.
Verification outcomes are recorded in `.test/PHASE4_REPORT.md`; earlier phase
reports remain historical evidence. This document does not declare publication
readiness for the complete six-phase application.

Payroll officers use Earnings > Generate Earnings Sheet to preview and prepare
daily, weekly, monthly or custom inclusive periods. Weeks run Monday through
Sunday. Defaults use the authenticated user's configured timezone, falling back
to UTC, as in the production workflows; a client timezone override cannot change
financial eligibility. Selection uses immutable earning dates, with today as an
upper bound. Historical work dates continue to select historical rates. Archived
or disabled workers retain their earned amounts. Explicit worker and historical
production-line filters are preserved on the sheet.

Preview does not reserve sources. Generation revalidates them and records actual
counts, exclusions and amounts. The company/request-token unique constraint makes
normalized request retries idempotent and rejects conflicting token reuse.
PostgreSQL partial unique indexes on each source where allocation state is
`reserved` or `approved` prevent duplicate claims. Released allocations remain
in the audit trail. Index initialization is idempotent; existing conflicting
history stops an upgrade for investigation and is never silently deleted.

All financial mutations first acquire the same sorted company revision guard
used by Phases 2 and 3. That guard serializes source claims, sheet revisions,
review, release, correction limits and dispute resolution. Stale repeatable-read
transactions reach Odoo's normal serialization retry boundary. Business methods
do not commit partial transactions or catch database integrity errors. Private
generated-record methods elevate only server-built values after role, company
and source access checks; caller-controlled context flags grant no privilege.

A payroll officer submits a draft to an assigned production reviewer. Supervisors
use Production > Earnings Production Reviews: operational quantities, names and
source dates are available, while financial models and financial reference fields
remain protected. A manager can approve only the exact confirmed revision and
must differ from both submitter and reviewer, including users with overlapping
roles. Approval preserves a canonical JSON snapshot and SHA-256 integrity hash;
this is an integrity check, not a digital signature or legal certification.
Approved sheets, lines, allocations and adjustments cannot be edited, reset,
cancelled, deleted or copied through ordinary ORM/import/RPC operations.

Draft refresh can add eligible sources or release selected reservations with a
reason. Returns preserve reservations and review history and increment revision.
Cancellation before approval releases reservations atomically and preserves the
cancelled document. Prior unallocated earnings require explicit inclusion and
remain separately identified. Supplementary sheets can reference an approved
original while selecting only additional unallocated sources.

Adjustments require a documented entitlement/correction case, source or private
evidence, calculation basis and independent manager approval. Financial eligibility
requires that source or evidence at submission and approval. A draft may first be
saved so private evidence can be attached to its actual protected record.
Financial eligibility
is the actual approval business date. Negative amounts are restricted to documented
historical calculation corrections with an authorized process reference, cannot
exceed the original credited amount cumulatively, and cannot create a negative
worker total or be offset against another worker's positive earnings. These are
financial corrections, not automatic wage deductions. Inspected cross-worker
rework can receive a separate compensation adjustment for the rework worker while
the original worker's standard credit remains unchanged. Adjustment approval,
inclusion in an approved sheet, and a documented external compensation resolution
remain distinguishable records; none proves payment.

The dispute desk preserves original worker statements and confirmed operational
evidence. Resolution through an adjustment requires an approved linked adjustment,
and external handling requires a reference. Financial dispute resolution does not
automatically restate historical quality statistics. Directly contested financial
sources must be excluded or investigated before submission/approval. Other relevant
unresolved items require an explicit manager partial-approval reason and remain
in an immutable excluded-item snapshot, available for later resolution. Partial
approval never waives remaining worker compensation or resolves unrelated cases.

Financial documents and attachments are restricted to financial roles in enabled
companies. Evidence cannot be shared publicly or reassigned to another thread;
notifications are limited to authorized users. Activities contain no earnings
amounts. Browser/CSS/responsive rendering is unverified: UI contracts are verified
through the real ORM, restricted-user views, metadata, onchanges and form tests.
No Computer Use is permitted by the project preference.

Approval is a payroll-ready piece-earnings entitlement document. It is not proof
of salary payment, statutory payroll compliance or accounting settlement. Final
PDF statements, payroll CSV export and dashboards remain Phase 5 work. There are
no payslips, journal entries, bank files, statutory deductions, wage payments,
public worker portals, release ZIPs or store description pages in Phase 4.

Phase 2 adds production bundles, independent operation capacities, immutable
production evidence, a keyboard-input barcode scan station, audited voiding and
QWeb bundle tickets. See `.test/PHASE2_REPORT.md` for the executed verification
status and remaining limitations. Phase 1 configuration and rate behavior below
are retained. Phase 3 adds the protected quality and earnings workflows described below.

Supervisors prepare draft bundles from active style mappings applicable to the
product and line, then open them. Opening freezes identity, capacity and operation
snapshots. Close requires every operation to be fully recorded. Managers can
reopen with a reason; prior closure metadata and chatter remain. Cancellation
requires a reason and no production history, including void history. Only unused
draft bundles can be deleted. Copies receive a new draft identity and fresh
applicable mappings, with no production history.

Operators use Production â†’ Scan Station. Scan or type worker, bundle and operation
barcodes into separate fields, enter whole pieces, review, then submit. Barcode
normalization matches Phase 1: trim and uppercase, retaining leading zeros.
An empty worker operation list authorizes **no operations**. A worker must have
an active employee, enabled piece-work, and the bundle's production line.
Supervisors can select authorized manual entry and justify historical work dates;
future dates and dates before bundle production are rejected. The server records
the actual submitting user and timestamp independently of the production date.

After success the station retains its token and payload, so retries return the
original entry. Use Next Bundle to clear bundle/operation/quantity and issue a new
token while retaining the worker. Change Worker / Reset clears the worker too.
Changing scan fields clears stale selections; changed details require Review.
An RPC response is shown only after successful entry creation; the normal Odoo
request boundary commits atomically before delivering the response. No addon
method commits business data manually. A worker barcode is identification only.

The production ledger has read-only ACLs for all garment roles. Public generic
create/write/import/copy/delete cannot mutate it. `submit_production` validates
explicit business roles, source access, enabled company, worker eligibility,
dates and authoritative capacity, and constructs every relationship/snapshot.
Only that exact ORM create is elevated; the void service similarly elevates only
its fixed audit transition after supervisor authorization. Wizard ownership and
company domains apply globally. There is no context-based internal bypass.

All production submissions, voids and bundle changes serialize through the same
sorted company revision guard as rate retirement. Updating the guard detects
stale PostgreSQL repeatable-read snapshots; verified Odoo request retry restarts
the transaction. This conservative company-wide lock trades write parallelism for
correctness, including idempotent token races. No integrity/serialization errors
are swallowed. Token uniqueness is enforced per company in PostgreSQL. An actor
cannot retrieve another actor's token result; changed payloads conflict, and a
voided token always remains void. Calculations aggregate only recorded evidence,
with separate capacity per operation and no sequential-operation restriction.

The Manufacturing Order link is informational. This addon neither reserves MO
quantity nor reconciles MO-wide capacity, stock, valuation or work-order completion.
Protected reopen/void hooks are ready for Phase 3/4 downstream restrictions;
those phases must extend them when adding quality or earnings records.

PDF tickets use standard Community QWeb and Code 128, with company-scoped source
access checked before rendering. They list garment variant attributes, line,
quantity and operation capacities without confidential rates. Physical scanner
and visual browser/CSS/responsive verification are not claimed. Per the workspace
preference, UI contracts are checked through restricted-user ORM metadata/views.

This addon prepares the foundation for garment piece earnings. It is not a
statutory payroll, salary payment, accounting or manufacturing scheduling engine.
The retained Phase 1 foundation covers operational configuration and rate agreements.

Install from the custom addons path with Community dependencies `base`, `mail`,
`web`, `hr`, and `mrp`. Assign the dedicated Garment Piece-Rate groups in user
settings. The app opens Configuration: Operations, Production Lines, Style
Operations, Workers, and (for payroll officers/managers) Piece Rates.

This actual Odoo 20 source uses the unified `ir.access` API for both group
permissions and global company restrictions. The addon therefore loads
`security/ir.access.csv` instead of the proposed obsolete `ir.model.access.csv`
filename, and defines company restrictions with `operation` and `domain`.

Workers reference `hr.employee`; only the public work name and active eligibility
flag are projected using Odoo's narrowly scoped related-field computation.
No HR officer/administrator groups are implied. Employee and supervisor links
are field-restricted; forms disable opening/creating HR records. Operational
users can identify a worker without receiving a private HR record link. Barcode
values identify operations/workers and never authenticate or authorize access.

Codes and barcodes are trimmed and uppercased. Missing identifiers use a company
prefix and UUID, backed by company-specific uniqueness constraints, including
archived rows. Human agreement numbers use an Odoo sequence. Mandatory company
ownership is fixed after creation. Masters and agreements are retained rather
than deleted; mapping identity is conservatively immutable from creation.

Standard Employee, Product and Workcenter company changes are also checked in
the reverse direction, including archived references and delegated resource or
template reassignment. Shared products/workcenters remain supported when valid.
Company currency cannot change once an approved or retired garment agreement
exists, so historical agreements cannot silently acquire a different currency.
These safeguards use supported custom inheritance of the standard models.

A reference guard table serializes forward relationship assignments and reverse
source edits, using sorted namespace/record keys and revision updates to reject
stale repeatable-read snapshots. Source administrators retain their standard
permissions. Minimal SQL existence checks run only after source write access has
been checked; they inspect relationship/company metadata, never confidential
amounts, names or agreement details. This avoids granting HR/product/resource
administrators broad garment-rate access or using broad sudo.

Payroll officers prepare drafts. Managers approve only drafts with an agreement
reference, and retire approved agreements using an inclusive end date and reason.
Approved amount, basis, scope, dates and reference are immutable. Revisions use
new agreements. Retirement records its actor, timestamp and reason, retains
historical validity and closes future eligibility. It cannot extend the original
end date or extend past today. Generic create/write/import/copy cannot inject an
approval or audit fields. A copied agreement is a new draft. The chatter records
approval and retirement alongside immutable lifecycle metadata.

Approved and retired ranges may not overlap at identical scope; inclusive start
and end dates and open-ended ranges are supported. Approval/retirement serialize
on a custom company guard table, in sorted company order. Updating the guard row
ensures concurrent requests with stale PostgreSQL repeatable-read snapshots fail
with a serialization error; Odoo's request retry starts a fresh transaction and
then detects the overlap. A company-wide guard intentionally trades some
parallelism for correctness. There is no third-party extension dependency.

The protected `_resolve_rate(company, worker, product, operation, work_date)`
service requires rate read permissions and enabled company ownership, and never
defaults the actual work date to today. It returns `ok`, `missing_rate`, or
`conflicting_rate` and a record only for `ok`. Priority is worker+product,
worker-only, product-only, then operation default. Archived approved agreements
and retired agreements remain historically eligible. New production will call
the worker's protected `_ensure_production_eligible(operation)` separately.
These internal methods cannot be called through public RPC.

`_calculate_amount(accepted_quantity)` retains six agreed rate decimals and
computes `quantity * rate / basis` with Decimal before rounding the earning once
through company currency `round`. Supported integer bases are 1, 10 and 100;
accepted quantities are nonnegative integers. The rate field deliberately uses
fixed Float precision rather than currency-rounded Monetary precision. The
read-only currency field identifies the company currency in list/form views.
No financial earnings records are created in this phase.

## Verification

Run with the project's configured Python environment:

```powershell
..\..\.venv\Scripts\python.exe .test\run_tests.py fresh --database gpr_p1_test_unique_name
..\..\.venv\Scripts\python.exe .test\run_tests.py test --database gpr_p1_test_unique_name
..\..\.venv\Scripts\python.exe .test\run_tests.py test --database gpr_p1_test_unique_name --tags /gt_garment_piece_rate_pay:TestPieceRates.test_t20_approval
..\..\.venv\Scripts\python.exe .test\run_tests.py upgrade --database gpr_p1_test_unique_name
```

The runner reads existing configuration without printing secrets, uses a separate
data directory, accepts only marked disposable databases, and never drops any
database. `fresh` rejects existing databases. `test`/`upgrade` upgrade this addon
and run selected Odoo-discovered tests. Logs and machine-readable outcomes remain
in `.test/`. The concurrency test uses committed fixtures and two independent
Python/Odoo processes with distinct PostgreSQL backends and synchronized
repeatable-read snapshots. This permits real commit/retry testing despite Odoo
holding its in-process registry lock around post-install tests. These fixtures
remain only in the isolated test DB. Tests are tagged post-install.

See `.test/PHASE1_REPORT.md` and `.test/traceability.csv` for executed results.
UI verification uses server-side view processing and role-specific metadata,
actions, menus, domains, permissions and currency contracts. No Computer Use is
permitted; visual CSS/responsive/browser rendering remains unobserved.

## Retained Phase 2 architecture

Quality acceptance, linked rework, earnings snapshots and ledger generation,
sheets and adjustments are now implemented through Phase 4. Payroll export remains
deferred. Phase 2 extends the rate
retirement reference hook to valid production work dates and uses the same company
guard when recording production. The hook conservatively protects all matching
recorded work within the agreement scope and original effective range.

No store description page or ZIP packaging is included. The complete six-phase
application is not declared publication-ready.


## Phase 3 quality and earnings engine

Final recheck also protects the work-entry earnings summary from live currency
rerounding. Acceptance business dates are captured on the confirmed review/rework
source, so later inspector timezone changes cannot alter deferred financial dates.
Evidence validates contextual defaults before creation, permits only an owned staged
composer upload to bind to an authorized source, and rejects source changes or
financial attachment links into operational chatter. Previously confirmed acceptance
events missing a captured business date require verified historical source evidence
before new financial credit; the engine does not guess from a changed user profile.

Quality inspectors use Production > Inspect Production to inspect a valid work
entry in whole pieces. A draft consumes no pending quantity. Confirmation can
occur after bundle closure; closure never implies quality approval. Rejection
requires an active company reason. A confirmed decision is permanent; report a
quality dispute to retain the original evidence pending an authorized correction.

Completed operation-pieces always equal accepted plus unresolved rejected plus
pending inspection operation-pieces. Accepted includes successful rework recovery.
Open rework reserves a subset of rejected pieces, never additional production.
These quantities must not be described as finished garment quantities.

Supervisors assign rework against a confirmed rejection lineage. Completion covers
the entire assignment, then an inspector accepts/rejects the complete attempt.
Unused assignments can be cancelled with a reason. Failed recovery releases the
pieces for another attempt without losing the original rejection lineage. Total
attempt volume can exceed unique rejected pieces; unique recovery cannot.

Standard operation credit recovered through rework belongs to the ORIGINAL worker,
using the ORIGINAL work date and historical snapshot. This is an operation-credit
policy, not a determination of all wages legally owed. A different rework worker
requires an explanatory assignment reason and a financial compensation exception.
The additional worker's compensation remains unresolved until a manager records
an authorized external compensation reference, or Phase 4 handles an adjustment.
No second standard operation earning, deduction or penalty is generated.

New production attempts historical rate resolution only on first valid recording.
An identical production retry never creates a later snapshot. Missing/conflicting
rates preserve valid production and quality evidence and create a financial
exception. Managers use Earnings > Resolve Historical Rate and document evidence
after approving an eligible historical agreement through the existing workflow.
The lookup always uses original company, worker, product, operation and work date.
Previously accepted events are credited in deterministic timestamp/type/id order.
The resolution date becomes their earning date; original work and acceptance dates
are preserved. Repeating resolution does not overwrite the snapshot or duplicate
credits. Phase 2 evidence requires this controlled historical resolution.

Earnings entries are append-only. Each confirmed positive acceptance event has one
database-protected source identity and one stable credit sequence. Decimal rate
arithmetic is followed by Odoo HALF-UP rounding with the saved currency increment.
Each new amount equals the rounded cumulative entitlement less all prior credits.
Valid fractional entitlements may produce a zero rounded EVENT; unresolved rates
never produce zero placeholders. The custom Monetary field preserves this already
rounded allocation instead of applying the live currency rounding again on storage.
The ledger retains currency metadata, numeric aggregation and financial exports.

Financial model/field access is limited to payroll officers and managers. Model
write/unlink/copy guards protect immutable evidence even where source update ACLs
are needed by Odoo's private attachment machinery. Operational users never receive
financial confirmation payloads. Financial exception creation does not subscribe
the operational detecting actor. Evidence remains private, company checked and
anchored to its original source; replacement/reassignment/deletion is rejected.

Lock hierarchy: acquire sorted company revision guards before source validation
and evidence transitions. The same guard serializes production submission, void,
quality, rework, rate resolution and cumulative earnings. Its UPDATE detects stale
repeatable-read snapshots. Serialization/integrity/technical errors propagate to
the supported Odoo request retry/rollback boundary; business methods never commit.
Local savepoints additionally roll back failed recording/confirmation/resolution
operations if their caller handles an exception. Database uniqueness protects
request tokens, work-entry snapshots, source events and unresolved conditions.

Production void cancels dependent drafts only when otherwise eligible. Confirmed
quality, any non-cancelled rework, historical recovery or earnings block voiding.
Draft inspections alone never create a permanent financial restriction.

Verification uses real ORM users, view metadata, domains, actions and database
transactions. Computer Use is prohibited by project preference. Browser rendering,
CSS and responsive visual appearance are unobserved. Executed results, actual
volume measurements and acceptance traceability are recorded in `.test/`.

Phase 4 adds earnings sheets, approval, allocations and separate auditable
corrections/compensation as described above. Payslips, accounting entries, stock
moves, automatic deductions and salary settlement are outside scope. Final
statements and payroll exports remain deferred to Phase 5; release packages are
not created in Phase 4.
