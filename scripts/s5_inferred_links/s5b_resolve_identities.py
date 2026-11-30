"""
Creates the collections linksAccountIdentity and identities of the main database: which accounts belong to the same person, across the Apache account (id),
Jira (username), Bugzilla (email), GitHub (login) and git (author email).

Accounts are linked only by deterministic evidence, never by names alone:
  apache-email     an @apache.org email (git author, Bugzilla user) whose local part is an Apache id (collection people)
  same-email       the same email as git author, Bugzilla user or Jira username
  noreply-email    a GitHub noreply email (12345+login@users.noreply.github.com) is the GitHub login
  commit-login     a commit of alparet-github.commits that has an author email and the GitHub login GitHub resolved it to
  jira-apache-id   the Jira username is an Apache id and the Jira user has the same display name as the Apache account, or works in a project of which that
                   Apache id is a committer or PMC member
Two Apache ids are never merged into one person (an edge that would do it is ignored and counted). Mailing-list addresses and placeholder emails are not linked.

  linksAccountIdentity   one document per account: _id and from "<system>:<id>" (system apache | jira | bugzilla | github | git; id: Apache id, Jira username, GitHub login, and the
                 lower-cased email for bugzilla and git), to (identities._id, the person), system, account, name, methods (the kinds of evidence of the account), origin, isBot
  identities     one document per person: _id (apache:<id> if the person has an Apache account, else the first account), name, names, emails, accounts[{system, id}],
                 systems, apacheId, isBot, botEvidence and activity {projects, issues, pulls, commits, bySystem, firstActivity, lastActivity}: issues authored (issues),
                 pull requests authored (pulls) and commits authored (commits) per Apache project
Also adds person to author and assignee of issues, to author of pulls and to author of commits. Bots are flagged by GitHub's account type, [bot] logins, a short list of known
automation accounts (asfgit, githubbot, hudson, ...), display names with "bot" and similar, and list addresses; this is a heuristic.

Needs s0a, s2a, s3a, s3c, s3d (and the GitHub download for the logins). Rebuilt from scratch every time. s5c then merges identities with the same name by explicit rules (never by name alone).

Usage:
    python scripts/s5_inferred_links/s5b_resolve_identities.py [--commits-only]
(--commits-only only adds author.person to the commits that s3c built since, from the existing account links)
"""
import os
import re
import sys
from collections import Counter, defaultdict

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))  # the scripts folder, for _common
from _common import main_database, raw_database  # noqa: E402
from link_origin import weakest  # noqa: E402

NOREPLY = re.compile(r"^(?:\d+\+)?([^@]+)@users\.noreply\.github\.com$", re.I)
LIST_LOCALS = {"dev", "user", "users", "commits", "notifications", "issues", "private", "general", "jira", "bugs", "announce", "cvs", "svn", "builds", "infra", "root", "webmaster", "nobody", "admin"}
PLACEHOLDER = {"noreply@github.com", "unknown", "none", "(none)", "root@localhost", "unknown@unknown", "user@example.com", "nobody@apache.org", "noreply@apache.org"}
BOT_LOGINS = {"asfgit", "asf-ci", "asfbot", "githubbot", "hudson", "jenkins", "jenkins-bot", "asfimport", "dependabot", "renovate", "snyk-bot", "github-actions", "codecov", "stale", "jira-importer", "buildbot"}
BOT_EMAIL_LOCALS = {"buildbot"}  # git authors whose email starts with these are automation (found by checking the data: the busiest unflagged account was buildbot@apache.org; also buildbot@unknown)
BOT_NAME = re.compile(r"(?i)\b(bot|subversion and git services|asf ?import|github ?actions)\b|\[bot\]")  # not jenkins/hudson: they are surnames too (the accounts are in BOT_LOGINS)
PRIORITY = {"apache": 0, "github": 1, "jira": 2, "bugzilla": 3, "git": 4}


class Accounts:
	"""Union-find over accounts ("system:id"); components never contain two different Apache ids."""

	def __init__(self):
		self.parent, self.apache, self.evidence, self.name, self.refused = {}, {}, defaultdict(set), {}, 0

	def add(self, node, name=None):
		self.parent.setdefault(node, node)
		if node.startswith("apache:"):
			self.apache.setdefault(node, node)
		if name and node not in self.name:
			self.name[node] = name

	def find(self, a):
		while self.parent[a] != a:
			self.parent[a] = self.parent[self.parent[a]]
			a = self.parent[a]
		return a

	def union(self, a, b, how):
		self.add(a)
		self.add(b)
		ra, rb = self.find(a), self.find(b)
		if ra != rb:
			if ra in self.apache and rb in self.apache:
				self.refused += 1
				return False
			self.parent[rb] = ra
			if rb in self.apache:
				self.apache[ra] = self.apache.pop(rb)
		self.evidence[a].add(how)
		self.evidence[b].add(how)
		return True


def usable_email(e):
	e = (e or "").strip().lower()
	if "@" not in e or e in PLACEHOLDER or e.endswith("@localhost") or e.split("@")[0] in LIST_LOCALS and e.endswith("apache.org"):
		return None
	return e


def person_on_commits(adb):
	"""Adds author.person to the thin commits from the existing account links (the accounts of a person do not change when commits are added)."""
	adb["commits"].aggregate([{"$addFields": {"_k": {"$concat": ["git:", "$author.id"]}}}, {"$lookup": {"from": "linksAccountIdentity", "localField": "_k", "foreignField": "_id", "as": "_a"}},
		{"$set": {"author.person": {"$arrayElemAt": ["$_a.to", 0]}}}, {"$project": {"author": 1}}, {"$merge": {"into": "commits", "on": "_id", "whenMatched": "merge", "whenNotMatched": "discard"}}], allowDiskUse=True)
	adb["commits"].create_index("author.person")


def person_on_items(adb):
	"""Adds person to author and assignee of the issues and to author of the pull requests, from the existing account links (also used by s5c after it merged identities)."""
	for coll, fields in (("issues", ("author", "assignee")), ("pulls", ("author",))):
		for field in fields:
			adb[coll].aggregate([{"$match": {field + ".system": {"$exists": True}}}, {"$addFields": {"_k": {"$concat": ["$" + field + ".system", ":", "$" + field + ".id"]}}},
				{"$lookup": {"from": "linksAccountIdentity", "localField": "_k", "foreignField": "_id", "as": "_a"}}, {"$set": {field + ".person": {"$arrayElemAt": ["$_a.to", 0]}}},
				{"$project": {field: 1}}, {"$merge": {"into": coll, "on": "_id", "whenMatched": "merge", "whenNotMatched": "discard"}}], allowDiskUse=True)
	adb["issues"].create_index("author.person")
	adb["pulls"].create_index("author.person")


def main():
	if "--commits-only" in sys.argv:  # only add person to the commits that s3c built since, without rebuilding the identities
		adb = main_database()
		if not adb["linksAccountIdentity"].estimated_document_count():
			sys.exit("linksAccountIdentity is empty: run s5b without --commits-only first.")
		person_on_commits(adb)
		print("person added to commits (%d of %d)" % (adb["commits"].count_documents({"author.person": {"$exists": True, "$ne": None}}), adb["commits"].estimated_document_count()))
		return
	adb, jdb, bdb, gdb = main_database(), raw_database("jira"), raw_database("bugzilla"), raw_database("github")
	if not adb["commits"].estimated_document_count() or not adb["issues"].estimated_document_count():
		sys.exit("The collections commits and issues are empty: run s3a, s3c, s3d and s3e first.")
	# an earlier version wrote author {person: null} onto items without an author: restore them
	for coll in ("issues", "pulls"):
		adb[coll].update_many({"author": {"$ne": None}, "author.system": {"$exists": False}}, {"$set": {"author": None}})
	acc, bot = Accounts(), defaultdict(set)
	people = {d["_id"]: d.get("name") for d in adb["apachePeople"].find({}, {"name": 1})}
	for pid, name in people.items():
		acc.add("apache:" + pid, name)
	members = defaultdict(set)  # Jira key -> Apache ids that are committers or PMC members of the project of the key
	key2project = {d["key"]: d["to"] for d in adb["linksTrackerProject"].find({"platform": "jira", "to": {"$ne": None}}, {"key": 1, "to": 1})}
	project_members = {d["_id"]: set(d.get("committers") or []) | set(d.get("pmcMembers") or []) for d in adb["apacheProjects"].find({}, {"committers": 1, "pmcMembers": 1})}
	for key, project in key2project.items():
		members[key] = project_members.get(project, set())
	by_email = {}  # email -> first account with it

	def email_account(system, email):
		"""The account of an email in a system (git or bugzilla); links it to the Apache id / GitHub login / other accounts of the same email."""
		node = "%s:%s" % (system, email)
		acc.add(node)
		local, _, domain = email.partition("@")
		if domain == "apache.org" and local in people:
			acc.union(node, "apache:" + local, "apache-email")
		m = NOREPLY.match(email)
		if m:
			acc.union(node, "github:" + m.group(1), "noreply-email")
		if email in by_email:
			if by_email[email] != node:
				acc.union(node, by_email[email], "same-email")
		else:
			by_email[email] = node
		return node

	# ---- accounts of Bugzilla, Jira, git, GitHub
	for u in bdb["users"].find({}, {"email": 1, "real_name": 1, "name": 1}):
		e = usable_email(u.get("email") or u.get("name"))
		if e:
			acc.add("bugzilla:" + e, u.get("real_name") or None)
			email_account("bugzilla", e)
		elif u.get("email") or u.get("name"):
			bot["bugzilla:" + str(u.get("email") or u.get("name")).strip().lower()].add("list-address")
			acc.add("bugzilla:" + str(u.get("email") or u.get("name")).strip().lower(), u.get("real_name") or None)
	jira_projects = {}
	for u in jdb["users"].find({}, {"displayName": 1, "projectname": 1}):
		node = "jira:" + u["_id"]
		acc.add(node, u.get("displayName"))
		jira_projects[u["_id"]] = u.get("projectname") or []
		e = usable_email(u["_id"]) if "@" in u["_id"] else None
		if e:
			if e in by_email:
				acc.union(node, by_email[e], "same-email")
			else:
				by_email[e] = node
			if e.endswith("@apache.org") and e.split("@")[0] in people:
				acc.union(node, "apache:" + e.split("@")[0], "apache-email")
		if u["_id"].lower() in BOT_LOGINS or BOT_NAME.search(u.get("displayName") or ""):
			bot[node].add("name" if BOT_NAME.search(u.get("displayName") or "") else "known-account")
	print("accounts: apache %d, bugzilla %d, jira %d" % (len(people), bdb["users"].estimated_document_count(), len(jira_projects)))

	git_names = {}
	for g in gdb["commits"].aggregate([{"$match": {"author.email": {"$ne": None}}}, {"$group": {"_id": {"$toLower": "$author.email"}, "name": {"$first": "$author.name"}}}], allowDiskUse=True):
		e = usable_email(g["_id"])
		if e:
			git_names[e] = g["name"]
			acc.add("git:" + e, g["name"])
			email_account("git", e)
		elif g["_id"]:
			acc.add("git:" + g["_id"], g["name"])
	for node in list(acc.parent):  # also the git accounts whose email is not usable (buildbot@unknown)
		if node.startswith("git:") and node[4:].split("@")[0].lower() in BOT_EMAIL_LOCALS:
			bot[node].add("known-account")
	print("git accounts:", len(git_names))

	for g in gdb["commits"].aggregate([{"$match": {"author.user.login": {"$ne": None}, "author.email": {"$ne": None}}}, {"$group": {"_id": {"e": {"$toLower": "$author.email"}, "l": "$author.user.login"}}}], allowDiskUse=True):
		e = usable_email(g["_id"]["e"])
		if e:
			acc.add("github:" + g["_id"]["l"])
			email_account("git", e)
			acc.union("git:" + e, "github:" + g["_id"]["l"], "commit-login")
	for coll in ("issues", "pulls"):
		for g in adb[coll].aggregate([{"$match": {"author.system": "github"}}, {"$group": {"_id": {"l": "$author.id", "b": "$author.bot"}}}], allowDiskUse=True):
			acc.add("github:" + g["_id"]["l"])
			if g["_id"]["b"]:
				bot["github:" + g["_id"]["l"]].add("github-type")
	for node in list(acc.parent):
		if node.startswith("github:"):
			login = node[7:]
			if login.lower() in BOT_LOGINS or login.endswith("[bot]"):
				bot[node].add("known-account" if login.lower() in BOT_LOGINS else "[bot]")
	print("github accounts:", sum(1 for n in acc.parent if n.startswith("github:")))

	# ---- Jira username = Apache id, confirmed by the display name or by the project membership
	norm = lambda s: re.sub(r"[^a-z]", "", (s or "").lower())
	for u, projects in jira_projects.items():
		if u in people and acc.find("jira:" + u) != acc.find("apache:" + u):
			if norm(acc.name.get("jira:" + u)) and norm(acc.name.get("jira:" + u)) == norm(people[u]) or any(u in members.get(k, ()) for k in projects):
				acc.union("jira:" + u, "apache:" + u, "jira-apache-id")

	# ---- persons
	comps = defaultdict(list)
	for node in acc.parent:
		comps[acc.find(node)].append(node)
	person_of, identities = {}, []
	for root, nodes in comps.items():
		nodes.sort(key=lambda n: (PRIORITY[n.split(":", 1)[0]], n))
		pid = acc.apache.get(root) or nodes[0]
		for n in nodes:
			person_of[n] = pid
		systems = sorted({n.split(":", 1)[0] for n in nodes})
		names = Counter(acc.name[n] for n in nodes if acc.name.get(n))
		name = acc.name.get(pid) or (names.most_common(1)[0][0] if names else None)
		evid = sorted({b for n in nodes for b in bot.get(n, ())})
		identities.append(dict(_id=pid, name=name, names=[x for x, _ in names.most_common(8)], emails=sorted(n.split(":", 1)[1] for n in nodes if n.split(":", 1)[0] in ("git", "bugzilla")),
			accounts=[dict(system=n.split(":", 1)[0], id=n.split(":", 1)[1]) for n in nodes], systems=systems, apacheId=pid[7:] if pid.startswith("apache:") else None,
			isBot=bool(evid), botEvidence=evid))
	print("persons: %d from %d accounts (%d with more than one account; %d merges of two Apache ids refused)" % (len(identities), len(acc.parent), sum(1 for i in identities if len(i["accounts"]) > 1), acc.refused))

	# ---- activity per person: issues, pull requests and commits authored, per Apache project
	act = defaultdict(lambda: dict(projects=Counter(), bySystem=Counter(), issues=0, pulls=0, commits=0, first=None, last=None))

	def note(pid, project, system, n, first, last, kind):
		a = act[pid]
		if project:
			a["projects"][project] += n
		a["bySystem"][system] += n
		a[kind] += n
		a["first"] = first if a["first"] is None else min(a["first"], first)
		a["last"] = last if a["last"] is None else max(a["last"], last)

	for coll in ("issues", "pulls"):
		for g in adb[coll].aggregate([{"$match": {"author": {"$ne": None}, "created": {"$ne": None}}}, {"$group": {"_id": {"s": "$author.system", "i": "$author.id", "p": "$project"}, "n": {"$sum": 1}, "first": {"$min": "$created"}, "last": {"$max": "$created"}}}], allowDiskUse=True):
			pid = person_of.get("%s:%s" % (g["_id"]["s"], g["_id"]["i"]))
			if pid:
				note(pid, g["_id"]["p"], g["_id"]["s"], g["n"], g["first"], g["last"], coll)
	for g in adb["commits"].aggregate([{"$group": {"_id": {"e": "$author.id", "p": "$project"}, "n": {"$sum": 1}, "first": {"$min": "$authoredAt"}, "last": {"$max": "$authoredAt"}}}], allowDiskUse=True):
		pid = person_of.get("git:" + (g["_id"]["e"] or ""))
		if pid:
			note(pid, g["_id"]["p"], "git", g["n"], g["first"], g["last"], "commits")
	for i in identities:
		a = act.get(i["_id"])
		i["activity"] = dict(projects=sorted(a["projects"]), issues=a["issues"], pulls=a["pulls"], commits=a["commits"], bySystem=dict(a["bySystem"]), firstActivity=a["first"], lastActivity=a["last"]) if a else dict(projects=[], issues=0, pulls=0, commits=0, bySystem={}, firstActivity=None, lastActivity=None)

	# ---- write
	adb["linksAccountIdentity"].drop()
	adb["identities"].drop()
	docs = [{"_id": n, "from": n, "to": person_of[n], "system": n.split(":", 1)[0], "account": n.split(":", 1)[1], "name": acc.name.get(n), "methods": sorted(acc.evidence.get(n, ())), "origin": weakest("linksAccountIdentity", acc.evidence.get(n, ())), "isBot": n in bot} for n in acc.parent]
	for k in range(0, len(docs), 20000):
		adb["linksAccountIdentity"].insert_many(docs[k:k + 20000], ordered=False)
	for k in range(0, len(identities), 20000):
		adb["identities"].insert_many(identities[k:k + 20000], ordered=False)
	adb["linksAccountIdentity"].create_index("to")
	adb["linksAccountIdentity"].create_index("origin")
	adb["identities"].create_index("systems")
	adb["identities"].create_index("activity.projects")
	adb["identities"].create_index("apacheId")
	adb["identities"].create_index("isBot")
	print("linksAccountIdentity %d, identities %d" % (len(docs), len(identities)))

	# ---- person on the issues, pulls and commits
	person_on_items(adb)
	person_on_commits(adb)
	print("person added to issues, pulls and commits")


if __name__ == "__main__":
	main()
