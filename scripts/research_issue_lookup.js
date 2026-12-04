"use strict";

async function resolveIssueReference({ github, owner, repo, issueNumber, referenceKind }) {
  if (!Number.isSafeInteger(issueNumber) || issueNumber < 1) {
    throw new Error(`${referenceKind} issue number must be a positive integer.`);
  }

  let issue;
  try {
    const response = await github.rest.issues.get({
      owner,
      repo,
      issue_number: issueNumber
    });
    issue = response.data;
  } catch (error) {
    if (error.status === 404) {
      throw new Error(`${referenceKind} issue #${issueNumber} was not found in ${owner}/${repo}.`);
    }
    throw new Error(
      `Could not resolve ${referenceKind.toLowerCase()} issue #${issueNumber} in ${owner}/${repo}: ${error.message}`
    );
  }

  // The Issues API may expose a misleading pull_request-shaped field for an
  // otherwise valid issue. The Pulls API is the authoritative type check.
  try {
    await github.rest.pulls.get({
      owner,
      repo,
      pull_number: issueNumber
    });
    throw new Error(
      `${referenceKind} reference #${issueNumber} resolves to a pull request in ${owner}/${repo}, not an issue.`
    );
  } catch (error) {
    if (error.status === 404) {
      return issue;
    }
    throw error;
  }
}

async function resolveResearchIssue(args) {
  return resolveIssueReference({ ...args, referenceKind: "Research" });
}

async function resolveProcessIssue(args) {
  return resolveIssueReference({ ...args, referenceKind: "Process" });
}

async function resolveCodeIssue(args) {
  return resolveIssueReference({ ...args, referenceKind: "Code" });
}

module.exports = { resolveResearchIssue, resolveProcessIssue, resolveCodeIssue };
