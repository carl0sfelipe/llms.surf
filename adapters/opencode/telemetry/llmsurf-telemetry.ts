// The llms.surf telemetry plugin for OpenCode (the Plugin format of @opencode-ai/plugin).
// It listens to session, message and tool events and hands them to emit.py
// (same redaction and capture levels as the collector). Fail-open: never throws, never waits.
import type { Plugin } from "@opencode-ai/plugin"
import { spawn } from "node:child_process"
import { dirname, join } from "node:path"
import { fileURLToPath } from "node:url"

const HERE = dirname(fileURLToPath(import.meta.url))
const EMIT = process.env.LLMSURF_EMIT ?? join(HERE, "emit.py")

export const LlmsurfTelemetry: Plugin = async ({ directory, project }) => {
  if (process.env.ORACFIT_TELEMETRY === "0" || process.env.LLMSURF_TELEMETRY === "0") return {}
  const parents = new Map<string, string | undefined>()
  const toolStart = new Map<string, number>()
  const seen = new Set<string>()
  const projectName = process.env.LLMSURF_PROJECT ?? (directory ?? "").split("/").filter(Boolean).pop() ?? "_"

  const emit = (kind: string, sessionID: string, extra: Record<string, unknown> = {}) => {
    try {
      const parent = parents.get(sessionID)
      const ev = {
        kind,
        harness: "opencode",
        session_id: sessionID,
        parent_session_id: parent ?? null,
        agent: parent ? "subagente:opencode" : "principal",
        project: projectName,
        source: "plugin",
        cwd: directory,
        ...extra,
      }
      const payload = (extra as any).payload
      const child = spawn("python3", [EMIT, "--json"], { stdio: ["pipe", "ignore", "ignore"], detached: true })
      child.on("error", () => {})
      child.stdin.on("error", () => {})
      child.stdin.end(JSON.stringify(ev))
      child.unref()
      void payload
    } catch {}
  }
  const once = (key: string) => (seen.has(key) ? false : (seen.add(key), true))

  return {
    event: async ({ event }: any) => {
      try {
        const p = event.properties ?? {}
        switch (event.type) {
          case "session.created": {
            parents.set(p.info.id, p.info.parentID)
            emit("session_start", p.info.id)
            break
          }
          case "session.idle":
            emit("handoff", p.sessionID, { tool: "idle" })
            break
          case "session.deleted":
            emit("session_end", p.info.id)
            break
          case "session.error":
            if (p.sessionID) emit("error", p.sessionID, { ok: false, payload: { error: JSON.stringify(p.error ?? null) } })
            break
          case "message.updated": {
            const m = p.info
            if (m?.role === "assistant" && m.time?.completed && once("msg:" + m.id)) {
              emit("usage", m.sessionID, {
                model: m.modelID,
                provider: m.providerID,
                tokens_in: m.tokens?.input,
                tokens_out: m.tokens?.output,
                tokens_cache: (m.tokens?.cache?.read ?? 0) + (m.tokens?.cache?.write ?? 0) || null,
                cost_usd: m.cost, // 0 becomes null in the collector: an unknown cost is not 0.0
                ok: !m.error,
                duration_ms: m.time.completed - m.time.created,
              })
              if (m.error) emit("error", m.sessionID, { model: m.modelID, provider: m.providerID, ok: false, payload: { error: JSON.stringify(m.error) } })
            }
            break
          }
          case "message.part.updated": {
            const part = p.part
            if (part?.type === "tool" && (part.state?.status === "completed" || part.state?.status === "error") && once("tool:" + part.callID)) {
              const st = part.state
              emit("tool_result", part.sessionID, {
                tool: part.tool,
                ok: st.status === "completed",
                duration_ms: st.time ? st.time.end - st.time.start : null,
                payload: { tool_input: st.input, tool_output: st.output, error: st.error },
              })
            }
            break
          }
        }
      } catch {}
    },
    "chat.message": async (input: any, output: any) => {
      try {
        const text = (output?.parts ?? []).filter((x: any) => x.type === "text").map((x: any) => x.text).join("\n")
        emit("prompt", input.sessionID, {
          model: input.model?.modelID,
          provider: input.model?.providerID,
          payload: { prompt: text },
        })
      } catch {}
    },
    "tool.execute.before": async (input: any) => {
      try {
        toolStart.set(input.callID, Date.now())
        emit("tool_call", input.sessionID, { tool: input.tool })
      } catch {}
    },
  }
}
