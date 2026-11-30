"""
Writes data/githubrepos.txt: one line per public repository of the Apache Software Foundation GitHub organization
(https://github.com/orgs/apache/repositories), in the same style as jiraprojects.txt and bugzillaprojects.txt:
`url;commits;issues;stars;forks;pull requests;created;last push;archived`
(commits of the default branch; issues without pull requests, open and closed; pull requests of any state; dates as YYYY-MM-DD;
archived is 1 or 0).

Uses the GraphQL API with the GitHub token (.env) of alparet-github-repo-downloader: about 64 pages of 50 repos, a few points each.

Usage:
    python scripts/s1_download_data/s1a_get_list_of_github_repos.py
"""
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))  # the scripts folder, for _common
from _common import DATA_DIR, project_dir  # noqa: E402

sys.path.insert(0, project_dir("alparet-github-repo-downloader"))
from config import GitHubAuthToken  # noqa: E402
from downloader.githubgraphqldownloader import GithubGraphQLDownloader  # noqa: E402

OUTPUT_FILE = os.path.join(DATA_DIR, "githubrepos.txt")
REPOS_QUERY = """
query($cursor:String) {
  rateLimit { remaining resetAt }
  organization(login:"apache") {
    repositories(first:50, after:$cursor, privacy:PUBLIC, orderBy:{field:NAME, direction:ASC}) {
      pageInfo { hasNextPage endCursor }
      nodes {
        url stargazerCount forkCount createdAt pushedAt isArchived
        pullRequests { totalCount }
        issues { totalCount }
        defaultBranchRef { target { ... on Commit { history { totalCount } } } }
      }
    }
  }
}
"""


def main():
	gqd = GithubGraphQLDownloader(GitHubAuthToken)
	repos = {}
	for node in gqd.download_paginated_object(REPOS_QUERY, {}, ["organization", "repositories"]):
		commits = (((node.get("defaultBranchRef") or {}).get("target") or {}).get("history") or {}).get("totalCount") or 0  # empty repos have no branch
		repos[node["url"]] = (commits, node["issues"]["totalCount"], node["stargazerCount"], node["forkCount"], node["pullRequests"]["totalCount"],
			(node.get("createdAt") or "")[:10], (node.get("pushedAt") or "")[:10], 1 if node.get("isArchived") else 0)
		if len(repos) % 500 == 0:
			print("Fetched %d repositories so far..." % len(repos))

	os.makedirs(DATA_DIR, exist_ok=True)
	with open(OUTPUT_FILE, "w", encoding="utf-8") as f:
		for url in sorted(repos, key=str.lower):
			f.write(url + ";" + ";".join(str(n) for n in repos[url]) + "\n")
	print("Done! Wrote %d repositories to %s" % (len(repos), OUTPUT_FILE))


if __name__ == "__main__":
	main()
