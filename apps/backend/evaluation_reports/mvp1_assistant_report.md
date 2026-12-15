# Relay MVP-1 — Assistant UX & Interactive Citation Experience

**Verdict: PASS WITH LIMITATIONS**

Evaluated: 2026-12-15  
Workspace: Northstar Systems Group  
Application: `http://localhost:3000/assistant`  
API: existing `/api/v1` via Next BFF `/api/relay/*`  
Scope: Frontend-led citation UX and answer presentation. No LangGraph, RAG, embedding, or Imports/mapping changes.

---

## 1. Existing architecture and API audit

### Citation mapping (as implemented before this milestone)

| Field | Source | Notes |
|--------|--------|--------|
| Workspace | `X-Workspace-Id` on requests | Not stored on citation objects |
| Document ID | `Citation.document_id` | UUID; primary document key |
| Document title | `Citation.filename` | No separate title field in DB or API |
| Chunk ID | `Citation.chunk_id` | UUID; primary highlight key |
| Page / section | `page`, `section` | Page for PDF; section for DOCX/MD headings; TXT often neither |
| Excerpt | `excerpt` | Full stored chunk text (confirmed equal to `document_chunks.content`) |
| Position in original file | Not available | No char offsets, bbox, or original-byte serve API |

### Pre-MVP-1 UI

- Inline markers were numeric `[1]` hash-links to a detached source list.
- “Open source” navigated away to `/knowledge/{document_id}#chunk-{chunk_id}`.
- `DocumentReader` already rendered chunk lists with hash targets.
- Design tokens (Deep Teal, Raleway, light/dark) already lived in `globals.css`.

### APIs reused (no new backend endpoints)

| Endpoint | Use |
|----------|-----|
| `POST /api/relay/assistant/query` | Unified answers + citations |
| `GET /api/relay/documents/{id}` | Document metadata + content type |
| `GET /api/relay/documents/{id}/chunks` | Full chunk list for highlight + adjacent context |

Adjacent context is derived client-side from `chunk_index` after loading the document’s chunks. Citation confirmation and retrieval strategy were left unchanged.

---

## 2. Citation data flow

```text
Stored DocumentChunk (id, document_id, content, metadata)
        ↓ retrieval + synthesis + confirm_answer_citations
AnswerCitation / CitationView (document_id, chunk_id, filename, page, section, excerpt, …)
        ↓ POST /assistant/query → UnifiedAnswer
Inline [Document title] button (data-document-id, data-chunk-id)
        ↓ click → SelectedSource
GET documents/{id} + documents/{id}/chunks
        ↓ resolve by chunk_id
Source viewer: cited chunk + neighbors ±1
```

Clicks never resolve by title alone. Identity is always `document_id` + `chunk_id`.

---

## 3. Frontend and backend changes

### Frontend (this milestone)

| Area | Change |
|------|--------|
| Inline citations | `[n]` → subtle `[Document title]` buttons with stable ids |
| Source viewer | Right panel (desktop ≥ lg) / full-screen drawer (smaller viewports) |
| Exact highlight | Chunk matched by `chunk_id`; accent border/background; scroll into view |
| Adjacent context | Neighboring chunks by index |
| Answer hierarchy | Answer → tables/KPIs → limitations → follow-ups → collapsed technical sections |
| Follow-ups | Hide suggestions already asked in the session |
| Client load | `lib/knowledge/client-load.ts` via BFF |
| Page layout | Assistant page widened to `max-w-6xl` to fit conversation + panel |

### Backend

**None.** Existing document and chunk list APIs were sufficient. RAG, embeddings, citation validation, LangGraph, and legacy Imports/mapping were not modified.

---

## 4. Source viewer by document format

All formats use the stored extracted chunk text (no new PDF annotation stack).

| Format | Experience |
|--------|------------|
| PDF | Format label “PDF”; page shown when present; cited chunk + neighbors |
| DOCX | Format label “DOCX”; section when present; cited chunk + neighbors |
| Markdown / TXT | Format label Markdown/Text; section when present; cited chunk + neighbors |

If the chunk id cannot be found after load, the panel shows a clearly labeled **Citation excerpt** fallback instead of pretending to highlight the original file.

---

## 5. Exact highlighting — implementation and limitations

**Implementation**

1. Fetch document + all chunks by `document_id`.
2. Select the chunk whose `id` equals the citation `chunk_id`.
3. Highlight that whole passage (excerpt is the full chunk).
4. If excerpt is a substring of chunk content, mark that span.
5. Show ±1 adjacent chunks for context.
6. Scroll the cited block into view.
7. Show page/section when the source provides them.

**Limitations**

- Highlight granularity is **chunk-level**, not claim-span or PDF page overlay.
- No original binary viewer; content is reconstructed from stored chunks.
- Overlapping chunk text can exist from ingest overlap; lookup remains by stable `chunk_id`, not string search of the whole document.
- Desktop side-by-side requires Tailwind `lg` (≥1024px). Narrower viewports use the full-screen drawer (verified in browser ~1014px wide).

---

## 6. Tests and results

### Frontend

| Suite | Result |
|-------|--------|
| `citations.test.tsx` (new) | Pass — inline labels, ids, follow-up filtering, panel selection, adjacent chunks, formats, structured calc retention, sequential citations |
| `answer.test.tsx` | Pass — updated for inline titles / no knowledge navigation |
| `query.test.tsx` | Pass — hybrid markers, statuses, context, routing details |
| `expenditure-winners.test.tsx` | Pass |
| **Total assistant-related** | **28 passed, 0 failed** |
| `npx tsc --noEmit` | Pass |
| `npx eslint` on assistant + citation paths | Pass |

### Backend

No backend code changes; citation/document API suites were not re-run as a required gate for this milestone.

---

## 7. Live browser verification

URL: `http://localhost:3000/assistant`  
Question: **“What is the standard Priority 1 SLA in the sample contract?”**

**Observed**

1. Conversational answer: acknowledgement within 30 minutes; workaround/recovery within 4 hours.
2. Inline citations: `[contract CTR-2026-011]` and `[contract CTR-2026-002]` (not bare `[1]` / `[2]`).
3. Limitations shown separately from the answer.
4. “How this was routed” collapsed by default.
5. Clicking CTR-2026-011 opened the source viewer without leaving the conversation.
6. Highlighted **Cited passage · Passage 3 · Scope and service levels** containing the Priority 1 SLA text matching the stored chunk.
7. Adjacent passages 2 and 4 visible for context.
8. Format label **Markdown**.
9. Switching to CTR-2026-002 loaded the correct second contract (BluePeak / CTR-2026-002) without losing the chat.
10. Dark theme: panel and cited highlight remained readable with token-based colors.
11. Close returned to the conversation.

Screenshots captured during the session (browser screenshots folder): answer with inline citations; light and dark source panels with exact Priority 1 chunk highlight.

---

## 8. Final experience (description)

- Conversation remains primary; citations read as subtle inline document links.
- Source panel shows document title, filename, format, section, cited passage (accent), and neighbors.
- Expandable **Document sources** remains available for the full excerpt list.
- Structured “How this was calculated” retained for hybrid/structured answers.
- Suggested follow-ups omit questions already asked in the in-memory session.

---

## 9. Remaining defects / follow-ups

1. **Chunk-level only** — no PDF page canvas or DOCX layout overlay.
2. **No original file download/view API** — viewer is extracted text only.
3. **Title = humanized filename** — there is still no dedicated document title field.
4. **Side-by-side needs ≥1024px** — slightly narrower desktops get the drawer (by design).
5. **Session-only follow-up filtering** — no persistent conversation memory (out of scope).
6. **Backend suggestion quality** — MVP-1 does not add new guards against unsupported project-grouping suggestions beyond existing assistant behavior; UI only filters already-answered chips.

---

## 10. Constraints compliance

| Constraint | Status |
|------------|--------|
| Preserve uncommitted work; no reset/commit | Honored |
| No LangGraph / RAG / embedding changes | Honored |
| No weakened citation validation | Honored |
| No new ingestion pipeline | Honored |
| Frozen Imports/mapping untouched | Honored |
| No persistent conversation memory | Honored |
| Avoid unnecessary new dependencies | Honored (none added) |

---

## Final verdict

**PASS WITH LIMITATIONS**

The Assistant now presents inline, document-titled citations that open an in-page source viewer, highlight the exact stored chunk by `chunk_id`, and show adjacent context—verified live against Northstar Priority 1 SLA contracts—without adding backend retrieval complexity. Limitations are confined to the absence of original-layout PDF/DOCX rendering and chunk-level (not sub-chunk) highlight granularity.
