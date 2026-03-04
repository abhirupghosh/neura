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

PROJECTS_QUERY = """
query Projects($first: Int, $after: String) {
  projects(first: $first, after: $after) {
    nodes {
      id
      name
      description
      state
      url
    }
    pageInfo {
      hasNextPage
      endCursor
    }
  }
}
"""

WORKFLOW_STATES_QUERY = """
query WorkflowStates($teamId: String!) {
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

ISSUES_QUERY = """
query Issues($teamId: String, $projectId: String, $first: Int, $after: String) {
  issues(
    filter: {
      team: { id: { eq: $teamId } }
      project: { id: { eq: $projectId } }
    }
    first: $first
    after: $after
    orderBy: sortOrder
  ) {
    nodes {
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
    pageInfo {
      hasNextPage
      endCursor
    }
  }
}
"""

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
query Labels($teamId: String!) {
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
      state {
        id
        name
        type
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
      state {
        id
        name
        type
      }
      assignee {
        id
        name
      }
    }
  }
}
"""
