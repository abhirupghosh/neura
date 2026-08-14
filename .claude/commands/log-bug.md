# Log a Bug to a GitHub Issue + Local Journal

Document a bug that was just fixed so future agents can learn from it. The bug
is stored as a comment on the active GitHub Issue (any Neura repo) and in
the local journal (fast agent reference).

Input: $ARGUMENTS

## Steps:

1. **Gather context** from the current session:
   - If $ARGUMENTS is provided, use it as the bug summary
   - Otherwise, analyze recent git commits to identify the fix:
     ```bash
     git log --oneline -5
     git diff HEAD~1 --stat
     ```

2. **Determine the next bug number**:
   - Read `.claude/bugs/JOURNAL.md`
   - Find the highest `BUG-NNN` number and increment by 1
   - If no entries exist yet, start at BUG-001

3. **Analyze the fix** to extract:
   - **Root cause**: What was actually wrong? (not just the symptom)
   - **File(s)**: Which files were changed to fix it?
   - **Fix**: What was the code change? Keep it concise.
   - **Lesson**: What should an agent do differently to avoid this? This is the most important field.
   - **Tags**: Categorize for searchability (e.g., `async`, `pydantic`, `sqlalchemy`, `testing`, `imports`, `types`, `edge-case`)
   - **Triggered by**: If this fix was prompted by a PR review comment (Greptile or human), capture the reviewer's comment text and/or URL. Check:
     ```bash
     gh pr view --json comments,reviews --jq '.comments[-5:],.reviews[-5:]'
     ```

4. **Log to the GitHub Issue** with `gh issue comment`:
   - Find the active issue from the branch name (`feat/123-…`) or an
     `owner/repo#N` already in play. Do not parse Linear `NEURA-*`.
   - Add a comment with this format:
     ```
     ## Bug Fix: BUG-<NNN> — <one-line summary>

     | Field | Value |
     |-------|-------|
     | **Fix Commit** | <short hash> |
     | **File(s)** | <affected files> |
     | **Tags** | <comma-separated> |

     ### Root Cause
     <what actually went wrong>

     ### Fix Applied
     <what was changed>

     ### Reviewer Comment (if applicable)
     > <quote the reviewer comment that flagged this, with attribution>
     > — <reviewer name>, <PR comment URL or "Greptile automated review">

     ### Lesson Learned
     <actionable rule for future agents>
     ```
   - If no GitHub Issue is linked, create one in the current repo with
     `gh issue create --title "BUG-<NNN>: …" --label bug` and comment there.
     Do not file a Linear issue.

5. **Append the entry** to `.claude/bugs/JOURNAL.md` directly below the `<!-- New entries go below this line -->` comment:
   ```
   ### BUG-<NNN>: <one-line summary>
   - **Date**: <today's date>
   - **Commit**: <short hash of the fix commit>
   - **File(s)**: <affected files>
   - **Root cause**: <what actually went wrong>
   - **Fix**: <what was changed>
   - **Lesson**: <what to do differently next time>
   - **Triggered by**: <reviewer name + comment summary, or "self-discovered">
   - **Tags**: <comma-separated tags>
   - **Issue**: <owner/repo#N>
   ```

6. **Check if this bug reveals a pattern**:
   - Search the journal for entries with similar tags or root causes
   - If 3+ entries share the same pattern, add a note at the top of the journal under a `## Recurring Patterns` section summarizing the pattern and the rule to follow

7. **Confirm** the entry was added by showing:
   - The local journal entry
   - The GitHub Issue URL and comment confirmation
