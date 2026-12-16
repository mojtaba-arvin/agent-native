"""Regression tests for the trusted research-issue resolver used by task acceptance."""

from pathlib import Path
import subprocess
import unittest


ROOT = Path(__file__).resolve().parents[1]


class ResearchIssueAcceptanceSmokeTests(unittest.TestCase):
    def test_trusted_resolver_accepts_issue_and_rejects_non_issue_references(self):
        script = r"""
const assert = require("node:assert/strict");
const { resolveResearchIssue } = require("./scripts/research_issue_lookup.js");

async function main() {
  const validIssue = {
    number: 556,
    title: "feat(worker): add Rust v0.1 durable job execution supervisor and handle registration",
    state: "open",
    labels: [{ name: "kind:research" }],
    body: "## Goal\\nImplement the supervisor.\\n\\n## Acceptance\\nProve it."
  };
  const assertRepositoryScope = ({ owner, repo }) => {
    assert.equal(owner, "mojtaba-arvin");
    assert.equal(repo, "agent-native");
  };
  const validGithub = {
    rest: {
      issues: { get: async ({ owner, repo, issue_number }) => {
        assertRepositoryScope({ owner, repo });
        assert.equal(issue_number, 556);
        return { data: validIssue };
      }},
      pulls: { get: async ({ owner, repo, pull_number }) => {
        assertRepositoryScope({ owner, repo });
        assert.equal(pull_number, 556);
        const error = new Error("not a pull request");
        error.status = 404;
        throw error;
      }}
    }
  };
  assert.equal((await resolveResearchIssue({
    github: validGithub, owner: "mojtaba-arvin", repo: "agent-native", issueNumber: 556
  })).number, 556);

  const pullGithub = {
    rest: {
      issues: { get: async ({ owner, repo }) => {
        assertRepositoryScope({ owner, repo });
        return { data: { ...validIssue, number: 628 } };
      }},
      pulls: { get: async ({ owner, repo, pull_number }) => {
        assertRepositoryScope({ owner, repo });
        assert.equal(pull_number, 628);
        return { data: { number: 628 } };
      }}
    }
  };
  await assert.rejects(
    resolveResearchIssue({ github: pullGithub, owner: "mojtaba-arvin", repo: "agent-native", issueNumber: 628 }),
    /resolves to a pull request/
  );

  const missingGithub = {
    rest: {
      issues: { get: async ({ owner, repo }) => {
        assertRepositoryScope({ owner, repo });
        const error = new Error("missing");
        error.status = 404;
        throw error;
      }},
      pulls: { get: async () => { throw new Error("must not be called"); }}
    }
  };
  await assert.rejects(
    resolveResearchIssue({ github: missingGithub, owner: "mojtaba-arvin", repo: "agent-native", issueNumber: 999999 }),
    /not found/
  );

  const foreignOnlyGithub = {
    rest: {
      // The fixture exists only in another repository. The task-acceptance
      // caller must resolve the numeric reference in its own repository.
      issues: { get: async ({ owner, repo, issue_number }) => {
        assertRepositoryScope({ owner, repo });
        assert.equal(issue_number, 556);
        const error = new Error("not found in the PR repository");
        error.status = 404;
        throw error;
      }},
      pulls: { get: async () => { throw new Error("must not be called"); }}
    }
  };
  await assert.rejects(
    resolveResearchIssue({ github: foreignOnlyGithub, owner: "mojtaba-arvin", repo: "agent-native", issueNumber: 556 }),
    /not found/
  );

  const unavailableGithub = {
    rest: {
      issues: { get: async ({ owner, repo }) => {
        assertRepositoryScope({ owner, repo });
        const error = new Error("rate limited");
        error.status = 403;
        throw error;
      }},
      pulls: { get: async () => { throw new Error("must not be called"); }}
    }
  };
  await assert.rejects(
    resolveResearchIssue({ github: unavailableGithub, owner: "mojtaba-arvin", repo: "agent-native", issueNumber: 556 }),
    /rate limited/
  );
}

main().catch(error => { console.error(error); process.exitCode = 1; });
"""
        completed = subprocess.run(
            ["node", "-e", script],
            cwd=ROOT,
            capture_output=True,
            text=True,
            check=False,
        )
        self.assertEqual(completed.returncode, 0, completed.stdout + completed.stderr)


if __name__ == "__main__":
    unittest.main()
