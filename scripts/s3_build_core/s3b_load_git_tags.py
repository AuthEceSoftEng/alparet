"""
Loads the tags of the git clones into the collection tags of the raw database alparet-github: one document per tag, with the commit it points to. A tag is a git reference, not a
GitHub release: only some tags have a release (collection releases of the same database, which joins by repo_name and tag_name; releases.tag_commit is tags.sha), and the release
catalog of the Apache projects (collection releases of the main database) can be tied to the commits through the tags. Only tags are loaded (branches of a clone are not part of the dataset).

    _id           "<repo_name>___<tag>"
    repo_name, name   repo_name (<owner>_<repo>) and the tag name
    annotated     true for an annotated tag (a tag object with a tagger, date and message), false for a lightweight tag
    sha           the commit the tag points to (peeled for an annotated tag); its document in commits has _id "<repo_name>___<sha>"
    in_history    true if the commit is in the default-branch history that commits holds (release branches may not be)
    date          UTC date of the tag (annotated) or of the commit (lightweight), ISO string
    tagger        {name, email} of an annotated tag
    subject       the first line of the tag message (annotated) or of the commit message (lightweight)

Only repos that s3a has merged (in_history needs their commits). Resumable like s3a (collection downloads of the main database, "gitRefs/<repo_name>"); --refresh reloads all.

Usage:
    python scripts/s3_build_core/s3b_load_git_tags.py [list of repos | repo_name ...] [--refresh]
"""
import os
import re
import subprocess
import sys
from datetime import datetime, timezone

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))  # the scripts folder, for _common
from _common import DATA_DIR, DEFAULT_CODE_FOLDER, main_database, raw_database, setting  # noqa: E402

CODE_FOLDER = setting("ALPARET_CODE_FOLDER", DEFAULT_CODE_FOLDER)
FORMAT = "%(refname:short)%1f%(objecttype)%1f%(objectname)%1f%(*objectname)%1f%(*objecttype)%1f%(creatordate:iso-strict)%1f%(taggername)%1f%(taggeremail)%1f%(subject)"


def date(s):
	try:
		return datetime.fromisoformat(s).astimezone(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
	except ValueError:
		return None


def read_tags(repo):
	path = os.path.join(CODE_FOLDER, repo, "sourcecode")
	out = subprocess.run(["git", "-c", "core.quotepath=off", "-C", path, "for-each-ref", "refs/tags", "--format=" + FORMAT], capture_output=True, check=True).stdout
	tags = []
	for line in out.decode("utf-8", errors="replace").split("\n"):
		f = line.split("\x1f")
		if len(f) < 9:
			continue
		name, kind, sha, peeled, peeled_kind, when, tagger, email, subject = f[:9]
		if kind == "tag":  # annotated: the commit is what it points to
			if peeled_kind != "commit":
				continue
			sha = peeled
		elif kind != "commit":
			continue
		tags.append(dict(name=name, annotated=kind == "tag", sha=sha, date=date(when), subject=subject, tagger=dict(name=tagger, email=email.strip("<>")) if kind == "tag" else None))
	return tags


def main():
	args = [a for a in sys.argv[1:] if not a.startswith("--")]
	refresh = "--refresh" in sys.argv
	if args and os.path.exists(args[0]):
		repos = ["apache_" + l.strip().split(";")[0].split("/")[-1] for l in open(args[0], encoding="utf-8") if l.strip()]
	elif args:
		repos = args
	else:
		repos = ["apache_" + l.strip().split(";")[0].split("/")[-1] for l in open(os.path.join(DATA_DIR, "githubrepos.txt"), encoding="utf-8") if l.strip()]
	adb, gdb = main_database(), raw_database("github")
	merged = {d["_id"].split("/", 1)[1] for d in adb["downloads"].find({"_id": re.compile("^gitCommits/"), "status": 200, "target": "alparet-github.commits"}, {"_id": 1})}
	done = {d["_id"].split("/", 1)[1] for d in adb["downloads"].find({"_id": re.compile("^gitRefs/"), "status": 200, "target": "alparet-github.tags"}, {"_id": 1})}
	gdb["tags"].create_index("repo_name")
	gdb["tags"].create_index("sha")
	total = 0
	todo = [r for r in repos if r in merged and (refresh or r not in done)]
	print("%d repos in the list, %d to load (%d not merged by s3a yet)" % (len(repos), len(todo), sum(1 for r in repos if r not in merged)))
	for i, repo in enumerate(todo, 1):
		if not os.path.isdir(os.path.join(CODE_FOLDER, repo, "sourcecode")):
			print("no clone for", repo)
			continue
		try:
			tags = read_tags(repo)
		except subprocess.CalledProcessError as e:
			print("git failed for %s: %s" % (repo, e.stderr.decode("utf-8", errors="replace").strip()[:200]))
			continue
		history = set()
		if tags:
			history = {d["sha"] for d in gdb["commits"].find({"repo_name": repo, "sha": {"$in": [t["sha"] for t in tags]}}, {"sha": 1})}
		docs = [dict(t, _id="%s___%s" % (repo, t["name"]), repo_name=repo, in_history=t["sha"] in history) for t in tags]
		gdb["tags"].delete_many({"repo_name": repo})
		if docs:
			gdb["tags"].insert_many(docs, ordered=False)
		adb["downloads"].replace_one({"_id": "gitRefs/" + repo}, {"_id": "gitRefs/" + repo, "status": 200, "target": "alparet-github.tags", "fetched": datetime.utcnow(), "counts": {"tags": len(docs)}}, upsert=True)
		total += len(docs)
		if docs:
			print("%d/%d %s: %d tags (total %d)" % (i, len(todo), repo, len(docs), total))
			sys.stdout.flush()
	print("tags: %d documents" % gdb["tags"].estimated_document_count())


if __name__ == "__main__":
	main()
