"""
Creates the part of the collections linksCommitIssue and linksCommitPull of the main database that are found in the commit messages of the collection commits of alparet-github (s3a):
a Jira key (SANTUARIO-123), a Bugzilla bug (bug 123, Bugzilla 123, show_bug.cgi?id=123, PR: 123) or a GitHub reference to the same repo (#123), which is an issue (linksCommitIssue) or a pull
request (linksCommitPull). The links that GitHub recorded (s4a) must exist: a GitHub reference is only added when GitHub did not record the pair and the rule below holds.

    _id         "<commit>><toKey>:<method>"
    from        the commit ("<repo_name>___<sha>"); repo, sha, project
    to          issues._id (jira:<id>, bugzilla:<id>, github-issue:<id>) or pulls._id (github-pull:<id>); toKey: SANTUARIO-123, 12345, apache_ant#12. A link always has both ends.
    source      jira | bugzilla | github: where the target is
    method      message-jira | message-bugzilla | message-github
    evidence    the matched text of the message
    origin      extracted

Rules:
  - Only the text before quoted release notes is read ("Bumps [x](...) from a to b", <details>, Release notes, Sourced from): the numbers in them belong to the dependency's project.
  - message-jira: a Jira key whose issue is in the dataset. A key of an issue that was moved to another Jira project is followed to the issue it became (the change of the key is in the change
    history of the issue). A key without an issue in the dataset is not a link.
  - message-bugzilla: the bug must belong to the same Apache project as the repo (bug numbers of other projects are too ambiguous).
  - message-github: GH-123 or a #123 that stands alone (after a space, ( or [, and not a stack frame like "#1 0x7f..."), of an issue or pull request that exists in the repo and that was not created
    after the commit. If GitHub recorded the pair (an event, the merge commit or a pull request commit) the link already exists as a recorded link and is not repeated. Otherwise the number may be
    one of another repo (history that was imported), so the link is made only when the commit and the target belong together: the title of the target is in the message (as text, or at least 60% of
    its words), or the commit was authored within 30 days of the creation or closing of the target.

Rebuilt per repo (only the message links of the repo are replaced), so it can be rerun after more of the GitHub data was downloaded. Needs s2a, s3a, s3c, s3d, s3e and s4a.

Usage:
    python scripts/s5_inferred_links/s5a_create_message_links.py [repo_name ...]
"""
import os
import re
import sys
from datetime import datetime, timedelta

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))  # the scripts folder, for _common
from _common import main_database, raw_database  # noqa: E402
from link_origin import origin_of  # noqa: E402

JIRA = re.compile(r"(?<![A-Za-z0-9_-])([A-Z][A-Z0-9_]+)-(\d+)(?![A-Za-z0-9])")
BUGZILLA = [re.compile(r"\b(?:[Bb]ug|BUG|[Bb]ugzilla|BUGZILLA)\s*(?:id|ID|number|no\.?)?\s*[:#]?\s*(\d{1,6})\b"), re.compile(r"show_bug\.cgi\?id=(\d+)"), re.compile(r"\bPR\s*:?\s*(\d{3,6})\b")]
GITHUB_PREFIX = re.compile(r"(?<![A-Za-z0-9_-])GH-(\d+)(?![A-Za-z0-9])")  # "GH-123: title", the convention of arrow and others
GITHUB = re.compile(r"(?:^|(?<=[\s(\[]))#(\d+)(?!\d)(?!\s+0x)", re.M)  # a #123 that stands alone; not "key#2" of a query plan, "&#123;" or a stack frame "#1 0x7f..."
CUT = re.compile(r"<details>|Release notes|Sourced from|Bumps \[|Bumps the ")  # where the quoted release notes of a dependency bump start
STOP = set("this that with from have been were will into when then than which while about after before there their".split())
RECORDED = ["github-event", "merge-commit", "pull-commit"]
METHODS = ["message-jira", "message-bugzilla", "message-github"]
WINDOW = timedelta(days=30)


def clean(msg):
	"""The message without the quoted release notes of a dependency bump (when they do not start at the very beginning)."""
	m = CUT.search(msg)
	return msg[:m.start()] if m and m.start() > 0 else msg


def words(text):
	return {w for w in re.findall(r"[a-z0-9]{4,}", (text or "").lower()) if w not in STOP}


def normalized(text):
	return re.sub(r"[^a-z0-9]+", " ", (text or "").lower()).strip()


def title_in_message(title, text):
	"""The title of the target is in the message: as text (8 characters or more), or at least 60% of its words (a title of 3 words or more)."""
	t = normalized(title)
	if len(t) >= 8 and t[:60].strip() in normalized(text):
		return True
	tw = words(title)
	return len(tw) >= 3 and len(tw & words(text)) / len(tw) >= 0.6


def near_in_time(when, created, closed):
	"""The commit was authored between the creation of the target and 30 days after its closing, and within 30 days of its creation or closing."""
	if not when or not created or not (created <= when <= (closed or when) + WINDOW):
		return False
	return min(abs((when - x).days) for x in (created, closed) if x) <= 30


def key_changes(jdb):
	"""Old Jira key -> new key, from the change history of the issues that were moved to another project (the field Key)."""
	changes = {}
	for e in jdb["events"].find({"items.field": "Key"}, {"items": 1}):
		for it in e["items"]:
			if it.get("field") == "Key" and it.get("fromString") and it.get("toString") and it["fromString"] != it["toString"]:
				changes[it["fromString"]] = it["toString"]
	return changes


def current_key(key, jira, changes):
	"""The key of the issue in the dataset: the key itself, or where the issue went when it was moved (a chain of moves is followed); None when there is no such issue."""
	for _ in range(10):
		if key in jira:
			return key
		if key not in changes:
			return None
		key = changes[key]
	return None


def main():
	adb, gdb, jdb = main_database(), raw_database("github"), raw_database("jira")
	repos = sys.argv[1:] or sorted(adb["commits"].distinct("repo"))
	if not repos or not adb["issues"].estimated_document_count():
		sys.exit("The collections commits and issues are empty: run s3a, s3c, s3d and s3e first.")
	repo_projects = {d["key"]: d["to"] for d in adb["linksTrackerProject"].find({"platform": "github"}, {"key": 1, "to": 1})}
	jira, bugzilla = {}, {}  # issue key -> issue id; bug id -> (issue, Apache project)
	for d in adb["issues"].find({"source": "jira"}, {"key": 1}):
		jira[d["key"]] = d["_id"]
	for d in adb["issues"].find({"source": "bugzilla"}, {"key": 1, "project": 1}):
		bugzilla[d["key"]] = (d["_id"], d.get("project"))
	changes = key_changes(jdb)
	print("%d Jira issues, %d Bugzilla bugs, %d changes of a Jira key" % (len(jira), len(bugzilla), len(changes)))
	for name in ("linksCommitIssue", "linksCommitPull"):
		for index in ([("repo", 1)], [("from", 1)], [("to", 1)], [("source", 1), ("method", 1)], [("origin", 1)]):
			adb[name].create_index(index)
	total = 0
	for n, repo in enumerate(repos, 1):
		numbers = {}  # GitHub number -> issue or pull request id
		dates = {}  # issue or pull request id -> (created, closed)
		for coll in ("issues", "pulls"):
			for d in adb[coll].find({"source": "github", "tracker": repo} if coll == "issues" else {"tracker": repo}, {"key": 1, "created": 1, "closed": 1}):
				numbers[int(d["key"].rsplit("#", 1)[1])] = d["_id"]
				dates[d["_id"]] = (d.get("created"), d.get("closed"))
		authored = {d["_id"]: d.get("authoredAt") for d in adb["commits"].find({"repo": repo}, {"authoredAt": 1})}
		committed = {}  # commit -> committed date
		links = {}
		repo_project = repo_projects.get(repo)  # the Apache project of the repo
		references = []  # GitHub references: (commit, sha, number, evidence, text of the message)

		def add(commit, sha, target, target_key, source, method, evidence):
			links.setdefault("%s>%s:%s" % (commit, target_key, method), {"from": commit, "to": target, "toKey": target_key, "repo": repo, "sha": sha, "project": repo_project, "source": source,
				"method": method, "evidence": evidence[:80], "origin": origin_of("linksCommit", method)})

		for c in gdb["commits"].find({"repo_name": repo}, {"sha": 1, "message": 1, "committed_date": 1, "authored_date": 1}):
			commit, text = "%s___%s" % (repo, c["sha"]), clean(c.get("message") or "")
			when = c.get("committed_date") or c.get("authored_date")
			if when:
				committed[commit] = datetime.strptime(when[:19], "%Y-%m-%dT%H:%M:%S")
			for m in JIRA.finditer(text):
				key = current_key(m.group(0), jira, changes)
				if key:
					add(commit, c["sha"], jira[key], key, "jira", "message-jira", m.group(0))
			for rx in BUGZILLA:
				for m in rx.finditer(text):
					if m.group(1) in bugzilla and bugzilla[m.group(1)][1] and bugzilla[m.group(1)][1] == repo_project:
						add(commit, c["sha"], bugzilla[m.group(1)][0], m.group(1), "bugzilla", "message-bugzilla", m.group(0))
			for rx in (GITHUB_PREFIX, GITHUB):
				for m in rx.finditer(text):
					if int(m.group(1)) in numbers:
						references.append((commit, c["sha"], int(m.group(1)), m.group(0), text))

		# the GitHub references: not repeated when GitHub recorded the pair; otherwise kept only when the commit and the target belong together
		confirmed = set()
		for name in ("linksCommitIssue", "linksCommitPull"):
			confirmed |= {(d["from"], d["to"]) for d in adb[name].find({"repo": repo, "method": {"$in": RECORDED}}, {"from": 1, "to": 1})}
		open_refs = [r for r in references if (r[0], numbers[r[2]]) not in confirmed]
		titles = {}
		wanted = sorted({r[2] for r in open_refs})
		for coll in ("issues", "pulls"):
			for i in range(0, len(wanted), 1000):
				for d in gdb[coll].find({"repo_name": repo, "number": {"$in": wanted[i:i + 1000]}}, {"number": 1, "title": 1}):
					titles[d["number"]] = d.get("title") or ""
		newer = not_together = 0
		for commit, sha, number, evidence, text in open_refs:
			target = numbers[number]
			created, closed = dates[target]
			when = committed.get(commit)
			if when and created and created > when:  # a reference cannot precede what it refers to
				newer += 1
			elif title_in_message(titles.get(number), text) or near_in_time(authored.get(commit), created, closed):
				add(commit, sha, target, "%s#%d" % (repo, number), "github", "message-github", evidence)
			else:
				not_together += 1
		issue_docs = [dict(_id=i, **d) for i, d in links.items() if not d["to"].startswith("github-pull:")]
		pull_docs = [dict(_id=i, **d) for i, d in links.items() if d["to"].startswith("github-pull:")]
		for name, docs in (("linksCommitIssue", issue_docs), ("linksCommitPull", pull_docs)):
			adb[name].delete_many({"repo": repo, "method": {"$in": METHODS}})
			for i in range(0, len(docs), 5000):
				adb[name].insert_many(docs[i:i + 5000], ordered=False)
		total += len(links)
		print("%d/%d %s: %d message links, %d to issues and %d to pull requests (total %d); GitHub references not repeated: %d recorded, %d newer than the commit, %d without title or date match" % (
			n, len(repos), repo, len(links), len(issue_docs), len(pull_docs), total, len(references) - len(open_refs), newer, not_together))
		sys.stdout.flush()
	print("linksCommitIssue: %d documents; linksCommitPull: %d documents" % (adb["linksCommitIssue"].estimated_document_count(), adb["linksCommitPull"].estimated_document_count()))


if __name__ == "__main__":
	main()
