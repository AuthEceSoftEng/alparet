"""
Creates the collection projectSummary of the main database: one document per Apache project that has at least one tracker or repo, the place to start from.
It only summarizes the other collections (apacheProjects, linksTrackerProject, issues, pulls, commits, apacheActivity, apacheReleases) and can be rebuilt at any time.

    _id, name, kind, established, retired, podlingStatus     from apacheProjects
    platforms     {github, jira, bugzilla}: for each linked platform {keys[] (repo_names, Jira keys, Bugzilla products), items (issues, bugs and pull requests), first, last} (dates of the first and last one)
    platformCount number of platforms of the project (0 to 3)
    commits       {total, first, last} of commits
    timeline      [{source (jira|bugzilla|github|git), kind (issue|bug|pull|commit), year, opened, closed}] issues, bugs and pull requests opened and closed (commits: opened only) per year
    activity12m   the last 12 months from the ASF Community Metrics: {mailMessages, commits, committers, prsOpened, prsMerged, trend (dormant|atRisk|declining|null)}
    community     {committers, pmcMembers, rosterSize}
    releases      {total, first, last}

Needs s0a, s2a, s3d, s3c.

Usage:
    python scripts/s6_create_extracts/s6a_create_project_summary.py
"""
import os
import sys
from collections import defaultdict

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))  # the scripts folder, for _common
from _common import main_database  # noqa: E402


def main():
	adb = main_database()
	if not adb["issues"].estimated_document_count():
		sys.exit("The collection issues is empty: run s3d_create_issues.py and s3e_create_pulls.py first.")
	projects = {d["_id"]: d for d in adb["apacheProjects"].find()}
	activity = {d["_id"]: d for d in adb["apacheActivity"].find()}
	keys = defaultdict(lambda: defaultdict(list))  # project -> platform -> keys
	for d in adb["linksTrackerProject"].find({"to": {"$ne": None}}, {"to": 1, "platform": 1, "key": 1}):
		keys[d["to"]][d["platform"]].append(d["key"])
	items = defaultdict(lambda: defaultdict(lambda: dict(items=0, first=None, last=None)))  # project -> source -> counts
	timeline = defaultdict(lambda: defaultdict(lambda: dict(opened=0, closed=0)))  # project -> (source, kind, year) -> counts
	for coll, source, kind in (("issues", "$source", "$kind"), ("pulls", "github", "pull")):  # the pulls have no source and kind fields: they are GitHub's
		src, knd = ({"$literal": source} if not source.startswith("$") else source), ({"$literal": kind} if not kind.startswith("$") else kind)
		for g in adb[coll].aggregate([{"$match": {"project": {"$ne": None}}}, {"$group": {"_id": {"p": "$project", "s": src, "k": knd, "y": {"$year": "$created"}}, "n": {"$sum": 1}, "first": {"$min": "$created"}, "last": {"$max": "$created"}}}], allowDiskUse=True):
			i = g["_id"]
			a = items[i["p"]][i["s"]]
			a["items"] += g["n"]
			a["first"] = g["first"] if a["first"] is None else min(a["first"], g["first"])
			a["last"] = g["last"] if a["last"] is None else max(a["last"], g["last"])
			timeline[i["p"]][(i["s"], i["k"], i["y"])]["opened"] += g["n"]
		for g in adb[coll].aggregate([{"$match": {"project": {"$ne": None}, "closed": {"$ne": None}}}, {"$group": {"_id": {"p": "$project", "s": src, "k": knd, "y": {"$year": "$closed"}}, "n": {"$sum": 1}}}], allowDiskUse=True):
			i = g["_id"]
			timeline[i["p"]][(i["s"], i["k"], i["y"])]["closed"] += g["n"]
	commits = {}
	for g in adb["commits"].aggregate([{"$match": {"project": {"$ne": None}}}, {"$group": {"_id": {"p": "$project", "y": {"$year": "$authoredAt"}}, "n": {"$sum": 1}, "first": {"$min": "$authoredAt"}, "last": {"$max": "$authoredAt"}}}], allowDiskUse=True):
		c = commits.setdefault(g["_id"]["p"], dict(total=0, first=None, last=None))
		c["total"] += g["n"]
		c["first"] = g["first"] if c["first"] is None else min(c["first"], g["first"])
		c["last"] = g["last"] if c["last"] is None else max(c["last"], g["last"])
		timeline[g["_id"]["p"]][("git", "commit", g["_id"]["y"])]["opened"] += g["n"]
	releases = {g["_id"]: g for g in adb["apacheReleases"].aggregate([{"$group": {"_id": "$project", "total": {"$sum": 1}, "first": {"$min": "$date"}, "last": {"$max": "$date"}}}])}

	docs = []
	for pid in sorted(set(keys) | set(items) | set(commits)):
		p = projects.get(pid) or {}
		platforms = {}
		for platform in ("github", "jira", "bugzilla"):
			if keys[pid].get(platform):
				a = items[pid].get(platform) or dict(items=0, first=None, last=None)
				platforms[platform] = dict(keys=sorted(keys[pid][platform]), items=a["items"], first=a["first"], last=a["last"])
		act = activity.get(pid) or {}
		git = act.get("git") or {}
		docs.append(dict(_id=pid, name=p.get("name"), kind=p.get("kind"), established=p.get("established"), retired=p.get("retired"), podlingStatus=p.get("podlingStatus"),
			platforms=platforms, platformCount=len(platforms), commits=commits.get(pid) or dict(total=0, first=None, last=None),
			timeline=[dict(source=s, kind=k, year=y, **v) for (s, k, y), v in sorted(timeline[pid].items(), key=lambda kv: (kv[0][0], kv[0][1], kv[0][2] or 0))],
			activity12m=dict(mailMessages=sum(l.get("messages", 0) for l in (act.get("mailing") or {}).get("lists", [])) if act else None, commits=git.get("commits"), committers=git.get("committers"),
				prsOpened=git.get("prsOpened"), prsMerged=git.get("prsMerged"), trend=(act.get("trend") or {}).get("class")),
			community=dict(committers=len(p.get("committers") or []), pmcMembers=len(p.get("pmcMembers") or []), rosterSize=len(p.get("roster") or [])),
			releases=dict(total=(releases.get(pid) or {}).get("total", 0), first=(releases.get(pid) or {}).get("first"), last=(releases.get(pid) or {}).get("last"))))
	adb["projectSummary"].drop()
	adb["projectSummary"].insert_many(docs)
	adb["projectSummary"].create_index("platformCount")
	adb["projectSummary"].create_index("kind")
	adb["projectSummary"].create_index("activity12m.trend")
	print("projectSummary: %d projects (%d in all three platforms)" % (len(docs), sum(1 for d in docs if d["platformCount"] == 3)))


if __name__ == "__main__":
	main()
