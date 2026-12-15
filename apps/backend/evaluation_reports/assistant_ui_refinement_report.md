# Relay — Assistant UI Refinement: ChatGPT-Style Conversational Layout

**Verdict: PASS WITH LIMITATIONS**

Evaluated: 2026-12-15  
Application: `http://localhost:3000/assistant`  
Scope: Frontend presentation only. No LangGraph, RAG, retrieval, citation validation, or API schema changes.

---

## 1. Components and layout inspected

| Area | Paths |
|------|--------|
| Page shell | `apps/frontend/src/app/assistant/page.tsx` |
| Chat controller / composer | `apps/frontend/src/components/assistant/assistant-chat.tsx` |
| Transcript / bubbles | `apps/frontend/src/components/assistant/assistant-transcript.tsx` |
| Unified answers | `apps/frontend/src/components/assistant/unified-answer.tsx` |
| Structured answers | `apps/frontend/src/components/assistant/structured-answer.tsx` |
| Source viewer | `apps/frontend/src/components/assistant/source-viewer.tsx` |
| App chrome (unchanged) | `apps/frontend/src/components/shell/app-shell.tsx`, `header.tsx`, `sidebar.tsx` |
| Design tokens | `apps/frontend/src/app/globals.css` |

---

## 2. Old layout issues addressed

| Issue | Resolution |
|-------|------------|
| Large “Assistant” H1 + intro paragraph | Removed from the page; breadcrumb remains in the shell header |
| Full-width stretched chat | Centered `max-w-[50rem]` (~800px) conversation + composer column |
| Tall static textarea | Single-line compact composer that auto-grows |
| External Send button / “Ask Relay” label | Inline send icon; label is screen-reader only |
| Dashboard-card assistant replies | Answered/partial replies render without heavy card chrome |
| Yellow partial answer wash | Partial answers use the same clean left-aligned surface as answered |
| “How this was routed” | Already removed earlier; confirmed absent in live UI |
| Teal focus ring on composer | Global `:focus-visible` outline overridden on the textarea |

---

## 3. Final conversation layout and alignment

- Page fills `calc(100dvh - var(--header-height))` under the existing header/sidebar.
- Messages and composer share `ASSISTANT_COLUMN_CLASS` = `mx-auto w-full max-w-[50rem]`.
- Live CDP measurement: column and form both **800px** wide in a ~1014px viewport.
- User messages: `justify-end`, bubble `w-fit max-w-[85%]` with `bg-accent` (light teal).
- Assistant messages: `justify-start`, full column width, no avatar row.
- Empty transcript returns `null`; empty state is owned by `AssistantEmptyState`.

---

## 4. Composer sizing and auto-resize behavior

- Default: `rows={1}`, pill/rounded-3xl shell, ~one line tall with internal send control.
- `resizeComposerTextarea` sets height from `scrollHeight`, capped at `COMPOSER_MAX_HEIGHT_PX` (200).
- Beyond the cap: `overflowY: auto` for internal scrolling.
- Enter sends; Shift+Enter inserts a newline.
- Input stays editable while a reply is in flight; send stays disabled until the turn finishes.
- Loading indicator: animated `Thinking.` / `Thinking..` / `Thinking...` in the scroll area.

---

## 5. Attachment behavior

**No assistant attachment upload pipeline existed** (no file input, no FormData, no attach control in the chat composer).

Per constraints (“support existing attachment functionality” / “do not introduce a new upload pipeline”), **no new attachment UI was invented**. Knowledge/dataset upload flows elsewhere were left untouched.

---

## 6. Scrolling and responsive behavior

- Scrollable message pane + sticky bottom composer with subtle top border / translucent background.
- Stick-to-bottom scrolling when the user is near the bottom or after sending; does not force-scroll when reading older content.
- Desktop: centered column; source viewer opens beside the conversation (`lg:h-full`, left border).
- Mobile: conversation uses available width with padding; source viewer keeps the existing full-screen drawer + overlay.
- Mobile viewport override (390×844) exercised; drawer/close controls present.

---

## 7. Citations and source viewer

Confirmed live against Northstar:

- Structured spend table for “Show expenditure by quarter.”
- Document answer for “What does our leave policy say?” with titled inline citations.
- Citation click opened the source panel (“leave and time off policy”), with cited passage highlighting and nearby context.
- “How this was calculated” remains (calculation evidence), not routing path disclosure.
- “How this was routed” absent from the DOM.

---

## 8. Tests and results

| Check | Result |
|-------|--------|
| `npx tsc --noEmit` | Pass |
| ESLint on touched assistant paths | Pass |
| `query.test.tsx`, `answer.test.tsx`, `citations.test.tsx`, `structured.test.tsx` | Pass |
| New `chat-layout.test.tsx` (heading removal, column class, empty state, alignment, resize, Enter/Shift+Enter, no invented attachments) | Pass |

---

## 9. Live browser verification

Walkthrough at `/assistant` (frontend on `:3000`, backend on `:8000`):

1. Empty conversation — heading “What would you like to know?” + four example prompts; no page H1/intro.
2. Short user message via example prompt — right-aligned teal bubble; empty state dismissed.
3. Long multi-line draft — composer grew vertically toward the max height.
4. Long assistant response with citations — leave policy answer + continue chips + document sources.
5. Structured financial table — expenditure-by-quarter table + calculation details.
6. Source viewer open/close — citation panel with chunk highlight.
7. Attachments — N/A (no existing assistant attach flow).
8. Light and dark themes — both render; dark theme verified during citation walkthrough.
9. Desktop (~1014px) and mobile (390×844) widths — column centering and drawer behavior checked.

---

## 10. Screenshots / screenshot descriptions

| Capture | Description |
|---------|-------------|
| `assistant-empty-state.png` | Centered empty state, compact bottom composer, shell breadcrumb only |
| Composer multi-line draft | Auto-grown composer with eight lines of draft text |
| Expenditure table turn | User bubble + left-aligned structured table response |
| `assistant-source-viewer.png` | Dark-theme source panel with cited leave-policy passage |

---

## 11. Remaining limitations

1. **No chat attachments** — none existed to preserve; adding them would require a new pipeline (out of scope).
2. **Status captions** such as “Business data” / “Documents · partial” remain for answer context; only routing path UI is hidden.
3. **Composer focus** relies on an important outline override against the global `:focus-visible` ring; keyboard users still get a neutral border, not the teal ring.
4. **Viewport ≤ ~800px** makes the centered column appear full-width (expected).
5. **Browser automation** can leave stale textarea DOM text when fill/submit race React state; product Enter/send path clears draft correctly on real interaction.

---

## 12. Final verdict

**PASS WITH LIMITATIONS**

Acceptance criteria for conversation-first layout, compact auto-resizing composer, alignment, empty state, citations/source viewer, typecheck, lint, and frontend tests are met. The sole material limitation is the absence of assistant attachments, which were not part of the prior product surface and were intentionally not invented.
