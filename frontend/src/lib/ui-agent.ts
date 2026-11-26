"use client";

import { createAgent, registerTools, type AgentAction } from "@ui-sdk/react/agent";

function allow(step: AgentAction): boolean {
  return !step.confirm;
}

const agent = typeof window === "undefined" ? null : createAgent({ allow });

if (agent) {
  registerTools(agent, { allow });
  Object.assign(window, { agent });
}

export { agent };
