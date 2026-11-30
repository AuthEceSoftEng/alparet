"""
Exports one Apache project (or several, one package each) from the databases of alparet into a self-contained package: one folder per project with gzipped
JSON Lines files (MongoDB extended JSON) of every collection of the project, the git history as bundles, and a manifest. Packages of different projects
do not overlap and can be loaded together (import_projects.py), so a larger dataset is just a set of packages.

What a package contains (the project is selected through the collection linksTrackerProject: its Jira projects, Bugzilla products and GitHub repos):
  alparet            apacheProjects, apacheProducts, apacheRepos, apacheReleases, apacheActivity, apachePeople, linksTrackerProject, issues, pulls, commits (thin), linksCommitIssue,
                     linksCommitPull, linksIssueIssue, linksPullIssue, releases, linksIssueRelease, linksPullRelease, linksAccountIdentity, identities, projectSummary
  alparet-jira       projects, issues, comments, events, worklogs, users of the Jira projects of the project
  alparet-bugzilla   the same for its Bugzilla products
  alparet-github     everything of its repos (the commits with their messages and files, the tags), the project boards that have items of its repos (and those items), the profiles of the logins that occur
  alparet-git/commitCode the patches of the commits, as built by s3e (left out with --no-patches)
  code/              (only with --code) one git bundle per repo (the history of the default branch)
Rules: row-level data keeps exactly its values in the full dataset; commit links whose target is not in the package (another project, an issue that is not in the
dataset) are dropped and counted in the manifest; links between issues and pull requests stay when at least one end is in the package (the other end may be an item of another project,
which the link names by key), releases are those of the project and release links those of its issues and pull requests; identities, account links and people are limited to the accounts seen in the package, and the activity of
identities is recomputed from the package; names and emails of persons are replaced by one username per person and profile details are removed (pseudonymize.py), everything else
(logins, commits, free text, patches) stays.

Usage:
    python dump/export_project.py zookeeper bookkeeper [--out DIR] [--allow-incomplete] [--no-patches] [--code] [--zip]
The default output folder is ALPARET_RELEASE_FOLDER (default: alparet-dataset/release next to the alparet folder). A project whose repos are not completely downloaded is refused
unless --allow-incomplete is given.
"""
import argparse
import copy
import gzip
import hashlib
import json
import os
import shutil
import subprocess
import sys
from collections import Counter, defaultdict
from datetime import datetime

from bson import json_util

sys.path.insert(0, os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "scripts"))  # the scripts folder of alparet, for _common
from _common import DATA_DIR, DEFAULT_CODE_FOLDER, DEFAULT_RELEASE_FOLDER, main_database, raw_database, setting  # noqa: E402
from pseudonymize import Pseudonymizer  # noqa: E402

HERE = os.path.dirname(os.path.abspath(__file__))
FORMAT_VERSION = 1
GITHUB_COLLECTIONS = ["repos", "stats", "issues", "issueComments", "issueEvents", "pulls", "pullComments", "pullConversationComments", "pullReviews", "pullEvents", "pullCommits",
	"commits", "tags", "commitComments", "contributors", "milestones", "releases"]
BOARD_COLLECTIONS = ["projects", "projectFields", "projectViews", "projectStatusUpdates"]


# ------------------------------------------------------------------------------------------------ writing
class Writer:
	"""Writes the collections of a package as gzipped JSON Lines, one file per collection, in a deterministic way (sorted by _id, sorted keys, fixed gzip header)."""

	def __init__(self, outdir, pseudonyms):
		self.outdir, self.pseudonyms, self.files, self.indexes = outdir, pseudonyms, [], {}

	@staticmethod
	def ordered(source, query, chunk=200):
		"""The documents matching query in the order of their _id. The ids are collected through the index of the query and the documents fetched in chunks: sorting the cursor by _id
		makes MongoDB walk the whole _id index of a large collection (very slow for the patches)."""
		ids = [d["_id"] for d in source.find(query, {"_id": 1})]
		try:
			ids.sort()
		except TypeError:
			ids.sort(key=str)
		for i in range(0, len(ids), chunk):
			part = ids[i:i + chunk]
			found = {d["_id"]: d for d in source.find({"_id": {"$in": part}})}
			for id_ in part:
				if id_ in found:
					yield found[id_]

	def write(self, database, name, source, query, transform=None, documents=None):
		"""Writes the documents of source (a pymongo collection) matching query, or the given documents (a list), to <database>/<name>.jsonl.gz."""
		folder = os.path.join(self.outdir, database)
		os.makedirs(folder, exist_ok=True)
		if documents is None:
			cursor = self.ordered(source, query)
			self.indexes[database + "." + name] = [dict(keys=list(v["key"]), unique=bool(v.get("unique"))) for k, v in source.index_information().items() if k != "_id_"]
		else:
			cursor = iter(sorted(documents, key=lambda d: str(d["_id"])))
		path = os.path.join(folder, name + ".jsonl.gz")
		total = 0
		with open(path, "wb") as raw, gzip.GzipFile(filename="", mode="wb", fileobj=raw, compresslevel=6, mtime=0) as handle:
			for doc in cursor:
				if transform:
					doc = transform(doc)
					if doc is None:
						continue
				doc = self.pseudonyms.apply(database, name, doc if documents is None else copy.deepcopy(doc))
				handle.write(json_util.dumps(doc, json_options=json_util.RELAXED_JSON_OPTIONS, sort_keys=True, separators=(",", ":")).encode("utf-8") + b"\n")
				total += 1
		if total == 0:  # no empty files
			os.remove(path)
			print("  %-17s %-26s %9d documents" % (database, name, 0))
			return 0
		parts, counts = [path], {path: total}
		for p in parts:
			self.files.append(dict(file=os.path.relpath(p, self.outdir).replace(os.sep, "/"), database=database, collection=name, documents=counts[p], bytes=os.path.getsize(p), sha256=sha256(p)))
		print("  %-17s %-26s %9d documents" % (database, name, total))
		sys.stdout.flush()
		return total


def sha256(path):
	h = hashlib.sha256()
	with open(path, "rb") as f:
		for block in iter(lambda: f.read(1 << 20), b""):
			h.update(block)
	return h.hexdigest()


# ------------------------------------------------------------------------------------------------ selection
def select(adb, project, allow_incomplete, patches=True):
	if adb["apacheProjects"].count_documents({"_id": project}) == 0:
		sys.exit("%s: not an Apache project of the collection apacheProjects." % project)
	links = list(adb["linksTrackerProject"].find({"to": project}))
	jira = sorted(d["key"] for d in links if d["platform"] == "jira")
	bugzilla = sorted(d["key"] for d in links if d["platform"] == "bugzilla")
	github = sorted(d["key"] for d in links if d["platform"] == "github")
	problems, notes = [], []
	websites = {l.strip() for l in open(os.path.join(os.path.dirname(HERE), "data", "websiterepos.txt"), encoding="utf-8") if l.strip() and not l.startswith("#")} if os.path.exists(os.path.join(os.path.dirname(HERE), "data", "websiterepos.txt")) else set()
	jdb, bdb, gdb = raw_database("jira"), raw_database("bugzilla"), raw_database("github")
	for key in jira:
		if not jdb["projects"].count_documents({"key": key, "lastcrawlcomplete": True}):
			problems.append("Jira project %s is not completely downloaded" % key)
	for prod in bugzilla:
		if not bdb["projects"].count_documents({"name": prod, "lastcrawlcomplete": True}):
			problems.append("Bugzilla product %s is not completely downloaded" % prod)
	in_list = {"apache_" + l.strip().split(";")[0].split("/")[-1] for l in open(os.path.join(DATA_DIR, "githubrepos.txt"), encoding="utf-8") if l.strip()}
	complete = {d["repo_name"] for d in gdb["repos"].find({"repo_name": {"$in": github}, "lastcrawlcomplete": True}, {"repo_name": 1})}
	repos = []
	for r in github:
		if r in complete:
			repos.append(r)
		elif r in in_list:
			problems.append("GitHub repo %s is in the download list but not completely downloaded" % r)
		else:
			notes.append("GitHub repo %s is not part of the downloaded repos and is left out" % r)
	# the derived collections must be up to date with the raw data (rerun s3d / s4a, s5a / s5b / s6a otherwise)
	for key in jira:
		if jdb["issues"].count_documents({"projectname": key}) != adb["issues"].count_documents({"source": "jira", "tracker": key}):
			problems.append("issues of Jira project %s are out of date (rerun s3d)" % key)
	for prod in bugzilla:
		if bdb["bugs"].count_documents({"projectname": prod}) != adb["issues"].count_documents({"source": "bugzilla", "tracker": prod}):
			problems.append("issues of Bugzilla product %s are out of date (rerun s3d)" % prod)
	for r in repos:
		if gdb["issues"].count_documents({"repo_name": r}) != adb["issues"].count_documents({"source": "github", "tracker": r}):
			problems.append("issues of repo %s are out of date (rerun s3d github)" % r)
		if gdb["pulls"].count_documents({"repo_name": r}) != adb["pulls"].count_documents({"tracker": r}):
			problems.append("pulls of repo %s are out of date (rerun s3e)" % r)
		if not adb["downloads"].count_documents({"_id": "gitCommits/" + r, "status": 200, "target": "alparet-github.commits"}):
			problems.append("the git data of repo %s is not merged into the commits of alparet-github (run s3a)" % r)
		elif adb["commits"].count_documents({"repo": r}) != gdb["commits"].count_documents({"repo_name": r}):
			problems.append("the thin commits of repo %s are out of date (run s3c)" % r)
		if not adb["downloads"].count_documents({"_id": "gitRefs/" + r, "status": 200, "target": "alparet-github.tags"}):
			problems.append("the tags of repo %s are not loaded (run s3b)" % r)
		if patches and r not in websites and adb["commits"].count_documents({"repo": r}, limit=1) and not raw_database("git")["_commitCodeRepos"].count_documents({"_id": r}):
			problems.append("the patches of repo %s are not built (run s3f, or export with --no-patches)" % r)
	for c, step in (("linksIssueIssue", "s4b"), ("releases", "s5d"), ("linksIssueRelease", "s5d")):
		if not adb[c].estimated_document_count():
			problems.append("the collection %s is empty (run %s)" % (c, step))
	if problems and not allow_incomplete:
		sys.exit("%s: refused:\n  %s\n(use --allow-incomplete to export what is there)" % (project, "\n  ".join(problems)))
	if not (jira or bugzilla or repos):
		sys.exit("%s: no tracker or repo to export." % project)
	return dict(project=project, jira=jira, bugzilla=bugzilla, github=repos, problems=problems, notes=notes,
		links=[dict(id=d["_id"], method=d.get("method")) for d in links])


def issue_query(sel):
	"""The issues of the project: its Jira projects, Bugzilla products and GitHub repos."""
	parts = [{"source": s, "tracker": {"$in": sel[s]}} for s in ("jira", "bugzilla", "github") if sel[s]]
	return {"$or": parts} if len(parts) > 1 else parts[0]


# ------------------------------------------------------------------------------------------------ export of one project
def export(project, args, pseudonyms):
	adb, jdb, bdb, gdb = main_database(), raw_database("jira"), raw_database("bugzilla"), raw_database("github")
	sel = select(adb, project, args.allow_incomplete, not args.no_patches)
	outdir = os.path.join(args.out, project)
	if os.path.exists(outdir):
		shutil.rmtree(outdir)
	os.makedirs(outdir)
	w = Writer(outdir, pseudonyms)
	print("%s: Jira %s | Bugzilla %s | GitHub %d repos" % (project, sel["jira"], sel["bugzilla"], len(sel["github"])))
	for note in sel["notes"] + sel["problems"]:
		print("  note:", note)
	started = datetime.utcnow()
	wi_query = issue_query(sel)
	repos_q = {"$in": sel["github"]}

	# ---- raw Jira and Bugzilla
	if sel["jira"]:
		k = {"$in": sel["jira"]}
		w.write("alparet-jira", "projects", jdb["projects"], {"key": k})
		for c in ("issues", "comments", "events", "worklogs"):
			w.write("alparet-jira", c, jdb[c], {"projectname": k})

		def trim_users(doc, keys=sel["jira"]):
			doc["projectname"] = [x for x in doc.get("projectname") or [] if x in keys]
			return doc
		w.write("alparet-jira", "users", jdb["users"], {"projectname": k}, trim_users)
	if sel["bugzilla"]:
		k = {"$in": sel["bugzilla"]}
		w.write("alparet-bugzilla", "projects", bdb["projects"], {"name": k})
		for c in ("bugs", "comments", "events"):
			w.write("alparet-bugzilla", c, bdb[c], {"projectname": k})

		def trim_bz_users(doc, keys=sel["bugzilla"]):
			doc["projectname"] = [x for x in doc.get("projectname") or [] if x in keys]
			return doc
		w.write("alparet-bugzilla", "users", bdb["users"], {"projectname": k}, trim_bz_users)

	# ---- raw GitHub: repos, boards with items of the repos
	if sel["github"]:
		for c in GITHUB_COLLECTIONS:
			w.write("alparet-github", c, gdb[c], {"repo_name": repos_q})
		items_q = {"content.repo_name": repos_q}
		boards = sorted(gdb["projectItems"].distinct("project_key", items_q))
		w.write("alparet-github", "projectItems", gdb["projectItems"], items_q)
		for c in BOARD_COLLECTIONS:
			w.write("alparet-github", c, gdb[c], {"project_key": {"$in": boards}})

	# ---- the Apache layer
	w.write("alparet", "apacheProjects", adb["apacheProjects"], {"_id": project})
	w.write("alparet", "apacheProducts", adb["apacheProducts"], {"$or": [{"_id": project}, {"pmc": project}]})
	w.write("alparet", "apacheRepos", adb["apacheRepos"], {"project": project})
	w.write("alparet", "apacheReleases", adb["apacheReleases"], {"project": project})
	w.write("alparet", "apacheActivity", adb["apacheActivity"], {"_id": project})
	w.write("alparet", "linksTrackerProject", adb["linksTrackerProject"], {"_id": {"$in": [l["id"] for l in sel["links"]]}})

	# ---- core
	w.write("alparet", "issues", adb["issues"], wi_query)
	item_ids = {d["_id"] for d in adb["issues"].find(wi_query, {"_id": 1})}
	pull_query = {"tracker": {"$in": sel["github"]}}
	w.write("alparet", "pulls", adb["pulls"], pull_query) if sel["github"] else w.write("alparet", "pulls", None, None, documents=[])
	pull_ids = {d["_id"] for d in adb["pulls"].find(pull_query, {"_id": 1})} if sel["github"] else set()
	if sel["github"]:
		w.write("alparet", "commits", adb["commits"], {"repo": repos_q})
		if not args.no_patches:
			w.write("alparet-git", "commitCode", raw_database("git")["commitCode"], {"repo_name": repos_q})

	# ---- links of commits: both ends must be in the package
	dropped = Counter()

	def keep_link(ids, doc):
		if doc.get("to") is None:
			dropped["target not in the dataset"] += 1
			return None
		if doc["to"] not in ids:
			dropped["target in another project"] += 1
			return None
		return doc
	for name, ids in (("linksCommitIssue", item_ids), ("linksCommitPull", pull_ids)):
		if sel["github"]:
			w.write("alparet", name, adb[name], {"repo": repos_q}, lambda doc, ids=ids: keep_link(ids, doc))
		else:
			w.write("alparet", name, None, None, documents=[])

	# ---- links between issues and pull requests (one end in the package is enough) and releases
	both = item_ids | pull_ids

	def keep_item_link(doc):
		if doc.get("from") not in both and doc.get("to") not in both:
			dropped["issue link: no end in the package"] += 1
			return None
		if doc.get("from") not in both or doc.get("to") not in both:
			dropped["issue link: kept with an end outside the package"] += 1
		return doc
	for name in ("linksIssueIssue", "linksPullIssue"):
		w.write("alparet", name, adb[name], {"$or": [{"fromProject": project}, {"toProject": project}]}, keep_item_link)
	w.write("alparet", "releases", adb["releases"], {"project": project})
	release_ids = {d["_id"] for d in adb["releases"].find({"project": project}, {"_id": 1})}

	def keep_release_link(doc):
		if doc["from"] not in both or doc["to"] not in release_ids:
			dropped["release link: item or release not in the package"] += 1
			return None
		return doc
	for name in ("linksIssueRelease", "linksPullRelease"):
		w.write("alparet", name, adb[name], {"$or": [{"toProject": project}, {"fromProject": project}]}, keep_release_link)

	# ---- accounts seen in the package -> account links, identities, people
	seen = set()
	for coll, match in (("issues", wi_query), ("pulls", pull_query)):
		if coll == "pulls" and not sel["github"]:
			continue
		for g in adb[coll].aggregate([{"$match": match}, {"$group": {"_id": {"a": "$author.system", "i": "$author.id", "b": "$assignee.system", "j": "$assignee.id"}}}], allowDiskUse=True):
			for s, i in ((g["_id"].get("a"), g["_id"].get("i")), (g["_id"].get("b"), g["_id"].get("j"))):
				if s and i:
					seen.add("%s:%s" % (s, i))
	if sel["github"]:
		for g in adb["commits"].aggregate([{"$match": {"repo": repos_q}}, {"$group": {"_id": "$author.id"}}], allowDiskUse=True):
			if g["_id"]:
				seen.add("git:" + g["_id"])
		for g in gdb["commits"].aggregate([{"$match": {"repo_name": repos_q, "author.user.login": {"$ne": None}}}, {"$group": {"_id": "$author.user.login"}}], allowDiskUse=True):
			seen.add("github:" + g["_id"])
	if sel["jira"]:
		seen.update("jira:" + d["_id"] for d in jdb["users"].find({"projectname": {"$in": sel["jira"]}}, {"_id": 1}))
	if sel["bugzilla"]:
		seen.update("bugzilla:" + (d.get("email") or d.get("name") or "").strip().lower() for d in bdb["users"].find({"projectname": {"$in": sel["bugzilla"]}}, {"email": 1, "name": 1}))
	seen_list = sorted(seen)
	persons = set()
	kept = {}
	for i in range(0, len(seen_list), 20000):
		for d in adb["linksAccountIdentity"].find({"_id": {"$in": seen_list[i:i + 20000]}}):
			kept[d["_id"]] = d
			persons.add(d["to"])
	person_list = sorted(persons)
	for i in range(0, len(person_list), 20000):  # the Apache account of every person
		for d in adb["linksAccountIdentity"].find({"to": {"$in": person_list[i:i + 20000]}, "system": "apache"}):
			kept[d["_id"]] = d
	w.write("alparet", "linksAccountIdentity", None, None, documents=list(kept.values()))

	activity = defaultdict(lambda: dict(issues=0, pulls=0, commits=0, bySystem=Counter(), first=None, last=None))

	def note(person, system, n, first, last, kind):
		a = activity[person]
		a["bySystem"][system] += n
		a[kind] += n
		if first is not None:
			a["first"] = first if a["first"] is None else min(a["first"], first)
		if last is not None:
			a["last"] = last if a["last"] is None else max(a["last"], last)
	for coll, match in (("issues", wi_query), ("pulls", pull_query)):
		if coll == "pulls" and not sel["github"]:
			continue
		for g in adb[coll].aggregate([{"$match": match}, {"$match": {"author.person": {"$ne": None}}}, {"$group": {"_id": {"p": "$author.person", "s": "$author.system"}, "n": {"$sum": 1}, "first": {"$min": "$created"}, "last": {"$max": "$created"}}}], allowDiskUse=True):
			note(g["_id"]["p"], g["_id"]["s"], g["n"], g["first"], g["last"], coll)
	if sel["github"]:
		for g in adb["commits"].aggregate([{"$match": {"repo": repos_q, "author.person": {"$ne": None}}}, {"$group": {"_id": "$author.person", "n": {"$sum": 1}, "first": {"$min": "$authoredAt"}, "last": {"$max": "$authoredAt"}}}], allowDiskUse=True):
			note(g["_id"], "git", g["n"], g["first"], g["last"], "commits")
	kept_ids = set(kept)
	identities = []
	for i in range(0, len(person_list), 20000):
		for d in adb["identities"].find({"_id": {"$in": person_list[i:i + 20000]}}):
			d["accounts"] = [a for a in d["accounts"] if "%s:%s" % (a["system"], a["id"]) in kept_ids]
			d["emails"] = sorted(a["id"] for a in d["accounts"] if a["system"] in ("git", "bugzilla"))
			d["systems"] = sorted({a["system"] for a in d["accounts"]})
			a = activity.get(d["_id"])
			d["activity"] = dict(projects=[project] if a else [], issues=a["issues"] if a else 0, pulls=a["pulls"] if a else 0, commits=a["commits"] if a else 0, bySystem=dict(a["bySystem"]) if a else {},
				firstActivity=a["first"] if a else None, lastActivity=a["last"] if a else None)
			identities.append(d)
	w.write("alparet", "identities", None, None, documents=identities)
	apache_ids = {d["account"] for d in kept.values() if d["system"] == "apache"}
	pj = adb["apacheProjects"].find_one({"_id": project}) or {}
	apache_ids.update(pj.get("committers") or [])
	apache_ids.update(pj.get("pmcMembers") or [])
	apache_ids.update(m["id"] for m in pj.get("roster") or [] if m.get("id"))
	apache_list = sorted(apache_ids)
	people = []
	for i in range(0, len(apache_list), 20000):
		people += list(adb["apachePeople"].find({"_id": {"$in": apache_list[i:i + 20000]}}))
	w.write("alparet", "apachePeople", None, None, documents=people)

	# ---- extract
	summary = adb["projectSummary"].find_one({"_id": project})
	if summary:
		chosen = {"github": set(sel["github"]), "jira": set(sel["jira"]), "bugzilla": set(sel["bugzilla"])}
		summary["platforms"] = {p: dict(v, keys=[k for k in v["keys"] if k in chosen[p]]) for p, v in summary.get("platforms", {}).items() if chosen[p] and any(k in chosen[p] for k in v["keys"])}
		summary["platformCount"] = len(summary["platforms"])
	w.write("alparet", "projectSummary", None, None, documents=[summary] if summary else [])

	# ---- the git history
	code = []
	if sel["github"] and args.code:
		os.makedirs(os.path.join(outdir, "code"), exist_ok=True)
		folder = setting("ALPARET_CODE_FOLDER", DEFAULT_CODE_FOLDER)
		for r in sel["github"]:
			target = os.path.join(outdir, "code", r + ".bundle")
			result = subprocess.run(["git", "-C", os.path.join(folder, r, "sourcecode"), "bundle", "create", target, "HEAD"], capture_output=True)
			if result.returncode:
				print("  no bundle for %s: %s" % (r, result.stderr.decode("utf-8", errors="replace").strip()[:120]))
				continue
			code.append(dict(file="code/%s.bundle" % r, repo=r, bytes=os.path.getsize(target), sha256=sha256(target)))
			print("  code/%s.bundle  %.1f MB" % (r, os.path.getsize(target) / 1e6))
			sys.stdout.flush()

	manifest = dict(formatVersion=FORMAT_VERSION, project=project, created=started.strftime("%Y-%m-%dT%H:%M:%SZ"), selection=sel, privacy="names and emails of persons replaced by one username per person, profile details removed (README)",
		droppedLinks=dict(dropped), files=w.files, code=code, indexes=w.indexes,
		sharedCollections=["alparet.apachePeople", "alparet.identities", "alparet.linksAccountIdentity", "alparet-jira.users", "alparet-bugzilla.users"] + ["alparet-github." + c for c in BOARD_COLLECTIONS])
	with open(os.path.join(outdir, "manifest.json"), "w", encoding="utf-8") as f:
		json.dump(manifest, f, indent=1, default=str, sort_keys=True)
	docs = sum(x["documents"] for x in w.files)
	print("%s: %d documents in %d files, %d bundles, dropped links %s -> %s" % (project, docs, len(w.files), len(code), dict(dropped), outdir))
	if args.zip:
		archive = shutil.make_archive(outdir, "zip", root_dir=args.out, base_dir=project)
		print("  wrote", archive)


def main():
	p = argparse.ArgumentParser(description="Exports Apache projects as self-contained packages (one folder per project).")
	p.add_argument("projects", nargs="+", help="ids of the Apache projects (collection projects of the main database), e.g. zookeeper")
	p.add_argument("--out", default=setting("ALPARET_RELEASE_FOLDER", DEFAULT_RELEASE_FOLDER), help="output folder (one subfolder per project)")
	p.add_argument("--allow-incomplete", action="store_true", help="export even if some Jira project, Bugzilla product or repo of the project is not completely downloaded")
	p.add_argument("--no-patches", action="store_true", help="leave out the patches (alparet-git); by default they are exported with the other databases")
	p.add_argument("--code", action="store_true", help="also create a git bundle per repo (the history of the default branch; large, not part of the bundles to send)")
	p.add_argument("--zip", action="store_true", help="also create <out>/<project>.zip")
	args = p.parse_args()
	os.makedirs(args.out, exist_ok=True)
	adb = main_database()
	pseudonyms = Pseudonymizer(adb)
	for project in args.projects:
		export(project, args, pseudonyms)


if __name__ == "__main__":
	main()
