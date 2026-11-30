"""
Converters of the Apache metadata files into the documents of the main database (see SCHEMA.md), and the writer of those documents.

Every converter takes the parsed JSON of one file and returns (documents, info):
  - documents: a list of (collection, _id, fields to set, fields to add to sets) that is merged into the collection, so that several files can
    contribute to the same document (e.g. a project is described by committee, podling, LDAP and project-map files)
  - info: file-level metadata (last-updated dates, thresholds, officers, ...), stored in the log `downloads`
The same converters are used by the crawler (s0a) and by the one-off migration of the old collection asf_metadata.
"""
import re
from collections import defaultdict

from pymongo import UpdateOne

KIND_PRIORITY = ["pmc", "committee", "retired", "podling", "other"]  # a project gets the first kind that any file says


# ------------------------------------------------------------------------------------------------ helpers
def clean(d):
	"""The fields of d without the None values."""
	return {k: v for k, v in d.items() if v is not None}


def items(payload, id_field="id"):
	"""The (id, entity) pairs of a file that is either a dict of entities or a list of entities with an id."""
	return list(payload.items()) if isinstance(payload, dict) else [(e[id_field], e) for e in payload]


def roster_list(roster):
	"""{apache id: {name, date}} -> [{id, name, date}]"""
	return [clean({"id": i, "name": v.get("name"), "date": v.get("date")}) for i, v in sorted((roster or {}).items())]


def ldap_time(s):
	"""20170713020428Z -> 2017-07-13T02:04:28Z"""
	m = re.fullmatch(r"(\d{4})(\d{2})(\d{2})(\d{2})(\d{2})(\d{2})Z", s or "")
	return "%s-%s-%sT%s:%s:%sZ" % m.groups() if m else s


def month_of(s):
	"""03/2012 -> 2012-03 (None for anything else)"""
	m = re.fullmatch(r"(\d{2})/(\d{4})", s or "")
	return "%s-%s" % (m.group(2), m.group(1)) if m else None


def vcs_of(url):
	return "svn" if "svn." in (url or "") or "/svn/" in (url or "") else ("git" if url else None)


def project(pid, sets=None, kind=None):
	return ("projects", pid, clean(sets or {}), {"_kinds": kind} if kind else None)


# ------------------------------------------------------------------------------------------------ projects.apache.org
def foundation_committees(payload):
	docs = []
	for pid, d in items(payload):
		docs.append(project(pid, {"name": d.get("name"), "group": d.get("group"), "chair": d.get("chair"), "established": d.get("established"),
			"reporting": d.get("reporting"), "homepage": d.get("homepage"), "shortDesc": d.get("shortdesc"), "charter": d.get("charter"),
			"rdf": d.get("rdf"), "roster": roster_list(d.get("roster"))}, "pmc"))
	return docs, {}


def foundation_committees_retired(payload):
	docs = []
	for pid, d in items(payload):
		docs.append(project(pid, {"name": d.get("name"), "established": d.get("established"), "retired": d.get("retired"), "homepage": d.get("homepage"),
			"shortDesc": d.get("shortdesc"), "charter": d.get("charter"), "roster": roster_list(d["roster"]) if d.get("roster") is not None else None}, "retired"))
	return docs, {}


def foundation_podlings(payload):
	return [project(pid, {"name": d.get("name"), "description": d.get("description"), "homepage": d.get("homepage"), "sponsorPmc": d.get("pmc"),
		"started": d.get("started")}, "podling") for pid, d in items(payload)], {}


def foundation_projects(payload):
	docs = []
	for did, d in items(payload):
		docs.append(("products", did, clean({"name": d.get("name"), "pmc": d.get("pmc"), "status": d.get("status"), "source": d.get("source"), "created": d.get("created"),
			"license": d.get("license"), "category": d.get("category"), "programmingLanguage": d.get("programming-language"), "homepage": d.get("homepage"),
			"description": d.get("description"), "shortDesc": d.get("shortdesc"), "downloadPage": d.get("download-page"), "mailingList": d.get("mailing-list"),
			"bugDatabase": d.get("bug-database"), "repository": d.get("repository"), "maintainer": d.get("maintainer")}), None))
	return docs, {}  # the release lists of the catalog are the same data as the metrics releases and are not stored twice


def foundation_repositories(payload):
	return [("repos", name, clean({"url": url, "vcs": vcs_of(url)}), None) for name, url in payload.items()], {}


def foundation_people(payload):
	return [("people", pid, clean({"name": d.get("name"), "member": d.get("member"), "groups": d.get("groups")}), None) for pid, d in payload.items()], {}


# ------------------------------------------------------------------------------------------------ whimsy.apache.org
def whimsy_committee_info(payload):
	docs = []
	for pid, d in payload["committees"].items():
		est = month_of(d.get("established"))
		docs.append(project(pid, {"displayName": d.get("display_name"), "site": d.get("site"), "description": d.get("description"), "mailList": d.get("mail_list"),
			"established": est, "establishedText": None if est else d.get("established"), "report": d.get("report"), "nextMeetingEpoch": d.get("nextMeetingEpoch"),
			"chair": next(iter(d["chair"]), None) if d.get("chair") else None, "roster": roster_list(d.get("roster"))}, "pmc" if d.get("pmc") else "committee"))
	info = {k: payload.get(k) for k in ("last_updated", "committee_count", "pmc_count", "nextBoardMeetings", "officers", "board")}
	return docs, {k: v for k, v in info.items() if v is not None}


def whimsy_committee_retired(payload):
	# only the exact dates: the months (retired, established) come from the foundation file, which wins where both say something; finalize() derives them from the dates when only this file knows the project
	docs = [project(pid, {"displayName": d.get("display_name"), "description": d.get("description"), "retiredDate": d.get("retired_date"),
		"establishedDate": d.get("established_date")}, "retired") for pid, d in payload["retired"].items()]
	return docs, clean({"last_updated": payload.get("last_updated"), "retired_count": payload.get("retired_count")})


def whimsy_podling_status(payload):
	docs = [project(pid, {"podlingStatus": status}, "retired" if status == "retired" else "podling") for pid, status in payload["podling"].items()]
	return docs, clean({"last_updated": payload.get("last_updated"), "podling_count": payload.get("podling_count"), "status_counts": payload.get("status_counts")})


def whimsy_ldap_projects(payload):
	docs = []
	for pid, d in payload["projects"].items():
		kind = "pmc" if d.get("pmc") else ("podling" if d.get("podling") in ("current", "graduated") else None)
		docs.append(project(pid, {"committers": d.get("members"), "pmcMembers": d.get("owners"), "ldapCreated": ldap_time(d.get("createTimestamp")),
			"ldapModified": ldap_time(d.get("modifyTimestamp")), "ldapModifiedBy": d.get("modifiedBy")}, kind or "other"))
	return docs, clean({"lastTimestamp": ldap_time(payload.get("lastTimestamp")), "project_count": payload.get("project_count")})


def whimsy_ldap_people(payload):
	docs = [("people", pid, clean({"name": d.get("name"), "ldapCreated": ldap_time(d.get("createTimestamp"))}), None) for pid, d in payload["people"].items()]
	return docs, clean({"lastCreateTimestamp": ldap_time(payload.get("lastCreateTimestamp")), "people_count": payload.get("people_count")})


def whimsy_icla_info(payload):
	docs = [("people", pid, clean({"name": name, "iclaSigned": True}), None) for pid, name in payload["committers"].items()]
	return docs, clean({"last_updated": payload.get("last_updated"), "committer_count": payload.get("committer_count")})


# ------------------------------------------------------------------------------------------------ ASF Community Metrics
def metrics_project_map(payload):
	docs = []
	for pid, d in payload.items():
		docs.append(project(pid, {"incubating": d.get("incubating"), "archived": d.get("archived")}, "other"))
		for r in d.get("repos") or []:
			docs.append(("repos", r["name"], clean({"project": pid, "subRepo": r.get("sub_repo"), "defaultBranch": r.get("default_branch"), "archived": r.get("archived")}), None))
	return docs, {}


def metrics_foundation(payload):
	return [], {"newRosterEntries": payload.get("new_roster_entries"), "newlyRetired": payload.get("newly_retired")}


def metrics_releases(payload):
	return [("releases", "%s/%s" % (pid, name), {"project": pid, "name": name, "date": date}, None) for pid, rels in payload.items() for name, date in rels.items()], {}


def metrics_activity_trends(payload):
	docs = []
	for key, label in (("declining", "declining"), ("at_risk", "atRisk"), ("dormant", "dormant")):
		for x in payload.get(key) or []:
			docs.append(("activity", x["project"], {"trend": {"class": label, "mailing": clean({"trendPct": x.get("ml_trend_pct"), "recent": x.get("ml_recent"), "prior": x.get("ml_prior")}),
				"git": clean({"trendPct": x.get("git_trend_pct"), "recent": x.get("git_recent"), "prior": x.get("git_prior"), "total12Months": x.get("git_total_12mo")})}}, None))
	return docs, {k: payload.get(k) for k in ("generated", "window", "thresholds", "summary") if payload.get(k) is not None}


def metrics_project_mail(pid, payload):
	lists = []
	for l in payload.get("active_lists") or []:
		msgs, parts = l.get("active_months") or {}, l.get("participants_by_month") or {}
		lists.append(clean({"name": l.get("list_name"), "listId": l.get("list_id"), "messages": l.get("messages"), "participants": l.get("participants"),
			"participantsPeakMonth": l.get("participants_peak_month"), "threads": l.get("threads"),
			"months": [clean({"month": m, "messages": msgs.get(m), "participants": parts.get(m)}) for m in sorted(set(msgs) | set(parts))]}))
	return [("activity", pid, {"mailing": clean({"domain": payload.get("domain"), "timespan": payload.get("timespan"), "lists": lists})}, None)], {}


def metrics_project_git(pid, payload):
	totals = payload.get("totals") or {}
	repos = [clean({"name": r.get("repo_name"), "commits": r.get("commits"), "committers": r.get("committers"),
		"months": [clean({"month": m, "commits": v.get("commits"), "committers": v.get("committers"), "prsOpened": v.get("prs_opened"),
			"prsMerged": v.get("prs_merged"), "prsClosed": v.get("prs_closed")}) for m, v in sorted((r.get("monthly") or {}).items())]}) for r in payload.get("active_repos") or []]
	git = clean({"vcs": payload.get("vcs"), "org": payload.get("org"), "svnUrl": payload.get("svn_url"), "commits": totals.get("commits"), "committers": totals.get("committers"),
		"prsOpened": totals.get("prs_opened"), "prsMerged": totals.get("prs_merged"), "repoNames": payload.get("repos"), "repos": repos})
	return [("activity", pid, {"git": git}, None)], {}


# ------------------------------------------------------------------------------------------------ writing
def name_of(collection):
	"""The collections of the foundation's data have the prefix apache in the main database: projects -> apacheProjects."""
	return "apache" + collection[0].upper() + collection[1:]


def write(db, docs):
	"""Merges the documents into their collections (upserts, in order). Returns the number of documents written per collection."""
	ops = defaultdict(list)
	for collection, _id, sets, adds in docs:
		collection = name_of(collection)
		update = {}
		if sets:
			update["$set"] = sets
		if adds:
			update["$addToSet"] = adds
		if update:
			ops[collection].append(UpdateOne({"_id": _id}, update, upsert=True))
	counts = {}
	for collection, lst in ops.items():
		for i in range(0, len(lst), 1000):
			db[collection].bulk_write(lst[i:i + 1000], ordered=True)
		counts[collection] = len(lst)
	return counts


def finalize(db):
	"""Settles the kind of every project from the kinds the files said, adds the defaults of people and creates the indexes."""
	ops = []
	for d in db["apacheProjects"].find({"_kinds": {"$exists": True}}, {"_kinds": 1}):
		kind = next((k for k in KIND_PRIORITY if k in d["_kinds"]), "other")
		ops.append(UpdateOne({"_id": d["_id"]}, {"$set": {"kind": kind}, "$unset": {"_kinds": ""}}))
	for i in range(0, len(ops), 1000):
		db["apacheProjects"].bulk_write(ops[i:i + 1000], ordered=False)
	db["apachePeople"].update_many({"iclaSigned": {"$exists": False}}, {"$set": {"iclaSigned": False}})
	for month, date in (("retired", "retiredDate"), ("established", "establishedDate")):  # the month of a date that only Whimsy has
		db["apacheProjects"].update_many({month: {"$exists": False}, date: {"$exists": True}}, [{"$set": {month: {"$substr": ["$" + date, 0, 7]}}}])
	for collection, keys in (("projects", ["kind", "roster.id", "committers", "pmcMembers"]), ("products", ["pmc", "bugDatabase"]), ("repos", ["project"]),
			("people", ["groups"]), ("releases", ["project", "date"]), ("activity", ["trend.class"])):
		for k in keys:
			db[name_of(collection)].create_index(k)
