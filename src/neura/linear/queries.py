"""GraphQL query and mutation string constants for the Linear API."""

from __future__ import annotations

# ---------------------------------------------------------------------------
# Queries
# ---------------------------------------------------------------------------

VIEWER_QUERY = """
query Viewer {
  viewer {
    id
    name
    email
    displayName
    avatarUrl
  }
}
"""

TEAMS_QUERY = """
query Teams {
  teams {
    nodes {
      id
      name
      key
    }
  }
}
"""

_PROJECT_FIELDS = """
      id
      name
      description
      state
      url
      teams {
        nodes {
          id
          name
          key
        }
      }
"""

PROJECTS_QUERY = (
    """
query Projects($first: Int, $after: String) {
  projects(first: $first, after: $after) {
    nodes {
"""
    + _PROJECT_FIELDS
    + """
    }
    pageInfo {
      hasNextPage
      endCursor
    }
  }
}
"""
)

PROJECT_DETAIL_QUERY = (
    """
query ProjectDetail($projectId: String!) {
  project(id: $projectId) {
"""
    + _PROJECT_FIELDS
    + """
  }
}
"""
)

WORKFLOW_STATES_QUERY = """
query WorkflowStates($teamId: ID!) {
  workflowStates(filter: { team: { id: { eq: $teamId } } }) {
    nodes {
      id
      name
      type
      position
      color
    }
  }
}
"""

_ISSUES_FIELDS_PREFIX = """
    nodes {
      id
      identifier
      title
"""

_ISSUES_FIELDS_SUFFIX = """
      priority
      sortOrder
      url
      createdAt
      updatedAt
      state {
        id
        name
        type
        position
        color
      }
      assignee {
        id
        name
        email
        displayName
        avatarUrl
      }
      team {
        id
        name
        key
      }
      labels {
        nodes {
          id
          name
          color
        }
      }
      project {
        id
        name
      }
    }
    pageInfo {
      hasNextPage
      endCursor
    }"""


def _issues_fields(*, include_description: bool = True) -> str:
    description = "      description\n" if include_description else ""
    return f"{_ISSUES_FIELDS_PREFIX}{description}{_ISSUES_FIELDS_SUFFIX}"


def build_issues_query(
    *,
    team_id: bool = False,
    project_id: bool = False,
    include_description: bool = True,
) -> str:
    """Build an issues query with only the filters that are actually needed.

    Linear's GraphQL API treats ``eq: null`` as "match NULL", not "skip filter".
    We therefore omit filter clauses for parameters that are not provided.
    Callers that only need metadata can omit ``description`` from the GraphQL
    selection so source-refresh jobs do not fetch or persist issue bodies.
    """
    params = ["$first: Int", "$after: String"]
    filters: list[str] = []

    if team_id:
        params.append("$teamId: ID!")
        filters.append("team: { id: { eq: $teamId } }")
    if project_id:
        params.append("$projectId: ID!")
        filters.append("project: { id: { eq: $projectId } }")

    params_str = ", ".join(params)
    filter_block = f"filter: {{ {' '.join(filters)} }}\n    " if filters else ""

    return f"""
query Issues({params_str}) {{
  issues(
    {filter_block}first: $first
    after: $after
    orderBy: updatedAt
  ) {{{_issues_fields(include_description=include_description)}
  }}
}}
"""


# Pre-built variant for backwards compatibility (no filters).
ISSUES_QUERY = build_issues_query()

ISSUE_DETAIL_QUERY = """
query IssueDetail($issueId: String!) {
  issue(id: $issueId) {
    id
    identifier
    title
    description
    priority
    sortOrder
    url
    createdAt
    updatedAt
    state {
      id
      name
      type
      position
      color
    }
    assignee {
      id
      name
      email
      displayName
      avatarUrl
    }
    team {
      id
      name
      key
    }
    labels {
      nodes {
        id
        name
        color
      }
    }
    project {
      id
      name
    }
  }
}
"""

LABELS_QUERY = """
query Labels($teamId: ID!) {
  issueLabels(filter: { team: { id: { eq: $teamId } } }) {
    nodes {
      id
      name
      color
    }
  }
}
"""

USERS_QUERY = """
query Users {
  users {
    nodes {
      id
      name
      email
      displayName
      avatarUrl
      active
      teams {
        nodes {
          id
        }
      }
    }
  }
}
"""

# ---------------------------------------------------------------------------
# Mutations
# ---------------------------------------------------------------------------

ISSUE_CREATE_MUTATION = """
mutation IssueCreate($input: IssueCreateInput!) {
  issueCreate(input: $input) {
    success
    issue {
      id
      identifier
      title
      url
      sortOrder
      state {
        id
        name
        type
      }
      assignee {
        id
        name
      }
      labels {
        nodes {
          id
          name
          color
        }
      }
    }
  }
}
"""

ISSUE_UPDATE_MUTATION = """
mutation IssueUpdate($id: String!, $input: IssueUpdateInput!) {
  issueUpdate(id: $id, input: $input) {
    success
    issue {
      id
      identifier
      title
      url
      sortOrder
      state {
        id
        name
        type
      }
      assignee {
        id
        name
      }
      labels {
        nodes {
          id
          name
          color
        }
      }
    }
  }
}
"""

COMMENT_CREATE_MUTATION = """
mutation CommentCreate($input: CommentCreateInput!) {
  commentCreate(input: $input) {
    success
    comment {
      id
      body
      url
      createdAt
      issue {
        id
        identifier
      }
    }
  }
}
"""

PROJECT_CREATE_MUTATION = (
    """
mutation ProjectCreate($input: ProjectCreateInput!) {
  projectCreate(input: $input) {
    success
    project {
"""
    + _PROJECT_FIELDS
    + """
    }
  }
}
"""
)
