"""
Creates the collection issues of the main database: one thin, normalized document per Jira issue, Bugzilla bug and GitHub issue, so that the three trackers can be queried and compared
with the same fields. The text (title, description, comments) and all other fields stay in the raw databases, reachable through ref. (Pull requests are another thing and have their own
collection, pulls, made by s3e.)

    _id            "jira:<issue id>", "bugzilla:<bug id>", "github-issue:<id>"
    source, kind   jira | bugzilla | github  and  issue | bug
    ref            {coll, id}: the document in the raw database of the source (alparet-jira / -bugzilla / -github)
    project        Apache project of the tracker (collection linksTrackerProject), or null
    tracker        Jira key, Bugzilla product, GitHub repo_name
    key            SANTUARIO-1, the bug id, apache_ant#123
    type           Jira issue type (Bug, Improvement, ...), Bugzilla: bug or enhancement, GitHub: issue type if set (null otherwise)
    state          open | closed
    status         the raw status (Jira status, Bugzilla status, GitHub state)
    resolution     Jira resolution, Bugzilla resolution, GitHub state_reason; null while open
    created, updated, closed     UTC dates (closed: Jira resolution date, Bugzilla last change to RESOLVED/CLOSED/VERIFIED, GitHub closed_at)
    author, assignee             {system, id}: Jira username, Bugzilla email (lower-cased), GitHub login (github also: bot true | false); assignee null if none
    commentsCount  comments (Jira, Bugzilla, GitHub conversation; Bugzilla without the first comment, the description)
    firstResponse  date of the first comment by somebody other than the author, or null
    reopenCount    how many times it was reopened

Only GitHub repos whose download is complete are included (lastcrawlcomplete). Rerun after the GitHub crawl to add the others: a tracker is replaced
as a whole. Needs s2a (linksTrackerProject) and the downloads of step 1.

Usage:
    python scripts/s3_build_core/s3d_create_issues.py [jira] [bugzilla] [github] [tracker ...]       (default: all sources; trackers limit it to those Jira keys / products / repos)
"""
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))  # the scripts folder, for _common
from _common import main_database, raw_database  # noqa: E402
from thin_common import account, comment_stats, count_by, date, first_response, login  # noqa: E402

BUGZILLA_CLOSED = ["RESOLVED", "CLOSED", "VERIFIED"]
TRACKERS = [a for a in sys.argv[1:] if a not in ("jira", "bugzilla", "github")]  # only these Jira keys / Bugzilla products / repo names (for tests)


def replace(adb, source, tracker, docs):
	adb["issues"].delete_many({"source": source, "tracker": tracker})
	for i in range(0, len(docs), 5000):
		adb["issues"].insert_many(docs[i:i + 5000], ordered=False)


def build_jira(adb, links):
	jdb = raw_database("jira")
	keys = sorted(d["key"] for d in jdb["projects"].find({}, {"key": 1}) if not TRACKERS or d["key"] in TRACKERS)
	total = 0
	for k, key in enumerate(keys, 1):
		comments = comment_stats(jdb["comments"].aggregate([{"$match": {"projectname": key}}, {"$group": {"_id": {"i": "$issue", "a": "$author"}, "n": {"$sum": 1}, "first": {"$min": "$created"}}}], allowDiskUse=True))
		reopened = count_by(jdb["events"].aggregate([{"$match": {"projectname": key, "items": {"$elemMatch": {"field": "status", "toString": "Reopened"}}}}, {"$group": {"_id": "$issue", "n": {"$sum": 1}}}]))
		docs = []
		for d in jdb["issues"].find({"projectname": key}, {"key": 1, "issuetype.name": 1, "status.name": 1, "status.statusCategory.key": 1, "resolution.name": 1, "created": 1, "updated": 1,
				"resolutiondate": 1, "reporter": 1, "creator": 1, "assignee": 1}):
			closed = ((d.get("status") or {}).get("statusCategory") or {}).get("key") == "done"
			author = d.get("reporter") or d.get("creator")
			n, by = comments.get(d["_id"], [0, {}])
			docs.append(dict(_id="jira:" + d["_id"], source="jira", kind="issue", ref=dict(coll="issues", id=d["_id"]), project=links.get(("jira", key)), tracker=key, key=d["key"],
				type=(d.get("issuetype") or {}).get("name"), state="closed" if closed else "open", status=(d.get("status") or {}).get("name"),
				resolution=(d.get("resolution") or {}).get("name"), created=date(d.get("created")), updated=date(d.get("updated")), closed=date(d.get("resolutiondate")) if closed else None,
				author=account("jira", author), assignee=account("jira", d.get("assignee")), commentsCount=n, firstResponse=first_response(by, author), reopenCount=reopened.get(d["_id"], 0)))
		replace(adb, "jira", key, docs)
		total += len(docs)
		print("jira %d/%d %s: %d (total %d)" % (k, len(keys), key, len(docs), total))
		sys.stdout.flush()


def build_bugzilla(adb, links):
	bdb = raw_database("bugzilla")
	products = sorted(d["name"] for d in bdb["projects"].find({}, {"name": 1}) if not TRACKERS or d["name"] in TRACKERS)
	total = 0
	for k, prod in enumerate(products, 1):
		comments = comment_stats(bdb["comments"].aggregate([{"$match": {"projectname": prod, "count": {"$gt": 0}}}, {"$group": {"_id": {"i": "$bug_id", "a": "$creator"}, "n": {"$sum": 1}, "first": {"$min": "$time"}}}], allowDiskUse=True))
		closed_at, reopened = {}, {}
		for g in bdb["events"].aggregate([{"$match": {"projectname": prod, "changes.field_name": "status"}}, {"$unwind": "$changes"}, {"$match": {"changes.field_name": "status"}},
				{"$project": {"bug_id": 1, "when": 1, "added": "$changes.added"}}]):
			if g["added"] in BUGZILLA_CLOSED:
				closed_at[g["bug_id"]] = max(closed_at.get(g["bug_id"], ""), g["when"])
			elif g["added"] == "REOPENED":
				reopened[g["bug_id"]] = reopened.get(g["bug_id"], 0) + 1
		docs = []
		for d in bdb["bugs"].find({"projectname": prod}, {"creator": 1, "assigned_to": 1, "status": 1, "resolution": 1, "is_open": 1, "severity": 1, "creation_time": 1, "last_change_time": 1}):
			closed = not d.get("is_open", True)
			n, by = comments.get(d["_id"], [0, {}])
			docs.append(dict(_id="bugzilla:%s" % d["_id"], source="bugzilla", kind="bug", ref=dict(coll="bugs", id=d["_id"]), project=links.get(("bugzilla", prod)), tracker=prod, key=str(d["_id"]),
				type="enhancement" if d.get("severity") == "enhancement" else "bug", state="closed" if closed else "open", status=d.get("status"), resolution=d.get("resolution") or None,
				created=date(d.get("creation_time")), updated=date(d.get("last_change_time")), closed=date(closed_at.get(d["_id"]) or d.get("last_change_time")) if closed else None,
				author=account("bugzilla", d.get("creator")), assignee=account("bugzilla", d.get("assigned_to") if d.get("assigned_to") != "nobody@apache.org" else None), commentsCount=n,
				firstResponse=first_response(by, d.get("creator")), reopenCount=reopened.get(d["_id"], 0)))
		replace(adb, "bugzilla", prod, docs)
		total += len(docs)
		print("bugzilla %d/%d %s: %d (total %d)" % (k, len(products), prod, len(docs), total))
		sys.stdout.flush()


def build_github(adb, links):
	gdb = raw_database("github")
	repos = sorted(d["repo_name"] for d in gdb["repos"].find({"lastcrawlcomplete": True}, {"repo_name": 1}) if not TRACKERS or d["repo_name"] in TRACKERS)
	total = 0
	for k, repo in enumerate(repos, 1):
		project = links.get(("github", repo))
		docs = []
		comments = comment_stats(gdb["issueComments"].aggregate([{"$match": {"repo_name": repo}}, {"$group": {"_id": {"i": "$issue_number", "a": "$user.login"}, "n": {"$sum": 1}, "first": {"$min": "$created_at"}}}], allowDiskUse=True))
		reopened = count_by(gdb["issueEvents"].aggregate([{"$match": {"repo_name": repo, "event": "ReopenedEvent"}}, {"$group": {"_id": "$issue_number", "n": {"$sum": 1}}}]))
		for d in gdb["issues"].find({"repo_name": repo}, {"number": 1, "state": 1, "state_reason": 1, "type": 1, "created_at": 1, "updated_at": 1, "closed_at": 1, "user": 1, "assignees": 1, "comments_total": 1}):
			closed = d.get("state") == "closed"
			author = login(d.get("user"))
			n, by = comments.get(d["number"], [0, {}])
			assignee = login((d.get("assignees") or [None])[0])
			docs.append(dict(_id="github-issue:%s" % d["_id"], source="github", kind="issue", ref=dict(coll="issues", id=d["_id"]), project=project, tracker=repo, key="%s#%d" % (repo, d["number"]),
				type=(d.get("type") or {}).get("name") if isinstance(d.get("type"), dict) else d.get("type"), state="closed" if closed else "open", status=d.get("state"),
				resolution=(d.get("state_reason") or None) if closed else None, created=date(d.get("created_at")), updated=date(d.get("updated_at")), closed=date(d.get("closed_at")) if closed else None,
				author=account("github", author, bot=(d.get("user") or {}).get("type") == "Bot"), assignee=account("github", assignee), commentsCount=max(n, d.get("comments_total") or 0),
				firstResponse=first_response(by, author), reopenCount=reopened.get(d["number"], 0)))
		replace(adb, "github", repo, docs)
		total += len(docs)
		print("github %d/%d %s: %d (total %d)" % (k, len(repos), repo, len(docs), total))
		sys.stdout.flush()


def main():
	sources = [a for a in sys.argv[1:] if a in ("jira", "bugzilla", "github")] or ["jira", "bugzilla", "github"]
	adb = main_database()
	links = {(d["platform"], d["key"]): d["to"] for d in adb["linksTrackerProject"].find({}, {"platform": 1, "key": 1, "to": 1})}
	if not links:
		sys.exit("The collection linksTrackerProject is empty: run s2a_create_project_links.py first.")
	for s in sources:
		{"jira": build_jira, "bugzilla": build_bugzilla, "github": build_github}[s](adb, links)
	for field in (["project", "created"], ["source", "tracker"], ["author.id"], ["state"], ["closed"], ["key"]):
		adb["issues"].create_index([(f, 1) for f in field])
	print("issues: %d documents (%s)" % (adb["issues"].estimated_document_count(), ", ".join("%s %d" % (s, adb["issues"].count_documents({"source": s})) for s in ("jira", "bugzilla", "github"))))


if __name__ == "__main__":
	main()
