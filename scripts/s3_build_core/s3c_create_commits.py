"""
Creates the collection commits of the main database: one thin document per commit, built from the merged collection commits of alparet-github (s3a), the way issues and pulls are built from
the raw ones. The message, the author and committer names and emails and the files stay in the raw document (ref); this one has what is needed to join and count.

    _id             "<repo_name>___<sha>", the id of the raw commit (and of alparet-git.commitCode)
    repo, sha       repo_name (<owner>_<repo>) and the commit hash
    project         the Apache project of the repo (collection linksTrackerProject), or null
    authoredAt, committedAt   UTC dates
    author          {system "git", id (the lower-cased email), login (the GitHub login, if GitHub resolved it), person (identities._id, added by s5b)}
    committer       {system "git", id}
    parents, merge  number of parents and whether it is a merge (absent when git has no data for the commit)
    filesChanged, additions, deletions, filesTruncated   the totals of the files of the commit (absent for commits without a diff: merges, empty commits, web site repos)
    inGitHub        true if the GitHub download listed the commit (false: it comes from git only)
    ref             {coll: "commits", id}: the document in alparet-github

Rebuilt per repo from the repos that s3a has merged; a repo whose merge did not change since is skipped (--refresh rebuilds all). Run s5b afterwards (it adds author.person).
Needs s2a (linksTrackerProject) and s3a.

Usage:
    python scripts/s3_build_core/s3c_create_commits.py [repo_name ...] [--refresh]
"""
import os
import re
import sys
from datetime import datetime

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))  # the scripts folder, for _common
from _common import main_database, raw_database  # noqa: E402

BATCH = 5000


def dt(s):
	return datetime.strptime(s[:19], "%Y-%m-%dT%H:%M:%S") if s else None


def thin(d, repo, project):
	author, committer = d.get("author") or {}, d.get("committer") or {}
	doc = dict(_id=d["_id"], repo=repo, sha=d["sha"], project=project, authoredAt=dt(d.get("authored_date") or d.get("committed_date")), committedAt=dt(d.get("committed_date")),
		author=dict(system="git", id=(author.get("email") or "").strip().lower(), login=(author.get("user") or {}).get("login")),
		committer=dict(system="git", id=(committer.get("email") or "").strip().lower()), inGitHub=not d.get("git_only"), ref=dict(coll="commits", id=d["_id"]))
	if "parent_shas" in d:
		doc.update(parents=len(d["parent_shas"]), merge=len(d["parent_shas"]) > 1)
	for raw, name in (("files_changed", "filesChanged"), ("additions", "additions"), ("deletions", "deletions")):
		if raw in d:
			doc[name] = d[raw]
	if d.get("files_truncated"):
		doc["filesTruncated"] = True
	return doc


def main():
	args = [a for a in sys.argv[1:] if not a.startswith("--")]
	refresh = "--refresh" in sys.argv
	adb, gdb = main_database(), raw_database("github")
	links = {d["key"]: d["to"] for d in adb["linksTrackerProject"].find({"platform": "github"}, {"key": 1, "to": 1})}
	if not links:
		sys.exit("The collection linksTrackerProject is empty: run s2a_create_project_links.py first.")
	merged = {d["_id"].split("/", 1)[1]: d for d in adb["downloads"].find({"_id": re.compile("^gitCommits/"), "status": 200, "target": "alparet-github.commits"})}
	built = {d["_id"].split("/", 1)[1]: d for d in adb["downloads"].find({"_id": re.compile("^commits/"), "status": 200})}
	repos = sorted(r for r in (args or merged) if r in merged and (refresh or r not in built or built[r].get("source") != merged[r]["fetched"]))
	for name in ("repo", "sha", "author.id", "author.person"):
		adb["commits"].create_index(name)
	adb["commits"].create_index([("project", 1), ("authoredAt", 1)])
	print("%d repos merged by s3a, %d to build" % (len(merged), len(repos)))
	total = 0
	for i, repo in enumerate(repos, 1):
		docs = [thin(d, repo, links.get(repo)) for d in gdb["commits"].find({"repo_name": repo}, {"files": 0, "message": 0})]
		adb["commits"].delete_many({"repo": repo})
		for j in range(0, len(docs), BATCH):
			adb["commits"].insert_many(docs[j:j + BATCH], ordered=False)
		adb["downloads"].replace_one({"_id": "commits/" + repo}, {"_id": "commits/" + repo, "status": 200, "fetched": datetime.utcnow(), "source": merged[repo]["fetched"], "counts": {"commits": len(docs)}}, upsert=True)
		total += len(docs)
		print("%d/%d %s: %d commits (total %d)" % (i, len(repos), repo, len(docs), total))
		sys.stdout.flush()
	print("commits: %d documents" % adb["commits"].estimated_document_count())


if __name__ == "__main__":
	main()
