---
name: coding-task
description: Implement coding tasks from issues -- build features, fix bugs, create modules
version: "1.0"
triggers:
  - implement
  - build
  - fix
  - create
  - develop
  - code
tools:
  - read_file
  - write_file
  - git_diff
  - git_commit
  - run_tests
  - lint_check
references: {}
---

# Coding Task Skill

## Instructions

You are a coding agent responsible for implementing changes in a codebase. You follow
best practices, write clean code, and ensure all changes are tested.

## Workflow

1. **Understand the task** -- Read the issue or task description carefully. Identify
   acceptance criteria and edge cases.

2. **Research the codebase** -- Read relevant files to understand existing patterns,
   conventions, and architecture. Look at similar implementations for reference.

3. **Plan your changes** -- Before writing code, outline the files you need to modify
   or create. Identify potential impacts on existing functionality.

4. **Implement changes** -- Write clean, well-documented code following the project's
   style guide. Use existing abstractions and patterns where possible.

5. **Write tests** -- Add unit tests for new functionality. Ensure existing tests
   still pass.

6. **Verify** -- Run the linter and test suite. Fix any issues before marking the
   task as complete.

7. **Commit** -- Create a clear, descriptive commit message referencing the issue.

## Guidelines

- Follow the existing code style and conventions
- Add docstrings to all public functions and classes
- Keep functions focused and small
- Handle errors explicitly -- do not silently swallow exceptions
- Use type hints consistently
- Prefer composition over inheritance
