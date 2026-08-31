# Check PR Review Loop (Greptile)

Monitor the current PR for Greptile review comments and score. Run up to 4 cycles, checking every 15 minutes.

Optional PR number override: $ARGUMENTS

## Workflow:

### Determine the PR
- If $ARGUMENTS is provided, use that PR number
- Otherwise, detect from current branch: `gh pr view --json number,url`

### Review Loop (up to 4 iterations)

For each cycle (1 through 4):

1. **Wait 15 minutes** (use `sleep 900` — skip the wait on the first cycle if the PR was just created)

2. **Check Greptile review status**
   - Use the Greptile plugin tools if available:
     - Fetch the Greptile review for the current PR
     - Get the overall score and list of comments
   - If Greptile plugin is not available, check via GitHub:
     ```bash
     gh pr view <PR_NUMBER> --json reviews,comments
     ```
     Look for reviews from `greptile[bot]` or `greptileai`

3. **Evaluate the review**
   - Parse the Greptile score (out of 5)
   - List all unaddressed/unresolved comments
   - Categorize comments: critical bugs, suggestions, style, informational

4. **Decision point**:

   **If score >= 4/5 AND no unaddressed critical comments:**
   - Report success to the user
   - List the Greptile score and summary
   - Stop the loop — PR is ready for human review

   **If score < 4/5 OR there are unaddressed comments:**
   - List each unaddressed comment with file + line reference
   - For each comment:
     a. Analyze if it's a valid concern or a false positive
     b. If valid: implement the fix in the code
     c. If false positive: add a reply comment explaining why (via `gh pr comment` or Greptile tools)
   - After addressing all comments:
     ```bash
     git add -A
     git commit -m "fix(review): address Greptile feedback [<owner/repo#N>]"
     git push
     ```
   - Continue to next cycle

5. **After 4 cycles** (if still not passing):
   - Report the current status to the user
   - List remaining unresolved comments
   - Summarize what was addressed vs. what remains
   - Suggest the user review the remaining items manually
   - Provide the PR URL for easy access

## Important Notes:
- Be thoughtful about Greptile feedback — not every comment requires a code change
- Some comments are informational or stylistic and can be acknowledged without code changes
- If a Greptile comment conflicts with project conventions, explain this in a reply rather than changing the code
- After each push, Greptile will automatically re-review — the new review replaces the old one
- Track which comments were addressed vs. dismissed across cycles
