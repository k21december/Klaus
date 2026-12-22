import type { ServerMessage, StepStatus, StepView, Turn } from "./types";

function argsText(value: Record<string, string> | undefined): string {
  if (!value) return "";
  return Object.entries(value)
    .map(([key, item]) => `${key}=${item}`)
    .join("  ");
}

function newStep(worker: string, action: string, reason: string, status: StepStatus): StepView {
  return { worker, action, reason, args: "", status, output: "", durationMs: null };
}

/** Fold one server message into a turn. Returns a new object; never mutates. */
export function applyEvent(turn: Turn, event: ServerMessage): Turn {
  const steps = turn.steps.map((step) => ({ ...step }));
  const find = (status: StepStatus, worker: string, action: string) =>
    steps.findIndex((s) => s.status === status && s.worker === worker && s.action === action);

  switch (event.type) {
    case "plan": {
      const added = event.steps.map((step) => ({
        ...newStep(step.worker, step.action, step.reason, "pending"),
        args: argsText(step.args),
      }));
      return { ...turn, steps: [...steps, ...added] };
    }
    case "tool_call": {
      const index = find("pending", event.worker, event.action);
      const base = index === -1 ? newStep(event.worker, event.action, event.reason, "pending") : steps[index];
      const running = { ...base, status: "running" as const, args: argsText(event.args) };
      if (index === -1) steps.push(running);
      else steps[index] = running;
      return { ...turn, steps };
    }
    case "tool_result": {
      // A tool blocked by account policy reports a result without a call.
      let index = find("running", event.worker, event.action);
      if (index === -1) index = find("pending", event.worker, event.action);
      const base = index === -1 ? newStep(event.worker, event.action, "", "pending") : steps[index];
      const done: StepView = {
        ...base,
        status: event.status,
        output: event.result ?? event.error ?? "",
        durationMs: event.duration_ms ?? null,
      };
      if (index === -1) steps.push(done);
      else steps[index] = done;
      return { ...turn, steps };
    }
    case "approval_required":
      return {
        ...turn,
        approval: { id: event.id, worker: event.worker, action: event.action, reason: event.reason, args: event.args },
      };
    case "approval":
      return { ...turn, approval: null };
    case "final":
      return {
        ...turn,
        steps: steps.filter((step) => step.status !== "pending"),
        answer: event.result,
        status: "done",
        latencyMs: event.latency_ms,
      };
    case "error":
      return {
        ...turn,
        steps: steps.filter((step) => step.status !== "pending"),
        answer: event.message,
        status: "error",
      };
    default:
      return turn;
  }
}
