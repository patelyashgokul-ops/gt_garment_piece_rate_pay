# Garment Piece-Rate Pay — Phase 2

Golok Technology · Odoo 20 Community · 20.0.2.0.0 · OPL-1 · USD 179

Phase 2 adds production bundles, independent operation capacities, immutable
production evidence, a keyboard-input barcode scan station, audited voiding and
QWeb bundle tickets. See `.test/PHASE2_REPORT.md` for the executed verification
status and remaining limitations. Phase 1 configuration and rate behavior below
are retained. No quality acceptance or earnings transactions are generated.

Supervisors prepare draft bundles from active style mappings applicable to the
product and line, then open them. Opening freezes identity, capacity and operation
snapshots. Close requires every operation to be fully recorded. Managers can
reopen with a reason; prior closure metadata and chatter remain. Cancellation
requires a reason and no production history, including void history. Only unused
draft bundles can be deleted. Copies receive a new draft identity and fresh
applicable mappings, with no production history.

Operators use Production → Scan Station. Scan or type worker, bundle and operation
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
Phase 1 contains operational configuration and rate agreements only.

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

## Reserved future architecture

Later phases may introduce `gt.gpr.bundle`, `gt.gpr.bundle.operation`,
`gt.gpr.work.entry`, `gt.gpr.quality.review`, `gt.gpr.earning.entry`, `gt.gpr.sheet`,
`gt.gpr.sheet.line`, `gt.gpr.adjustment`, `gt.gpr.exception`, `gt.gpr.scan.wizard`
and `gt.gpr.sheet.generate.wizard`. No placeholder tables are created.

Phase 2 must extend rate `_latest_recorded_work_date()` to lock/check real
production and earnings references before any eligibility reduction. Phase 1
has no work records and does not claim this future integration is implemented.
Production writers must participate in the same company guard serialization so
retirement cannot race new recorded work. Existing mapping and master identities
and restrictive foreign keys preserve references.

Future earnings must snapshot source agreement, agreed amount, basis, currency,
work date, accepted quantity and final calculated amount. Bundle capacities,
partial production, idempotent scans, accepted/rejected/pending reconciliation,
linked rework without duplicate standard earnings, immutable sheet allocation,
auditable adjustments and an authorized dispute/correction process remain future
work. Rejected pieces must not be assumed legally unpaid. MRP integration must
reference standard manufacturing orders without changing stock, valuation or
work-order completion. No payslips, payments or journal entries are generated.

No store description page or ZIP packaging is included. This is a Phase 1
foundation, not a publication-ready complete application.
