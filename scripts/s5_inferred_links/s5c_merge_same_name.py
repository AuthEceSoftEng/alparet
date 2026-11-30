"""
Merges identities of the same person that s5b could not join by an account link, using the full name together with explicit rules. Nothing here uses a name alone and nothing is
guessed: every merge is one of the rules below, and the rule is written on the accounts it joined (linksAccountIdentity.methods, origin extracted).

Candidates: two identities that are not bots, have the same full name (at least two words, at least 5 letters, lower-cased), are active in at least one common Apache project, and
that name belongs to at most 8 identities. Two candidates that both have an Apache id are not a candidate (an Apache id is one person).

A candidate pair is in CONFLICT when all of these hold: both identities have an account in the same system (code = git author email or GitHub login, Jira, Bugzilla; the Apache
account does not count), their active years (first to last activity) overlap, and no login or email name of one is equal to (or, at 4 letters or more, contained in) a login or
email name of the other.

  1. No conflict: the identities have no system in common, or a login or email name links them, or their active years do not overlap.      method same-name-no-conflict
  2. Conflict, and at least one commit of one identity belongs to a pull request opened by the other.                                        method same-name-pull-request
  3. Conflict, and at least one commit authored by one identity was committed by the other (the committer's email is an account of it).  method same-name-committer
  4. Conflict, and the two share an email domain that is not a public mail provider (PUBLIC_MAIL).                                          method same-name-email-domain
  5. Conflict, none of 2 to 4: the pair is not merged.

Merging is transitive, so the pairs of rules 1 to 4 form groups; a group is not merged at all if two of its identities form a pair of rule 5, or if it has two Apache ids. The
merged group keeps the id of the Apache account, else of its first account (as s5b chooses it); the other identities are removed, their accounts point to the kept one (linksAccountIdentity.to),
the activity is added up, and person is recomputed on the issues, pulls and commits. The counts of every rule are printed.

Needs s5a, s5b (run s5b first: it rebuilds the identities from the accounts, and this script must not be run twice on the same result).

Usage:
    python scripts/s5_inferred_links/s5c_merge_same_name.py [--dry-run]
(--dry-run only counts, writes nothing)
"""
import json
import os
import re
import sys
from collections import Counter, defaultdict
from itertools import combinations

from pymongo import ReplaceOne, UpdateMany

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.dirname(HERE))  # the scripts folder, for _common and link_origin
sys.path.insert(0, HERE)  # s5b
from _common import main_database  # noqa: E402
import s5b_resolve_identities as s5b  # noqa: E402

MAX_GROUP = 8
GENERIC = {"admin", "info", "root", "git", "me", "mail", "user", "dev", "none", "noreply", "support", "test", "contact", "office", "hello"}  # local parts that say nothing about a person
PUBLIC_MAIL = {"gmail.com", "googlemail.com", "yahoo.com", "hotmail.com", "outlook.com", "qq.com", "163.com", "126.com", "live.com", "icloud.com", "me.com", "protonmail.com", "yahoo.co.jp",
	"yahoo.com.hk", "foxmail.com", "sina.com", "msn.com", "users.noreply.github.com", "apache.org", "gmx.de", "gmx.net", "web.de", "mail.ru", "yandex.ru", "naver.com", "hanmail.net", "aol.com",
	"yahoo.co.uk", "yahoo.fr", "orange.fr", "free.fr", "t-online.de", "comcast.net", "sbcglobal.net", "mac.com", "pm.me", "163.net", "sohu.com", "yeah.net", "rediffmail.com", "yahoo.in",
	"yahoo.com.cn", "gmail.com.br"}
METHODS = {"no-conflict": "same-name-no-conflict", "pull-request": "same-name-pull-request", "committer": "same-name-committer", "email-domain": "same-name-email-domain"}
LINKED_MIN = 4  # letters from which a login or email name that is contained in another counts as linked


def normalized(name):
	return " ".join(re.sub(r"[^a-z ]+", " ", (name or "").lower()).split())


def norm(s):
	return re.sub(r"[^a-z0-9]", "", s.lower())


def stems(i):
	"""The logins and email names of an identity (lower-cased, letters and digits only), without those that say nothing about a person."""
	out = set()
	for e in i.get("emails") or []:
		if "@" not in e:
			continue
		local = e.split("@", 1)[0]
		if "users.noreply.github.com" in e and "+" in local:
			local = local.split("+", 1)[1]
		out.add(norm(local))
	for a in i.get("accounts") or []:
		v = a["id"]
		out.add(norm(v.split("@", 1)[0] if "@" in v else v))
	return {s for s in out if len(s) >= 3 and s not in GENERIC and not s.startswith("jirauser")}


def linked(a, b):
	for x in stems(a):
		for y in stems(b):
			if x == y or (min(len(x), len(y)) >= LINKED_MIN and (x in y or y in x)):
				return True
	return False


def systems(i):
	out = {"code" if a["system"] in ("github", "git") else a["system"] for a in i.get("accounts") or []}
	if (i.get("activity") or {}).get("commits"):
		out.add("code")
	out.discard("apache")
	return out


def years(i):
	"""First and last year of activity; an identity without activity counts as active in every year."""
	a = i.get("activity") or {}
	f, l = str(a.get("firstActivity"))[:4], str(a.get("lastActivity"))[:4]
	return (int(f) if f.isdigit() else 0), (int(l) if l.isdigit() else 9999)


def overlap(a, b):
	(f1, l1), (f2, l2) = years(a), years(b)
	return f1 <= l2 and f2 <= l1


def domains(i):
	return {e.split("@", 1)[1].lower() for e in i.get("emails") or [] if "@" in e} - PUBLIC_MAIL


def commit_in_pull_request(adb, author, opener):
	"""True if at least one commit authored by the identity author belongs to a pull request opened by the identity opener."""
	ids = [d["_id"] for d in adb["commits"].find({"author.person": author}, {"_id": 1})]
	for k in range(0, len(ids), 10000):
		pulls = adb["linksCommitPull"].distinct("to", {"from": {"$in": ids[k:k + 10000]}})
		if pulls and adb["pulls"].count_documents({"_id": {"$in": pulls}, "author.person": opener}, limit=1):
			return True
	return False


def committed_by(adb, author, committer):
	"""True if at least one commit authored by the identity author was committed with an email that is an account of the identity committer."""
	emails = adb["commits"].distinct("committer.id", {"author.person": author})
	keys = ["git:" + e.lower() for e in emails if e and "@" in e]
	return bool(keys) and adb["linksAccountIdentity"].count_documents({"_id": {"$in": keys}, "to": committer}, limit=1) > 0


def candidates(adb):
	groups = adb["identities"].aggregate([
		{"$match": {"name": {"$regex": r"^\S+\s+\S+"}, "isBot": {"$ne": True}}},
		{"$group": {"_id": {"$toLower": "$name"}, "ids": {"$push": {"_id": "$_id", "name": "$name", "names": "$names", "emails": "$emails", "accounts": "$accounts", "systems": "$systems",
			"apacheId": "$apacheId", "activity": "$activity", "isBot": "$isBot", "botEvidence": "$botEvidence"}}, "n": {"$sum": 1}}},
		{"$match": {"n": {"$gte": 2, "$lte": MAX_GROUP}}}], allowDiskUse=True)
	for g in groups:
		name = normalized(g["_id"])
		if len(name.split()) < 2 or len(name) < 5:
			continue
		for a, b in combinations(sorted(g["ids"], key=lambda x: x["_id"]), 2):
			if a.get("apacheId") and b.get("apacheId"):
				continue
			if set((a.get("activity") or {}).get("projects") or []) & set((b.get("activity") or {}).get("projects") or []):
				yield a, b


def merged_identity(members, pid):
	"""One identity document from the identities of a group; pid is the id to keep."""
	by_id = {m["_id"]: m for m in members}
	keep = by_id[pid]
	order = [keep] + [m for m in members if m["_id"] != pid]
	names, accounts, seen = [], [], set()
	for m in order:
		names += [n for n in m.get("names") or [] if n not in names]
		for a in m.get("accounts") or []:
			if (a["system"], a["id"]) not in seen:
				seen.add((a["system"], a["id"]))
				accounts.append(a)
	projects, by_system, first, last = set(), Counter(), None, None
	total = dict(issues=0, pulls=0, commits=0)
	for m in order:
		act = m.get("activity") or {}
		projects |= set(act.get("projects") or [])
		by_system.update(act.get("bySystem") or {})
		for k in total:
			total[k] += act.get(k) or 0
		if act.get("firstActivity") is not None:
			first = act["firstActivity"] if first is None else min(first, act["firstActivity"])
		if act.get("lastActivity") is not None:
			last = act["lastActivity"] if last is None else max(last, act["lastActivity"])
	doc = dict(keep)
	doc.update(names=names[:8], emails=sorted({e for m in order for e in m.get("emails") or []}), accounts=accounts, systems=sorted({s for m in order for s in m.get("systems") or []}),
		activity=dict(projects=sorted(projects), bySystem=dict(by_system), firstActivity=first, lastActivity=last, **total))
	return doc


def main():
	dry = "--dry-run" in sys.argv
	adb = main_database()
	if not adb["identities"].estimated_document_count():
		sys.exit("The collection identities is empty: run s5b_resolve_identities.py first.")
	if adb["linksAccountIdentity"].count_documents({"methods": {"$regex": "^same-name-"}}, limit=1):
		sys.exit("The identities were already merged by name: run s5b_resolve_identities.py again first.")
	rules, merge_pairs, bad_pairs = Counter(), [], []
	for a, b in candidates(adb):
		if not (systems(a) & systems(b)):
			reason, method = "no-common-system", "no-conflict"
		elif linked(a, b):
			reason, method = "linked-accounts", "no-conflict"
		elif not overlap(a, b):
			reason, method = "years-do-not-overlap", "no-conflict"
		elif commit_in_pull_request(adb, a["_id"], b["_id"]) or commit_in_pull_request(adb, b["_id"], a["_id"]):
			reason = method = "pull-request"
		elif committed_by(adb, a["_id"], b["_id"]) or committed_by(adb, b["_id"], a["_id"]):
			reason = method = "committer"
		elif domains(a) & domains(b):
			reason = method = "email-domain"
		else:
			reason, method = "conflict-without-link", None
		rules[reason] += 1
		if method:
			merge_pairs.append((a, b, method))
		else:
			bad_pairs.append((a, b))
		if sum(rules.values()) % 5000 == 0:
			print("  pairs judged:", sum(rules.values()), flush=True)
	print("candidate pairs: %d | %s" % (sum(rules.values()), dict(rules)))

	parent = {}

	def find(x):
		parent.setdefault(x, x)
		while parent[x] != x:
			parent[x] = parent[parent[x]]
			x = parent[x]
		return x

	docs = {}
	for a, b, _ in merge_pairs:
		docs[a["_id"]], docs[b["_id"]] = a, b
		parent[find(a["_id"])] = find(b["_id"])
	groups = defaultdict(list)
	for i in docs:
		groups[find(i)].append(i)
	held = set()
	for a, b in bad_pairs:
		if a["_id"] in parent and b["_id"] in parent and find(a["_id"]) == find(b["_id"]):
			held.add(find(a["_id"]))
	for root, ids in groups.items():
		if len({docs[i]["apacheId"] for i in ids if docs[i].get("apacheId")}) > 1:
			held.add(root)
	merged_groups = {r: ids for r, ids in groups.items() if r not in held}
	merged_pairs = [(a, b, m) for a, b, m in merge_pairs if find(a["_id"]) not in held]
	by_method = Counter(m for _, _, m in merged_pairs)
	removed = sum(len(ids) - 1 for ids in merged_groups.values())
	report = dict(candidatePairs=sum(rules.values()), pairsByRule=dict(rules), groupsHeld=len(held), pairsInHeldGroups=len(merge_pairs) - len(merged_pairs), conflictPairsNotMerged=rules["conflict-without-link"],
		pairsMerged=len(merged_pairs), pairsMergedByMethod=dict(by_method), peopleMerged=len(merged_groups), identitiesJoined=sum(len(ids) for ids in merged_groups.values()), identitiesRemoved=removed,
		groupSizes={str(k): v for k, v in sorted(Counter(len(ids) for ids in merged_groups.values()).items())})
	print(json.dumps(report, indent=1))
	if dry:
		return
	methods_of = defaultdict(set)  # identity id -> methods of the pairs it is in
	for a, b, m in merged_pairs:
		methods_of[a["_id"]].add(METHODS[m])
		methods_of[b["_id"]].add(METHODS[m])
	new_docs, remove_ids, link_ops = [], [], []
	for root, ids in merged_groups.items():
		members = [docs[i] for i in ids]
		with_apache = [m["_id"] for m in members if m.get("apacheId")]
		pid = with_apache[0] if with_apache else sorted(ids, key=lambda i: (s5b.PRIORITY.get(i.split(":", 1)[0], 9), i))[0]
		new_docs.append(ReplaceOne({"_id": pid}, merged_identity(members, pid)))
		remove_ids += [i for i in ids if i != pid]
		for i in [pid] + [x for x in ids if x != pid]:  # the kept identity first: the accounts that move to it must not get its methods
			link_ops.append(UpdateMany({"to": i}, {"$set": {"to": pid, "origin": "extracted"}, "$addToSet": {"methods": {"$each": sorted(methods_of[i])}}}))
	for k in range(0, len(link_ops), 5000):
		adb["linksAccountIdentity"].bulk_write(link_ops[k:k + 5000], ordered=True)
	for k in range(0, len(new_docs), 5000):
		adb["identities"].bulk_write(new_docs[k:k + 5000], ordered=False)
	for k in range(0, len(remove_ids), 10000):
		adb["identities"].delete_many({"_id": {"$in": remove_ids[k:k + 10000]}})
	adb["linksIdentityIdentity"].drop()  # the collection of the earlier version, which only listed the pairs
	print("identities: %d merged groups, %d identities removed, %d now" % (len(merged_groups), len(remove_ids), adb["identities"].estimated_document_count()))
	s5b.person_on_items(adb)
	s5b.person_on_commits(adb)
	print("person recomputed on issues, pulls and commits")


if __name__ == "__main__":
	main()
