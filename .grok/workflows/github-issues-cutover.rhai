let meta = #{
    name: "github-issues-cutover",
    description: "Orchestrate Linear→GitHub Issues cutover phases B–E after Phase A cache is on the branch",
    when_to_use: "Continuing the GitHub Issues tracker replacement of Linear; Phase A (cache/sync/webhooks/API) already committed",
    phases: [
        #{ title: "Assess", detail: "Confirm Phase A surface and open gaps" },
        #{ title: "Implement", detail: "Fan out B/C (or sequential D) per args.phase" },
        #{ title: "Verify", detail: "Lint + targeted pytest + report" },
    ],
};

// args.phase: "b" | "c" | "bc" | "d" | "e" | "all"  (default "bc")
// args.branch: optional branch name hint for agents (default current)
let phase_arg = if args == () { () } else { args.phase };
let branch_arg = if args == () { () } else { args.branch };
let phase_sel = if phase_arg == () { "bc" } else { phase_arg };
let branch_hint = if branch_arg == () { "feat/github-issues-phase-a-cache" } else { branch_arg };

let assess_schema = #{
    "type": "object",
    "required": ["phase_a_ok", "summary", "blockers"],
    "properties": #{
        "phase_a_ok": #{ "type": "boolean" },
        "summary": #{ "type": "string" },
        "blockers": #{ "type": "array", "items": #{ "type": "string" }, "maxItems": 12 },
        "next_recommended": #{ "type": "string" },
    },
};

let implement_schema = #{
    "type": "object",
    "required": ["done", "summary", "files_touched", "tests_run"],
    "properties": #{
        "done": #{ "type": "boolean" },
        "summary": #{ "type": "string" },
        "files_touched": #{ "type": "array", "items": #{ "type": "string" }, "maxItems": 40 },
        "tests_run": #{ "type": "string" },
        "follow_ups": #{ "type": "array", "items": #{ "type": "string" }, "maxItems": 12 },
    },
};

let verify_schema = #{
    "type": "object",
    "required": ["passed", "summary", "failures"],
    "properties": #{
        "passed": #{ "type": "boolean" },
        "summary": #{ "type": "string" },
        "failures": #{ "type": "array", "items": #{ "type": "string" }, "maxItems": 20 },
    },
};

// ---------------------------------------------------------------------------
phase("Assess");
// ---------------------------------------------------------------------------

let assess_prompt = "";
assess_prompt += "You are assessing the GitHub Issues cutover in neura. ";
assess_prompt += "Branch context: " + branch_hint + ". ";
assess_prompt += "Phase A should already exist: migration 066_github_issues_cache, ";
assess_prompt += "github_issue_repo, issue_sync, webhook issues handlers, ";
assess_prompt += "GET /api/projects/{id}/issues, POST /api/github/sync includes issues. ";
assess_prompt += "Use read_file, grep, git log/status — do not edit. ";
assess_prompt += "Confirm Phase A files exist and note remaining work for phases B (frontend board), ";
assess_prompt += "C (orchestrator ticket_id + coding harness), D (delete Linear code), E (drop tables). ";
assess_prompt += "Return phase_a_ok=true only if the core Phase A surface is present in the tree.";

let assess = agent(assess_prompt, #{
    label: "assess-phase-a",
    capability_mode: "read-only",
    agent_type: "explore",
    output_schema: assess_schema,
});

if assess == () || !assess.success || assess.output == () {
    pause("infra", "Assess agent failed — inspect /workflows and resume or re-run.");
}

log("Assess: " + assess.output.summary);
// Only hard-stop when the assessor explicitly says Phase A is missing.
// Missing/uncertain fields (including validate_only canned output) continue
// so implement agents can re-check the tree themselves.
if assess.output.phase_a_ok == false {
    pause(
        "verification",
        "Phase A surface missing or incomplete — finish Phase A before cutover workflow continues.",
    );
}

// ---------------------------------------------------------------------------
phase("Implement");
// ---------------------------------------------------------------------------

let jobs = [];

if phase_sel == "b" || phase_sel == "bc" || phase_sel == "all" {
    let pb = "";
    pb += "Implement Phase B of GitHub Issues cutover on branch " + branch_hint + ". ";
    pb += "Goal: project Issues board/list UI can show GitHub Issues (not Linear) when the ";
    pb += "project has GitHub repo bindings. ";
    pb += "Context: backend already has GET /api/projects/{project_id}/issues (+ detail/comments) ";
    pb += "and POST /api/github/sync/{project_id} syncs issues. ";
    pb += "Do: (1) add frontend API client helpers for those routes in frontend/src/lib/api.ts ";
    pb += "(mirror Linear list helpers); (2) retarget projects/[projectId]/issues page and/or ";
    pb += "board to load GitHub issues when a GitHub integration exists — prefer a thin list ";
    pb += "first (open/closed columns or tabs); (3) keep changes scoped to frontend/; ";
    pb += "(4) add or update component tests if patterns exist; (5) do NOT delete Linear yet. ";
    pb += "Use the repo conventions (Next.js, existing linear components as reference). ";
    pb += "Commit only if tests/lint for touched frontend pass; otherwise leave working tree ready. ";
    pb += "Return done, summary, files_touched, tests_run, follow_ups.";
    jobs.push(#{
        prompt: pb,
        label: "phase-b-frontend",
        capability_mode: "all",
        agent_type: "frontend",
        output_schema: implement_schema,
    });
}

if phase_sel == "c" || phase_sel == "bc" || phase_sel == "all" {
    let pc = "";
    pc += "Implement Phase C of GitHub Issues cutover on branch " + branch_hint + ". ";
    pc += "Goal: agent orchestrator + coding harness use GitHub Issues ticket ids, not Linear. ";
    pc += "Canonical ticket_id format: owner/repo#number (e.g. abhirupghosh/neura#42). ";
    pc += "Do: (1) plan schema rename linear_issue_id → ticket_id in agent_orchestrator tables ";
    pc += "and code_sessions (Alembic migration after 066); (2) update orchestrator MCP tools ";
    pc += "claim_ticket/get_ticket_context/etc. to accept ticket_id (temporary linear_issue_id ";
    pc += "alias OK); (3) replace linear_writer with GitHub issue comment writeback via ";
    pc += "GitHubClient.post_issue_comment; (4) retarget CodingSessionFlow to GitHub issues ";
    pc += "events (assigned/labeled) resolving project via list_projects_for_github_repo; ";
    pc += "(5) update tests; (6) do NOT delete the full Linear package yet (that's Phase D). ";
    pc += "Read existing code under src/neura/agent_orchestrator, flows/coding_session.py, ";
    pc += "github/issue_sync.py, and migration 066 before editing. ";
    pc += "Run focused pytest for orchestrator/coding/github issue modules. ";
    pc += "Return done, summary, files_touched, tests_run, follow_ups.";
    jobs.push(#{
        prompt: pc,
        label: "phase-c-orchestrator",
        capability_mode: "all",
        agent_type: "backend",
        output_schema: implement_schema,
    });
}

if phase_sel == "d" || phase_sel == "all" {
    let pd = "";
    pd += "Implement Phase D: strip Linear product surface from neura on " + branch_hint + ". ";
    pd += "ONLY after GitHub Issues product paths exist (Phase A–C). Verify that before deleting. ";
    pd += "Remove: src/neura/linear/, api_linear router mount, /webhook/linear, mcp_servers/linear.yaml, ";
    pd += "LinearIntegrationConfig usage from project create (reject type=linear), Linear frontend ";
    pd += "board dependencies that still import Linear APIs, LINEAR_* from Settings if unused, ";
    pd += "linear materializer refresh paths that are dead. ";
    pd += "Do NOT drop DB tables yet (Phase E). Keep historical migrations. ";
    pd += "Run broad pytest subset; fix breakages. Return done, summary, files_touched, tests_run.";
    jobs.push(#{
        prompt: pd,
        label: "phase-d-delete-linear",
        capability_mode: "all",
        agent_type: "general-purpose",
        output_schema: implement_schema,
    });
}

if phase_sel == "e" {
    let pe = "";
    pe += "Implement Phase E only: Alembic migration to DROP linear_issues, ";
    pe += "linear_workflow_states, linear_teams (and leftover Linear oauth tables if any). ";
    pe += "Document Infisical LINEAR_* secret deletion as a runbook step — do not delete secrets ";
    pe += "from Infisical yourself unless explicitly allowed. Branch " + branch_hint + ". ";
    pe += "Return done, summary, files_touched, tests_run.";
    jobs.push(#{
        prompt: pe,
        label: "phase-e-drop-tables",
        capability_mode: "all",
        agent_type: "database",
        output_schema: implement_schema,
    });
}

if jobs.len() == 0 {
    pause("verification", "Unknown args.phase — use b|c|bc|d|e|all");
}

log("Launching " + jobs.len().to_string() + " implement agent(s) for phase=" + phase_sel);
let impl_results = parallel(jobs);

let impl_summaries = [];
let any_failed = false;
let i = 0;
for r in impl_results {
    if r == () || !r.success || r.output == () {
        any_failed = true;
        impl_summaries.push("job " + i.to_string() + ": FAILED");
    } else {
        let status = if r.output.done == true { "done" } else { "partial" };
        impl_summaries.push(status + ": " + r.output.summary);
        if r.output.done != true {
            any_failed = true;
        }
    }
    i += 1;
}

// ---------------------------------------------------------------------------
phase("Verify");
// ---------------------------------------------------------------------------

let verify_prompt = "";
verify_prompt += "Verify the GitHub Issues cutover work on branch " + branch_hint + ". ";
verify_prompt += "Run: GITHUB_WEBHOOK_SECRET=ci-test-secret uv run ruff check on touched paths if known; ";
verify_prompt += "GITHUB_WEBHOOK_SECRET=ci-test-secret uv run pytest tests/test_github_issue_sync.py ";
verify_prompt += "tests/test_github_issue_webhook_processor.py tests/test_github_webhook_processor.py ";
verify_prompt += "tests/test_api_github.py -q ; add any new tests related to orchestrator/frontend if present. ";
verify_prompt += "Also git status / git diff --stat. ";
verify_prompt += "passed=true only if critical tests pass. Report failures as short strings.";

let verify = agent(verify_prompt, #{
    label: "verify-cutover",
    capability_mode: "execute",
    agent_type: "backend-testing",
    output_schema: verify_schema,
});

let verify_ok = false;
let verify_summary = "verify agent failed";
let verify_failures = [];
if verify != () && verify.success && verify.output != () {
    verify_ok = verify.output.passed == true;
    verify_summary = verify.output.summary;
    if verify.output.failures != () {
        verify_failures = verify.output.failures;
    }
}

let report = #{
    phase_selected: phase_sel,
    branch: branch_hint,
    assess: assess.output,
    implement: impl_summaries,
    implement_any_failed: any_failed,
    verify_ok: verify_ok,
    verify_summary: verify_summary,
    verify_failures: verify_failures,
};

let path = write_scratch_file(
    "cutover-report.json",
    json_encode(report),
);

if any_failed || !verify_ok {
    log("Cutover workflow finished with gaps — see " + path);
    complete(#{
        path: path,
        ok: false,
        report: report,
    });
}

complete(#{
    path: path,
    ok: true,
    report: report,
});
