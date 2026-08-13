let meta = #{
    name: "evidence-phases-2-4",
    description: "Harden presign/transcode, GitHub attach+sticky comments, and legacy MCP unmount",
    when_to_use: "After Phase 1 evidence player ships; build or verify Phases 2-4 on t3code/enable-browser-video-uploads",
    phases: [
        #{ title: "Inventory", detail: "diff the tree against the locked Phase 2-4 plan" },
        #{ title: "Build", detail: "parallel implementers for transcode, GitHub comments, unmount gaps" },
        #{ title: "Verify", detail: "ruff + focused pytest + remaining-gap report" },
    ],
};

let inventory_schema = #{
    "type": "object",
    "required": ["summary", "gaps"],
    "properties": #{
        "summary": #{ "type": "string" },
        "gaps": #{ "type": "array", "items": #{ "type": "string" }, "maxItems": 16 },
    },
};

let build_schema = #{
    "type": "object",
    "required": ["done", "summary", "files_touched"],
    "properties": #{
        "done": #{ "type": "boolean" },
        "summary": #{ "type": "string" },
        "files_touched": #{ "type": "array", "items": #{ "type": "string" }, "maxItems": 30 },
        "tests_run": #{ "type": "string" },
        "remaining": #{ "type": "array", "items": #{ "type": "string" }, "maxItems": 12 },
    },
};

let verify_schema = #{
    "type": "object",
    "required": ["passed", "summary"],
    "properties": #{
        "passed": #{ "type": "boolean" },
        "summary": #{ "type": "string" },
        "failures": #{ "type": "array", "items": #{ "type": "string" }, "maxItems": 16 },
    },
};

fn conventions() {
    let s = "";
    s += "Repo rules: from __future__ import annotations; raw asyncpg SQL with $N placeholders; ";
    s += "no SQLAlchemy ORM; Alembic revision ids <= 32 chars; ruff line length 100. ";
    s += "Do not commit, push, or open a PR. Stay on t3code/enable-browser-video-uploads. ";
    s += "Use read_file/grep before editing. Run GITHUB_WEBHOOK_SECRET=ci-test-secret uv run pytest ";
    s += "on the files you touch. Settings tests use Settings(_env_file=None). ";
    s;
}

fn locked() {
    let s = "";
    s += "Locked decisions: WebM+MP4 video, PNG+JPEG+WebP images; base64 25MB + presign 100MB; ";
    s += "async WebM to MP4, keep both; private R2; /evidence/{id} for any logged-in user; ";
    s += "sticky GitHub App comment per issue/PR; upload succeeds if GitHub fails; ";
    s += "generic evidence + many-to-many github_pr/issue/branch links; ";
    s += "R2 key evidence/{id}/filename; new work only on /mcp/agent-workbench; unmount legacy last. ";
    s;
}

let phase_arg = if args == () { () } else { args.phase };
let phase_sel = if phase_arg == () { "all" } else { phase_arg };
if phase_sel != "2" && phase_sel != "3" && phase_sel != "4" && phase_sel != "all" {
    pause("verification", "Pass args.phase as 2, 3, 4, or all.");
}

phase("Inventory");
let inv_prompt = "";
inv_prompt += "Inventory remaining Phase 2-4 work for browser video evidence. ";
inv_prompt += conventions();
inv_prompt += locked();
inv_prompt += "Use git status, git diff --stat, and read_file/grep. Do not edit. ";
inv_prompt += "Read src/neura/queue/jobs/evidence_transcode.py, ";
inv_prompt += "src/neura/workbench/github_evidence_comment.py, ";
inv_prompt += "src/neura/workbench/workbench_mcp.py (create/complete/attach/detach), ";
inv_prompt += "src/neura/main.py (legacy MCP mounts), Dockerfile (ffmpeg). ";
inv_prompt += "gaps[] must be concrete missing behaviors or failing tests, not style nits. ";
inv_prompt += "Empty gaps is valid only after you inspected those files.";
let inv = agent(inv_prompt, #{
    label: "inventory",
    capability_mode: "read-only",
    output_schema: inventory_schema,
});
let gaps = [];
if inv != () && inv.success && inv.output.gaps != () {
    gaps = inv.output.gaps;
}
log("inventory gaps=" + gaps.len().to_string());

phase("Build");
let jobs = [];
if phase_sel == "2" || phase_sel == "all" {
    let p = "";
    p += "Phase 2: presigned PUT + async WebM to MP4. ";
    p += conventions();
    p += locked();
    p += "Inspect and finish: S3Storage.presign_put/head, create_evidence_upload, ";
    p += "complete_evidence_upload, process_evidence_transcode, Dockerfile ffmpeg, ";
    p += "AGENT_WORKBENCH_MAX_PRESIGN_BYTES=100MB, player prefers derived MP4. ";
    p += "If already complete, run tests and only fix real failures. ";
    p += "Return files_touched and tests_run. remaining[] for unfinished work.";
    jobs.push(#{
        prompt: p,
        label: "phase-2-presign-transcode",
        capability_mode: "all",
        agent_type: "backend",
        output_schema: build_schema,
    });
}
if phase_sel == "3" || phase_sel == "all" {
    let p = "";
    p += "Phase 3: attach_evidence/detach_evidence, sticky GitHub comment, auto-bind on PR open. ";
    p += conventions();
    p += locked();
    p += "Inspect and finish: github_evidence_comment.py, GitHubClient.update_issue_comment, ";
    p += "app.py process_pr_opened_evidence_bind, fail-open + retry job. ";
    p += "One sticky comment per issue/PR, updated not duplicated. Branch-only posts nothing. ";
    p += "If already complete, run tests and only fix real failures.";
    jobs.push(#{
        prompt: p,
        label: "phase-3-github-comments",
        capability_mode: "all",
        agent_type: "backend",
        output_schema: build_schema,
    });
}
if phase_sel == "4" || phase_sel == "all" {
    let p = "";
    p += "Phase 4: unmount legacy /mcp/pr-evidence, /mcp/agent-memory, /mcp/agent-orchestrator. ";
    p += conventions();
    p += locked();
    p += "Keep register_* helpers and pr_evidence table. Update CLAUDE.md and setup docs. ";
    p += "Add/keep tests that those three setup URLs 404 and /mcp/agent-workbench/setup is 200. ";
    p += "If already complete, run tests and only fix real failures.";
    jobs.push(#{
        prompt: p,
        label: "phase-4-unmount",
        capability_mode: "all",
        agent_type: "backend",
        output_schema: build_schema,
    });
}
let built = parallel(jobs);
let summaries = [];
let i = 0;
while i < built.len() {
    let r = built[i];
    if r != () && r.success && r.output.summary != () {
        summaries.push(r.output.summary);
    } else {
        summaries.push("build slot failed or empty");
    }
    i += 1;
}

phase("Verify");
let vprompt = "";
vprompt += "Verify Phase 2-4 evidence work. ";
vprompt += conventions();
vprompt += "Run: uv run ruff check src/neura/workbench src/neura/queue src/neura/main.py ";
vprompt += "src/neura/github/client.py src/neura/server/app.py. ";
vprompt += "Run: GITHUB_WEBHOOK_SECRET=ci-test-secret uv run pytest ";
vprompt += "tests/queue/test_evidence_transcode.py tests/workbench/test_github_evidence_comment.py ";
vprompt += "tests/workbench/test_workbench_mcp.py tests/test_legacy_mcp_unmounted.py ";
vprompt += "tests/test_github_client.py -q --tb=line. ";
vprompt += "passed=true only if both commands succeed. List failures with command output excerpts.";
let ver = agent(vprompt, #{
    label: "verify",
    capability_mode: "execute",
    agent_type: "backend-testing",
    output_schema: verify_schema,
});
let passed = false;
let vsum = "verify did not return";
if ver != () && ver.success && ver.output.summary != () {
    vsum = ver.output.summary;
    if ver.output.passed == true {
        passed = true;
    }
}

let report = "";
report += "# Phase 2-4 workflow\n\n";
report += "selected=" + phase_sel + "\n";
report += "inventory_gaps=" + gaps.len().to_string() + "\n";
report += "verify_passed=" + passed.to_string() + "\n\n";
report += vsum + "\n";
let path = write_scratch_file("phase-2-4-report.md", report);
complete(#{
    path: path,
    selected: phase_sel,
    inventory_gaps: gaps.len(),
    verify_passed: passed,
    build_summaries: summaries,
});
