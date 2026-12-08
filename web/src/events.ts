import type { ServerEvent, StepView, Turn } from "./types";

function kwargsText(value: unknown): string {
  if (!value || typeof value !== "object") return "";
  const entries = Object.entries(value as Record<string, unknown>);
  if (!entries.length) return "";
  return entries.map(([key, item]) => `${key}=${String(item)}`).join("  ");
}

export function applyEvent(turn: Turn, event: ServerEvent): Turn {
  const next: Turn = {
    ...turn,
    steps: turn.steps.map((step) => ({ ...step })),
  };

  if (event.type === "plan") {
    const incoming = Array.isArray(event.steps) ? event.steps : [];
    const added: StepView[] = incoming.map((item) => {
      const step = item as Record<string, unknown>;
      return {
        worker: String(step.worker ?? ""),
        action: String(step.action ?? ""),
        reason: String(step.reason ?? ""),
        kwargs: kwargsText(step.kwargs),
        status: "pending",
        output: "",
      };
    });
    next.steps = [...next.steps, ...added];
    return next;
  }

  if (event.type === "step_start" || event.type === "step_end") {
    const worker = String(event.worker ?? "");
    const action = String(event.action ?? "");
    const wanted = event.type === "step_start" ? "pending" : "running";
    const index = next.steps.findIndex(
      (step) => step.status === wanted && step.worker === worker && step.action === action,
    );
    if (index === -1) return next;
    const current = next.steps[index];
    if (event.type === "step_start") {
      next.steps[index] = { ...current, status: "running" };
      return next;
    }
    const status = String(event.status ?? "error");
    const output = String(event.result ?? event.error ?? "");
    const safeStatus =
      status === "success" || status === "error" || status === "unavailable" ? status : "error";
    next.steps[index] = { ...current, status: safeStatus, output };
    return next;
  }

  if (event.type === "final") {
    next.answer = String(event.result ?? "");
    next.status = "done";
    next.latencyMs = typeof event.latency_ms === "number" ? event.latency_ms : next.latencyMs;
    next.steps = next.steps.filter((step) => step.status !== "pending");
    return next;
  }

  if (event.type === "error") {
    next.status = "error";
    next.answer = String(event.message ?? "The task failed.");
    return next;
  }

  return next;
}
