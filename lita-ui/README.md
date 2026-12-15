# Lita UI — v0.1 (mock-backed)

A desktop-shell frontend for Lita, built with React + TypeScript + Tailwind, meant to be wrapped in Tauri.

## Run it now (no backend needed)

```
npm install
npm run dev
```

This runs entirely against `MockLitaClient` (see `src/lib/api.ts`), which plays back a scripted
task run so the whole UI — composer, evidence timeline, approval dialog, requirements checklist —
is demoable today.

## Connecting the real backend

Lita's Python side (`CodingAgentRuntimeV3`) is synchronous and in-process — it has no HTTP surface.
Before this UI can talk to it for real, someone needs to write a small FastAPI service that:

1. Wraps `runtime.run(task)`, running it off the event loop thread.
2. Streams one WebSocket message per `TaskStep` as `state.add_step()` is called, instead of
   blocking until the whole task finishes.
3. Turns the terminal's `y/N` approval prompts into `approval_request` messages, and blocks the
   relevant tool call on the matching `approval_response`.
4. Maps `ToolResult` / `TaskStep` / `AuditLogger` fields onto the message shapes documented at the
   top of `src/lib/api.ts`.

That adapter is **not implemented** in this delivery — it needs the actual approval-prompt and
`ToolResult` source to be built correctly, the same way every backend fix in this project has been
built from real source rather than assumption.

Once it exists, the only frontend change needed is in `src/App.tsx`:

```ts
function createClient(): LitaClient {
  return new WebSocketLitaClient("ws://localhost:8000/ws"); // was MockLitaClient
}
```

## Structure

```
src/
  types.ts              # ActivityStep, RequirementView, ApprovalRequest, etc.
  lib/
    api.ts               # adapter contract + MockLitaClient + WebSocketLitaClient stub
    mockData.ts
  components/
    Sidebar.tsx
    StatusBadge.tsx
    TaskComposer.tsx
    ActivityTimeline.tsx  # the evidence log — one row per runtime step
    ApprovalDialog.tsx
    ProjectPanel.tsx
  App.tsx
```

## Next stages (not built yet)

- Projects / History views (nav items are present but only "New Task" is wired up)
- Settings panel (model, keep_alive, context size)
- Wiring `WebSocketLitaClient` once the FastAPI adapter exists
- Tauri shell (`src-tauri/`) for the actual desktop packaging
