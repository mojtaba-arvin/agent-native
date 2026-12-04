from __future__ import annotations

import subprocess
import unittest
from pathlib import Path


ROOT = Path(__file__).resolve().parents[1]
WORKFLOW = ROOT / ".github" / "workflows" / "task-acceptance.yml"


NODE_TEST = r"""
const assert = require("node:assert/strict");
const {
  resolveResearchIssue,
  resolveProcessIssue,
  resolveCodeIssue
} = require("./scripts/research_issue_lookup.js");

function notFound() {
  const error = new Error("Not Found");
  error.status = 404;
  return error;
}

async function validResearchIssueWithPullRequestShapedField() {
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

async function validProcessIssueUsesAuthoritativeTypeCheck() {
  const calls = [];
  const github = {
    rest: {
      issues: {
        get: async args => {
          calls.push(["issue", args]);
          return { data: { number: 653, pull_request: { url: "misleading-shape" }, labels: [] } };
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
  const issue = await resolveProcessIssue({
    github, owner: "mojtaba-arvin", repo: "agent-native", issueNumber: 653
  });
  assert.equal(issue.number, 653);
  assert.deepEqual(calls.map(([kind, args]) => [kind, args.owner, args.repo]), [
    ["issue", "mojtaba-arvin", "agent-native"],
    ["pull", "mojtaba-arvin", "agent-native"]
  ]);
}


async function validCodeIssueUsesAuthoritativeTypeCheck() {
  const calls = [];
  const github = {
    rest: {
      issues: {
        get: async args => {
          calls.push(["issue", args]);
          return { data: { number: 665, labels: ["kind:code"], body: "## Scope\\n\\n## Acceptance" } };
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
  const issue = await resolveCodeIssue({
    github, owner: "mojtaba-arvin", repo: "agent-native", issueNumber: 665
  });
  assert.equal(issue.number, 665);
  assert.deepEqual(calls.map(([kind, args]) => [kind, args.owner, args.repo]), [
    ["issue", "mojtaba-arvin", "agent-native"],
    ["pull", "mojtaba-arvin", "agent-native"]
  ]);
}

async function realPullRequestsAreRejected() {
  const github = {
    rest: {
      issues: { get: async () => ({ data: { number: 610, pull_request: {} } }) },
      pulls: { get: async () => ({ data: { number: 610 } }) }
    }
  };
  await assert.rejects(
    resolveResearchIssue({ github, owner: "mojtaba-arvin", repo: "agent-native", issueNumber: 610 }),
    /Research reference #610 resolves to a pull request/
  );
  await assert.rejects(
    resolveProcessIssue({ github, owner: "mojtaba-arvin", repo: "agent-native", issueNumber: 610 }),
    /Process reference #610 resolves to a pull request/
  );
  await assert.rejects(
    resolveCodeIssue({ github, owner: "mojtaba-arvin", repo: "agent-native", issueNumber: 610 }),
    /Code reference #610 resolves to a pull request/
  );
}

async function missingIssuesAreRejected() {
  const github = {
    rest: {
      issues: { get: async () => { throw notFound(); } },
      pulls: { get: async () => { throw notFound(); } }
    }
  };
  await assert.rejects(
    resolveResearchIssue({ github, owner: "mojtaba-arvin", repo: "agent-native", issueNumber: 999999 }),
    /Research issue #999999 was not found/
  );
  await assert.rejects(
    resolveProcessIssue({ github, owner: "mojtaba-arvin", repo: "agent-native", issueNumber: 999999 }),
    /Process issue #999999 was not found/
  );
  await assert.rejects(
    resolveCodeIssue({ github, owner: "mojtaba-arvin", repo: "agent-native", issueNumber: 999999 }),
    /Code issue #999999 was not found/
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
  await resolveProcessIssue({ github, owner: "example-owner", repo: "other-repo", issueNumber: 42 });
  await resolveCodeIssue({ github, owner: "example-owner", repo: "other-repo", issueNumber: 42 });
  assert.equal(calls[0].owner, "example-owner");
  assert.equal(calls[0].repo, "other-repo");
  assert.equal(calls[1].owner, "example-owner");
  assert.equal(calls[1].repo, "other-repo");
}

(async () => {
  await validResearchIssueWithPullRequestShapedField();
  await validProcessIssueUsesAuthoritativeTypeCheck();
  await validCodeIssueUsesAuthoritativeTypeCheck();
  await realPullRequestsAreRejected();
  await missingIssuesAreRejected();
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

    def test_workflow_uses_trusted_base_resolvers_not_issues_pull_request_field(self):
        source = WORKFLOW.read_text(encoding="utf-8")
        self.assertIn("base', 'scripts', 'research_issue_lookup.js", source)
        self.assertIn("resolveResearchIssue({", source)
        self.assertIn("resolveProcessIssue({", source)
        self.assertIn("resolveCodeIssue({", source)
        self.assertNotIn("issue.pull_request", source)
        self.assertIn(r"has_scope: /^## Scope\\s*$/m.test(issueBody)", source)
        self.assertIn(r"has_acceptance: /^## Acceptance\\s*$/m.test(issueBody)", source)


if __name__ == "__main__":
    unittest.main()
