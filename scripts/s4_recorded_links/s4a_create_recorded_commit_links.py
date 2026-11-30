"""
Creates the recorded part of the collections linksCommitIssue and linksCommitPull of the main database: the links between a commit and an issue (linksCommitIssue) or a pull request
(linksCommitPull) that GitHub itself recorded (alparet-github), copied as they are: issues and pull requests referenced or closed by a commit (timeline events), the merge commit of a pull
request and the commits of a pull request (only for the repos downloaded completely). The links found in the commit messages are made by s5a, which needs these.

    _id         "<commit>><toKey>:<method>"
    from        the commit ("<repo_name>___<sha>", in the collection commits of both alparet and alparet-github); repo, sha, project
    to          issues._id (github-issue:<id>) or pulls._id (github-pull:<id>); toKey: apache_ant#12
    source      github
    method      github-event | merge-commit | pull-commit
    evidence    the event (ReferencedEvent, ClosedEvent) or a phrase
    origin      recorded

Rebuilt per repo (only the links of these three methods of the repo are replaced), so it can be rerun after more of the GitHub data was downloaded. Needs s2a, s3c, s3d and s3e.

Usage:
    python scripts/s4_recorded_links/s4a_create_recorded_commit_links.py [repo_name ...]
"""
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))  # the scripts folder, for _common
from _common import main_database, raw_database  # noqa: E402
from link_origin import origin_of  # noqa: E402

METHODS = ["github-event", "merge-commit", "pull-commit"]


def main():
	adb, gdb = main_database(), raw_database("github")
	repos = sys.argv[1:] or sorted(adb["commits"].distinct("repo"))
	if not repos or not adb["issues"].estimated_document_count():
		sys.exit("The collections commits and issues are empty: run s3a, s3c, s3d and s3e first.")
	repo_projects = {d["key"]: d["to"] for d in adb["linksTrackerProject"].find({"platform": "github"}, {"key": 1, "to": 1})}
	for name in ("linksCommitIssue", "linksCommitPull"):
		for index in ([("repo", 1)], [("from", 1)], [("to", 1)], [("source", 1), ("method", 1)], [("origin", 1)]):
			adb[name].create_index(index)
	total = 0
	for n, repo in enumerate(repos, 1):
		full = "apache/" + repo[len("apache_"):]
		numbers = {}  # GitHub number -> issue or pull request id
		for coll in ("issues", "pulls"):
			for d in adb[coll].find({"source": "github", "tracker": repo} if coll == "issues" else {"tracker": repo}, {"key": 1}):
				numbers[int(d["key"].rsplit("#", 1)[1])] = d["_id"]
		links = {}
		project = repo_projects.get(repo)  # the Apache project of the repo

		def github(sha, number, method, evidence):
			if number in numbers:
				commit, key = "%s___%s" % (repo, sha), "%s#%d" % (repo, number)
				links.setdefault("%s>%s:%s" % (commit, key, method), {"from": commit, "to": numbers[number], "toKey": key, "repo": repo, "sha": sha, "project": project, "source": "github",
					"method": method, "evidence": evidence[:80], "origin": origin_of("linksCommit", method)})

		for coll in ("issueEvents", "pullEvents"):
			number = "issue_number" if coll == "issueEvents" else "pull_number"
			for e in gdb[coll].find({"repo_name": repo, "$or": [{"commit.repo": full}, {"closer.type": "Commit"}]}, {"event": 1, number: 1, "commit": 1, "closer": 1}):
				if e.get("commit") and e["commit"].get("repo") == full and e["commit"].get("sha"):
					github(e["commit"]["sha"], e[number], "github-event", e["event"])
				elif e.get("closer") and e["closer"].get("type") == "Commit" and e["closer"].get("sha"):
					github(e["closer"]["sha"], e[number], "github-event", e["event"])
		for p in gdb["pulls"].find({"repo_name": repo, "merge_commit_sha": {"$ne": None}}, {"number": 1, "merge_commit_sha": 1}):
			github(p["merge_commit_sha"], p["number"], "merge-commit", "merge commit of the pull request")
		for p in gdb["pullCommits"].find({"repo_name": repo}, {"pull_number": 1, "sha": 1}):
			github(p["sha"], p["pull_number"], "pull-commit", "commit of the pull request")

		issue_docs = [dict(_id=i, **d) for i, d in links.items() if not d["to"].startswith("github-pull:")]
		pull_docs = [dict(_id=i, **d) for i, d in links.items() if d["to"].startswith("github-pull:")]
		for name, docs in (("linksCommitIssue", issue_docs), ("linksCommitPull", pull_docs)):
			adb[name].delete_many({"repo": repo, "method": {"$in": METHODS}})
			for i in range(0, len(docs), 5000):
				adb[name].insert_many(docs[i:i + 5000], ordered=False)
		total += len(links)
		print("%d/%d %s: %d recorded links, %d to issues and %d to pull requests (total %d)" % (n, len(repos), repo, len(links), len(issue_docs), len(pull_docs), total))
		sys.stdout.flush()
	print("linksCommitIssue: %d documents; linksCommitPull: %d documents" % (adb["linksCommitIssue"].estimated_document_count(), adb["linksCommitPull"].estimated_document_count()))


if __name__ == "__main__":
	main()
