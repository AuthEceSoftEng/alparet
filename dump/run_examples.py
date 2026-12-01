"""
Runs example queries on the ALPARET databases (restored from the archives of the deposit) and prints the results: the start-here summary of a project and one example for
each of six kinds of questions (see the website, Developer Resources): the effect of moving to GitHub Issues (A2), how many commits reference an issue (B1), people across trackers and
projects (C2), work done by bots (C3), projects at risk (D3) and issue lifecycles across trackers (E1), followed by examples on links between issues or pull requests and releases (G1, G2, H1, H2) and on the files, change sizes and tags of the project's commits (F1 to F6; the files are nested in the commits of alparet-github). Only pymongo is needed. With a small set of projects some
results are empty or small; the queries are the ones of the website.

Usage:
    python run_examples.py [--project zookeeper] [--uri mongodb://localhost:27017/] [--prefix test-]
Without --project the project with the most issues and pull requests is used for the project-specific examples.
"""
import argparse
import re
from datetime import datetime

import pymongo
from pymongo.errors import OperationFailure

DAY = 86400000


def days(a, b):
	return {"$divide": [{"$subtract": [a, b]}, DAY]}


def show(title, rows, limit=8):
	rows = list(rows)
	print("\n== %s" % title)
	if not rows:
		print("   (no results)")
	for r in rows[:limit]:
		print("  ", {k: (round(v, 2) if isinstance(v, float) else v) for k, v in r.items()})
	if len(rows) > limit:
		print("   ... %d more" % (len(rows) - limit))


def main():
	p = argparse.ArgumentParser(description="Runs example queries on the ALPARET databases.")
	p.add_argument("--uri", default="mongodb://localhost:27017/")
	p.add_argument("--prefix", default="")
	p.add_argument("--project", help="id of a project present in the databases")
	args = p.parse_args()
	A = pymongo.MongoClient(args.uri)[args.prefix + "alparet"]
	if not A["projectSummary"].estimated_document_count():
		raise SystemExit("The database %salparet is empty: restore the archives of the deposit first (mongorestore)." % args.prefix)
	projects = [d["_id"] for d in A["projectSummary"].find({}, {"_id": 1})]
	print("projects in the databases:", ", ".join(sorted(projects)))
	project = args.project or (list(A["issues"].aggregate([{"$group": {"_id": "$project", "n": {"$sum": 1}}}, {"$sort": {"n": -1}}, {"$limit": 1}])) or [{"_id": projects[0]}])[0]["_id"]
	print("project of the examples: %s" % project)

	s = A["projectSummary"].find_one({"_id": project}, {"timeline": 0})
	print("\n== Start here: projectSummary of %s" % project)
	print("   %s (%s), platforms %s, %d commits (%s .. %s), last 12 months %s, community %s, releases %s" % (
		s.get("name"), s.get("kind"), {k: "%s: %d items" % (",".join(v["keys"][:3]), v["items"]) for k, v in s["platforms"].items()}, s["commits"]["total"],
		str(s["commits"]["first"])[:10], str(s["commits"]["last"])[:10], s.get("activity12m"), s.get("community"), s.get("releases", {}).get("total")))
	show("Start here: the trackers and repos of the project (linksTrackerProject)", A["linksTrackerProject"].find({"to": project}, {"platform": 1, "key": 1, "method": 1, "origin": 1, "items": 1, "_id": 0}))

	show("A2: issues per source and year (volume, average days to close, distinct authors)", A["issues"].aggregate([
		{"$match": {"project": project}},
		{"$group": {"_id": {"source": "$source", "year": {"$year": "$created"}}, "opened": {"$sum": 1},
			"avgDaysToClose": {"$avg": {"$cond": [{"$eq": ["$state", "closed"]}, days("$closed", "$created"), None]}}, "authors": {"$addToSet": "$author.person"}}},
		{"$project": {"opened": 1, "avgDaysToClose": 1, "authors": {"$size": "$authors"}}}, {"$sort": {"_id.source": 1, "_id.year": 1}}]), 12)

	commits = {d["_id"]: d["commits"] for d in A["commits"].aggregate([{"$match": {"project": project, "parents": 1}}, {"$group": {"_id": {"$year": "$authoredAt"}, "commits": {"$sum": 1}}}])}
	message_links = {"$match": {"project": project, "method": re.compile("^(message-|github-event$)")}}
	linked = {d["_id"]: d["linked"] for d in A["linksCommitIssue"].aggregate([
		message_links, {"$project": {"from": 1}}, {"$unionWith": {"coll": "linksCommitPull", "pipeline": [message_links, {"$project": {"from": 1}}]}}, {"$group": {"_id": "$from"}},
		{"$lookup": {"from": "commits", "localField": "_id", "foreignField": "_id", "as": "c"}},
		{"$group": {"_id": {"$year": {"$first": "$c.authoredAt"}}, "linked": {"$sum": 1}}}])}
	show("B1: share of (non-merge) commits per year with a reference to an issue, bug or pull request in the message",
		[{"year": y, "commits": n, "linked": linked.get(y, 0), "share": round(linked.get(y, 0) / n, 3)} for y, n in sorted(commits.items())], 30)
	by_method = [{"$match": {"project": project}}, {"$group": {"_id": {"source": "$source", "method": "$method", "origin": "$origin"}, "links": {"$sum": 1}}}]
	show("B1: links of commits by source, method and origin (to issues and to pull requests)", list(A["linksCommitIssue"].aggregate(by_method)) + list(A["linksCommitPull"].aggregate(by_method)))

	show("C2: people by number of projects and systems they are active in", A["identities"].aggregate([
		{"$match": {"isBot": False, "$or": [{"activity.issues": {"$gt": 0}}, {"activity.pulls": {"$gt": 0}}, {"activity.commits": {"$gt": 0}}]}},
		{"$group": {"_id": {"projects": {"$size": "$activity.projects"}, "systems": {"$size": "$systems"}}, "people": {"$sum": 1}}}, {"$sort": {"_id.projects": 1, "_id.systems": 1}}]))
	show("C2: the accounts of the most active person of the project", A["identities"].aggregate([
		{"$match": {"activity.projects": project, "isBot": False}}, {"$sort": {"activity.commits": -1}}, {"$limit": 1}, {"$project": {"accounts": 1, "systems": 1, "activity": 1}}]))

	github_authors = [{"$project": {"created": 1, "author.bot": 1}}]
	show("C3: GitHub issues and pull requests by bots and people, per year", A["issues"].aggregate([{"$match": {"source": "github"}}] + github_authors + [{"$unionWith": {"coll": "pulls", "pipeline": github_authors}},
		{"$group": {"_id": {"year": {"$year": "$created"}, "bot": "$author.bot"}, "n": {"$sum": 1}}}, {"$sort": {"_id.year": 1}}]), 6)
	show("C3: the biggest bot accounts", A["identities"].aggregate([{"$match": {"isBot": True}}, {"$addFields": {"volume": {"$add": ["$activity.issues", "$activity.pulls", "$activity.commits"]}}},
		{"$sort": {"volume": -1}}, {"$limit": 5}, {"$project": {"accounts": 1, "botEvidence": 1, "activity": 1}}]))

	show("D3: closed issues since 2023 by 12-month trend class of the project (needs several projects)", A["issues"].aggregate([
		{"$match": {"project": {"$ne": None}, "state": "closed", "created": {"$gte": datetime(2023, 1, 1)}}},
		{"$group": {"_id": "$project", "closed": {"$sum": 1}, "avgDaysToClose": {"$avg": days("$closed", "$created")}, "avgReopens": {"$avg": "$reopenCount"}}},
		{"$lookup": {"from": "projectSummary", "localField": "_id", "foreignField": "_id", "as": "s"}}, {"$unwind": "$s"},
		{"$group": {"_id": {"$ifNull": ["$s.activity12m.trend", {"$cond": [{"$ne": ["$s.activity12m.commits", None]}, "notFlagged", "noMetrics"]}]},
			"projects": {"$sum": 1}, "avgDaysToClose": {"$avg": "$avgDaysToClose"}, "avgReopens": {"$avg": "$avgReopens"}}}]))

	def lifecycle(median):
		close, first = days("$closed", "$created"), {"$divide": [{"$subtract": ["$firstResponse", "$created"]}, 3600000]}
		pick = (lambda x, how: {"$median": {"input": x, "method": "approximate"}}) if median else (lambda x, how: {"$avg": x})
		return A["issues"].aggregate([
			{"$match": {"created": {"$gte": datetime(2015, 1, 1)}}},
			{"$group": {"_id": {"source": "$source", "kind": "$kind"}, "items": {"$sum": 1}, "closedShare": {"$avg": {"$cond": [{"$eq": ["$state", "closed"]}, 1, 0]}},
				"answeredShare": {"$avg": {"$cond": [{"$ne": ["$firstResponse", None]}, 1, 0]}}, "reopenedShare": {"$avg": {"$cond": [{"$gt": ["$reopenCount", 0]}, 1, 0]}},
				"daysToClose": pick({"$cond": [{"$eq": ["$state", "closed"]}, close, None]}, "close"), "hoursToFirstResponse": pick({"$cond": [{"$ne": ["$firstResponse", None]}, first, None]}, "first")}}], allowDiskUse=True)
	try:
		rows, what = list(lifecycle(True)), "median"
	except OperationFailure:  # $median needs MongoDB 7
		rows, what = list(lifecycle(False)), "average"
	show("E1: issue lifecycles across trackers since 2015 (%s days to close and hours to first response)" % what, rows)

	# ---- links between issues and releases (packages made before s4b / s5d do not have them)
	if A["linksIssueIssue"].count_documents({}, limit=1):
		show("G1: links between issues of the project by relation and method (how many cross into another project)", A["linksIssueIssue"].aggregate([
			{"$match": {"$or": [{"fromProject": project}, {"toProject": project}]}},
			{"$group": {"_id": {"relation": "$relation", "method": "$method"}, "links": {"$sum": 1}, "acrossProjects": {"$sum": {"$cond": ["$crossProject", 1, 0]}}}}, {"$sort": {"links": -1}}]))
		show("G2: duplicates: the issues with the most duplicates reported against them", A["linksIssueIssue"].aggregate([
			{"$match": {"relation": "duplicates", "toProject": project, "to": {"$ne": None}}}, {"$group": {"_id": {"original": "$toKey"}, "duplicates": {"$sum": 1}}}, {"$sort": {"duplicates": -1}}, {"$limit": 5}]))
	if A["releases"].count_documents({}, limit=1):
		show("H1: how the releases of the project are named (which of the release catalog, Jira versions, git tags, GitHub releases and milestones know them)", A["releases"].aggregate([
			{"$match": {"project": project}}, {"$group": {"_id": {"$reduce": {"input": "$sources", "initialValue": "", "in": {"$concat": ["$$value", {"$cond": [{"$eq": ["$$value", ""]}, "", "+"]}, "$$this"]}}}, "releases": {"$sum": 1}}}, {"$sort": {"releases": -1}}]))
		show("H2: the latest releases with the number of issues fixed in them (Jira fixVersions)", A["releases"].find(
			{"project": project, "date": {"$ne": None}, "fixedIssues": {"$gt": 0}}, {"version": 1, "component": 1, "date": 1, "sources": 1, "fixedIssues": 1, "_id": 0}).sort("date", -1).limit(6))

	# ---- commits, files and tags of the project's repos: commits (thin) in alparet; the commits with their messages and files, and the tags, in alparet-github
	G = A.client[args.prefix + "alparet-github"]
	repos = A["linksTrackerProject"].distinct("key", {"to": project, "platform": "github"})
	in_repos = {"$in": repos}
	if not G["commits"].count_documents({"repo_name": in_repos, "files": {"$exists": True}}, limit=1):
		print("\n== F: no commit files for the repos of %s (the package was made before the files were added)" % project)
		return
	with_files = {"repo_name": in_repos, "files": {"$exists": True}}
	show("F1: the most changed files of the project (commits that touched them, lines added and deleted)", G["commits"].aggregate([
		{"$match": with_files}, {"$unwind": "$files"},
		{"$group": {"_id": {"repo": "$repo_name", "path": "$files.path"}, "commits": {"$sum": 1}, "added": {"$sum": "$files.additions"}, "deleted": {"$sum": "$files.deletions"}}},
		{"$sort": {"commits": -1}}, {"$limit": 8}], allowDiskUse=True))
	top = (list(G["commits"].aggregate([{"$match": with_files}, {"$unwind": "$files"}, {"$match": {"files.status": {"$ne": "D"}}},
		{"$group": {"_id": {"repo": "$repo_name", "path": "$files.path"}, "commits": {"$sum": 1}}}, {"$sort": {"commits": -1}}, {"$limit": 1}], allowDiskUse=True)) or [None])[0]
	if top:
		shas = G["commits"].distinct("sha", {"repo_name": top["_id"]["repo"], "files.path": top["_id"]["path"]})[:5000]
		show("F2: the files that change together with %s (number of commits that touched both)" % top["_id"]["path"], G["commits"].aggregate([
			{"$match": {"repo_name": top["_id"]["repo"], "sha": {"$in": shas}}}, {"$unwind": "$files"}, {"$match": {"files.path": {"$ne": top["_id"]["path"]}}},
			{"$group": {"_id": "$files.path", "together": {"$sum": 1}}}, {"$sort": {"together": -1}}, {"$limit": 8}], allowDiskUse=True))
	show("F3: kinds of change (A added, M modified, D deleted, R renamed, ...) and binary files", G["commits"].aggregate([
		{"$match": with_files}, {"$unwind": "$files"},
		{"$group": {"_id": "$files.status", "files": {"$sum": 1}, "binary": {"$sum": {"$cond": ["$files.binary", 1, 0]}}, "lines": {"$sum": {"$add": ["$files.additions", "$files.deletions"]}}}}, {"$sort": {"files": -1}}], allowDiskUse=True))
	show("F4: files per commit and the share of commits that touch test files", G["commits"].aggregate([
		{"$match": with_files},
		{"$addFields": {"tests": {"$anyElementTrue": {"$map": {"input": "$files", "as": "f", "in": {"$regexMatch": {"input": "$$f.path", "regex": "(^|/)(tests?|src/test|__tests__)/|[Tt]est[A-Z_.]|_test[.]"}}}}}}},
		{"$group": {"_id": None, "commits": {"$sum": 1}, "avgFiles": {"$avg": "$files_changed"}, "maxFiles": {"$max": "$files_changed"}, "shareWithTests": {"$avg": {"$cond": ["$tests", 1, 0]}}}}], allowDiskUse=True))
	show("F5: size of the changes per year (non-merge commits: commits, files, lines added and deleted)", A["commits"].aggregate([
		{"$match": {"repo": in_repos, "parents": 1}}, {"$group": {"_id": {"$year": "$authoredAt"}, "commits": {"$sum": 1}, "files": {"$sum": "$filesChanged"}, "added": {"$sum": "$additions"}, "deleted": {"$sum": "$deletions"}}},
		{"$sort": {"_id": 1}}]), 30)
	show("F6: the latest tags (releases) of the project and the commits they point to", G["tags"].find({"repo_name": in_repos}, {"name": 1, "date": 1, "annotated": 1, "in_history": 1, "sha": 1, "_id": 0}).sort("date", -1).limit(5))


if __name__ == "__main__":
	main()
