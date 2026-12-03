"use strict";

async function resolveResearchIssue({ github, owner, repo, issueNumber }) {
  if (!Number.isSafeInteger(issueNumber) || issueNumber < 1) {
    throw new Error("Research issue number must be a positive integer.");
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
      throw new Error(`Research issue #${issueNumber} was not found in ${owner}/${repo}.`);
    }
    throw new Error(
      `Could not resolve research issue #${issueNumber} in ${owner}/${repo}: ${error.message}`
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
      `Research reference #${issueNumber} resolves to a pull request in ${owner}/${repo}, not an issue.`
    );
  } catch (error) {
    if (error.status === 404) {
      return issue;
    }
    throw error;
  }
}

module.exports = { resolveResearchIssue };
