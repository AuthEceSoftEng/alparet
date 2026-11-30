"""
Creates the collections linksIssueIssue and linksPullIssue of the main database: the links between issues (Jira issues, Bugzilla bugs, GitHub issues) in linksIssueIssue, and from a pull
request to an issue in linksPullIssue (the pull request is the "from" end), taken from the structured records of the trackers, not from free text. One document per link; the types of the three
trackers are normalized to a few relations. Links between two pull requests do not occur in the records; a link that would have a pull request as the target of a directed relation is counted and
not stored.

    _id           "<from>><to>:<relation>:<method>" ("from" and "to" as the id of the issue for Jira and Bugzilla and as the key for GitHub, also when the item is not in the data)
    from, to      id of the issue (collection issues) or pull request (collection pulls); both are always set: a link with an end that is not in the data (another Jira project that was not
                  downloaded, a private bug, a repo outside the dataset, a repo whose download is not complete) is not stored
    fromKey, toKey, fromProject, toProject     key (SANTUARIO-1, 123, apache_ant#12) and Apache project of each end (the project is null if unknown)
    relation      directed, "from" <relation> "to":
                    duplicates   from is a duplicate of to
                    blocks       from blocks to (Jira "depends upon" and "requires", Bugzilla depends_on, are stored as the inverse blocks)
                    part-of      from is a part of to (sub-task of, child of, contained in, incorporated in)
                    clones       from is a clone of to
                    causes       from causes to (Jira Problem/Incident and Regression)
                    supersedes   from supersedes to
                    fixes        from fixes to (Jira Completes; GitHub: a pull request linked to an issue to close it)
                    split-into   from was split into to
                    migrated-from  from (Jira issue) was migrated from to (Bugzilla bug); stored only when the bug is in the data and its summary is the same as the issue's
                  and, without a direction (the ends are in a fixed order):
                    relates      related to / references
                    other        a link type whose direction is not clear (Jira Blocked, Dependent, Dependency, Parent Feature, Testing)
    linkType      the type in the tracker (Jira link type, Bugzilla field, ...), to go back to the raw record
    method        jira-issuelink | jira-parent | jira-bugzillaid | bugzilla-field | bugzilla-see-also | github-closing | github-connected | github-duplicate
    origin        recorded (all of them are records of the trackers)
    directed      false for relates and other
    crossProject  true when both ends have a project and the projects differ

Sources: Jira issuelinks and parent (sub-tasks and Jira parents) and bugzillaid (the issues migrated from Bugzilla), Bugzilla dupe_of, blocks, depends_on and see_also, GitHub
closing_issues of the pull requests, ConnectedEvent / DisconnectedEvent (manual links, the last event counts) and MarkedAsDuplicateEvent. A link seen from both ends is one document.
The collections are rebuilt from scratch every time; run it after s3d and s3e (and again after the GitHub crawl: links to a repo that is not complete are not stored).

Usage:
    python scripts/s4_recorded_links/s4b_create_issue_links.py
"""
import os
import re
import sys
import time
from collections import Counter

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))  # the scripts folder, for _common
from _common import main_database, raw_database  # noqa: E402
from link_origin import origin_of  # noqa: E402

BATCH = 20000

# Jira link type -> (relation, reverse): for an entry of X with outwardIssue Y the link is X -> Y, reversed Y -> X
JIRA_TYPES = {
	"Reference": ("relates", False), "Related": ("relates", False), "Duplicate": ("duplicates", False), "Blocker": ("blocks", False), "dependent": ("blocks", True),
	"Required": ("blocks", True), "Incorporates": ("part-of", True), "Container": ("part-of", True), "Child-Issue": ("part-of", True), "Cloners": ("clones", False),
	"Problem/Incident": ("causes", False), "Regression": ("causes", False), "Supercedes": ("supersedes", False), "Completes": ("fixes", False), "Issue split": ("split-into", False),
}
UNDIRECTED = ("relates", "other")


def token_of(url):
	"""An issue or pull request key mentioned in the see_also of a Bugzilla bug: bugzilla:<id>, a Jira key or a GitHub key (apache_<repo>#<number>), or None."""
	m = re.search(r"show_bug\.cgi\?id=(\d+)", url)
	if m:
		return "bugzilla:" + m.group(1), m.group(1)
	m = re.search(r"/browse/([A-Z][A-Z0-9_]+-\d+)", url)
	if m:
		return m.group(1), m.group(1)
	m = re.search(r"github\.com/([\w.-]+)/([\w.-]+)/(?:issues|pull)/(\d+)", url)
	if m:
		key = "%s_%s#%s" % (m.group(1), m.group(2), m.group(3))
		return key, key
	return None


class Writer:
	"""Collects raw links (tokens of the two ends), resolves the tokens against issues and pulls in batches and inserts the documents."""

	def __init__(self, adb):
		self.issues, self.pulls = adb["issues"], adb["pulls"]
		self.out_issue, self.out_pull = adb["linksIssueIssue"], adb["linksPullIssue"]
		self.rows, self.seen, self.total, self.counts, self.skipped = [], set(), 0, Counter(), Counter()

	def add(self, a, a_key, b, b_key, relation, link_type, method):
		"""a, b: "jira:<id>", "bugzilla:<id>" or a GitHub key; a_key, b_key: the key as shown to people."""
		if relation in UNDIRECTED and a > b:
			a, a_key, b, b_key = b, b_key, a, a_key
		_id = "%s>%s:%s:%s" % (a, b, relation, method)
		if _id in self.seen or a == b:
			return
		self.seen.add(_id)
		self.rows.append((_id, a, a_key, b, b_key, relation, link_type, method))
		if len(self.rows) >= BATCH:
			self.flush()

	def resolve(self, tokens):
		found = {}
		ids = [t for t in tokens if t.startswith(("jira:", "bugzilla:"))]
		keys = [t for t in tokens if not t.startswith(("jira:", "bugzilla:"))]
		for i in range(0, len(ids), 10000):
			for d in self.issues.find({"_id": {"$in": ids[i:i + 10000]}}, {"key": 1, "project": 1}):
				found[d["_id"]] = dict(d, _kind="issue")
		for i in range(0, len(keys), 10000):
			for coll, kind in ((self.issues, "issue"), (self.pulls, "pull")):
				for d in coll.find({"key": {"$in": keys[i:i + 10000]}}, {"key": 1, "project": 1}):
					found[d["key"]] = dict(d, _kind=kind)
		return found

	def flush(self):
		if not self.rows:
			return
		found = self.resolve({r[1] for r in self.rows} | {r[3] for r in self.rows})
		issue_docs, pull_docs = [], []
		for _id, a, a_key, b, b_key, relation, link_type, method in self.rows:
			fa, fb = found.get(a), found.get(b)
			if not fa or not fb:
				self.skipped["an end outside the data"] += 1  # another Jira project, a private bug, a repo that is not in the data or not complete
				continue
			kind_a, kind_b = fa["_kind"], fb["_kind"]
			if kind_a == "pull" and kind_b == "pull":
				self.skipped["between two pull requests"] += 1
				continue
			if kind_b == "pull":  # the pull request is always the "from" end of linksPullIssue
				if relation not in UNDIRECTED:
					self.skipped["a pull request as the target of a directed relation"] += 1
					continue
				a, a_key, b, b_key, fa, fb = b, b_key, a, a_key, fb, fa
				_id = "%s>%s:%s:%s" % (a, b, relation, method)
			doc = dict(_id=_id, **{"from": fa["_id"], "to": fb["_id"]}, fromKey=fa["key"], toKey=fb["key"],
				fromProject=fa.get("project"), toProject=fb.get("project"), relation=relation, linkType=link_type, method=method,
				origin=origin_of("linksItem", method), directed=relation not in UNDIRECTED)
			doc["crossProject"] = bool(doc["fromProject"] and doc["toProject"] and doc["fromProject"] != doc["toProject"])
			(pull_docs if fa["_kind"] == "pull" else issue_docs).append(doc)
			self.counts[method] += 1
		for out, docs in ((self.out_issue, issue_docs), (self.out_pull, pull_docs)):
			if docs:
				out.insert_many(docs, ordered=False)
		self.total += len(issue_docs) + len(pull_docs)
		self.rows = []


def jira_links(w, jdb):
	n = 0
	q = {"$or": [{"issuelinks.0": {"$exists": True}}, {"parent": {"$exists": True}}, {"bugzillaid": {"$exists": True}}]}
	proj = {"key": 1, "issuelinks.type.name": 1, "issuelinks.inwardIssue.id": 1, "issuelinks.inwardIssue.key": 1, "issuelinks.outwardIssue.id": 1, "issuelinks.outwardIssue.key": 1,
		"parent.id": 1, "parent.key": 1, "bugzillaid": 1, "issuetype.name": 1}
	for d in jdb["issues"].find(q, proj, batch_size=2000):
		me, me_key = "jira:" + str(d["_id"]), d.get("key")
		for l in d.get("issuelinks") or []:
			name = (l.get("type") or {}).get("name") or ""
			relation, reverse = JIRA_TYPES.get(name, ("other", False))
			if l.get("outwardIssue"):
				other, outward = l["outwardIssue"], True
			elif l.get("inwardIssue"):
				other, outward = l["inwardIssue"], False
			else:
				continue
			if other.get("id") is None:
				continue
			o, o_key = "jira:" + str(other["id"]), other.get("key")
			x, x_key, y, y_key = (me, me_key, o, o_key) if outward else (o, o_key, me, me_key)  # x --outward--> y
			if reverse:
				x, x_key, y, y_key = y, y_key, x, x_key
			w.add(x, x_key, y, y_key, relation, name, "jira-issuelink")
		p = d.get("parent")
		if p and p.get("id") is not None:
			w.add(me, me_key, "jira:" + str(p["id"]), p.get("key"), "part-of", (d.get("issuetype") or {}).get("name"), "jira-parent")
		if d.get("bugzillaid") is not None:
			w.add(me, me_key, "bugzilla:%s" % d["bugzillaid"], str(d["bugzillaid"]), "migrated-from", "bugzillaid", "jira-bugzillaid")
		n += 1
		if n % 100000 == 0:
			print("  jira issues with links read: %d, links %d" % (n, w.total + len(w.rows)), flush=True)
	w.flush()
	print("jira: %d issues read, links so far %d" % (n, w.total), flush=True)


def bugzilla_links(w, bdb):
	q = {"$or": [{"dupe_of": {"$ne": None}}, {"blocks.0": {"$exists": True}}, {"depends_on.0": {"$exists": True}}, {"see_also.0": {"$exists": True}}]}
	for d in bdb["bugs"].find(q, {"id": 1, "dupe_of": 1, "blocks": 1, "depends_on": 1, "see_also": 1}):
		me, me_key = "bugzilla:%s" % d["_id"], str(d["_id"])
		if d.get("dupe_of"):
			w.add(me, me_key, "bugzilla:%s" % d["dupe_of"], str(d["dupe_of"]), "duplicates", "dupe_of", "bugzilla-field")
		for b in d.get("blocks") or []:
			w.add(me, me_key, "bugzilla:%s" % b, str(b), "blocks", "blocks", "bugzilla-field")
		for b in d.get("depends_on") or []:
			w.add("bugzilla:%s" % b, str(b), me, me_key, "blocks", "depends_on", "bugzilla-field")
		for url in d.get("see_also") or []:
			t = token_of(url)
			if t:
				w.add(me, me_key, t[0], t[1], "relates", "see_also", "bugzilla-see-also")
	w.flush()
	print("bugzilla: links so far %d" % w.total, flush=True)


def norm(text):
	return re.sub(r"[^a-z0-9]+", "", (text or "").lower())


def check_migrated(adb, jdb, bdb):
	"""The bugzillaid of a Jira issue is not always a bug of the ASF Bugzilla (some projects were migrated from other Bugzilla servers, whose ids are unrelated): a link to a
	bug in the data is kept only when the summaries are the same (after removing punctuation and case, one may contain the other); otherwise the link is not stored."""
	out = adb["linksIssueIssue"]
	bad = []
	rows = list(out.find({"method": "jira-bugzillaid", "to": {"$ne": None}}, {"from": 1, "to": 1}))
	for i in range(0, len(rows), 5000):
		chunk = rows[i:i + 5000]
		jira = {"jira:" + str(d["_id"]): norm(d.get("summary")) for d in jdb["issues"].find({"_id": {"$in": [r["from"].split(":", 1)[1] for r in chunk]}}, {"summary": 1})}
		bugs = {"bugzilla:%s" % d["_id"]: norm(d.get("summary")) for d in bdb["bugs"].find({"_id": {"$in": [int(r["to"].split(":", 1)[1]) for r in chunk]}}, {"summary": 1})}
		for r in chunk:
			a, b = jira.get(r["from"], ""), bugs.get(r["to"], "")
			if not (a and b and (a == b or (min(len(a), len(b)) >= 12 and (a in b or b in a)) or a[:30] == b[:30])):
				bad.append(r["_id"])
	for i in range(0, len(bad), 5000):
		out.delete_many({"_id": {"$in": bad[i:i + 5000]}})
	print("migrated-from: %d links to a bug in the data, %d of them not stored because the summaries differ (the id is from another Bugzilla)" % (len(rows), len(bad)), flush=True)


def key_of(repo, number):
	"""Key of a GitHub issue or pull request: repo "apache/poi", number 12 -> apache_poi#12"""
	return "%s#%s" % (repo.replace("/", "_"), number)


def github_links(w, gdb):
	for d in gdb["pulls"].find({"closing_issues_total": {"$gt": 0}}, {"repo_name": 1, "number": 1, "closing_issues": 1}):
		me = "%s#%s" % (d["repo_name"], d["number"])
		for c in d.get("closing_issues") or []:
			if c.get("repo") and c.get("number") is not None:
				w.add(me, me, key_of(c["repo"], c["number"]), key_of(c["repo"], c["number"]), "fixes", "closingIssuesReferences", "github-closing")
	w.flush()
	print("github closing: links so far %d" % w.total, flush=True)
	# manual links in the Development sidebar: the last Connected / Disconnected event of a pair counts
	state = {}
	for coll in ("issueEvents", "pullEvents"):
		for e in gdb[coll].find({"event": {"$in": ["ConnectedEvent", "DisconnectedEvent"]}, "subject": {"$ne": None}}, {"repo_name": 1, "issue_number": 1, "pull_number": 1, "subject": 1, "event": 1, "created_at": 1}):
			s = e["subject"]
			if not s.get("repo") or s.get("number") is None:
				continue
			here, there = "%s#%s" % (e["repo_name"], e["issue_number"] if coll == "issueEvents" else e["pull_number"]), key_of(s["repo"], s["number"])
			if coll == "issueEvents" and s.get("type") == "PullRequest":
				pair = (there, here)  # the pull request closes the issue
			elif coll == "pullEvents" and s.get("type") == "Issue":
				pair = (here, there)
			else:
				continue
			if pair not in state or e["created_at"] >= state[pair][0]:
				state[pair] = (e["created_at"], e["event"])
	for (a, b), (_, event) in sorted(state.items()):
		if event == "ConnectedEvent" and "%s>%s:fixes:github-closing" % (a, b) not in w.seen:
			w.add(a, a, b, b, "fixes", "ConnectedEvent", "github-connected")
	w.flush()
	# the event is on the timeline of the canonical issue: canonical is that issue, duplicate the one that was marked as its duplicate
	for e in gdb["issueEvents"].find({"event": "MarkedAsDuplicateEvent", "canonical": {"$ne": None}, "duplicate": {"$ne": None}}, {"canonical": 1, "duplicate": 1}):
		c, d = e["canonical"], e["duplicate"]
		if c.get("repo") and c.get("number") is not None and d.get("repo") and d.get("number") is not None:
			w.add(key_of(d["repo"], d["number"]), key_of(d["repo"], d["number"]), key_of(c["repo"], c["number"]), key_of(c["repo"], c["number"]), "duplicates", "MarkedAsDuplicateEvent", "github-duplicate")
	w.flush()
	print("github: links so far %d" % w.total, flush=True)


def main():
	start = time.time()
	adb = main_database()
	if not adb["issues"].estimated_document_count():
		sys.exit("The collection issues is empty: run s3d_create_issues.py and s3e_create_pulls.py first.")
	adb["issues"].create_index("key")
	adb["pulls"].create_index("key")
	adb["linksIssueIssue"].drop()
	adb["linksPullIssue"].drop()
	w = Writer(adb)
	jira_links(w, raw_database("jira"))
	bugzilla_links(w, raw_database("bugzilla"))
	github_links(w, raw_database("github"))
	check_migrated(adb, raw_database("jira"), raw_database("bugzilla"))
	for name in ("linksIssueIssue", "linksPullIssue"):
		out = adb[name]
		out.create_index("from")
		out.create_index("to")
		out.create_index([("fromProject", 1), ("relation", 1)])
		out.create_index([("toProject", 1), ("relation", 1)])
		out.create_index([("method", 1), ("relation", 1)])
		out.create_index("origin")
		print("%s: %d documents in %.0f s" % (name, out.estimated_document_count(), time.time() - start))
		for d in out.aggregate([{"$group": {"_id": "$relation", "n": {"$sum": 1}, "cross": {"$sum": {"$cond": ["$crossProject", 1, 0]}}}}, {"$sort": {"n": -1}}]):
			print("  %-14s %8d links, %6d across projects" % (d["_id"], d["n"], d["cross"]))
	for method, n in sorted(w.counts.items()):
		print("  %-18s %8d" % (method, n))
	if w.skipped:
		print("not stored:", dict(w.skipped))


if __name__ == "__main__":
	main()
