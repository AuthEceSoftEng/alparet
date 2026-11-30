"""
Creates the collection linksTrackerProject of the main database: one document per Jira project, Bugzilla product and GitHub repo, linking it to the
Apache project it belongs to, with the method of the link. Trackers that could not be linked are kept, with to null, to see what is missing.

    _id         "<platform>:<key>", e.g. jira:SANTUARIO, bugzilla:Security - Now in JIRA, github:apache_santuario-java
    from        the tracker (the same as _id)
    to          id of the Apache project (collection apacheProjects), or null
    platform    jira | bugzilla | github
    key         Jira key, Bugzilla product name, GitHub repo_name (<owner>_<repo>, as in the collections of alparet-github)
    name        name of the Jira project / Bugzilla product / repo
    method      doap | name | repo | prefix (Jira), table | name (Bugzilla), repomap (GitHub), manual (any platform: hand-checked table MANUAL); null when not linked (rules in project_matching.py)
    origin      recorded (doap, repomap) | extracted (table, manual, name, repo, prefix), from link_origin.py; null when not linked
    items       issues of the Jira project, bugs of the Bugzilla product, issues + pull requests of the repo

Needs: s0a (collections apacheProjects, apacheProducts, apacheRepos), the Jira and Bugzilla downloads (s1d, s1e) and data/githubrepos.txt (s1a).
The collection is rebuilt from scratch every time.

Usage:
    python scripts/s2_link_projects/s2a_create_project_links.py
"""
import os
import sys
from collections import Counter

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))  # the scripts folder, for _common
from _common import DATA_DIR, main_database, raw_database  # noqa: E402
from project_matching import apply_manual, link_bugzilla, link_jira  # noqa: E402
from link_origin import origin_of  # noqa: E402

def main():
	adb = main_database()
	projects = {d["_id"]: d for d in adb["apacheProjects"].find({}, {"_id": 1})}
	if not projects:
		sys.exit("The collection apacheProjects is empty: run s0a_download_asf_metadata.py first.")
	doap = {d["_id"]: d for d in adb["apacheProducts"].find({}, {"pmc": 1, "bugDatabase": 1})}
	repo2proj = {d["_id"]: d["project"] for d in adb["apacheRepos"].find({"project": {"$exists": True}}, {"project": 1})}
	jdb, bdb = raw_database("jira"), raw_database("bugzilla")

	jira = {d["key"]: d.get("name") or d["key"] for d in jdb["projects"].find({}, {"key": 1, "name": 1})}
	jira_items = {d["_id"]: d["n"] for d in jdb["issues"].aggregate([{"$group": {"_id": "$projectname", "n": {"$sum": 1}}}], allowDiskUse=True)}
	bugzilla = [d["name"] for d in bdb["projects"].find({}, {"name": 1})]
	bugzilla_items = {d["_id"]: d["n"] for d in bdb["bugs"].aggregate([{"$group": {"_id": "$projectname", "n": {"$sum": 1}}}])}
	repos = {}  # repo name -> issues + pull requests
	for line in open(os.path.join(DATA_DIR, "githubrepos.txt"), encoding="utf-8"):
		p = line.strip().split(";")
		repos[p[0].split("/")[-1]] = int(p[2]) + int(p[5])

	docs = []
	for key, (project, how) in sorted(link_jira(set(projects), doap, repo2proj, jira).items()):
		docs.append(dict(_id="jira:" + key, project=project, platform="jira", key=key, name=jira[key], evidence=how))
	linked = {d["key"] for d in docs}
	docs += [dict(_id="jira:" + k, project=None, platform="jira", key=k, name=n, evidence=None) for k, n in sorted(jira.items()) if k not in linked]
	bz = link_bugzilla(set(projects), repo2proj, bugzilla)
	docs += [dict(_id="bugzilla:" + b, project=bz[b][0] if b in bz else None, platform="bugzilla", key=b, name=b, evidence=bz[b][1] if b in bz else None) for b in sorted(bugzilla)]
	docs += [dict(_id="github:apache_" + r, project=repo2proj.get(r), platform="github", key="apache_" + r, name=r, evidence="repomap" if r in repo2proj else None) for r in sorted(repos)]
	for d in docs:
		hit = None if d["project"] else apply_manual(d["platform"], d["key"], set(projects))
		if hit:
			d["project"], d["evidence"] = hit, "manual"
		d["origin"] = origin_of("linksTrackerProject", d["evidence"])
		d["items"] = repos[d["name"]] if d["platform"] == "github" else (jira_items if d["platform"] == "jira" else bugzilla_items).get(d["key"], 0)

	final = [{"_id": d["_id"], "from": d["_id"], "to": d["project"], "platform": d["platform"], "key": d["key"], "name": d["name"], "method": d["evidence"],
		"origin": d["origin"], "items": d["items"]} for d in docs]
	adb["linksTrackerProject"].drop()
	adb["linksTrackerProject"].insert_many(final)
	adb["linksTrackerProject"].create_index([("to", 1), ("platform", 1)])
	adb["linksTrackerProject"].create_index("origin")
	print("linksTrackerProject: %d documents" % len(docs))
	for platform in ("jira", "bugzilla", "github"):
		mine = [d for d in docs if d["platform"] == platform]
		linked = [d for d in mine if d["project"]]
		print("  %-9s %5d linked of %5d (items %d of %d) | method %s" % (platform, len(linked), len(mine), sum(d["items"] for d in linked), sum(d["items"] for d in mine), dict(Counter(d["evidence"] for d in linked))))


if __name__ == "__main__":
	main()
