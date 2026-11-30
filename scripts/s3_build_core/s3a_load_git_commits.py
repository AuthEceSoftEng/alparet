"""
Merges the git history of the clones (step 1, s1g) into the collection commits of the raw database alparet-github, with what the GitHub download does not have: the commit
messages, the parents and the files every commit changed. One streaming pass of git log (-M --raw --numstat) per repo, for the history of the default branch (HEAD), adds to the
document of every commit (the GitHub download keeps only sha, author, committer and date; the _id is the same, "<repo_name>___<sha>"):

    message         the full commit message
    authored_date   the author date (UTC, ISO string like committed_date)
    parent_shas     the hashes of the parents, in order (2 or more: a merge)
    files_changed, additions, deletions   totals over the files of the commit (absent for commits without a diff: merges, empty commits)
    files           [{path, old_path (renames, copies), status (A added, M modified, D deleted, R renamed, C copied, T type change), additions, deletions, binary (true)}]
                    git log -M --raw --numstat; at most 10,000 files, files_truncated is true if there were more (the totals stay exact)
    git_only        true for a commit that the GitHub download did not list (the document is then made from git: author, committer {name, email} without GitHub's user, and the dates)

The fields of the GitHub download are never touched (the downloader writes with $set and keeps these fields too). Only repos whose GitHub download is complete are merged
(lastcrawlcomplete), because the downloader treats an existing commit document as downloaded and would skip fetching the GitHub login of git-only documents; --include-incomplete overrides.
The patches (the code) are not stored here: see s3f (alparet-git.commitCode).

--no-stat leaves out the files and the totals for all repos given; the repos of web sites (data/websiterepos.txt) and apache_superset-site (git cannot compute its diffs in reasonable time)
are always loaded like that. Resumable: a repo that is done is logged in the collection downloads of the main database ("gitCommits/<repo_name>") and skipped; --refresh reloads all.
Needs the clones of s1g (folder ALPARET_CODE_FOLDER, default: alparet-dataset/alparet-github-code next to the alparet folder).

Usage:
    python scripts/s3_build_core/s3a_load_git_commits.py [list of repos | repo_name ...] [--refresh] [--no-stat] [--include-incomplete]
"""
import os
import re
import subprocess
import sys
import tempfile
from concurrent.futures import ThreadPoolExecutor, as_completed
from datetime import datetime, timezone

import pymongo

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))  # the scripts folder, for _common
from _common import DATA_DIR, DEFAULT_CODE_FOLDER, ROOT, main_database, raw_database, setting  # noqa: E402

CODE_FOLDER = setting("ALPARET_CODE_FOLDER", DEFAULT_CODE_FOLDER)
WORKERS = 4
BATCH = 1000
MAX_FILES = 10000
NO_STAT = {"apache_superset-site"}  # git cannot compute the diffs of this repo (a very large generated site) in reasonable time
FORMAT = "%x1e%H%x1f%P%x1f%an%x1f%ae%x1f%aI%x1f%cn%x1f%ce%x1f%cI%x1f%B%x1f"
RAW = re.compile(r":\d+ \d+ [0-9a-f]+ [0-9a-f]+ ([A-Z])\d*\t(.*)$")
UNSET_FILES = {"files_changed": "", "additions": "", "deletions": "", "files": "", "files_truncated": ""}


def website_repos():
	"""The repos of web sites (data/websiterepos.txt): their history is generated pages, whose diffs take hours to compute and say little, so they are loaded without files."""
	path = os.path.join(ROOT, "data", "websiterepos.txt")
	return {l.strip() for l in open(path, encoding="utf-8") if l.strip() and not l.startswith("#")} if os.path.exists(path) else set()


WEBSITES = website_repos()


def date(s):
	return datetime.fromisoformat(s).astimezone(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def parse_files(rest):
	"""The files of a commit from the text after the message: the --raw lines (status and paths), then the --numstat lines (changed lines), in the same order."""
	raw, num = [], []
	for line in rest.split("\n"):
		if line.startswith(":"):
			m = RAW.match(line)
			if m:
				raw.append((m.group(1), m.group(2).split("\t")))
		elif line.count("\t") >= 2 and line[0] in "0123456789-":
			num.append(line.split("\t", 2))
	files = []
	for i, (status, paths) in enumerate(raw):
		added, deleted = (num[i][0], num[i][1]) if i < len(num) else ("0", "0")
		f = dict(path=paths[-1], status=status, additions=0 if added == "-" else int(added), deletions=0 if deleted == "-" else int(deleted))
		if len(paths) > 1:
			f["old_path"] = paths[0]
		if added == "-":
			f["binary"] = True
		files.append(f)
	return files


def read_commits(repo, stat=True):
	"""Generator of (sha, fields) of one clone, streamed so that repos of any size can be read; fields has the git data and base, the document of a git-only commit."""
	path = os.path.join(CODE_FOLDER, repo, "sourcecode")
	cmd = ["git", "-c", "core.quotepath=off", "-C", path, "log", "--format=" + FORMAT] + (["-M", "--raw", "--numstat"] if stat else [])
	errors = tempfile.TemporaryFile()  # not a pipe: git writes warnings (e.g. skipped rename detection) while we read stdout, and a full pipe would block it forever
	p = subprocess.Popen(cmd, stdout=subprocess.PIPE, stderr=errors)
	buffer = []

	def finish():
		f = "".join(buffer).split("\x1f")
		if len(f) < 10:
			return None
		git = dict(message=f[8].rstrip(), authored_date=date(f[4]), parent_shas=f[1].split())
		files = parse_files(f[9]) if stat else []
		unset = dict(UNSET_FILES)
		if files:
			git.update(files_changed=len(files), additions=sum(x["additions"] for x in files), deletions=sum(x["deletions"] for x in files), files=files[:MAX_FILES])
			if len(files) > MAX_FILES:
				git["files_truncated"] = True
				unset.pop("files_truncated")
			for k in git:
				unset.pop(k, None)
		base = dict(repo_name=repo, sha=f[0], author=dict(name=f[2], email=f[3]), committer=dict(name=f[5], email=f[6]), committed_date=date(f[7]), git_only=True)
		return f[0], git, unset, base
	try:
		for line in p.stdout:
			text = line.decode("utf-8", errors="replace")
			if text.startswith("\x1e"):
				if buffer:
					result = finish()
					if result:
						yield result
				buffer = [text[1:]]
			else:
				buffer.append(text)
		if buffer:
			result = finish()
			if result:
				yield result
	finally:
		p.stdout.close()
		errors.seek(0)
		error = errors.read().decode("utf-8", errors="replace").strip()[-300:]
		errors.close()
		if p.wait() and "does not have any commits" not in error:  # an empty repo has no commits, which is fine
			raise RuntimeError(error[:200] or "git log failed")


def merge_repo(commits, repo, stat):
	"""Adds the git data to the documents of the commits of one repo (and creates the documents of the commits GitHub did not list); returns (commits, with files, git only)."""
	stat = stat and repo not in NO_STAT and repo not in WEBSITES
	ops, n, with_files = [], 0, 0
	before = commits.count_documents({"repo_name": repo, "git_only": True})
	for sha, git, unset, base in read_commits(repo, stat):
		update = {"$set": git, "$setOnInsert": base}
		if unset:
			update["$unset"] = unset
		ops.append(pymongo.UpdateOne({"_id": "%s___%s" % (repo, sha)}, update, upsert=True))
		n += 1
		with_files += "files" in git
		if len(ops) >= BATCH:
			commits.bulk_write(ops, ordered=False)
			ops = []
	if ops:
		commits.bulk_write(ops, ordered=False)
	return n, with_files, commits.count_documents({"repo_name": repo, "git_only": True}) - before


def main():
	args = [a for a in sys.argv[1:] if not a.startswith("--")]
	refresh = "--refresh" in sys.argv
	stat = "--no-stat" not in sys.argv
	if args and os.path.exists(args[0]):
		repos = ["apache_" + l.strip().split(";")[0].split("/")[-1] for l in open(args[0], encoding="utf-8") if l.strip()]
	elif args:
		repos = args
	else:
		repos = ["apache_" + l.strip().split(";")[0].split("/")[-1] for l in open(os.path.join(DATA_DIR, "githubrepos.txt"), encoding="utf-8") if l.strip()]
	adb, gdb = main_database(), raw_database("github")
	commits = gdb["commits"]
	complete = {d["repo_name"] for d in gdb["repos"].find({"lastcrawlcomplete": True}, {"repo_name": 1})}
	done = {d["_id"].split("/", 1)[1] for d in adb["downloads"].find({"_id": re.compile("^gitCommits/"), "status": 200, "target": "alparet-github.commits"}, {"_id": 1})}
	todo = [r for r in repos if (refresh or r not in done) and (r in complete or "--include-incomplete" in sys.argv)]
	waiting = [r for r in repos if r not in complete and "--include-incomplete" not in sys.argv]
	commits.create_index([("repo_name", 1), ("files.path", 1)])
	print("%d repos in the list, %d to merge, %d wait for their GitHub download to complete" % (len(repos), len(todo), len(waiting)))
	runnable = [r for r in todo if os.path.isdir(os.path.join(CODE_FOLDER, r, "sourcecode"))]
	for r in todo:
		if r not in runnable:
			print("no clone for", r)
	total = [0, 0, 0]
	with ThreadPoolExecutor(WORKERS) as pool:
		futures = {pool.submit(merge_repo, commits, r, stat): r for r in runnable}
		for i, fut in enumerate(as_completed(futures), 1):
			repo = futures[fut]
			try:
				n, with_files, git_only = fut.result()
			except Exception as e:  # e.g. a clone that cannot be read: not marked as done, retried by the next run
				print("git failed for %s: %s" % (repo, e))
				adb["downloads"].replace_one({"_id": "gitCommits/" + repo}, {"_id": "gitCommits/" + repo, "status": 500, "fetched": datetime.utcnow(), "error": str(e)[:200]}, upsert=True)
				continue
			adb["downloads"].replace_one({"_id": "gitCommits/" + repo}, {"_id": "gitCommits/" + repo, "status": 200, "target": "alparet-github.commits", "fetched": datetime.utcnow(), "stat": stat,
				"counts": {"commits": n, "withFiles": with_files, "gitOnly": git_only}}, upsert=True)
			total = [total[0] + n, total[1] + with_files, total[2] + git_only]
			print("%d/%d %s: %d commits (%d with files, %d not listed by GitHub) (total %d, %d, %d)" % (i, len(futures), repo, n, with_files, git_only, *total))
			sys.stdout.flush()
	print("alparet-github.commits: %d documents" % commits.estimated_document_count())


if __name__ == "__main__":
	main()
