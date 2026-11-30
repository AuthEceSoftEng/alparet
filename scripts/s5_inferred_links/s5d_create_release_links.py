"""
Creates the collections releases, linksIssueRelease and linksPullRelease of the main database: the releases of a project as seen by the places that name them, and the issues and pull requests
that belong to them.

releases: one document per release (a version of a component of a project), joining
    catalog          the ASF release catalog (collection apacheReleases): {id, name, date}
    jira             the versions of the Jira projects: [{project (Jira key), id, name, releaseDate, released, archived}]
    tags             the git tags of the repos: [{repo, name, sha, date}]
    candidateTags    release candidates and milestone builds (-rc1, -m2, -snapshot) of the release, found among the tags
    githubReleases   the GitHub releases: [{repo, id, tag, name, publishedAt}]
    milestones       the GitHub milestones: [{repo, number, title, closedAt}]

    _id           "<project>:<component>:<version>" ("main" when the release is that of the project as a whole), "#2" if that is not unique
    project, component, version (normalized, see below), name (the name in the first source that has one), parsed (false when the name has no number: Backlog, Future, ...)
    sources       which of catalog | jira | tag | githubRelease | milestone name the release; with one source there is nothing linked
    how           how the sources were put together: component (the same component name: Commons Lang in all of them), project (all of them name the project as a whole),
                  version (only the version agrees and there was nothing else to choose from); a list, one entry per source added to the first
    date, dateSpreadDays    the date of the release (catalog, else tag, else GitHub release, else Jira, else milestone) and the days between the earliest and latest date of the sources
    origin        extracted (two or more sources put together) | recorded (one source: the release as that source names it)
    fixedIssues, affectingIssues, milestoneIssues, milestonePulls     issues and pull requests of linksIssueRelease and linksPullRelease

The version is the number in the name ("Accumulo 1.10.0", "rel/1.10.0", "LANG_3_12_0", "v3.12"), without trailing .0 parts ("3.12.0" and "3.12" are "3.12"), and with the
qualifiers alpha, beta, rc (also cr), m (milestone) and snapshot that follow it ("2.0.0-beta-1" is "2-beta1"; incubating, final, ga and release are dropped).

linksIssueRelease and linksPullRelease: one document per (issue or pull request, release, role):
    _id           "<from>><to>:<role>"
    from, to      id of the issue (or pull request), id of the release (releases)
    fromProject, toProject     Apache project of the issue (or pull request) and of the release
    role          fix (Jira fixVersions) | affects (Jira versions) | milestone (the GitHub milestone of an issue or pull request)
    method        jira-fixVersion | jira-affectsVersion | github-milestone
    origin        recorded (the issue or pull request names the version itself)

Sources: linksTrackerProject (which Jira projects and repos belong to which project), alparet.apacheReleases, alparet-jira.projects (versions) and issues, alparet-github tags, releases,
milestones, issues and pulls (the repos of issues and pulls). The collections are rebuilt from scratch every time. Needs s0a, s2a, s3b, s3d and s3e.

Usage:
    python scripts/s5_inferred_links/s5d_create_release_links.py
"""
import os
import re
import sys
import time
from collections import Counter, defaultdict
from datetime import datetime

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))  # the scripts folder, for _common
from _common import main_database, raw_database  # noqa: E402
from link_origin import origin_of  # noqa: E402

PRIORITY = {"catalog": 0, "jira": 1, "tag": 2, "githubRelease": 3, "milestone": 4}
STOP = {"apache", "release", "releases", "rel", "tag", "tags", "version", "v", "final", "rc", "branch", "project", "ver"}
NUMBER = re.compile(r"(?<![a-z0-9])v?(\d+(?:[._]\d+)*)", re.I)
QUALIFIER = re.compile(r"[-._ ]?(alpha|beta|rc|cr|milestone|snapshot|incubating|final|ga|release|a|b|m)(?![a-z])[-._]?(\d+)?", re.I)
QUAL_NAMES = {"a": "alpha", "b": "beta", "cr": "rc", "milestone": "m"}
NOISE = {"incubating", "final", "ga", "release"}
MAX_GAP = 400  # days between the dates of two sources that are put together


def slug(text):
	return re.sub(r"[^a-z0-9]+", "-", (text or "").lower()).strip("-")


def tokens_of(text, project):
	"""The component names in a name: the words before the number (Commons Lang), without the generic ones; the project's own name does not count."""
	words = [w for w in slug(text).split("-") if w and w not in STOP]
	t = "-".join(words)
	return {t} if t and t != project else set()


def parse_version(text, project):
	"""Returns (version, parsed, candidate, tokens): the normalized version, whether the name has a number, whether it is a release candidate / milestone build / snapshot,
	and the component names found before the number."""
	text = text or ""
	best = None
	for m in NUMBER.finditer(text):
		parts = len(re.split(r"[._]", m.group(1)))
		if best is None or parts >= best[0]:
			best = (parts, m)
	if best is None:
		return slug(text) or "none", False, False, set()
	m = best[1]
	core = re.split(r"[._]", m.group(1))
	while len(core) > 1 and core[-1] == "0":
		core.pop()
	quals, pos = [], m.end()
	while True:
		q = QUALIFIER.match(text, pos)
		if not q:
			break
		name = q.group(1).lower()
		name = QUAL_NAMES.get(name, name)
		if name not in NOISE:
			quals.append(name + (q.group(2) or ""))
		pos = q.end()
	candidate = any(re.match(r"(rc|m|snapshot)\d*$", q) for q in quals)
	version = ".".join(core) + ("-" + "-".join(quals) if quals else "")
	return version, True, candidate, tokens_of(text[:m.start()], project)


def day(text):
	try:
		return datetime.strptime((text or "")[:10], "%Y-%m-%d")
	except ValueError:
		return None


def contains(a, b):
	"""One component name contains the other as whole words (lang, commons-lang)."""
	if a == b:
		return True
	a, b = sorted((a, b), key=len)
	return len(a) >= 3 and (b.startswith(a + "-") or b.endswith("-" + a) or "-" + a + "-" in b)


def component_score(node_tokens, doc_tokens):
	"""2: a component name in common; 1: both name the project as a whole; 0: one of them does; -1: they name different components."""
	if not node_tokens and not doc_tokens:
		return 1
	if not node_tokens or not doc_tokens:
		return 0
	return 2 if any(contains(a, b) for a in node_tokens for b in doc_tokens) else -1


class Doc:
	def __init__(self, node):
		self.nodes, self.how, self.tokens, self.containers = [], [], set(), {}
		self.add(node, None)

	def add(self, node, how):
		self.nodes.append(node)
		self.tokens |= node["tokens"]
		self.containers.setdefault(node["src"], node["container"])
		if how:
			self.how.append(how)

	def dates(self):
		return [d for d in (day(n["date"]) for n in self.nodes if not n.get("candidate")) if d]


def build_docs(project, nodes):
	"""nodes: all nodes of one version of one project (candidates last). Returns the list of Doc."""
	nodes = sorted(nodes, key=lambda n: (bool(n.get("candidate")), PRIORITY[n["src"]], n["container"], str(n["name"])))
	docs = []
	for n in nodes:
		best, best_score = None, None
		d_n = day(n["date"])
		for doc in docs:
			if n.get("candidate"):
				pass
			elif n["src"] in doc.containers and doc.containers[n["src"]] != n["container"]:
				continue
			score = component_score(n["tokens"], doc.tokens)
			if score < 0 or (score == 0 and len(docs) > 1):
				continue
			ds = doc.dates()
			if d_n and ds and min(abs((d_n - d).days) for d in ds) > MAX_GAP:
				continue
			if best is None or score > best_score:
				best, best_score = doc, score
		if best is None:
			n["candidate"] = False  # a release candidate that no release of the data follows is the release of its own version
			docs.append(Doc(n))
		else:
			best.add(n, {2: "component", 1: "project", 0: "version"}[best_score])
	# a release that names the project as a whole (the tags of the repo hadoop) joins the only release of a component (hadoop-common) that has nothing from its sources
	for wild in [d for d in docs if not d.tokens]:
		options = [d for d in docs if d.tokens and not set(d.containers) & set(wild.containers)]
		ds = wild.dates()
		options = [d for d in options if not (ds and d.dates() and min(abs((a - b).days) for a in ds for b in d.dates()) > MAX_GAP)]
		if len(options) == 1:
			for n in wild.nodes:
				options[0].add(n, "version")
			docs.remove(wild)
	return docs


def node_summary(n):
	return n["out"]


def make_document(project, version, doc, taken):
	nodes = doc.nodes
	main = [n for n in nodes if not n.get("candidate")]
	first = main[0] if main else nodes[0]
	by_len = sorted((t for t in doc.tokens), key=len, reverse=True)
	component = by_len[0] if by_len else "main"
	_id = "%s:%s:%s" % (project, component, version)
	if _id in taken:
		taken[_id] += 1
		_id += "#%d" % taken[_id]
	else:
		taken[_id] = 1
	sources = sorted({n["src"] for n in main}, key=PRIORITY.get)
	dates = doc.dates()
	spread = (max(dates) - min(dates)).days if len(dates) > 1 else None
	pick = {}
	for n in main:
		if n["date"] and n["src"] not in pick:
			pick[n["src"]] = n["date"][:10]
	date = next((pick[s] for s in ("catalog", "tag", "githubRelease", "jira", "milestone") if s in pick), None)
	how = sorted(set(doc.how))
	d = dict(_id=_id, project=project, component=component, version=version, name=first["name"], parsed=first["parsed"], sources=sources, how=how, date=date, dateSpreadDays=spread,
		origin="extracted" if len(sources) >= 2 else "recorded", catalog=None, jira=[], tags=[], candidateTags=[], githubReleases=[], milestones=[])
	for n in nodes:
		s = node_summary(n)
		if n["src"] == "catalog":
			d["catalog"] = d["catalog"] or s
		elif n["src"] == "jira":
			d["jira"].append(s)
		elif n["src"] == "tag":
			d["candidateTags" if n.get("candidate") else "tags"].append(s)
		elif n["src"] == "githubRelease":
			d["githubReleases"].append(s)
		else:
			d["milestones"].append(s)
	return d


def collect_nodes(adb, jdb, gdb):
	repo_project = {d["key"]: d["to"] for d in adb["linksTrackerProject"].find({"platform": "github", "to": {"$ne": None}}, {"key": 1, "to": 1})}
	jira_project = {d["key"]: d["to"] for d in adb["linksTrackerProject"].find({"platform": "jira", "to": {"$ne": None}}, {"key": 1, "to": 1})}
	nodes = defaultdict(list)  # (project, version) -> nodes

	def add(project, src, container, name, date, out, text=None, tokens=None):
		"""The component of a node is the name before the version number in its own name (maven-invoker-2.2); only when the name has none (2.2, v2.2) does the Jira project or the repo give it.
		Taking both would join the releases of two components that share a Jira project or a repo (maven-dependency-tree-2.2 and maven-invoker-2.2 in maven-shared)."""
		version, parsed, candidate, found = parse_version(text or name, project)
		n = dict(src=src, container=container, name=name, date=date, tokens=found or (tokens or set()), parsed=parsed, version=version,
			candidate=candidate and src not in ("catalog", "jira"), out=out)
		nodes[(project, version)].append(n)

	def repo_tokens(repo, project):
		return tokens_of(repo.split("_", 1)[-1], project)

	for d in adb["apacheReleases"].find({}, {"project": 1, "name": 1, "date": 1}):
		add(d["project"], "catalog", "catalog", d["name"], d.get("date"), {"id": d["_id"], "name": d["name"], "date": d.get("date")})
	for p in jdb["projects"].find({"key": {"$in": list(jira_project)}}, {"key": 1, "name": 1, "versions": 1}):
		project = jira_project[p["key"]]
		names = {t for t in (p["key"].lower(), slug(p.get("name"))) if t and t != project and t not in STOP}
		for v in p.get("versions") or []:
			add(project, "jira", p["key"], v.get("name"), v.get("releaseDate"), {"id": v["id"], "project": p["key"], "name": v.get("name"), "releaseDate": v.get("releaseDate"),
				"released": v.get("released"), "archived": v.get("archived")}, tokens=names)
	for d in gdb["tags"].find({}, {"repo_name": 1, "name": 1, "sha": 1, "date": 1}):
		project = repo_project.get(d["repo_name"])
		if project:
			add(project, "tag", d["repo_name"], d["name"], d.get("date"), {"repo": d["repo_name"], "name": d["name"], "sha": d.get("sha"), "date": d.get("date")}, tokens=repo_tokens(d["repo_name"], project))
	for d in gdb["releases"].find({}, {"repo_name": 1, "name": 1, "tag_name": 1, "published_at": 1}):
		project = repo_project.get(d["repo_name"])
		if project and d.get("tag_name"):
			add(project, "githubRelease", d["repo_name"], d.get("name") or d["tag_name"], d.get("published_at"),
				{"repo": d["repo_name"], "id": d["_id"], "tag": d["tag_name"], "name": d.get("name"), "publishedAt": d.get("published_at")}, text=d["tag_name"], tokens=repo_tokens(d["repo_name"], project))
	for d in gdb["milestones"].find({}, {"repo_name": 1, "number": 1, "title": 1, "closed_at": 1, "due_on": 1}):
		project = repo_project.get(d["repo_name"])
		if project and d.get("title") and NUMBER.search(d["title"]):
			add(project, "milestone", d["repo_name"], d["title"], d.get("closed_at") or d.get("due_on"),
				{"repo": d["repo_name"], "number": d["number"], "title": d["title"], "closedAt": d.get("closed_at")}, tokens=repo_tokens(d["repo_name"], project))
	return nodes, jira_project


def main():
	start = time.time()
	adb, jdb, gdb = main_database(), raw_database("jira"), raw_database("github")
	if not adb["issues"].estimated_document_count():
		sys.exit("The collection issues is empty: run s3d_create_issues.py first.")
	if not adb["apacheReleases"].estimated_document_count():
		sys.exit("The collection apacheReleases (the release catalog of s0a) is empty: the collection releases is the output of this script and must not hold the catalog.")
	nodes, jira_project = collect_nodes(adb, jdb, gdb)
	print("nodes: %d versions of %d projects" % (sum(len(v) for v in nodes.values()), len({k[0] for k in nodes})), flush=True)

	# release candidates, milestone builds and snapshots found only among tags, GitHub releases and milestones belong to the release they lead to
	for key in [k for k, v in nodes.items() if v and all(n["candidate"] for n in v)]:
		core = (key[0], re.sub(r"-.*$", "", key[1]))
		if core != key and core in nodes and any(not n["candidate"] for n in nodes[core]):
			nodes[core].extend(nodes.pop(key))

	docs, taken = [], {}
	for (project, version), group in sorted(nodes.items()):
		for doc in build_docs(project, group):
			docs.append(make_document(project, version, doc, taken))
	adb["releases"].drop()
	for i in range(0, len(docs), 5000):
		adb["releases"].insert_many(docs[i:i + 5000], ordered=False)
	by_sources = Counter(tuple(d["sources"]) for d in docs)
	print("releases: %d documents in %.0f s; origin %s" % (len(docs), time.time() - start, dict(Counter(d["origin"] for d in docs))))
	for s, n in by_sources.most_common(10):
		print("  %6d  %s" % (n, "+".join(s)))

	# version / milestone -> release
	jira_release, milestone_release, doc_info = {}, {}, {d["_id"]: d for d in docs}
	for d in docs:
		for j in d["jira"]:
			jira_release[str(j["id"])] = d["_id"]
		for m in d["milestones"]:
			milestone_release[(m["repo"], m["number"])] = d["_id"]

	for name in ("linksIssueRelease", "linksPullRelease"):
		adb[name].drop()
	outs = {"issue": adb["linksIssueRelease"], "pull": adb["linksPullRelease"]}
	counts, fixed, affecting, ms_issues, ms_pulls, unknown = Counter(), Counter(), Counter(), Counter(), Counter(), Counter()
	rows = {"issue": [], "pull": []}

	def flush():
		for kind, batch in rows.items():
			if batch:
				outs[kind].insert_many(batch, ordered=False)
				batch.clear()

	def emit(item, item_project, release, role, method):
		r = doc_info[release]
		kind = "pull" if item.startswith("github-pull:") else "issue"
		rows[kind].append({"_id": "%s>%s:%s" % (item, release, role), "from": item, "to": release, "fromProject": item_project, "toProject": r["project"], "role": role, "method": method,
			"origin": origin_of("linksRelease", method)})
		counts[method] += 1
		if role == "milestone":
			(ms_pulls if kind == "pull" else ms_issues)[release] += 1
		else:
			{"fix": fixed, "affects": affecting}[role][release] += 1
		if len(rows["issue"]) + len(rows["pull"]) >= 20000:
			flush()

	q = {"$or": [{"fixVersions.0": {"$exists": True}}, {"versions.0": {"$exists": True}}]}
	n = 0
	for d in jdb["issues"].find(q, {"fixVersions.id": 1, "versions.id": 1, "projectname": 1}, batch_size=2000):
		item, item_project = "jira:" + str(d["_id"]), jira_project.get(d.get("projectname"))
		for field, role, method in (("fixVersions", "fix", "jira-fixVersion"), ("versions", "affects", "jira-affectsVersion")):
			for release in {jira_release.get(str(v.get("id"))) or ("?" + str(v.get("id"))) for v in d.get(field) or []}:
				if release.startswith("?"):
					unknown[method] += 1
				else:
					emit(item, item_project, release, role, method)
		n += 1
		if n % 200000 == 0:
			print("  jira issues read: %d" % n, flush=True)
	flush()
	repos = set(adb["issues"].distinct("tracker", {"source": "github"})) | set(adb["pulls"].distinct("tracker"))
	for coll, prefix in (("issues", "github-issue:"), ("pulls", "github-pull:")):
		for d in gdb[coll].find({"milestone": {"$ne": None}, "repo_name": {"$in": list(repos)}}, {"milestone": 1, "repo_name": 1}):
			release = milestone_release.get((d["repo_name"], d["milestone"]))
			if release:
				emit(prefix + str(d["_id"]), doc_info[release]["project"], release, "milestone", "github-milestone")
	flush()
	from pymongo import UpdateOne
	ops = [UpdateOne({"_id": r}, {"$set": {"fixedIssues": fixed[r], "affectingIssues": affecting[r], "milestoneIssues": ms_issues[r], "milestonePulls": ms_pulls[r]}}) for r in doc_info]
	for i in range(0, len(ops), 5000):
		adb["releases"].bulk_write(ops[i:i + 5000], ordered=False)
	adb["releases"].create_index([("project", 1), ("version", 1)])
	adb["releases"].create_index("jira.id")
	adb["releases"].create_index("origin")
	adb["releases"].create_index([("tags.repo", 1), ("tags.name", 1)])
	for out in outs.values():
		out.create_index("from")
		out.create_index("to")
		out.create_index("origin")
		out.create_index([("toProject", 1), ("role", 1)])
	print("linksIssueRelease: %d documents, linksPullRelease: %d documents, in %.0f s: %s; Jira versions not in the projects' version lists: %s" % (
		outs["issue"].estimated_document_count(), outs["pull"].estimated_document_count(), time.time() - start, dict(counts), dict(unknown)))


if __name__ == "__main__":
	main()
