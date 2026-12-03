from __future__ import annotations

import subprocess
import unittest
from pathlib import Path


ROOT = Path(__file__).resolve().parents[1]
WORKFLOW = ROOT / ".github" / "workflows" / "task-acceptance.yml"


NODE_TEST = r"""
const assert = require("node:assert/strict");
const { resolveResearchIssue } = require("./scripts/research_issue_lookup.js");

function notFound() {
  const error = new Error("Not Found");
  error.status = 404;
  return error;
}

async function validIssueWithPullRequestShapedField() {
  const calls = [];
  const github = {
    rest: {
      issues: {
        get: async args => {
          calls.push(["issue", args]);
          return {
            data: {
              number: 556,
              html_url: "https://github.com/mojtaba-arvin/agent-native/issues/556",
              pull_request: { url: "misleading-shape" },
              labels: []
            }
          };
        }
      },
      pulls: {
        get: async args => {
          calls.push(["pull", args]);
          throw notFound();
        }
      }
    }
  };
  const issue = await resolveResearchIssue({
    github, owner: "mojtaba-arvin", repo: "agent-native", issueNumber: 556
  });
  assert.equal(issue.number, 556);
  assert.deepEqual(calls.map(([kind, args]) => [kind, args.owner, args.repo]), [
    ["issue", "mojtaba-arvin", "agent-native"],
    ["pull", "mojtaba-arvin", "agent-native"]
  ]);
}

async function realPullRequestIsRejected() {
  const github = {
    rest: {
      issues: { get: async () => ({ data: { number: 610, pull_request: {} } }) },
      pulls: { get: async () => ({ data: { number: 610 } }) }
    }
  };
  await assert.rejects(
    resolveResearchIssue({ github, owner: "mojtaba-arvin", repo: "agent-native", issueNumber: 610 }),
    /resolves to a pull request/
  );
}

async function missingIssueIsRejected() {
  const github = {
    rest: {
      issues: { get: async () => { throw notFound(); } },
      pulls: { get: async () => { throw notFound(); } }
    }
  };
  await assert.rejects(
    resolveResearchIssue({ github, owner: "mojtaba-arvin", repo: "agent-native", issueNumber: 999999 }),
    /was not found/
  );
}

async function explicitRepositoryScopeIsUsed() {
  const calls = [];
  const github = {
    rest: {
      issues: { get: async args => { calls.push(args); return { data: { number: 42, labels: [] } }; } },
      pulls: { get: async args => { calls.push(args); throw notFound(); } }
    }
  };
  await resolveResearchIssue({ github, owner: "example-owner", repo: "other-repo", issueNumber: 42 });
  assert.equal(calls[0].owner, "example-owner");
  assert.equal(calls[0].repo, "other-repo");
  assert.equal(calls[1].owner, "example-owner");
  assert.equal(calls[1].repo, "other-repo");
}

(async () => {
  await validIssueWithPullRequestShapedField();
  await realPullRequestIsRejected();
  await missingIssueIsRejected();
  await explicitRepositoryScopeIsUsed();
})().catch(error => {
  console.error(error);
  process.exitCode = 1;
});
"""


class ResearchIssueLookupTests(unittest.TestCase):
    def test_issue_and_pull_request_resolution_uses_authoritative_endpoint(self):
        completed = subprocess.run(
            ["node", "-e", NODE_TEST],
            cwd=ROOT,
            capture_output=True,
            text=True,
            check=False,
        )
        self.assertEqual(completed.returncode, 0, completed.stdout + completed.stderr)

    def test_workflow_uses_trusted_base_resolver_not_issues_pull_request_field(self):
        source = WORKFLOW.read_text(encoding="utf-8")
        self.assertIn("base', 'scripts', 'research_issue_lookup.js", source)
        self.assertIn("resolveResearchIssue({", source)
        self.assertNotIn("if (issue.pull_request)", source)


if __name__ == "__main__":
    unittest.main()
