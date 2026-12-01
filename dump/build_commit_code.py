"""
Builds the collection commitCode next to gitCommits: the patch (unified diff) of every commit, read from the git repositories. The dataset has the commit metadata
(messages, parents, the files every commit changed with their added and deleted lines) and, in the database alparet-git, the patches built with the default policy below. This script
builds the same collection from clones that you make yourself, for example with another policy (--source-only, --all) or for repos that were left out. Only pymongo and git are needed.

    alparet-git.commitCode   _id = the id of the commit in the collection commits ("<owner>_<repo>___<sha>"), repo_name, sha, patch (the unified diff, empty for merges),
                 patch_bytes (its size before filtering), omitted_files (files whose diff was left out), truncated (true if the diff of some file or of the commit was cut)
                 It goes to its own database (alparet-git) so that it can be left out: the commits themselves are read from the collection commits of the main database.

Policy (what goes into patch), so that the collection stays a manageable size:
  default       leaves out the repos of web sites and documentation sites (the list websiterepos.txt next to this script: their history is generated pages), and the
                diffs of generated, minified, lock and vendored files (a one-line note says so); the diff of a file is cut at --max-file-kb (100) and of a commit at --max-commit-mb (4)
  --source-only keeps only the diffs of source code and documentation files (leaves out data and web assets: json, xml, yaml, html, css, svg, csv, ...)
  --all         everything: web site repos, generated files, no cut per file (a commit is still cut at --max-commit-mb)

Clones: the repo <owner>_<repo> is looked for in the folder given with --clones as <owner>_<repo>/sourcecode, <owner>_<repo> or <owner>_<repo>.git; with --clone missing
repositories are cloned (as bare clones, full history) from https://github.com/<owner>/<repo>.git. A repo is skipped if it was built with the same policy already (--refresh rebuilds).

Usage:
    python build_commit_code.py --clones DIR [--clone] [--project zookeeper ...] [--repo apache_zookeeper ...] [--skip-repo apache_camel-karavan ...] [--source-only | --all]
                                [--prefix test-] [--database NAME] [--code-database NAME] [--uri mongodb://localhost:27017/] [--max-file-kb 100] [--max-commit-mb 4] [--refresh]

Example (a project in databases that were restored from the archives of the deposit):
    python build_commit_code.py --clones clones --clone --project zookeeper
    mongosh --eval 'db.getSiblingDB("alparet-git").commitCode.findOne({ repo_name: "apache_zookeeper" }, { patch: 1 })'
"""
import argparse
import os
import re
import subprocess
import sys
from datetime import datetime

import pymongo

HERE = os.path.dirname(os.path.abspath(__file__))
BATCH_BYTES = 8 * 1024 * 1024
GENERATED = re.compile(r"(\.min\.(js|css)$|\.map$|(^|/)(package-lock\.json|yarn\.lock|pnpm-lock\.yaml|Cargo\.lock|go\.sum|poetry\.lock|Gemfile\.lock|composer\.lock)$|(^|/)(node_modules|vendor|dist|build|target|third[_-]party|\.yarn)/|\.bundle\.|\.chunk\.|-bundle\.|\.pb\.go$|_pb2\.py$)")
DATA = re.compile(r"\.(json|csv|tsv|sql|html?|css|scss|less|svg|xml|ya?ml|txt|log|dat|ipynb|properties|rdf|ttl|ldif|po|pot|woff2?|ttf|eot)$", re.I)
DIFF = re.compile(r"diff --git a/(.*) b/(.*)$")


def find_clone(folder, repo):
	for sub in (os.path.join(repo, "sourcecode"), repo, repo + ".git"):
		path = os.path.join(folder, sub)
		if os.path.isdir(path):
			return path
	return None


def clone(folder, repo):
	owner, _, name = repo.partition("_")
	target = os.path.join(folder, repo + ".git")
	url = "https://github.com/%s/%s.git" % (owner, name)
	print("  cloning %s ..." % url)
	sys.stdout.flush()
	result = subprocess.run(["git", "clone", "--bare", "--quiet", url, target], capture_output=True)
	if result.returncode:
		print("  clone failed: %s" % result.stderr.decode("utf-8", errors="replace").strip()[:200])
		return None
	return target


def website_repos():
	# next to this script in the deposit, else in data/ of the repository
	paths = [os.path.join(HERE, "websiterepos.txt"), os.path.join(os.path.dirname(HERE), "data", "websiterepos.txt")]
	path = next((p for p in paths if os.path.exists(p)), None)
	if path is None:
		return set()
	return {l.strip() for l in open(path, encoding="utf-8") if l.strip() and not l.startswith("#")}


def omitted_reason(path, mode):
	"""Why the diff of a file is left out under the policy, or None."""
	if mode == "all":
		return None
	if GENERATED.search(path):
		return "generated or vendored file"
	if mode == "source-only" and DATA.search(path):
		return "data or web asset"
	return None


def patches(path, wanted, mode, max_file, max_commit):
	"""Yields (sha, patch, size before filtering, omitted files, truncated) for every commit of the history that is in wanted."""
	cmd = ["git", "-c", "core.quotepath=off", "-C", path, "log", "-p", "-M", "--no-color", "--format=%x1e%H"]
	p = subprocess.Popen(cmd, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL)  # stderr is not read: a full pipe would block git
	sha, parts, size, kept, section, omitted, truncated, skipping, marked, commit_marked = None, [], 0, 0, 0, 0, False, False, False, False

	def finish():
		patch = "".join(parts).strip("\n")
		too_long = len(patch) > 12 * 1024 * 1024  # cannot happen with the caps; MongoDB documents are limited to 16 MB
		return sha, patch[:12 * 1024 * 1024], size, omitted, truncated or too_long
	try:
		for line in p.stdout:
			text = line.decode("utf-8", errors="replace")
			if text.startswith("\x1e"):
				if sha is not None and sha in wanted:
					yield finish()
				sha, parts, size, kept, section, omitted, truncated, skipping, marked, commit_marked = text[1:].strip(), [], 0, 0, 0, 0, False, False, False, False
				continue
			size += len(text)
			if text.startswith("diff --git"):
				section, skipping, marked = 0, False, False
				m = DIFF.match(text.rstrip("\n"))
				reason = omitted_reason(m.group(2) if m else "", mode)
				if reason:
					skipping = True
					omitted += 1
					parts.append(text)
					parts.append("[... diff omitted: %s ...]\n" % reason)
			if skipping:
				continue
			section += len(text)
			if kept > max_commit:  # the commit is too long: one note, then the rest is dropped
				if not commit_marked:
					parts.append("[... rest of the commit omitted: too long ...]\n")
					commit_marked = True
				truncated = True
				continue
			if mode != "all" and section > max_file:  # the diff of this file is too long: one note per file
				if not marked:
					parts.append("[... diff truncated ...]\n")
					marked = True
				truncated = True
				continue
			kept += len(text)
			parts.append(text)
		if sha is not None and sha in wanted:
			yield finish()
	finally:
		p.stdout.close()
		p.wait()


def main():
	a = argparse.ArgumentParser(description="Builds the collection commitCode (patches of the commits) from git repositories.")
	a.add_argument("--clones", required=True, help="folder with the git repositories (<owner>_<repo>/sourcecode, <owner>_<repo> or <owner>_<repo>.git)")
	a.add_argument("--clone", action="store_true", help="clone the repositories that are not in the folder")
	a.add_argument("--project", nargs="*", default=[], help="only the repos of these projects")
	a.add_argument("--repo", nargs="*", default=[], help="only these repos (<owner>_<repo>)")
	a.add_argument("--skip-repo", nargs="*", default=[], help="leave these repos out as well")
	a.add_argument("--source-only", action="store_true", help="only the diffs of source code and documentation files")
	a.add_argument("--all", action="store_true", help="everything: web site repos, generated files, no cut per file")
	a.add_argument("--uri", default="mongodb://localhost:27017/")
	a.add_argument("--prefix", default="", help="prefix of the database names, if they were restored under another name")
	a.add_argument("--database", help="name of the main database with the commits (default: <prefix>alparet)")
	a.add_argument("--code-database", help="name of the database that receives commitCode (default: <prefix>alparet-git)")
	a.add_argument("--max-file-kb", type=int, default=100, help="longest diff kept per file (default 100 KB)")
	a.add_argument("--max-commit-mb", type=int, default=4, help="longest diff kept per commit (default 4 MB, below the document limit of MongoDB)")
	a.add_argument("--refresh", action="store_true", help="rebuild repos that were built already")
	args = a.parse_args()
	if args.all and args.source_only:
		sys.exit("Use either --all or --source-only.")
	mode = "all" if args.all else "source-only" if args.source_only else "default"

	client = pymongo.MongoClient(args.uri)
	main_db = client[args.database or args.prefix + "alparet"]
	out = client[args.code_database or args.prefix + "alparet-git"]
	source = "commits" if main_db["commits"].estimated_document_count() else "gitCommits"  # the thin commits of the main database (older builds: gitCommits)
	if not main_db[source].estimated_document_count():
		sys.exit("The collection commits is empty: restore the archives of the deposit first (mongorestore).")
	query = {}
	if args.project:
		query["project"] = {"$in": args.project}
	if args.repo:
		query["repo"] = {"$in": args.repo}
	sites = set() if mode == "all" else website_repos()
	all_repos = sorted(r for r in main_db[source].distinct("repo", query) if r not in args.skip_repo)
	repos = [r for r in all_repos if r not in sites]
	done = {d["_id"] for d in out["_commitCodeRepos"].find({"policy": mode})}
	out["commitCode"].create_index("repo_name")
	out["commitCode"].create_index("sha")
	os.makedirs(args.clones, exist_ok=True)
	max_file, max_commit = args.max_file_kb * 1024, args.max_commit_mb * 1024 * 1024
	print("policy %s: %d repos (%d website repos left out), commits from %s.%s, patches to %s.commitCode" % (mode, len(repos), len(all_repos) - len(repos), main_db.name, source, out.name))
	for i, repo in enumerate(repos, 1):
		if repo in done and not args.refresh:
			print("%d/%d %s: built already" % (i, len(repos), repo))
			continue
		path = find_clone(args.clones, repo) or (clone(args.clones, repo) if args.clone else None)
		if not path:
			print("%d/%d %s: no clone (use --clone or put it in %s)" % (i, len(repos), repo, args.clones))
			continue
		wanted = {d["sha"] for d in main_db[source].find({"repo": repo}, {"sha": 1})}
		out["_commitCodeRepos"].delete_one({"_id": repo})
		out["commitCode"].delete_many({"repo_name": repo})
		batch, size, count, cut, left_out = [], 0, 0, 0, 0
		for sha, patch, original, omitted, truncated in patches(path, wanted, mode, max_file, max_commit):
			batch.append(dict(_id="%s___%s" % (repo, sha), repo_name=repo, sha=sha, patch=patch, patch_bytes=original, omitted_files=omitted, truncated=truncated))
			size += len(patch)
			count += 1
			cut += truncated
			left_out += omitted
			if size >= BATCH_BYTES or len(batch) >= 2000:
				out["commitCode"].insert_many(batch, ordered=False)
				batch, size = [], 0
		if batch:
			out["commitCode"].insert_many(batch, ordered=False)
		out["_commitCodeRepos"].replace_one({"_id": repo}, {"_id": repo, "policy": mode, "commits": count, "truncated": cut, "omitted_files": left_out, "built": datetime.utcnow()}, upsert=True)
		print("%d/%d %s: %d of %d commits, %d diffs left out, %d commits cut" % (i, len(repos), repo, count, len(wanted), left_out, cut))
		sys.stdout.flush()
	print("commitCode: %d documents" % out["commitCode"].estimated_document_count())


if __name__ == "__main__":
	main()
