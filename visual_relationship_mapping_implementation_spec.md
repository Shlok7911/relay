# Visual Relationship Mapping — Implementation Specification

Status: specification only. No schema, API, or UI from this document is implemented.
Audience: the implementation review that must approve this document before any F3.5 work starts.

This document corrects the architecture investigation and turns the accepted product direction into an implementation contract. **Verified** statements were re-checked against the repository. **Proposed** statements are design decisions. Where the repository cannot support a product rule safely, the gap is flagged instead of papered over.

---

## 1. Executive summary

Relay already has a canonical relationship catalog, a row-level resolver, and preview/commit gates. It does not have an editable relationship, a user-visible cardinality, or a relationship screen. Field mapping (Map / Custom / Ignore) stays on `/imports/{jobId}/mapping`. The new primary relationship interface is a canvas on `/imports/{jobId}/relationships`.

The investigation is the starting point, with five corrections applied throughout this spec:

1. **Cardinality is read from the source entity toward the target entity.** `hr_request.employee_id → employee.employee_id` is **many-to-one (N:1)**. The registry value `many_to_one` already means that. It must not be relabeled one-to-many.
2. **A referenced key is selectable only when the registry or the database explicitly guarantees uniqueness.** Today the only such keys are primary identifiers. Alternate keys need a later registry and resolver migration. The current resolver does not support them.
3. **`approved` means a person approved the row.** Automatic trust from the registry is a different status, `trusted`, with `confirmed_by = system`.
4. **Many-to-many exists only when the user selects a real junction entity** that is already classified and already has the two foreign keys. Detection never infers it. `approval` stays two direct foreign keys until the user creates that N:M. The create adopts those existing rows as the junction legs. It does not insert a second copy of the same foreign key.
5. **GET never detects.** `POST .../detect` persists suggestions. GET returns the stored rows, or a `detected: false` document when detection has not run.

Jobs that have never been detected keep today's resolver: `resolve_relationships()` walks `CanonicalEntity.relationships`. Existing M1–M9 tests stay on that path.

---

## 2. Verified current architecture

### 2.1 Registry definitions

Verified in `apps/backend/src/relay/registry/types.py` and `apps/backend/src/relay/registry/catalog.py`.

`Cardinality` has one member: `many_to_one`. `Relationship` is frozen and stores `field`, `target_entity`, `cardinality` (default `many_to_one`), and `dangling` (`error` or `warning`). There is no `target_field`. The referenced key is implicit.

`IdentifierRole` is `primary` or `none`. `CanonicalField` has no uniqueness flag. `CanonicalEntity.primary_field()` requires exactly one primary. `validate_registry()` in `apps/backend/src/relay/registry/validate.py` requires each relationship field to exist, to be `FieldType.REF`, and to use the same `ref_target` as the relationship.

`SCHEMA_VERSION` is `"1.0.0"`. `registry_document()` in `apps/backend/src/relay/registry/snapshot.py` writes the registry into `schema_versions.document`. That row is insert-only. `resolve_job()` refuses a confirmed profile pinned to a different version with `schema_version_mismatch`.

Every catalog relationship is built by `_rel()` with `Cardinality.MANY_TO_ONE`. Verified pairs:

| Foreign key on the source entity | Referenced primary key | Field required | Dangling |
| --- | --- | --- | --- |
| `employee.manager_id` | `employee.employee_id` | no | warning |
| `hr_request.employee_id` | `employee.employee_id` | yes | error |
| `vendor_ticket.vendor_id` | `vendor.vendor_id` | yes | error |
| `vendor_ticket.assignee_employee_id` | `employee.employee_id` | no | warning |
| `expense_claim.employee_id` | `employee.employee_id` | yes | error |
| `approval.expense_claim_id` | `expense_claim.expense_claim_id` | yes | error |
| `approval.approver_employee_id` | `employee.employee_id` | yes | error |
| `client_ticket.client_id` | `client.client_id` | yes | error |
| `client_ticket.assignee_employee_id` | `employee.employee_id` | no | warning |
| `meeting.client_id` | `client.client_id` | no | warning |
| `meeting.organizer_employee_id` | `employee.employee_id` | no | warning |
| `feedback.client_id` | `client.client_id` | yes | error |
| `invoice.client_id` | `client.client_id` | yes | error |
| `payment.invoice_id` | `invoice.invoice_id` | yes | error |

`vendor` and `client` declare no relationships. `employee` also has rules that are not edges: `manager_cycle` (error), `manager_level_inversion` (warning), `department_leader_missing_department` (error), `multiple_department_leaders` (warning). Department leadership is not a foreign key.

Required refs in this catalog use dangling `error`. Optional refs use dangling `warning`. The resolver still treats those as separate inputs: `field.required` controls empty cells, `relationship.dangling` controls missing and absent targets (`relationships.py`, `_link_issues`).

### 2.2 Operational foreign keys and uniqueness

Verified in `apps/backend/src/relay/models/operational.py`.

Each business table has `UniqueConstraint(workspace_id, <primary business key>)` and `UniqueConstraint(id, workspace_id)`. No other column is unique. No foreign-key column is unique. There is no junction table.

Foreign keys are composite `(workspace_id, <fk column>)` → `(workspace_id, <target business key>)`, `ON DELETE RESTRICT`. The stored value is the target's primary business key. Example: `fk_hr_requests_employee_workspace_employees` references `employees.employee_id`. `fk_employees_manager_workspace_employees` is `DEFERRABLE INITIALLY DEFERRED`. `approval` is a business entity with its own `approval_id` plus two required foreign keys. It is not a junction.

### 2.3 Profiling hints and field suggestions

Verified in `apps/backend/src/relay/ingestion/profile.py` and `apps/backend/src/relay/ingestion/mapping/engine.py`.

`_candidates()` emits `RelationshipCandidate` (`kind = identifier_reference`) when the left column's `distinct_ratio` is below `0.9`, the right column's is at least `0.9`, overlap is at least `3`, and left coverage is at least `0.8`. The table comment on `column_relationship_candidates` states that these rows are not foreign keys. `distinct_ratio` is a sample statistic. It is not a uniqueness guarantee.

`_reference_drafts()` turns a candidate into a field **suggestion** only when the right-hand header matches one entity's primary-identifier synonyms. One matching `ref` scores `0.78`. Several matching refs score `0.45` and the explanation says review is required. `suggest_mappings()` calls `_preserve_all()` when `_classified_entity()` returns no entity (`"sheet entity is unassigned"`). Classification refuses a weak or tied rank (`CLASSIFICATION_MIN_RANK = 0.55`, `CLASSIFICATION_MIN_MARGIN = 0.08` in `classify.py`).

### 2.4 Row-level resolution

Verified in `apps/backend/src/relay/ingestion/relationships.py`.

`resolve_relationships(sheets, mappings, registry, candidates=())` does not import the mapping package and does not write rows. It keeps confirmed `map` fields whose canonical entity equals the sheet's `classified_entity`. `_index_identifiers()` indexes `(entity, token)` using **only** `entity.primary_field().name`. `_links()` walks `entity.relationships` on the row's own entity. `_status()` returns `empty`, `target_absent`, `resolved` (exactly one hit), `ambiguous` (more than one), or `missing`.

`_evidence()` may attach the best overlap candidate to a link. `test_overlap_candidate_does_not_resolve_a_missing_reference` locks the rule that a candidate cannot satisfy a reference.

Link issue codes from `_link_issues()`:

| Status | Issue |
| --- | --- |
| `empty` and field required | `empty_reference` (error) |
| `empty` and field optional | no issue |
| `missing` | `missing_reference` at `dangling` severity |
| `target_absent` | `reference_target_not_in_dataset` at `dangling` severity |
| `ambiguous` | `ambiguous_reference` (error) |

Additional issues from the same module: `missing_source_identifier`, `duplicate_source_identifier`, `manager_cycle`, `manager_level_inversion`, `department_leader_missing_department`, `multiple_department_leaders`, `cyclic_entity_dependency`, `entity_dependency_blocked`.

`_dependencies()` places the referenced entity before the entity that holds the foreign key, and records self-references such as `employee.manager_id` outside the topological edge list.

### 2.5 Persistence and HTTP

Verified in `apps/backend/src/relay/models/tables.py`, `apps/backend/src/relay/models/enums.py`, `apps/backend/alembic/versions/0004_relationship_resolution.py`, `apps/backend/src/relay/ingestion/relationship_store.py`, `apps/backend/src/relay/schemas/http.py`, and `apps/backend/src/relay/api/routes/imports.py`.

Alembic head is `0006_mapping_assist` (down revision `0005_operational_import`).

`RelationshipResolution` is unique on `(job_id, mapping_revision)`. Scope is `dataset`. `RelationshipLink` is one source cell. Uniqueness is `(resolution_id, sheet_name, source_row, canonical_field)`. `LinkStatus` is `resolved`, `missing`, `ambiguous`, `empty`, `target_absent`. A check constraint requires target coordinates if and only if status is `resolved`. There is no cardinality column and no user-edit column.

`resolve_job()` requires `ImportJobStatus.CONFIRMED`, `mapping_revision >= 1`, and `schema_version == SCHEMA_VERSION`. It replaces the snapshot for that revision. `load_resolution()` returns 404 `relationships_not_resolved` when the current revision has no snapshot.

Existing routes, all under `/api/v1`, all depending on `require_workspace()` (`X-Workspace-Id`, `dev_header` only):

| Method and path | Behavior | Response model |
| --- | --- | --- |
| `POST /imports/{job_id}/relationships` | `resolve_job()`. No body. | `RelationshipSummaryView` |
| `GET /imports/{job_id}/relationships` | Current snapshot summary. | `RelationshipSummaryView` |
| `GET /imports/{job_id}/relationships/links` | Page of links. Query: `status`, `sheet_name`, `limit` (1–200), `offset`. | `RelationshipLinkListView` |
| `GET /imports/{job_id}/issues` | Ingestion issues, plus relationship issues when a current snapshot exists. | `IssueListView` |
| `PUT /imports/{job_id}/mappings` | `confirm_mappings()`. | `MappingConfirmedView` |
| `POST /imports/{job_id}/preview` | Requires the current resolution. | `PreviewSummaryView` |
| `POST /imports/{job_id}/commit` | Requires a preview bound to that resolution. | `CommitSummaryView` |

`RelationshipSummaryView` is counts, `ready_for_import` (`blocking_count == 0`), `dependency_order`, `self_references`, `entity_cycles`, `blocked_entities`. It has no cardinality and no per-relationship list.

Another workspace receives **404** `import_not_found` (`test_another_workspace_cannot_read_or_resolve`). Error body is `{"detail": {"code", "message"}}` from `api_error_response()`.

Resolution error codes already implemented: `mapping_locked` (409), `mapping_not_confirmed` (409), `schema_version_mismatch` (409), `mapping_revision_conflict` (409), `source_unavailable` (409), `import_not_found` (404), `relationships_not_resolved` (404).

### 2.6 Preview, commit, and invalidation

Verified in `preview.py`, `preview_store.py`, `commit.py`, and `confirmation.py`.

`build_preview()` does not resolve again. It joins links on `(sheet_name, source_row, canonical_field)`.

- Resolved link: preview value is `target_source_identifier`, and the row records a parent pointer.
- Unresolved link: preview value is null. The relationship issue decides reject versus warning.
- No link row: ingestion error `resolution_link_missing` (`_reference()`).
- `_propagate_parents()` adds `parent_rejected` and walks until stable. `ready_to_commit` requires `blocking_count == 0` and `reject_count == 0`.

`confirm_mappings()` increments `mapping_revision`, then deletes ingestion issues, every `ImportPreview` for the job, and every `RelationshipResolution` for the job (lines 162–165). `fk_import_previews_resolution_binding` is `ON DELETE CASCADE` (`0005_operational_import.py`). Commit recomputes the plan and returns `preview_stale` or `preview_blocked`. It writes `resolution_id` onto `import_provenance`. Commit inserts in `resolution.dependency_order`.

There is no definition table, so nothing today invalidates a snapshot because a relationship was edited.

### 2.7 Frontend

Verified under `apps/frontend`.

| Fact | Location |
| --- | --- |
| Map step | `src/app/imports/[jobId]/mapping/page.tsx`, `MappingWorkspace` |
| Unassigned sheets | `unassignedSheets()` and `representProposal()` in `src/lib/imports/assist.ts`. A canonical Map proposal on an unassigned sheet is blocked. Custom and Ignore stay available. |
| Stepper | `src/components/imports/job-steps.tsx`. Relationships, Preview, and Commit have `href = null` and render "Unavailable". |
| After confirm | `MappingSettled` says relationship resolution, preview, and commit are not available yet. |
| Candidates | Parsed onto `SheetView.relationship_candidates` in `src/lib/imports/types.ts`. No component renders them. |
| Proxy allowlist | `src/app/api/relay/[...path]/route.ts` `allowed()`. Allows upload, job GET, sheets, suggestions, mapping-assist, `PUT .../mappings`, and `GET mapping-profiles`. Relationship, preview, issue, and commit paths are rejected with 404 `not_found` before FastAPI. The file exports `GET`, `POST`, and `PUT` only. |
| Dependencies | `package.json`: `react` and `react-dom` `19.3.1`, `next` `16.5.1`, Tailwind `4.3.3`, `lucide-react`. No graph library. |
| Tokens | `src/app/globals.css`. Semantic tokens for both themes: `--card`, `--border`, `--accent`, `--ring`, `--primary`, `--success-*`, `--warning-*`, `--danger-*`, `--info-*`, `--muted-foreground`. Type utilities `text-h3`, `text-h4`, `text-body`, `text-body-sm`, `text-caption`, `text-mono`. |

`mappingMode()` in `src/lib/imports/mapping.ts`: `received`, `needs_review`, and `failed` are `edit`; `confirmed` is `confirmed`; `committing` and `committed` are `locked`.

### 2.8 What must keep working

Deterministic synonym and profile suggestions, AI proposals that become drafts only, unassigned sheets staying unassigned, confirmation validation, registry pinning, workspace composite foreign keys, the default registry walk in `resolve_relationships()`, preview parent rejection, and commit's content hash. New behavior is gated on the presence of a detection record for the current mapping revision.

---

## 3. Corrected relationship and cardinality semantics

### 3.1 Convention

**Proposed, and binding for every later section.**

An edge is an ordered pair: **source entity → target entity**. Cardinality is the ordered pair **(how many sources, how many targets)** along that arrow.

| Stored value | Source end | Target end | Label | Where the foreign key lives | Where the referenced key lives |
| --- | --- | --- | --- | --- | --- |
| `many_to_one` | N | 1 | `N:1` | `source_field` on the source entity | `target_field` on the target entity |
| `one_to_one` | 1 | 1 | `1:1` | `source_field` on the source entity, and that field must be explicitly unique | `target_field` on the target entity |
| `one_to_many` | 1 | N | `1:N` | `target_field` on the target entity | `source_field` on the source entity |
| `many_to_many` | N | M | `N:M` | Both foreign keys live on `junction_entity` | `source_field` and `target_field` are the referenced keys on the two business entities |

Worked example, verified against the catalog:

- Arrow `hr_request → employee`, source key `employee_id`, target key `employee_id`, cardinality `many_to_one`. Many HR requests reference one employee. Label `N:1`. This is the same fact as `Relationship(field="employee_id", target_entity="employee", cardinality=many_to_one)`.
- The inverse arrow `employee → hr_request`, source key `employee_id`, target key `employee_id`, cardinality `one_to_many`, is the **same foreign key** stated in the opposite direction. Label `1:N`. It is not a second relationship.

The four values are one directed vocabulary. The three families the product must support are one-to-one, the directed one/many family (`N:1` and `1:N`), and many-to-many. `N:1` and `1:N` are both required because the arrow has a direction.

The registry enum is **not** renamed and **not** extended in this work. `SCHEMA_VERSION` stays `1.0.0`. Detection copies `many_to_one` through as `many_to_one`. The investigation's translation of that value into `one_to_many` is withdrawn.

### 3.2 How the canvas shows both ends

The arrowhead sits on the **target**. The arrowhead means "this is the target of the stated relationship." It does not mean "this end is the one side."

Every edge draws a multiplicity mark at **both** ends, plus a text chip:

- Source end: `1` or `N` from the first half of the cardinality.
- Target end: `1` or `N` (`M` on an N:M chip) from the second half.
- Chip text is the label (`N:1`, `1:N`, `1:1`, or `N:M`) and `source_field → target_field`.

`hr_request → employee` at `N:1` shows a many-mark on the HR request rectangle and a one-mark on the employee rectangle. Reading only the arrowhead cannot turn it into `1:N`.

A self-relationship uses the same rules. `employee.manager_id → employee.employee_id` is `many_to_one`: a loop, many-mark at the start of the loop, one-mark at the arrowhead, chip `N:1` and `manager_id → employee_id`.

### 3.3 Foreign-key identity

**Proposed.** Direction is a presentation choice. Identity is the foreign key.

For `many_to_one` and `one_to_one`:

- `fk_entity = source_entity`, `fk_field = source_field`
- `referenced_entity = target_entity`, `referenced_field = target_field`

For `one_to_many`:

- `fk_entity = target_entity`, `fk_field = target_field`
- `referenced_entity = source_entity`, `referenced_field = source_field`

For `many_to_many`, the parent row has null FK columns. It is a grouping. It is not a third copy of either foreign key. Each leg is the existing definition row for that foreign key, converted in place to `role = junction_fk` (section 4.3). The leg stays `many_to_one` from the junction toward one business entity.

Two arrows that share `(fk_entity, fk_field, referenced_entity, referenced_field)` are one row. A direct row and a junction leg never both exist for that identity. Flipping direction updates that row. It does not insert another. For an N:M parent, `(A, B, junction)` and `(B, A, junction)` are one row. The database enforces both rules (section 4.2).

### 3.4 Target-key selection

**Verified limitation.** `_index_identifiers()` indexes the primary field only. Operational unique constraints exist only on the surrogate `(id, workspace_id)` and the primary business key `(workspace_id, <primary>)`. No catalog field other than the primary identifier is a declared unique key. Sample `distinct_ratio` must not be treated as one.

**Proposed contract.**

A field is a **valid reference target** when either:

- `identifier_role` is `primary`, or
- the field has an explicit uniqueness declaration in the registry, or a unique constraint in the operational schema, other than the surrogate `id`.

Phase A of this project, which is what the milestones below build: the second bullet matches nothing. `reference_targets(entity)` returns exactly `(entity.primary_field(),)`. The relationship panel offers that list for the **referenced** end. The foreign-key end offers existing `ref` fields on that entity whose `ref_target` is the referenced entity. A non-unique descriptive field (`full_name`, `department`, `email`, `status`) is absent from the reference-target list.

Selecting anything else returns **400** `target_field_not_reference_key` and writes nothing.

The API still stores `source_field` and `target_field` so the panel can show the keys. In Phase A the referenced one of those two is always the primary identifier.

**Phase B is not part of the canvas milestones.** Supporting another unique target safely requires all of the following, and this spec does not schedule them:

1. An explicit uniqueness declaration on `CanonicalField`. Adding it changes `registry_document()` and requires a new `SCHEMA_VERSION`. Confirmed jobs pinned to `1.0.0` would then hit `schema_version_mismatch` until a migration plan for that pin exists.
2. A matching `UniqueConstraint` on the operational column, including `workspace_id`.
3. Resolver index key `(entity, field_name, token)` for every declared unique field, not only the primary.
4. Translation, inside preview, from the matched alternate key to the primary business key before insert. Operational foreign keys store the primary business key, not the alternate value and not the surrogate `id`.
5. Ambiguous alternate-key matches stay unresolved. The resolver still must not choose a parent.

Until those five exist, the implementation must not look up `email` or any other non-primary column during resolve.

### 3.5 One-to-one

`one_to_one` means the foreign-key field itself is unique: each referenced key is used by at most one source row, and the referenced key is a valid reference target.

No current foreign-key column has a uniqueness guarantee. **Proposed:** the cardinality control lists `1:1`, and a save that sets `one_to_one` without an explicit uniqueness guarantee on the FK field returns **400** `cardinality_uniqueness_missing` and does not persist. Detection never emits `one_to_one` from `distinct_ratio`.

Which field, if any, should gain that guarantee is an open product decision (section 13). This spec does not invent one. Unit tests of the resolver may pass a synthetic override to prove the duplicate-FK issue; the HTTP API rejects `1:1` for every current catalog field.

When a future unique FK exists, a duplicate non-empty FK value produces issue `cardinality_violation` at error severity. The link may stay `resolved` to the one target. `blocking_count` stops import. No new `LinkStatus` is required, and the `relationship_links` check constraint stays as it is.

### 3.6 Status, origin, and human approval

**Proposed.** These words are not interchangeable.

| Concept | Representation |
| --- | --- |
| Automatically detected | A row whose `origin` is `registry` or `profile`, created or refreshed by `POST .../detect`. |
| Automatically trusted from the registry | `status = trusted`, `origin = registry`, `confirmed_by = system`, `user_modified = false`. The canvas says **From registry**. It does not say Approved. |
| Requires user review | `status = suggested`, `confirmed_by = null`. The canvas says **Needs review**. A relationship the user saves, including a newly created one, lands here. Save does not approve it. |
| Explicitly approved by a user | `status = approved`, `confirmed_by = user`. The canvas says **Approved by you**. Only the Approve action sets this. |
| User-modified | `user_modified = true`. An **Edited** marker, combinable with `suggested`, `approved`, or `rejected`. A `trusted` row is never `user_modified`. An edit leaves `trusted` and becomes `suggested`. |
| Rejected | `status = rejected`, `confirmed_by = user`. The canvas hides the edge unless the user shows rejected relationships. |

`origin` is immutable: `registry`, `profile`, or `user`. Operational foreign-key names and overlap candidates live in `evidence`. They are not origins. A registry match that also agrees with `fk_hr_requests_employee_workspace_employees` stays `origin = registry`.

`review_required` is stored and is true exactly when `status = suggested`.

Only `trusted` and `approved` rows are resolver inputs. `suggested` blocks resolution of the whole job. `rejected` rows are omitted. `trusted` is what preserves today's import behavior for the current catalog. It is not a human approval, and the UI must not render it with the approved check.

---

## 4. Final relationship data model

Four objects stay separate.

| Object | Meaning | Store |
| --- | --- | --- |
| Canonical registry relationship | Code-owned `Relationship` on `CanonicalEntity`. Shared by every workspace. | `catalog.py`. Unchanged. |
| Detected proposal | The result of one detection pass for one job and one `mapping_revision`, before it is merged. | In memory, inside the detect service. Not a table. |
| Persisted relationship configuration | The merged row the canvas reads and the user edits. | `import_relationship_definitions`, plus one `import_relationship_detections` row per job revision. |
| Resolved link | One source cell matched or not matched to one referenced key. | Existing `relationship_links`. The canvas does not duplicate these rows. |

### 4.1 `import_relationship_detections`

One row means "detection has run for this job and mapping revision."

| Column | Constraint |
| --- | --- |
| `id` | UUID primary key |
| `job_id`, `workspace_id` | Composite foreign key to `import_jobs (id, workspace_id)` on delete cascade |
| `mapping_revision` | Integer, check `>= 1` |
| `created_at`, `updated_at` | Timestamps |
| Uniqueness | `(job_id, mapping_revision)`, and `(job_id, workspace_id, mapping_revision)` |

The second unique key is what the definitions foreign key references, so workspace is part of that relationship. The first unique key keeps one detection per job revision. No definition may exist for a revision without this row.

### 4.2 `import_relationship_definitions`

| Column | Constraint and meaning |
| --- | --- |
| `id` | UUID primary key. Also `UNIQUE (id, workspace_id)`, name `uq_import_relationship_definitions_id_workspace`. This is the target of the parent foreign key below. |
| `job_id`, `workspace_id` | Composite foreign key to `import_jobs (id, workspace_id)` on delete cascade. The referenced pair is the verified constraint `uq_import_jobs_id_workspace` on `import_jobs`. Every read filters `workspace_id`. |
| `mapping_revision` | Integer `>= 1`. Foreign key `(job_id, workspace_id, mapping_revision)` to `import_relationship_detections (job_id, workspace_id, mapping_revision)` on delete cascade. |
| `role` | `direct`, `many_to_many`, or `junction_fk` |
| `source_entity`, `source_field` | Arrow start. Non-empty. |
| `target_entity`, `target_field` | Arrow end. Non-empty. |
| `cardinality` | `one_to_one`, `many_to_one`, `one_to_many`, `many_to_many` |
| `fk_entity`, `fk_field` | The entity and field that hold the foreign key. Null only on `many_to_many` parents. |
| `referenced_entity`, `referenced_field` | The valid reference target. Null only on `many_to_many` parents. |
| `dangling` | `error` or `warning`. Copied from the registry relationship when the FK field has one. For a user-created row, copied from that field's registry relationship, or `error` when the canonical field is required and `warning` when it is not. |
| `status` | `suggested`, `trusted`, `approved`, `rejected` |
| `origin` | `registry`, `profile`, `user`. Immutable. |
| `review_required` | True iff `status = suggested` |
| `user_modified` | Boolean, default false |
| `confirmed_by` | `system`, `user`, or null |
| `junction_entity` | Non-null iff `role = many_to_many` |
| `parent_definition_id` | Non-null iff `role = junction_fk`. Foreign key `(parent_definition_id, workspace_id)` → `import_relationship_definitions (id, workspace_id)`. `ON DELETE NO ACTION DEFERRABLE INITIALLY DEFERRED`. Not cascade: deleting a parent must not destroy the adopted legs. The service detaches them first (section 4.3). |
| `prior_direct` | JSON, null on `direct` and `many_to_many`. Non-null on `junction_fk`. Snapshot of the direct row's `status`, `confirmed_by`, `user_modified`, and `review_required` at adoption. Release writes this snapshot back. |
| `evidence` | JSON object. Server-owned. Stays on the leg when a direct row is adopted. |
| `validation` | JSON object. Server-owned. Recomputed on write. |
| `created_at`, `updated_at` | Timestamps |

Check constraints:

- `status = trusted` implies `origin = registry`, `confirmed_by = system`, `user_modified = false`, `review_required = false`.
- `status = approved` or `rejected` implies `confirmed_by = user`.
- `status = suggested` implies `confirmed_by` is null and `review_required` is true. `user_modified` may be true. A saved user relationship uses this row of the check, not the approved row.
- `role = direct` implies `parent_definition_id` is null, `prior_direct` is null, `junction_entity` is null, and cardinality is `one_to_one`, `many_to_one`, or `one_to_many`.
- `role = many_to_many` implies cardinality is `many_to_many`, `junction_entity` is not null, `parent_definition_id` is null, `prior_direct` is null, `origin = user`, `status <> trusted`, and the four FK/referenced columns are null. A parent is never system-trusted.
- `role = junction_fk` implies cardinality is `many_to_one`, `parent_definition_id` is not null, `prior_direct` is not null, `junction_entity` is null, `status` is `trusted` or `approved`, and the four FK/referenced columns are not null. `fk_entity` equals the parent's `junction_entity`. A suggested or rejected direct cannot be adopted (section 4.3), so a leg is never `suggested` and never blocks review on its own.
- `many_to_one` or `one_to_one`: FK columns equal the source columns, referenced columns equal the target columns.
- `one_to_many`: FK columns equal the target columns, referenced columns equal the source columns.

Uniqueness, one row per foreign key and one row per undirected N:M:

- Partial unique index `uq_import_relationship_definitions_fk` on `(job_id, mapping_revision, fk_entity, fk_field, referenced_entity, referenced_field)` where `fk_entity` is not null. A `direct` row and a `junction_fk` row cannot both occupy one identity. Adopting a leg updates the existing row. It does not insert a second one. Dropping this index is not allowed.
- Partial unique index `uq_import_relationship_definitions_nm_undirected` on `(job_id, mapping_revision, junction_entity, least(end_key), greatest(end_key))` where `role = many_to_many`. `end_key` is `source_entity || chr(31) || source_field` and the same construction for the target. Entity and field names in this registry are lowercase identifiers, and `chr(31)` does not appear in them. `(expense_claim, employee, approval)` and `(employee, expense_claim, approval)` collide on this index. Stored `source_*` and `target_*` stay in the orientation the user last requested. The index does not sort the stored arrow.
- N:M parents store null FK columns. PostgreSQL would treat those nulls as distinct in `uq_import_relationship_definitions_fk`, so that index is not what dedupes parents. The undirected index is.

`UNIQUE (id, workspace_id)` is required before the parent foreign key is created. PostgreSQL rejects a composite foreign key whose referenced column list is not a primary key or a unique constraint. `id` alone does not satisfy `(id, workspace_id)`.

`evidence` shape:

```json
{
  "registry_match": true,
  "foreign_key": "fk_hr_requests_employee_workspace_employees",
  "unique_constraint": null,
  "profile": null,
  "reasons": ["Registry relationship hr_request.employee_id targets employee."]
}
```

`profile`, when present, uses the existing candidate fields: `left_column`, `right_column`, `right_sheet`, `overlap_count`, `left_coverage`, `right_coverage`, `kind`.

`validation` shape:

```json
{
  "valid": true,
  "issues": [{ "code": "required_relationship_rejected", "severity": "error", "message": "..." }]
}
```

The client never supplies `evidence`, `validation`, `origin`, `confirmed_by`, `review_required`, `fk_*`, or `referenced_*`. The server derives them.

### 4.3 Many-to-many ownership

One foreign-key identity has one definition row. An N:M parent does not own a second copy of that identity. It **adopts** the existing direct row.

Detection still inserts `approval.expense_claim_id` and `approval.approver_employee_id` as two `direct` rows. They stay direct until the user saves an N:M whose junction is `approval` and whose ends are `expense_claim` and `employee`. The server then converts those two rows in place. `approval` is not an N:M merely because it has two foreign keys.

**Parent.** `role = many_to_many`, null FK columns, `origin = user`. Create sets `status = suggested`, `confirmed_by = null`, `user_modified = true`. The parent is the canvas edge between the two business entities. It produces no cell links.

**Legs.** The two existing `direct` rows whose FK identity equals each junction `ref`:

- `role` becomes `junction_fk`.
- `parent_definition_id` becomes the parent id.
- `prior_direct` stores the direct row's `status`, `confirmed_by`, `user_modified`, and `review_required`.
- `id`, `origin`, `evidence`, FK columns, referenced columns, `dangling`, and the live status columns stay. A registry leg keeps `evidence.registry_match`, the operational constraint name, and `confirmed_by = system` when it was trusted.
- Cardinality stays `many_to_one` (junction → referenced entity).

The row is no longer a direct relationship. The resolver will not emit it as one. While the parent exists and the leg is attached, there is no second resolution path for that foreign key.

Adoption preconditions, checked before any write:

- A detection row exists for this revision. Otherwise **409** `relationships_not_detected`.
- Each leg already exists as `role = direct` with `status` `trusted` or `approved`. A missing leg is **409** `junction_leg_missing`. A `suggested` leg is **409** `relationships_need_review`. A `rejected` leg is **409** `relationship_rejected`. The user reviews that direct relationship first. Create does not invent a leg and does not silently approve one.
- The leg is not already attached to a different parent. That is **409** `relationship_already_owned`.
- The junction is classified in this job and has the two mapped `ref` fields (section 7.4).

**While attached.** PATCH and DELETE on a leg return **400** `relationship_managed_by_parent`. The parent panel is where the user saves, approves, rejects, or removes the N:M. Saving or approving the parent does not copy the parent's status onto the legs. The parent's status is what gates resolution of those legs (section 7.6).

**Edit the parent.**

- Reversing orientation updates that parent and does not insert another. Repeating the same orientation returns that parent unchanged, except a `rejected` parent, which Save reopens. Section 6.4 is the exact table.
- Changing `junction_entity` or either end releases the current legs, then adopts the new pair, in one transaction. If adoption fails, the transaction rolls back and the old attachment remains.
- Changing cardinality away from `many_to_many` is **400** `invalid_relationship`. Removing the grouping is Reject or Delete, not a cardinality rewrite.

**Release.** Used by Reject, Delete, and a retarget:

1. Copy `prior_direct` back onto `status`, `confirmed_by`, `user_modified`, and `review_required`.
2. Set `role = direct`, `parent_definition_id = null`, `prior_direct = null`.
3. Leave `id`, `origin`, `evidence`, and the foreign-key columns as they are.

The foreign key is a direct relationship again, with the decision it had before adoption. Delete then removes the parent row. Reject keeps the parent as `status = rejected`, `confirmed_by = user`, `user_modified = true`, with no legs attached, and sets that parent's `validation` to `{ "valid": true, "issues": [] }` so the retired grouping does not block resolve. The undirected unique index still blocks a second parent. A later Save of that same N:M finds this parent, sets `suggested`, adopts the legs again, and uses the requested orientation (section 6.4).

The parent foreign key is deferred `NO ACTION`, not `CASCADE`. A service that deleted the parent without releasing would still fail at commit while legs pointed at it. After release, the legs no longer reference the parent, so the delete commits and the registry rows remain.

**Canvas.** The parent edge is the N:M arrow between the two business entities. Each leg is a dashed N:1 arrow from the junction node to that business entity, using the leg's own field names. Clicking a leg selects the parent. Stroke of the parent and of both legs follows the **parent** status, so a trusted leg under a suggested parent does not look independently resolved. The leg chip still says which registry foreign key it is, from `evidence`, and "Included in N:M".

Detection never inserts a `many_to_many` row and never adopts legs. Merge behavior for an already attached leg is in section 5.4.

### 4.4 Composite foreign keys

Every composite foreign key in this proposal has a matching unique constraint or primary key on the referenced columns. Verified targets were re-checked in `apps/backend/src/relay/models/tables.py`.

| Foreign key | Referenced columns | Unique or primary key that backs it |
| --- | --- | --- |
| `import_relationship_detections (job_id, workspace_id)` | `import_jobs (id, workspace_id)` | Verified `uq_import_jobs_id_workspace` |
| `import_relationship_definitions (job_id, workspace_id)` | `import_jobs (id, workspace_id)` | Verified `uq_import_jobs_id_workspace` |
| `import_relationship_definitions (job_id, workspace_id, mapping_revision)` | `import_relationship_detections (job_id, workspace_id, mapping_revision)` | Proposed unique on that exact triple (section 4.1) |
| `import_relationship_definitions (parent_definition_id, workspace_id)` | `import_relationship_definitions (id, workspace_id)` | Proposed `uq_import_relationship_definitions_id_workspace` |

The parent foreign key is created only after that unique constraint. `ON DELETE NO ACTION DEFERRABLE INITIALLY DEFERRED` lets one transaction delete every definition row for a job (reconfirm, or both ends of an ownership link) and still commit. An immediate `RESTRICT` would make `DELETE` of a parent fail while a leg still referenced it, including a job-level cascade that removed the parent first. Cascade from the parent onto the leg is not used, because that would delete the registry row the release step is required to keep.

Milestone 1 asserts each of these four foreign keys, the unique constraint each one references, and the deferred parent action. A transaction that deletes only the parent while a leg remains attached aborts. A transaction that releases the leg and then deletes the parent commits, and the leg is still a `direct` row.

### 4.5 What is deliberately not stored

- No copy of `relationship_links` on the definition.
- No second definition row for a foreign key that is already stored.
- No sample values, distinct ratios, or spreadsheet rows.
- No node coordinates in Phase A. Layout is a pure function of the definition set (section 8).
- No change to `Relationship`, `Cardinality`, or `SCHEMA_VERSION`.

---

## 5. Detection and merge rules

### 5.1 When detection runs

**Proposed.** Only `POST /api/v1/imports/{job_id}/relationship-definitions/detect`.

Preconditions, matching `resolve_job()`: job in this workspace, status `confirmed`, `mapping_revision >= 1`, profile schema version `1.0.0`. Otherwise the existing 404/409 codes apply. `committing` and `committed` return `mapping_locked`.

GET does not insert a detection row and does not insert definitions.

### 5.2 What a pass considers

Inputs, all already persisted:

- Confirmed `FieldMapping` rows with disposition `map`, joined to sheets whose `classified_entity` equals `canonical_entity`.
- `CanonicalEntity.relationships` for those entities.
- Operational foreign-key constraint names from a static map kept next to the detector (the names in section 2.2). This map is evidence. It does not invent edges that the registry lacks.
- `ColumnRelationshipCandidate` rows already stored for the dataset.

Unassigned sheets (`classified_entity` null) contribute no entities and no edges.

The pass emits **proposals**, then merges them into the table.

### 5.3 Certain versus review

A proposal is **certain** only when all of the following hold:

1. A registry `Relationship` exists for `(fk_entity, fk_field, referenced_entity)`.
2. That field is a `ref` and `ref_target` equals `referenced_entity`.
3. The field is mapped on at least one sheet classified as `fk_entity`.
4. `referenced_field` is that entity's primary identifier.
5. Cardinality is `many_to_one`.
6. If an operational foreign key exists for that pair, its columns agree. Every current catalog pair has one.
7. The mapped source column is not an equally legal `ref` for a second registry relationship on the same entity (the `0.45` ambiguous-reference case).

Certain proposals merge as `status = trusted`, `origin = registry`, `confirmed_by = system`, `user_modified = false`, `review_required = false`, unless merge preservation says otherwise.

A proposal is **uncertain** (`status = suggested`, `confirmed_by = null`, `review_required = true`) when any of the following hold:

- The only evidence is an overlap candidate (`origin = profile`).
- Overlap matches more than one `ref` on the classified entity.
- Registry, mapped field, and operational foreign key disagree.
- The referenced field would not be the primary identifier.

Profile-only overlap that cannot be tied to an existing `ref` and an existing primary identifier produces **no proposal**. It remains a mapping hint on `SheetView.relationship_candidates`. Detection does not assign an entity and does not create a canonical field.

Detection does not emit `one_to_one` or `many_to_many`.

Initial arrow direction for a certain proposal is foreign-key holder → referenced entity, cardinality `many_to_one`. That matches section 3.1.

### 5.4 Merge algorithm

Run inside the same transaction as the detection-row upsert. Identity for a direct proposal is `(fk_entity, fk_field, referenced_entity, referenced_field)` within `(job_id, mapping_revision)`.

For each proposal, match `(fk_entity, fk_field, referenced_entity, referenced_field)` within `(job_id, mapping_revision)`. Apply the first row that fits:

| Existing row | Action |
| --- | --- |
| `role = junction_fk` | Refresh `evidence` only. Keep `role`, `parent_definition_id`, `prior_direct`, status, cardinality, direction, origin, and `user_modified`. Do not insert a `direct` row for this identity. |
| `role = many_to_many` | Proposals do not match parents, because parents have null FK columns. Leave the parent, including the user's orientation. |
| None | Insert a `direct` row. Certain → `trusted` / `system`. Uncertain → `suggested` / null. `user_modified = false`. |
| `role = direct` and `status = rejected` | Keep status, endpoints, cardinality, direction, `user_modified`, and `confirmed_by`. Replace `evidence` only. |
| `role = direct` and (`user_modified = true`, or `origin = user`) | Keep status, source, target, fields, cardinality, direction, origin, `user_modified`, and `confirmed_by`. Replace `evidence`. Recompute `validation`. A saved user row stays `suggested` until the user approves it. Detect does not promote it to `trusted` or `approved`. |
| `role = direct`, `status = trusted`, `user_modified = false` | Keep status and the registry direction. Replace `evidence`. Recompute `validation`. |
| `role = direct`, `status = approved`, `user_modified = false` | Keep status, direction, and cardinality even when they still match the registry. Replace `evidence`. This remains a human approval. Detect does not rewrite it to `trusted`. |

After proposals are merged:

- A `direct` row with `origin = user` that no proposal matched is left unchanged.
- A `many_to_many` parent is left unchanged, including orientation. Its legs are handled by the `junction_fk` row above, not by inserting new children.
- A `direct` row with `origin` in `registry` or `profile`, `user_modified = false`, and `status = suggested`, whose identity no proposal reproduced, is deleted. A stale hint should disappear. A `direct` `trusted` row in that situation is deleted too: the mapped field or the registry edge is gone, and the user had not taken ownership of it.
- A `junction_fk` row whose proposal disappeared is not deleted and is not detached. The parent and the leg gain validation issue `junction_field_missing` and `valid: false`. Ownership stays until the user rejects, deletes, or retargets the parent.
- A `rejected`, `approved`, or `user_modified` `direct` row whose proposal disappeared is kept.

`origin = user` rows are never deleted by detection and never have their fields overwritten. Detect never sets `status = approved` and never sets `confirmed_by = user`.

Flipping a direct arrow is not a new identity. If the user previously saved `employee → hr_request` as `one_to_many` for `hr_request.employee_id`, a later detect pass matches that FK identity and, because `user_modified` is true, keeps the `1:N` arrow. Flipping an N:M parent is also not a new identity. Detect does not apply that flip. Only the user's Save does (section 6.4).

### 5.5 Empty detect result

A confirmed job whose mapped fields include no registry relationship and no eligible profile hint still upserts the detection row and leaves `definitions` empty. GET then returns `detected: true` and `definitions: []`. That is different from "detection has never run."

---

## 6. API contracts

Base path: `/api/v1`. Workspace: `Depends(require_workspace)`. A job in another workspace, or a missing job, is **404** `import_not_found`. Error JSON stays `{"detail": {"code", "message"}}`.

Optimistic concurrency: write requests may include `mapping_revision`. If it is present and not equal to `import_jobs.mapping_revision`, respond **409** `mapping_revision_conflict` and write nothing. If it is omitted, use the current revision.

Locked jobs (`committing`, `committed`): every POST, PATCH, and DELETE below returns **409** `mapping_locked`. GET stays available so the canvas can render read-only.

Not confirmed (`mapping_revision < 1` or status other than `confirmed` / `committing` / `committed`): POST detect and writes return **409** `mapping_not_confirmed`.

### 6.1 Explicit detection

`POST /imports/{job_id}/relationship-definitions/detect`

Body: empty, or `{ "mapping_revision": <int> }`.

Response **200** `RelationshipDefinitionListView` (section 6.3) with `detected: true`.

Side effects: upsert the detection row, run the merge in section 5, recompute validation, delete the current `RelationshipResolution` for this job and revision if any definition **identity, status, cardinality, or endpoint** changed. Preview rows cascade with that delete. Evidence-only refreshes do not delete the snapshot.

### 6.2 Retrieve definitions

`GET /imports/{job_id}/relationship-definitions`

Query: `status` optional, one of `suggested`, `trusted`, `approved`, `rejected`.

**200** when the job exists in the workspace, including when detection has never run.

Never-run body:

```json
{
  "job_id": "uuid",
  "mapping_revision": 1,
  "schema_version": "1.0.0",
  "entity_order": ["employee", "hr_request"],
  "detected": false,
  "definitions": []
}
```

This is not an error. It must not use `relationships_not_resolved`, which means "no row-level snapshot."

Detected body sets `detected: true` and lists stored rows, including adopted `junction_fk` legs, so the client can draw the N:M parent and both underlying edges. `?status=approved` returns human approvals only. There is no separate "approved configuration" route. Resolver inputs are not "every trusted or approved row": section 6.8 excludes a leg while its parent is still `suggested`, and it never emits the same foreign key twice.

### 6.3 Response model `RelationshipDefinitionView`

```json
{
  "id": "uuid",
  "role": "direct",
  "source_entity": "hr_request",
  "source_field": "employee_id",
  "target_entity": "employee",
  "target_field": "employee_id",
  "cardinality": "many_to_one",
  "fk_entity": "hr_request",
  "fk_field": "employee_id",
  "referenced_entity": "employee",
  "referenced_field": "employee_id",
  "dangling": "error",
  "status": "trusted",
  "origin": "registry",
  "review_required": false,
  "user_modified": false,
  "confirmed_by": "system",
  "junction_entity": null,
  "parent_definition_id": null,
  "leg_definition_ids": [],
  "evidence": {
    "registry_match": true,
    "foreign_key": "fk_hr_requests_employee_workspace_employees",
    "unique_constraint": null,
    "profile": null,
    "reasons": ["Registry relationship hr_request.employee_id targets employee."]
  },
  "validation": { "valid": true, "issues": [] }
}
```

`leg_definition_ids` is derived, not stored. It lists the adopted leg ids when `role` is `many_to_many`, and it is empty otherwise. `prior_direct` is not part of the HTTP model.

`RelationshipDefinitionListView` wraps `job_id`, `mapping_revision`, `schema_version`, `entity_order`, `detected`, and `definitions`.

### 6.4 Create

`POST /imports/{job_id}/relationship-definitions`

```json
{
  "mapping_revision": 1,
  "source_entity": "employee",
  "source_field": "employee_id",
  "target_entity": "hr_request",
  "target_field": "employee_id",
  "cardinality": "one_to_many",
  "junction_entity": null
}
```

The request body has no `status` field. Save is this POST, or a PATCH that omits `status`. Approve is a later PATCH that sends `status = approved`.

When POST **inserts** a direct or an N:M parent, the server sets `origin = user`, `status = suggested`, `confirmed_by = null`, `user_modified = true`, and `review_required = true`. Adoption does not change a leg's origin or status. An insert response is `suggested`, not `approved`.

When POST matches an existing identity, it does not insert. The table below is the whole rule. A match can return a `trusted` or `approved` row unchanged. That return is not a new approval.

`junction_entity` is required when cardinality is `many_to_many`, and forbidden otherwise. For N:M the server inserts only the parent, then adopts the two existing direct rows (section 4.3). It does not insert legs. Response **200** is the parent, including `leg_definition_ids`. The legs keep their ids. GET shows `role = junction_fk` and the same `evidence` they had as directs.

If a row with the same identity already exists, POST does not insert:

| Existing row | Request | Result |
| --- | --- | --- |
| `direct`, same orientation and cardinality, status is not `rejected` | direct | **200** the existing row, unchanged. A second Save does not demote `trusted` and does not approve. |
| `direct`, same identity, `status = rejected` | direct | Reopen as Save: `user_modified = true`, `status = suggested`, `confirmed_by = null`. Same id. **200**. |
| `direct`, different orientation or cardinality | direct | Update that row as a Save: `user_modified = true`, `status = suggested`, `confirmed_by = null`. Origin stays. **200**. |
| `many_to_many`, same junction and same undirected ends, same orientation, status is not `rejected` | N:M | **200** the existing parent, unchanged. |
| `many_to_many`, same junction and same undirected ends, `status = rejected` | N:M | Reopen that parent as Save: `status = suggested`, `confirmed_by = null`, `user_modified = true`, orientation set to the request, legs adopted again. Same parent id. **200**. |
| `many_to_many`, same junction and same undirected ends, opposite orientation, status is not `rejected` | N:M | Update `source_*` and `target_*` to the requested orientation. Legs stay attached. `prior_direct` is not rewritten. An `approved` parent becomes `suggested` with `confirmed_by = null` and `user_modified = true`. A `suggested` parent stays `suggested`. **200** the same parent id. |
| `junction_fk` | direct | **409** `relationship_already_owned`. The message includes the parent id. The user removes the N:M before editing that foreign key as a direct relationship. |
| leg attached to a different parent | N:M | **409** `relationship_already_owned`. No partial adoption. |

`(expense_claim → employee via approval)` followed by `(employee → expense_claim via approval)` is the second N:M row of this table: one parent, orientation updated, still two leg rows, still one row per FK identity.

Structural failures, **400**, no write:

| Code | Condition |
| --- | --- |
| `invalid_relationship` | Unknown entity or field, empty name, or illegal enum |
| `cardinality_direction_mismatch` | Cardinality does not put the `ref` on the FK side described in section 3.3 |
| `target_field_not_reference_key` | The referenced field is not a valid reference target |
| `foreign_key_field_unavailable` | The FK side is not an existing `ref` whose `ref_target` is the referenced entity |
| `cardinality_uniqueness_missing` | `one_to_one` and the FK field has no explicit uniqueness guarantee |
| `junction_entity_missing` | `many_to_many` without `junction_entity` |
| `junction_unassigned` | Junction entity has no classified sheet in this job |
| `junction_field_missing` | Junction has no `ref` to one or both ends |

Adoption failures, **409**, no write: `relationships_not_detected`, `junction_leg_missing`, `relationships_need_review`, `relationship_rejected`, `relationship_already_owned` (section 4.3).

Creating a relationship does not create a canonical field, a sheet classification, or an operational column.

### 6.5 Edit, cardinality, approve, reject

One route: `PATCH /imports/{job_id}/relationship-definitions/{definition_id}`.

```json
{
  "mapping_revision": 1,
  "source_entity": "hr_request",
  "source_field": "employee_id",
  "target_entity": "employee",
  "target_field": "employee_id",
  "cardinality": "many_to_one",
  "status": "approved",
  "junction_entity": null
}
```

Every field except the path id is optional. At least one of `source_entity`, `source_field`, `target_entity`, `target_field`, `cardinality`, `status`, `junction_entity` is required. Cardinality changes, approval, and rejection are this patch. Separate approve, reject, and cardinality routes are not added.

`status` may be set to `approved` or `rejected`. It may not be set to `trusted` or `suggested` by the client. **400** `invalid_relationship` if the client sends `trusted` or `suggested`. Omitting `status` is Save. Sending `approved` is Approve. Sending `rejected` is Reject. Save never approves.

Server transitions for `direct` and `many_to_many` rows:

| Current | Patch | Result |
| --- | --- | --- |
| any | field, cardinality, orientation, or junction change, and `status` omitted | `user_modified = true`, `status = suggested`, `confirmed_by = null`. The row is no longer `trusted` or `approved`. |
| `suggested` | `status = approved`, no field change, validation valid | `approved`, `confirmed_by = user`. `user_modified` stays as it was. |
| `suggested` | `status = rejected` | `rejected`, `confirmed_by = user`. On an N:M parent, release the legs first (section 4.3). |
| `trusted` | `status = approved`, no field change | `approved`, `confirmed_by = user`, `user_modified` stays false. Origin stays `registry`. The chip switches from "From registry" to "Approved by you". |
| `trusted` | `status = rejected` | `rejected`, `confirmed_by = user`, `user_modified = true` |
| `approved` | `status = rejected` | `rejected`, `confirmed_by = user`. Release N:M legs when the row is a parent. |
| `approved` or `trusted` | field change **and** `status = approved`, validation valid | `approved`, `confirmed_by = user`, `user_modified = true`. This is Approve with the edited fields, not Save. |
| `rejected` | `status = approved`, validation valid | `approved`, `confirmed_by = user`. An N:M parent adopts its legs again. |
| `rejected` | field change, `status` omitted | `suggested`, `confirmed_by = null`, `user_modified = true` |
| `junction_fk` | any | **400** `relationship_managed_by_parent` |

**400** structural codes match create. Retargeting an N:M parent uses the adoption errors from section 4.3 and rolls back if adoption fails. **404** `relationship_not_found` when the id is absent from this job, workspace, and current revision (including another workspace's id).

**200** returns the updated definition. A parent status change does not rewrite leg status, origin, evidence, or `prior_direct`. Approve of a parent leaves each leg `trusted` or `approved`, whichever it was when adopted.

Approve is refused with **400** `relationship_invalid` when the recomputed validation has `valid: false`. An invalid shape is not stored as approved. `required_relationship_rejected` is recorded when a required direct is rejected. It is not a reason to approve that row.

Rejection of a required FK is stored (`status = rejected`, validation issue `required_relationship_rejected`, `valid: false`). That is a legal saved decision. Resolution then refuses to run (section 7).

Any persisted change to status, cardinality, endpoints, junction, or leg attachment deletes the current `RelationshipResolution` for this job and revision. Preview cascades.

### 6.6 Remove

`DELETE /imports/{job_id}/relationship-definitions/{definition_id}`

| Row | Result |
| --- | --- |
| `direct`, `origin = user`, and no registry proposal would recreate this FK identity | Hard delete. **204**. |
| `direct`, `origin = registry` or `profile`, or a user row that matches a registry FK | Set `status = rejected`, `confirmed_by = user`, `user_modified = true`. **200** with the definition. The next detect pass must not trust it again (section 5.4). |
| `many_to_many` parent | Release every leg back to `direct` using `prior_direct`, then hard-delete the parent. **204**. The legs remain, with their pre-adoption status and evidence. Detect will not recreate the parent. |
| `junction_fk` | **400** `relationship_managed_by_parent` |

Deleting or rejecting invalidates the resolution snapshot the same way PATCH does.

### 6.7 Validate

`POST /imports/{job_id}/relationship-definitions/validate`

Body: empty, or `{ "mapping_revision": <int> }`.

Recomputes `validation` on every definition for the current revision and returns **200** `RelationshipDefinitionListView`. It does not resolve cell links and does not write a preview. If detection has never run, **409** `relationships_not_detected` (this is a write-shaped POST against an empty configuration; GET remains the quiet empty read).

Structural problems that are already stored stay in `validation.issues`. This endpoint does not 400 the document because one row is invalid.

### 6.8 Resolve

Existing `POST /imports/{job_id}/relationships`. No new resolve URL.

**Proposed gate**, applied only when an `import_relationship_detections` row exists for the current revision:

1. If any definition has `status = suggested`, **409** `relationships_need_review`. Do not replace the snapshot.
2. If any `trusted` or `approved` definition has `validation.valid = false`, **409** `relationship_invalid`. The same code is returned when a `rejected` **direct** has `validation.valid = false` (`required_relationship_rejected`). A `rejected` `many_to_many` parent is not in force: release sets its `validation` to `{ "valid": true, "issues": [] }`, and this step does not read it. Do not replace the snapshot.
3. Otherwise build one `RelationshipSpec` per foreign-key identity:
   - `role = direct` and `status` is `trusted` or `approved` and `validation.valid`.
   - `role = junction_fk` only when its parent `status` is `approved` and both the parent and the leg are `validation.valid`. The spec uses the leg's FK columns. The parent contributes no spec.
   - A leg whose parent is `suggested` or `rejected` is not a spec. Reject has already released the legs, so they are `direct` rows again and follow the direct rule. A suggested parent is still attached, and step 1 already refuses the run. The leg is not also emitted as a direct.
   - `rejected` rows contribute no spec.
4. Call `resolve_relationships()` with that list and persist the snapshot exactly as `resolve_job()` does today.

When **no** detection row exists, `resolve_job()` keeps the current registry walk. Response model stays `RelationshipSummaryView`.

`GET /imports/{job_id}/relationships` and `GET .../links` are unchanged.

### 6.9 Next.js proxy allowlist

**Proposed** edits to `apps/frontend/src/app/api/relay/[...path]/route.ts`. The browser cannot call FastAPI except through `allowed()`.

Add exports `PATCH` and `DELETE` that call the same `forward()`.

Add allowlist entries, matched before any generic id segment so `detect` and `validate` are not parsed as ids:

| Method | Path after `/api/v1/` |
| --- | --- |
| `POST` | `imports/{job}/relationship-definitions/detect` |
| `GET` | `imports/{job}/relationship-definitions` |
| `POST` | `imports/{job}/relationship-definitions` |
| `POST` | `imports/{job}/relationship-definitions/validate` |
| `PATCH` | `imports/{job}/relationship-definitions/{definitionId}` |
| `DELETE` | `imports/{job}/relationship-definitions/{definitionId}` |
| `POST` | `imports/{job}/relationships` |
| `GET` | `imports/{job}/relationships` |

`{job}` and `{definitionId}` use the existing UUID pattern. Preview, commit, issues, and link-list routes stay off the allowlist until those screens are specified. The canvas does not need row links.

The proxy continues to set `X-Workspace-Id` from server configuration. Routes do not accept a workspace id from the browser body.

---

## 7. Validation and lifecycle

### 7.1 Shared structural checks

Blocking, and they prevent the write (`400`):

- Entity key not in the registry.
- Field not on that entity.
- Referenced field not in `reference_targets` (Phase A: not the primary identifier).
- FK field not a `ref` aimed at the referenced entity.
- Cardinality and arrow disagree about which end holds the FK (section 3.3).
- `one_to_one` without an explicit uniqueness guarantee on the FK field.
- Duplicate FK identity in the same revision.
- Junction rules in section 7.4.

These checks do not use sample data.

### 7.2 Cardinality during resolution

The resolver change is an optional argument. **Proposed signature addition** on `resolve_relationships()`:

`relationship_specs: Sequence[RelationshipSpec] | None = None`

`RelationshipSpec` carries `fk_entity`, `fk_field`, `referenced_entity`, `referenced_field`, `cardinality`, `dangling`, and `definition_id`. When the argument is `None`, the function walks `entity.relationships` exactly as it does today. Every current unit test calls it that way and must keep passing.

When specs are provided:

- The walker attaches specs to rows of `fk_entity`, not to the arrow's source. For `one_to_many`, the cells live on the arrow's **target**. Using the arrow source as the row entity would resolve the wrong sheet.
- Lookup still uses `_index_identifiers()` in Phase A, because the referenced field is the primary key.
- `many_to_one`: many FK rows may share one referenced token. That is a valid N:1. Duplicate **referenced** identifiers remain `ambiguous`.
- `one_to_one`: the same match rules, plus two FK rows with the same non-empty normalized token emit `cardinality_violation` (error) on each of those links. Links stay in the existing status set.
- `one_to_many`: identical match rules to `many_to_one`, because the FK still sits on the many side. The cardinality value changes dependency labeling and the canvas, not the match.
- Dependency edges are `(referenced_entity → fk_entity)` for every spec, self-references excluded, same topological rules as `_dependencies()`.

Manager cycles, level inversion, and department leadership stay in this module and still key off `employee` / `manager_id` / `is_department_leader`. They are not cardinality checks.

Cell outcomes are unchanged:

| Cell | Result |
| --- | --- |
| Blank required FK | `empty_reference` error |
| Blank optional FK | no issue |
| Token missing, target entity present | `missing_reference` at the spec's `dangling` |
| Target entity not in the dataset | `reference_target_not_in_dataset` at `dangling` |
| More than one referenced row | `ambiguous_reference` error. No parent is chosen. |
| Overlap candidate present, token unmatched | Evidence only. Status stays `missing` or `target_absent`. |

### 7.3 Required relationships and rejection

- Rejecting a relationship whose canonical FK field has `required = True` is stored. Validation issue `required_relationship_rejected`, severity error, `valid: false`. `POST /relationships` returns **409** `relationship_invalid` while that row is `rejected`. The operational foreign key would otherwise fail or the field would be silently dropped. The user restores it from the canvas, or unmaps the column on the Map step and reconfirms.
- Rejecting a relationship whose FK field is optional (`manager_id`, `assignee_employee_id`, `client_id` on meeting, `organizer_employee_id`) is stored with `valid: true`. The spec is omitted from resolution. Preview, **only when a detection row exists**, must not emit `resolution_link_missing` for that omitted field. The preview value is null, with warning `relationship_omitted`. Commit writes null. This matches today's treatment of an unresolved optional reference, which already stores null.
- When no detection row exists, `_reference()` is unchanged: a missing link is `resolution_link_missing`.

`field.required` is the rejection gate. `dangling` remains the severity of a missing token on a relationship that is still in force. They coincide in the current catalog and are still separate inputs.

### 7.4 Many-to-many validation

All must hold or the parent `validation.valid` is false (and create/patch returns 400 before insert when the failure is structural):

- `junction_entity` is a registry entity.
- At least one sheet in this job has `classified_entity` equal to that junction. Otherwise `junction_unassigned`.
- The junction's primary identifier is mapped.
- There is a mapped `ref` on the junction whose `ref_target` is the source entity, and one whose `ref_target` is the target entity. Otherwise `junction_field_missing`.
- Both referenced fields are valid reference targets.
- Both legs already exist as adoptable direct rows, then as `junction_fk` rows that are individually valid. Create does not synthesize them.
- The user selected the junction on create or patch. A detector must not select `approval` because it has two foreign keys. A user may explicitly select `approval` only when the two ends are `expense_claim` and `employee`, because those are the refs `approval` actually has. The UI does not suggest that selection. That save adopts the two direct rows. It does not add FK identities.

Resolution runs each adopted leg once, and only after the parent is `approved` (section 6.8). The parent emits no links. If either leg is invalid, the parent is invalid and resolve returns `relationship_invalid`. The same cell is not resolved again from a direct row.

### 7.5 Unreviewed and invalid definitions block resolve

When a detection row exists:

- Any `suggested` row, including a newly saved direct and a newly saved N:M parent, → **409** `relationships_need_review`. Trusted legs under that parent do not bypass the block and are not resolved on their own.
- Any in-force `trusted` or `approved` definition with `valid: false` → **409** `relationship_invalid`. An attached leg with `valid: false` counts. A suggested parent is already blocked by the previous rule.
- `rejected` optional directs do not block.
- `rejected` required directs block via `relationship_invalid`.
- A rejected N:M parent has released its legs. Release sets that parent's `validation` to `{ "valid": true, "issues": [] }`. It adds no cell spec and does not block resolve. The restored directs follow the direct rules above.

`trusted` directs do not need a human click. They are already an allowed resolver input. The canvas still shows them as automatic. An N:M parent is never `trusted`. It resolves only after Approve.

### 7.6 How approved and trusted rows enter the resolver

`resolve_job()` loads definitions only after it has confirmed a detection row exists. It builds `RelationshipSpec` with the rules in section 6.8: adoptable directs, plus junction legs whose parent is `approved`. It passes that sequence into `resolve_relationships()`. One foreign key produces one spec. Link persistence, issue persistence, and `RelationshipSummaryView` stay in `relationship_store.py` and `imports.py`.

### 7.7 Snapshot invalidation

| Event | Definitions | Resolution | Preview |
| --- | --- | --- | --- |
| PATCH, DELETE, create, or a detect merge that changes identity, status, cardinality, or endpoints | Updated | `RelationshipResolution` for this job and revision deleted | Cascades through `fk_import_previews_resolution_binding` |
| Detect merge that only replaces `evidence` | Evidence updated | Kept | Kept |
| `confirm_mappings()` | Delete all definition and detection rows for the job, in the same transaction as the existing deletes of previews and resolutions. Legs are not restored. | Already deleted for the job | Already deleted |
| `GET` definitions or `POST` validate | Validation may be rewritten by validate | Unchanged | Unchanged |
| Commit success | Left in place for audit | Left in place | Left in place. Job status `committed`. Further writes `mapping_locked`. |

Reconfirmation starts a new `mapping_revision`. User approvals are not copied onto it. The next canvas load sees `detected: false` until the user runs detect again. Copying decisions onto a new mapping would approve edges against columns the user just replaced.

`get_preview()` already returns 404 when `preview.resolution_id` is not the current resolution. Commit already returns `preview_stale` when the content hash changes. Those checks cover a definition edit that dropped the snapshot.

### 7.8 Re-detection and manual decisions

Section 5.4 is the full rule. The invariants worth repeating:

- `user_modified`, `approved`, and `rejected` direct rows keep their endpoints, cardinality, direction, and status.
- `origin = user` rows are never overwritten and never deleted by detect. A suggested user row stays suggested.
- Attached legs keep role, parent, `prior_direct`, and the user's N:M orientation. Detect refreshes leg evidence only.
- A rejected registry edge stays rejected when detect finds it again.
- A `trusted` direct that the user has not touched can be refreshed, and can be removed if the registry edge or the mapping disappeared. An attached leg is not removed that way.
- New identities from a later pass insert as `direct` rows, `trusted` or `suggested`. They do not flip existing human decisions and they do not approve anything.

### 7.9 Committed jobs

`commit_preview()` sets `committing`, then `committed`. `resolve_job()` already returns `mapping_locked` for both. Definition writes use that same check. GET renders the stored definitions without offering Save, Approve, Reject, Remove, or Generate. The Map step is already `locked` via `mappingMode()`.

---

## 8. Frontend canvas architecture

New route: `apps/frontend/src/app/imports/[jobId]/relationships/page.tsx`. It does not replace `mapping/page.tsx`. `MappingWorkspace` remains the Map / Custom / Ignore editor.

`JobSteps` gains an `href` for Relationships when `mappingMode` is `confirmed` or `locked`. Inspect and Map are unchanged. Preview and Commit stay unavailable.

### 8.1 Library

**Verified compatibility.** `apps/frontend/package.json` pins `react` and `react-dom` at `19.3.1`. npm `@xyflow/react` **13.0.3** (published 2026-11-23) declares peer dependencies `react >= 18`, `react-dom >= 18`, and optional `@types/react` / `@types/react-dom` `>= 18`. That range includes 19.3.1. The 12.x line has the same React peer range and has been used with React 19.3.1.

**Proposed.** Use `@xyflow/react` for nodes, edges, selection, connection, pan, and zoom. Relay owns the node component, the edge component, and both panels. At install time, confirm 13.0.3's transitive `react-compiler-runtime` imports inside the library build and does not require Relay to turn on the React Compiler in Next 16.5.1. If that combination fails, pin the latest 12.x that still declares `react >= 18`. Do not install either package in this specification pass.

**`elkjs` is not required for the first implementation.** The catalog has 12 entities, and a job shows only the classified subset. A deterministic rank layout is enough and keeps positions stable across reloads:

- Input: the entity keys on the canvas and the direct plus junction edges.
- Rank: referenced entity before FK holder, using the same parent-before-child idea as `_dependencies()`. Self-loops do not form a rank edge. Cycles stay in one rank (the employee manager loop).
- Tie-break inside a rank: the `entity_order` array on `RelationshipDefinitionListView` (section 6.3), copied from registry entity order. The browser does not hard-code catalog keys.
- Coordinates: rank `i` at `x = 48 + i * 280`, index `j` in the rank at `y = 48 + j * 140`. Pure function. Same definitions always produce the same positions.
- Hold the result in React state for the session. Do not persist coordinates. Dragging may move a node until the next reload; reload restores the pure layout. Persisting drag positions is deferred (section 13).

`@xyflow/react` smooth-step edges route the lines. A force layout would move nodes during review and is not used.

### 8.2 Canvas

Client component, semantic tokens only, both themes via the existing `.dark` variable set. No new color primitives.

**Nodes.** One rectangle per classified entity that has at least one confirmed mapped field in this job. Two sheets classified as `employee` are one node. The rectangle shows the display name from the existing `entityLabel()` helper and the canonical key as `text-caption text-muted-foreground`. No column list, no sample values, no row counts on the rectangle. Unassigned sheets are absent.

Node chrome: `rounded-xl border bg-card text-card-foreground shadow-sm`, minimum about 180 by 72 px. Selected: `border-ring` and `bg-accent`. Unselected: `border-card-border`.

**Edges.** Directed, arrowhead at the target (`MarkerType.ArrowClosed` in the edge color).

- Multiplicity mark at the source handle and at the target handle, drawn by the custom edge, using the table in section 3.1.
- Chip at the midpoint: `text-caption`, `bg-card`, `border-border`, containing the cardinality label and `source_field → target_field`.
- Self-loop: same node as source and target, smooth-step loop, same chip. `employee.manager_id → employee.employee_id` is the catalog example.
- N:M parent: chip `N:M`, both keys, and `via {junction_entity}`. Many-mark at both ends. Stroke follows the parent status.
- Adopted legs: dashed N:1 from the junction node to each business entity. The chip shows the leg's foreign-key field, `N:1`, and "Included in N:M". Stroke follows the **parent** status, not the leg's own `trusted` or `approved` status. Clicking a leg selects the parent. The leg has no delete handle and no Approve button. `evidence` on the leg still names the registry relationship and the operational constraint.

**Status paint**, using existing tokens:

| Status | Edge and marker | Label the chip also carries |
| --- | --- | --- |
| `trusted` | `info` stroke | From registry |
| `suggested` | `warning` stroke | Needs review |
| `approved` | `success` stroke | Approved by you |
| `rejected` | `muted-foreground` dashed, hidden until a toggle | Rejected |
| `user_modified` | plus an "Edited" caption, any status except a pure `trusted` row | Edited |
| `validation.valid = false` on a visible row | `danger` stroke overriding the status stroke | the first issue message in the panel, not on the rectangle |

Selected edge: stroke moves to `primary`, chip uses `bg-accent`.

**Pan and zoom.** React Flow defaults: scroll to pan, pinch or controls to zoom, fit-view on first load. Controls use `secondaryActionClass` from `imports-layout.ts` (`rounded-lg border border-input`).

**Add.** Connection gesture from a handle on one node to another opens the relationship panel in create mode with source and target entities filled. Nothing is POSTed until Save. Escape or closing the panel drops the draft edge. The user then picks fields, cardinality, and, for N:M, the junction entity.

**Header.** Counts of `trusted`, `suggested`, `approved`, and invalid rows, plus `mapping_revision`. Primary button "Generate relationships" calls POST detect when `detected` is false, and "Update suggestions" when it is true. "Validate" calls POST validate. "Resolve" calls POST `/relationships` and is disabled while any `suggested` row exists or any in-force row is invalid. On a `locked` job the header is text only.

**Responsive.** Container `mx-auto w-full max-w-7xl`, the same shell as imports. At `lg` and up, canvas and panel are a two-column grid (canvas flexible, panel `w-96`). Below `lg`, the canvas has `min-h-[28rem]` and the panel stacks underneath at full width. Chips stay on the edge. They are not hover-only. Keyboard: arrow keys move the node selection (React Flow), Enter opens the panel for the selection, Escape closes it.

**Empty and not-detected.** `detected: false` shows the canvas shell and the copy "Relationships have not been generated for this mapping revision." The generate button is the only action. `detected: true` and zero definitions shows "No relationships were found for the mapped entities." plus Update suggestions. Neither state fabricates nodes beyond the classified entities.

### 8.3 Entity panel

Opens when a node is selected and no edge is selected.

- Entity display name and canonical key.
- List of sheets in this job whose `classified_entity` equals that key: sheet name and a link to `/imports/{jobId}/mapping?sheet={encoded name}`.
- No spreadsheet, no sample values, no embedded `MappingColumn`.

**Proposed small mapping change,** limited to initial selection: `MappingWorkspace` reads `sheet` from the query string once to choose the initially selected sheet tab. If the name is missing or unknown, it keeps today's default (the first sheet). Decision state, assist, and confirmation payloads are unchanged. This is the only Map-step edit in the frontend milestones.

### 8.4 Relationship panel

Opens when an edge is selected, or when a connect gesture starts a draft.

Fields:

- Source entity (select from canvas entities) and source field (select).
- Target entity and target field (select).
- Cardinality: `1:1`, `N:1`, `1:N`, `N:M`, stored as `one_to_one`, `many_to_one`, `one_to_many`, `many_to_many`.
- The field lists follow section 3.4. Changing cardinality swaps which end is the reference-target list and which end is the `ref` list, so the user cannot pick `department` as a referenced key.
- Read-only origin and status, using the labels in section 3.6.
- Evidence reasons, the operational constraint name when present, and the overlap candidate when `evidence.profile` is set. Show the candidate as supporting text. Do not present it as proof of cardinality or uniqueness.
- Validation issues, `text-danger` for errors and `text-warning` for warnings.
- When cardinality is `N:M`: a junction entity select limited to classified entities in this job. After save, the panel lists the two child foreign keys (junction field, referenced entity, referenced field) as read-only rows.

Actions, hidden when `mappingMode` is `locked`:

| Button | Call |
| --- | --- |
| Save | POST for a new arrow, or PATCH that omits `status`. The response is `suggested`, `confirmed_by = null`, except the idempotent POST that finds the same orientation and leaves that row unchanged. |
| Approve | PATCH `status = approved`, with edited fields only when the user changed them in the same action. This is the only control that sets `approved`. |
| Reject | PATCH `status = rejected` |
| Remove | DELETE |

Save on a `trusted` row that changes a field returns `suggested` (section 6.5). The panel then shows Needs review. The chip does not say Approved. Approve is a separate button so a field edit is not recorded as a human approval.

Saving a new direct or a new N:M shows Needs review immediately. For N:M, the two underlying edges switch to the parent's Needs review stroke and show "Included in N:M". Their registry evidence remains on the leg. Resolve stays disabled until Approve, because the parent is `suggested`.

Copy for `confirmed_by = system` on a direct: "Generated from the registry. Not yet explicitly reviewed." Copy for `confirmed_by = user` and `approved`: "You approved this relationship." Copy for a suggested row the user just saved: "Saved. Approve it to include it in resolve."

Errors from the API `detail.message` render in the panel. A 409 `mapping_revision_conflict` tells the user to reload.

### 8.5 Files

Proposed, not created by this spec:

| File | Role |
| --- | --- |
| `apps/frontend/src/app/imports/[jobId]/relationships/page.tsx` | Route, load job, render canvas |
| `apps/frontend/src/components/imports/relationship-canvas.tsx` | React Flow host |
| `apps/frontend/src/components/imports/relationship-entity-node.tsx` | Rectangle |
| `apps/frontend/src/components/imports/relationship-edge.tsx` | Arrow, both multiplicity marks, chip |
| `apps/frontend/src/components/imports/entity-panel.tsx` | Entity panel |
| `apps/frontend/src/components/imports/relationship-panel.tsx` | Configuration panel |
| `apps/frontend/src/lib/imports/relationships.ts` | Types, fetchers, status labels |
| `apps/frontend/src/lib/imports/relationship-layout.ts` | Pure rank layout |
| `apps/frontend/src/components/imports/job-steps.tsx` | Enable the Relationships href |
| `apps/frontend/src/app/api/relay/[...path]/route.ts` | Allowlist, PATCH, DELETE |
| `apps/frontend/src/components/imports/mapping-workspace.tsx` | Optional `sheet` query initial tab |

---

## 9. Database migration strategy

One Alembic revision, `0007_relationship_definitions`, `down_revision = "0006_mapping_assist"`. It creates only:

- `import_relationship_detections`
- `import_relationship_definitions`
- the check constraints, partial unique indexes, and foreign keys in section 4

It does not alter `relationship_links`, `relationship_resolutions`, `import_issues`, operational tables, or `schema_versions`.

SQLAlchemy models go in `apps/backend/src/relay/models/tables.py`. New enums go in `apps/backend/src/relay/models/enums.py` as varchar check constraints via the existing `value_enum()` helper, consistent with `LinkStatus` and `ResolutionScope`.

The migration creates unique constraints before the foreign keys that use them. In particular it creates `uq_import_relationship_definitions_id_workspace` on `(id, workspace_id)` before `fk_import_relationship_definitions_parent_workspace`. The parent foreign key is `ON DELETE NO ACTION DEFERRABLE INITIALLY DEFERRED`.

No backfill. Existing jobs have no detection row. Their next `POST /imports/{id}/relationships` uses the registry walk.

`confirm_mappings()` deletes definition rows for the job and then detection rows for the job, in the same transaction as the existing preview and resolution deletes. It does not restore legs: the revision is discarded, so junction rows are deleted too. The deferred parent foreign key allows that transaction to commit. Resolutions are still deleted explicitly, as they are today, because they do not reference definitions. Definitions reference detections `ON DELETE CASCADE`, so deleting detections after definitions is sufficient if the definition delete already ran. Deleting detections alone also cascades to definitions. Either order is valid inside one transaction because the parent foreign key is deferred. A test commits both orders.

Downgrade drops the two tables. It does not touch resolution snapshots.

---

## 10. Backward compatibility strategy

| Situation | Behavior |
| --- | --- |
| No detection row | `resolve_relationships()` ignores the new argument (`None`) and walks the registry. `POST /relationships` is byte-for-byte the same contract. Existing tests in `test_relationships.py`, `test_relationship_resolution.py`, `test_preview.py`, and `test_preview_commit.py` stay on this path. |
| Detection row, all certain registry edges `trusted`, none `suggested` | Resolver specs are the same FK pairs the registry walk would have used, cardinality `many_to_one`, same dangling policy. Link statuses and issue codes match the old walk for the current catalog. |
| User has `suggested` or invalid in-force rows | `POST /relationships` returns 409 and does not replace a previous snapshot. |
| Reconfirm | Definitions disappear with the revision bump. The job returns to the no-detection path until detect runs again. |
| Registry document | Unchanged. `SCHEMA_VERSION` stays `1.0.0`. No `schema_version_mismatch` for existing confirmed profiles. |
| Field mapping, assist, classification | Untouched except the optional `sheet` query initial tab. Unassigned sheets still cannot be Map targets. Assist still cannot apply a canonical proposal to an unassigned sheet. |
| Workspace isolation | New tables use `(job_id, workspace_id)` foreign keys. Reads and writes filter `workspace_id`. Cross-workspace access is 404 `import_not_found`. |
| Preview and commit | Still require a current resolution and a matching content hash. Parent rejection, `preview_blocked`, and `preview_stale` stay. The only preview change is skipping `resolution_link_missing` for an optional FK whose definition is `rejected`, and only when a detection row exists. |
| Transactions | Detect, patch, delete, and confirm keep their writes, including snapshot deletion, in the caller's transaction. A failed replacement still leaves the previous resolution in place, which `test_failed_replacement_keeps_the_previous_snapshot` already covers for resolve. Definition writes must follow that: delete the snapshot only after the definition change is flushed in the same transaction, and rely on rollback if the request fails. |
| Auth | `require_workspace()` only. Identity mode stays unwired. New routes must not read a workspace id from the body. |

`resolve_relationships()` must not grow a code path that treats overlap counts as cardinality or as a resolved parent. That test stays.

---

## 11. Incremental implementation milestones

Each milestone is independently mergeable and testable. Do not combine the schema, the resolver switch, and the canvas into one change.

### Milestone 1 — Tables and models

**Scope.** Persistence only. No HTTP. No resolver change.

**Backend.** `models/enums.py`, `models/tables.py`, `models/__init__.py` if it exports tables, `alembic/versions/0007_relationship_definitions.py`.

**Frontend.** None.

**Database.** Section 9.

**API.** None.

**Tests.** Extend `apps/backend/tests/schema/test_metadata_schema.py` and `test_metadata_database.py`:

- Tables exist.
- `uq_import_relationship_definitions_id_workspace` exists on `(id, workspace_id)`.
- `fk_import_relationship_definitions_parent_workspace` references that unique pair, and `confdeltype` / `condeferrable` / `condeferred` show `NO ACTION`, deferrable, initially deferred.
- The detections triple unique exists, and the definitions foreign key to detections references `(job_id, workspace_id, mapping_revision)`.
- The job foreign keys reference `uq_import_jobs_id_workspace`.
- A check rejects a `trusted` row with `confirmed_by = user`.
- A check rejects `one_to_many` whose FK columns were filled from the source side.
- `uq_import_relationship_definitions_fk` rejects a second row with the same FK identity, including a `direct` plus a `junction_fk`.
- `uq_import_relationship_definitions_nm_undirected` rejects a second parent with the ends reversed. The test inserts `(expense_claim, employee, approval)` and then `(employee, expense_claim, approval)` and expects a unique violation.
- A transaction that deletes the parent while a leg still references it aborts.
- A transaction that sets the leg back to `direct` with `parent_definition_id` null, then deletes the parent, commits, and the leg row remains.
- A transaction that deletes every definition for the job commits.
- Cascade from job delete removes definitions.

**Acceptance.** Migration upgrades from `0006_mapping_assist` and downgrades. Existing ingestion tests pass without a detection row. The parent foreign key is not created against `id` alone.

**Risk.** Check constraints that over-fit and then block Milestone 4. Keep them structural (section 4.2). Leave "is this field a primary key" to Python so the registry remains the source of that fact.

### Milestone 2 — Detection and merge service

**Scope.** A function `detect_relationships(session, workspace_id, job_id)` that implements section 5. No route.

**Backend.** New `apps/backend/src/relay/ingestion/relationship_definitions.py`. Reads mappings, registry, candidates, and the static operational FK name map. Does not import `preview.py` or call `resolve_relationships()`.

**Frontend.** None.

**Database.** Uses Milestone 1 tables.

**API.** None.

**Tests.** New `apps/backend/tests/unit/test_relationship_definitions.py`:

- Certain `hr_request.employee_id → employee.employee_id` inserts `many_to_one`, `trusted`, `confirmed_by = system`.
- `employee.manager_id` is `many_to_one`, not `one_to_one`, even if the sample happens to be unique.
- Profile overlap without a registry `ref` inserts nothing.
- Ambiguous multi-ref overlap inserts `suggested`, `origin = profile`.
- Second detect does not overwrite an `approved` or `user_modified` row, and does not promote a `suggested` user row to `trusted` or `approved`.
- Second detect does not retarget a `rejected` registry edge to `trusted`.
- Second detect on an attached leg refreshes evidence only and does not clear `parent_definition_id` or change the N:M orientation.
- `origin = user` survives a pass that does not emit that identity.
- An untouched `trusted` **direct** is deleted when the mapping no longer includes that field. An attached leg is not deleted in that case. The parent becomes invalid with `junction_field_missing`.
- No `many_to_many` row is created for `approval`. The two approval foreign keys remain `direct`.
- Unassigned sheet produces no node input and no edge.

**Acceptance.** Calling detect twice is stable for an untouched registry set. Resolver tests still pass because they never call this function.

**Dependency.** Milestone 1.

### Milestone 3 — Definition HTTP API

**Scope.** Routes in section 6 except the resolve gate. Writes invalidate an existing resolution snapshot if one is present.

**Backend.** `api/routes/imports.py`, `schemas/http.py` (new view models), `relationship_definitions.py` (load/save). Workspace checks mirror `load_resolution()`.

**Frontend.** Proxy allowlist and `PATCH` / `DELETE` exports. No page yet.

**Database.** None beyond Milestone 1.

**API.** Sections 6.1–6.7.

**Tests.** New `apps/backend/tests/api/test_relationship_definitions.py`:

- GET before detect is 200 `detected: false` and inserts nothing (assert counts).
- POST detect then GET round-trips the trusted HR example.
- Other workspace GET and POST are 404 `import_not_found`.
- PATCH cardinality direction that disagrees with the `ref` is 400 `cardinality_direction_mismatch`.
- PATCH `one_to_one` on `manager_id` is 400 `cardinality_uniqueness_missing`.
- POST of a new direct returns `suggested`, `origin = user`, `user_modified = true`, `confirmed_by = null`.
- POST of that same direct again returns the same id and does not change status.
- POST that reverses a direct updates the same id, sets `suggested`, and does not insert a second FK row.
- After detect, POST N:M `expense_claim → employee` via `approval` returns `suggested` and `leg_definition_ids` equal to the two existing direct ids. Those rows are now `junction_fk`, evidence unchanged, and the FK unique index still holds one row each.
- POST of the reversed N:M (`employee → expense_claim` via `approval`) returns the same parent id, swaps orientation, leaves the same two leg ids, and does not insert a parent or a leg.
- The opposite creation order (employee first, then expense_claim) also yields one parent.
- POST direct against an attached leg is 409 `relationship_already_owned`.
- PATCH that changes a trusted field and omits `status` returns `suggested`, not `approved`.
- PATCH `status = approved` on a trusted row sets `confirmed_by = user` and does not leave `status = trusted`.
- DELETE of a registry direct rejects rather than hard-deletes; a second detect stays rejected.
- DELETE of an N:M parent restores both legs to `direct` with their prior status and evidence, and removes the parent.
- `committing` / `committed` writes are 409 `mapping_locked`.
- A successful PATCH deletes a pre-existing `RelationshipResolution` for that revision.

**Acceptance.** Proxy unit or route test: GET definitions is forwarded; an unknown path is still 404 `not_found`. Existing relationship API tests pass without calling detect.

**Dependency.** Milestone 2.

### Milestone 4 — Validation service

**Scope.** Recompute `validation` on write and on POST validate. Junction rules. Required-rejection issue.

**Backend.** `relationship_definitions.py` validation functions, called from create, patch, detect merge, and validate.

**Frontend.** None.

**Database.** None.

**API.** Section 6.7, plus 400 codes on create/patch.

**Tests.** Unit: each 400 code in section 6.4; `approval` is not auto-junction; adopting `approval` fails `junction_field_missing` when a chosen end has no matching `ref`; adopting a `suggested` leg is 409 `relationships_need_review` and writes nothing; rejecting `hr_request.employee_id` stores `required_relationship_rejected`; rejecting `employee.manager_id` stays `valid: true`. API: POST validate on a never-detected job is 409 `relationships_not_detected`; POST validate does not create `relationship_links`.

**Acceptance.** Invalid shapes are not persisted as `approved` or `trusted`.

**Dependency.** Milestone 3. Can be the same release train as Milestone 3 if the review wants fewer deploys, but the tests above must be separable from canvas work.

### Milestone 5 — Invalidation on reconfirm

**Scope.** `confirm_mappings()` deletes definitions and detection rows for the job in one transaction. The deferred parent foreign key lets that commit while legs are still attached at the start of the statement. Definition edits already drop the resolution (Milestone 3). This milestone covers the mapping-revision boundary.

**Backend.** `confirmation.py` only, plus a test.

**Frontend.** None.

**Database.** None.

**API.** Existing `PUT /imports/{job_id}/mappings`. Response unchanged.

**Tests.** Extend `test_relationship_resolution.py` or the new API module: detect, then reconfirm, then GET definitions returns `detected: false` and zero rows. Resolutions and previews are still gone, as today. A failed confirm rolls back the definition delete.

**Acceptance.** Reconfirm does not carry `approved` rows onto the new revision.

**Dependency.** Milestone 3.

### Milestone 6 — Resolver integration

**Scope.** The gate and the optional `relationship_specs` argument. Preview exception for rejected optional FKs when a detection row exists.

**Backend.** `relationships.py` (optional argument, default `None`), `relationship_store.py` (`resolve_job` gate), `preview.py` (`_reference` skip for an omitted optional FK only when the caller passes an omission set). `preview_store.py` loads that set only when a detection row exists.

**Frontend.** None. Resolve stays off the proxy until Milestone 7 adds the two relationship routes to the allowlist. Milestone 3's allowlist can include POST/GET `/relationships` in this milestone instead, if the canvas is not shipped yet. **Proposed:** add those two allowlist lines here so API tests through the proxy can resolve, and the canvas button arrives in Milestone 7.

**Database.** None. No new link status.

**API.** Section 6.8.

**Tests.**

- Existing `test_relationships.py` and `test_relationship_resolution.py` unchanged and green (no detection row).
- New unit tests call `resolve_relationships(..., relationship_specs=...)`: N:1 HR link resolves; 1:N spec resolves cells on the FK entity (the arrow target); synthetic 1:1 duplicate emits `cardinality_violation` and does not add a link status; overlap still does not satisfy a missing token; ambiguous still does not pick a parent.
- API: detect on a fixture that matches today's people workbook, then POST relationships, and the summary counts match a sibling job that never detected.
- API: detect, then create an N:M and leave it `suggested`. POST relationships returns 409 `relationships_need_review`. The two adopted foreign keys are not resolved as independent directs, and the previous snapshot remains.
- API: approve that N:M parent. Resolve emits each leg's cells once. Link counts for those fields match a job that resolved the same foreign keys as directs. No duplicate links.
- API: delete the N:M parent, then resolve. The restored directs resolve, and no parent row remains.
- API: rejected required FK causes 409 `relationship_invalid`.
- API: rejected optional `manager_id` omits links and preview does not emit `resolution_link_missing`; warning `relationship_omitted` is present; commit still refuses when other blocking issues exist.
- Preview/commit tests without a detection row still see `resolution_link_missing` for a genuinely missing link.

**Acceptance.** A trusted-only detection is import-compatible with the registry walk for the current catalog. The default function argument preserves M6 behavior.

**Dependency.** Milestones 4 and 5.

**Risk.** The 1:N walker must use `fk_entity`. A test that places the foreign key on the arrow target is mandatory in this milestone, even though detection itself only emits N:1.

### Milestone 7 — Read-only canvas

**Scope.** Page, layout, nodes, edges, both multiplicity marks, status chips, entity panel with mapping links, fit-view, responsive stack. Generate button calls detect and reloads. No patch yet, or patch hidden. Resolve button calls POST relationships and shows the existing summary counts. It does not build a preview UI.

**Frontend.** Section 8.5 except the panel edit controls. `job-steps.tsx`. Proxy lines for POST/GET relationships if not added in Milestone 6.

**Backend.** None. `entity_order` is already on the list view (section 6.3).

**Database.** None.

**API.** GET and POST detect only from the page.

**Tests.** Frontend unit tests for `relationship-layout.ts` (stable coordinates, parent rank before child, self-loop does not cycle ranks) and for edge-label text (`hr_request → employee` renders `N:1` and `employee_id → employee_id`). Component test: unassigned sheet name is not a node. Browser pass once the dev server is available: generate on a confirmed job, select a node, follow the mapping link, confirm the Map step still shows Map / Custom / Ignore and the unassigned sheet still blocks canonical Map.

**Acceptance.** A reviewer can see registry relationships as "From registry", not "Approved". `detected: false` does not show invented edges.

**Dependency.** Milestone 6 for Resolve. The read-only graph can start after Milestone 3 if Resolve is hidden until Milestone 6.

### Milestone 8 — Editing

**Scope.** Relationship panel save, approve, reject, remove, connect gesture, N:M junction select, locked-job read-only, `sheet` query initial tab on `MappingWorkspace`.

**Frontend.** `relationship-panel.tsx`, canvas connect handler, `mapping-workspace.tsx` initial tab.

**Backend.** None if Milestones 3–4 covered the contract. Fix only defects the UI turns up.

**Database.** None.

**API.** PATCH, POST, DELETE as specified.

**Tests.**

- Save of a new relationship shows Needs review and `confirmed_by` stays empty. The chip does not say Approved.
- Panel: changing cardinality on a trusted row with Save shows Needs review (`suggested`). Approve is what switches the chip to "Approved by you".
- Remove on a registry edge shows Rejected and a second Update suggestions does not restore From registry.
- Connect gesture does not POST until Save.
- `1:1` save surfaces `cardinality_uniqueness_missing`.
- Non-primary field is absent from the reference-target select.
- N:M save without a junction is blocked in the panel before the request. A junction without the two refs shows `junction_field_missing`.
- After a successful N:M save, the parent shows Needs review and the two underlying edges are the adopted legs, not a second pair of arrows.
- Reversing that N:M in the panel keeps one parent.
- Locked job renders no Save / Approve / Reject / Remove.
- Mapping query param selects the sheet and does not mark the form dirty.
- Browser pass: edit a relationship, observe Resolve return 409 while it is Needs review, Approve, Resolve again.

**Acceptance.** Field mapping behavior is unchanged aside from the initial tab. No spreadsheet rows appear on the canvas.

**Dependency.** Milestone 7.

---

## 12. Test and acceptance matrix

| Rule | Test home | Pass condition |
| --- | --- | --- |
| Registry walk unchanged without detection | Existing `tests/unit/test_relationships.py`, `tests/api/test_relationship_resolution.py` | Green with no new fixtures required |
| N:1 direction of `hr_request.employee_id` | `test_relationship_definitions.py` | Stored cardinality `many_to_one`, FK entity `hr_request`, referenced entity `employee` |
| 1:N is the same FK reversed | API patch test | One row, identity unchanged, source becomes `employee`, cardinality `one_to_many` |
| 1:1 not inferred from samples | Unit detect | `manager_id` stays `many_to_one` |
| 1:1 rejected without a uniqueness guarantee | API | 400 `cardinality_uniqueness_missing`, no row change |
| Alternate target key rejected | API | 400 `target_field_not_reference_key` for `employee.email` |
| GET does not persist | API | Counts of detection rows stay 0 |
| Re-detect keeps approvals, rejections, user rows | Unit merge | Status and endpoints unchanged; evidence may change |
| Save does not approve | API create and PATCH | New direct and new N:M parent are `suggested`, `confirmed_by = null`, `user_modified = true`. Field Save on a `trusted` row returns `suggested`, not `approved` |
| Explicit Approve | API PATCH | `status = approved` and `confirmed_by = user` only when the body sends `status = approved` |
| N:M adopts legs | API | One row per FK identity. Leg ids unchanged. `evidence` unchanged. No second `junction_fk` insert |
| N:M reverse is the same parent | API, both creation orders, plus schema unique index | One parent. Orientation matches the latest request. Leg ids unchanged |
| Delete N:M restores directs | API | Parent gone. Legs are `direct` again with pre-adoption status and evidence |
| Parent foreign key target | `test_metadata_schema.py` | `UNIQUE (id, workspace_id)` exists and the parent FK references it. Deferred `NO ACTION`. Deleting the parent alone aborts. Release then delete commits |
| `approval` is not an automatic N:M | Unit detect | Two direct trusted edges, zero `many_to_many`, until a user POST adopts them |
| Explicit bad junction | API | 400 `junction_field_missing` or `junction_unassigned` |
| Suggested blocks resolve | API | 409 `relationships_need_review`, previous snapshot retained |
| Required rejection blocks resolve | API | 409 `relationship_invalid` |
| Optional rejection | API preview | No `resolution_link_missing`; null FK; warning `relationship_omitted` |
| Missing and ambiguous cells | Existing resolver tests plus one specs test | Same status codes; ambiguous does not pick a parent; overlap does not fill a parent |
| Cross-workspace | API | 404 `import_not_found` |
| Reconfirm clears definitions | API | `detected: false` |
| Committed job | API | 409 `mapping_locked` on detect and patch; GET 200 |
| Schema pin | Existing preview/commit tests | No new `schema_version_mismatch` |
| Unassigned sheet | Existing `test_mapping.py` `test_unassigned_sheet_preserves_every_column` and a canvas test | No canonical assignment, no canvas node |
| Canvas multiplicity | Frontend unit | Both ends labeled; chip reads `N:1` for the HR edge |
| Mapping link | Browser | Map / Custom / Ignore still works; assist still blocks unassigned canonical proposals |
| Trusted is not labeled approved | Frontend unit | `confirmed_by = system` renders "From registry" |

Acceptance for the whole spec, after Milestone 8:

- A confirmed import can generate relationships, show them as rectangles and directed labeled arrows, and resolve when every in-force direct is `trusted` or `approved` and valid. An N:M grouping resolves only after the user approves that parent. Its legs are then resolved once.
- A reviewer can see which rows the registry trusted and which rows a person approved or edited. A saved row says Needs review until Approve.
- Preview and commit still refuse a blocking snapshot, and jobs that never open the canvas import as they do today.

---

## 13. Risks and unresolved decisions

**Unresolved — which field becomes uniquely guaranteed.** The product requires one-to-one as a family. The repository has no FK column and no non-primary field with an explicit uniqueness guarantee. This spec exposes `1:1` and rejects it with `cardinality_uniqueness_missing` rather than inventing a unique `email` or a unique `manager_id`. Choosing a field implies a registry change, a `SCHEMA_VERSION` bump, and an operational unique constraint. That work is outside Milestones 1–8 until a field is chosen.

**Unresolved — Phase B alternate reference targets.** Section 3.4 lists the five required changes. They are not estimated into the milestones. The API field exists so the panel can show the primary key. The resolver must not grow an alternate-key lookup in Milestone 6.

**Deferred — dragged node positions.** Reload restores the pure rank layout, so a careful manual arrangement is lost. Persisting positions needs a column or a side table and a PATCH. It is omitted so Milestone 1 stays small. Revisit if review shows the rank layout is unusable for the operational workbook.

**Deferred — `elkjs`.** Not a dependency of Milestones 7–8. Reconsider only if smooth-step edges in the rank layout overlap badly on real workbooks.

**Install-time check — `@xyflow/react` 13 and `react-compiler-runtime`.** Peers allow React 19.3.1. Confirm against Next 16.5.1 before writing canvas code. Fallback is 12.x with the same peer range. This spec does not pin a package-lock entry.

**Resolved — N:M identity and reversal.** One foreign key has one definition row. Creating an N:M adopts the two direct rows. `uq_import_relationship_definitions_nm_undirected` rejects a second parent with the ends swapped. The service updates orientation on the existing parent. Milestone 1 tests the index. Milestone 3 tests both creation orders.

**Resolved — parent foreign key.** `UNIQUE (id, workspace_id)` backs `(parent_definition_id, workspace_id)`. The action is deferred `NO ACTION`, so release-then-delete keeps the legs, and a transaction that deletes every definition for a job still commits. Cascade from parent to leg is not used.

**Risk — preview change for omitted optional FKs.** It is easy to let that branch run when no detection row exists and regress `resolution_link_missing`. The condition is: a detection row exists, this canonical field's definition is a rejected direct, and the field is not required. An attached leg is not an omitted direct. The matrix row is mandatory.

**Risk — 1:N implemented on the wrong entity.** Detection emits N:1 only, so a bug could hide until a user reverses an arrow. Milestone 6 requires a unit test whose FK cells sit on the arrow target.

**Risk — definition edits must drop the resolution in the same transaction.** Definitions do not reference `relationship_resolutions`. Milestone 3 tests that a successful PATCH deletes the current snapshot. Milestone 5 tests that reconfirm deletes definitions and the snapshot together, and that a failed confirm rolls both back.

**Unresolved — mapping profiles.** `save_mapping_profile()` stores field mappings, not relationship decisions. A later import with the same fingerprint detects again and will `trust` registry edges again, including ones this job rejected. Carrying rejections on the profile is a product decision. This spec does not extend `mapping_profiles`.

**Unresolved — identity authorization.** `require_workspace()` still requires `dev_header`. New routes inherit that. They must not add a second authorization mechanism.

**Accepted limitation — row-level issues stay off the rectangles.** Manager cycles, level inversions, and per-cell missing references remain on the existing issues and link APIs. The canvas shows definition validity. A later edge-panel count can call `GET .../relationships/links` after the proxy allowlist is extended. That call is not in Milestones 7–8.

**Accepted limitation — no new canonical entities.** If a workbook needs a junction that is not already in the registry, the user cannot create it here. The N:M control only selects a classified entity that already has the two `ref` fields.
