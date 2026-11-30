"""
Loads ALPARET project packages (folders or .zip files made by export_project.py) into MongoDB. It creates the databases if they do not exist
(alparet, alparet-jira, alparet-bugzilla, alparet-github, alparet-git; with --prefix X: Xalparet, ...), imports every file, creates the indexes and can be run
again with more packages: the packages of different projects do not overlap, and the few collections they share (users, people, identities, account
links, project boards) are merged. Only pymongo is needed.

You choose which databases to load with --databases (default: all that the packages have). Each database stands on its own as a data source (see the website for what each one needs from
the others), and a later run can add databases for a project that was loaded before; a project is skipped only if all the databases asked for were loaded already.
A package exported with --code has code/<owner>_<repo>.bundle, which `git clone <bundle>` turns into a repository; the importer ignores it.

Usage:
    python import_projects.py PACKAGE [PACKAGE ...] [--projects zookeeper ...] [--databases alparet github ...] [--uri mongodb://localhost:27017/] [--prefix test-] [--no-verify] [--force]
PACKAGE is a package folder, a .zip (which can hold any number of projects, like the zips of the deposit: one per database), or a folder that contains several packages. --projects loads only
these projects. --databases takes alparet, jira, bugzilla, github, git (or the full names). --force allows loading
into databases that already exist but were not created by this script (otherwise it refuses, so that an existing installation is never touched by accident).
"""
import argparse
import gzip
import hashlib
import json
import os
import shutil
import sys
import tempfile
import zipfile
from collections import Counter
from datetime import datetime

import pymongo
from bson import json_util
from pymongo.errors import BulkWriteError

DATABASES = ["alparet", "alparet-jira", "alparet-bugzilla", "alparet-github", "alparet-git"]
BATCH = 5000
USER_COLLECTIONS = ("alparet-jira.users", "alparet-bugzilla.users")


def sha256(path):
	h = hashlib.sha256()
	with open(path, "rb") as f:
		for block in iter(lambda: f.read(1 << 20), b""):
			h.update(block)
	return h.hexdigest()


def iter_packages(path, temp, projects=None):
	"""Yields the package folders of a path one at a time: the folder itself, the folders below it that have a manifest, or the packages inside a zip. A zip can hold any number
	of packages (one folder per project, each with its manifest.json); they are unzipped one at a time for the time of the import and removed afterwards, so the disk never
	holds more than one project of it. With projects (a set of ids) the other packages are not even unzipped."""
	if path.lower().endswith(".zip"):
		with zipfile.ZipFile(path) as z:
			for member in sorted(n for n in z.namelist() if n.split("/")[-1] == "manifest.json"):
				prefix = member[:-len("manifest.json")]
				if projects is not None and json.loads(z.read(member).decode("utf-8"))["project"] not in projects:
					continue
				target = tempfile.mkdtemp(dir=temp)
				try:
					for name in z.namelist():
						if name.startswith(prefix) and not name.endswith("/"):
							z.extract(name, target)
					yield os.path.join(target, prefix.rstrip("/"))
				finally:
					shutil.rmtree(target, ignore_errors=True)
	elif os.path.exists(os.path.join(path, "manifest.json")):
		if projects is None or json.load(open(os.path.join(path, "manifest.json"), encoding="utf-8"))["project"] in projects:
			yield path
	else:
		for name in sorted(os.listdir(path)):
			sub = os.path.join(path, name)
			if os.path.isdir(sub) or name.lower().endswith(".zip"):
				yield from iter_packages(sub, temp, projects)


def lines(path):
	with gzip.open(path, "rt", encoding="utf-8") as f:
		for line in f:
			if line.strip():
				yield json_util.loads(line)


def merge_identity(old, new):
	old["accounts"] = sorted({(a["system"], a["id"]) for a in old["accounts"]} | {(a["system"], a["id"]) for a in new["accounts"]})
	old["accounts"] = [dict(system=s, id=i) for s, i in old["accounts"]]
	old["emails"] = sorted(set(old.get("emails", [])) | set(new.get("emails", [])))
	old["systems"] = sorted(set(old.get("systems", [])) | set(new.get("systems", [])))
	old["apacheId"] = old.get("apacheId") or new.get("apacheId")
	old["isBot"] = bool(old.get("isBot") or new.get("isBot"))
	old["botEvidence"] = sorted(set(old.get("botEvidence", [])) | set(new.get("botEvidence", [])))
	a, b = old.get("activity") or {}, new.get("activity") or {}
	by = Counter(a.get("bySystem") or {})
	by.update(b.get("bySystem") or {})
	firsts = [d for d in (a.get("firstActivity"), b.get("firstActivity")) if d]
	lasts = [d for d in (a.get("lastActivity"), b.get("lastActivity")) if d]
	old["activity"] = dict(projects=sorted(set(a.get("projects", [])) | set(b.get("projects", []))), issues=a.get("issues", 0) + b.get("issues", 0), pulls=a.get("pulls", 0) + b.get("pulls", 0),
		commits=a.get("commits", 0) + b.get("commits", 0), bySystem=dict(by), firstActivity=min(firsts) if firsts else None, lastActivity=max(lasts) if lasts else None)
	return old


def load_file(coll, name, docs, shared):
	"""Writes the documents of one file; returns (written, skipped)."""
	written = skipped = 0
	batch = []

	def flush():
		nonlocal written, skipped, batch
		if not batch:
			return
		if name in USER_COLLECTIONS:
			ops = []
			for d in batch:
				projects = d.pop("projectname", [])
				_id = d.pop("_id")
				ops.append(pymongo.UpdateOne({"_id": _id}, {"$setOnInsert": d, "$addToSet": {"projectname": {"$each": projects}}}, upsert=True))
			coll.bulk_write(ops, ordered=False)
			written += len(batch)
		elif name == "alparet.identities":
			existing = {d["_id"]: d for d in coll.find({"_id": {"$in": [d["_id"] for d in batch]}})}
			ops = [pymongo.ReplaceOne({"_id": d["_id"]}, merge_identity(existing[d["_id"]], d) if d["_id"] in existing else d, upsert=True) for d in batch]
			coll.bulk_write(ops, ordered=False)
			written += len(batch)
		elif shared:
			coll.bulk_write([pymongo.ReplaceOne({"_id": d["_id"]}, d, upsert=True) for d in batch], ordered=False)
			written += len(batch)
		else:
			try:
				coll.insert_many(batch, ordered=False)
				written += len(batch)
			except BulkWriteError as e:
				duplicates = sum(1 for x in e.details["writeErrors"] if x["code"] == 11000)
				if duplicates != len(e.details["writeErrors"]):
					raise
				skipped += duplicates
				written += len(batch) - duplicates
		batch = []
	for d in docs:
		batch.append(d)
		if len(batch) >= BATCH:
			flush()
	flush()
	return written, skipped


def main():
	p = argparse.ArgumentParser(description="Loads ALPARET project packages into MongoDB.")
	p.add_argument("packages", nargs="+", help="package folders, .zip files, or folders that contain packages")
	p.add_argument("--uri", default="mongodb://localhost:27017/")
	p.add_argument("--prefix", default="", help="prefix of the four database names (e.g. test-)")
	p.add_argument("--no-verify", action="store_true", help="skip the check of the file sizes and checksums against the manifest")
	p.add_argument("--projects", nargs="+", help="load only these projects (ids such as zookeeper); default: every project in the packages")
	p.add_argument("--databases", nargs="+", help="load only these databases: alparet, jira, bugzilla, github, git (or the full names); default: all in the packages")
	p.add_argument("--force", action="store_true", help="load even into existing databases that were not created by this script")
	args = p.parse_args()

	alias = {n.replace("alparet-", ""): n for n in DATABASES}
	alias["alparet"] = "alparet"
	wanted = None
	if args.databases:
		wanted = {alias.get(x, x) for x in args.databases}
		if wanted - set(DATABASES):
			sys.exit("Unknown database: %s (choose from %s)" % (", ".join(sorted(wanted - set(DATABASES))), ", ".join(DATABASES)))
	client = pymongo.MongoClient(args.uri)
	dbs = {name: client[args.prefix + name] for name in DATABASES}
	marker = dbs["alparet"]["_imports"]
	existing = [n for n in DATABASES if dbs[n].list_collection_names()]
	if existing and "_imports" not in dbs["alparet"].list_collection_names() and not args.force:
		sys.exit("The databases %s already exist and were not created by this script. Use --prefix to load into new databases, or --force." % ", ".join(args.prefix + n for n in existing))
	temp = tempfile.mkdtemp()

	def all_packages():
		for path in args.packages:
			yield from iter_packages(path, temp, set(args.projects) if args.projects else None)
	indexes = {}
	found = 0
	for folder in all_packages():
		found += 1
		manifest = json.load(open(os.path.join(folder, "manifest.json"), encoding="utf-8"))
		project = manifest["project"]
		present = {f["database"] for f in manifest["files"]}
		done = marker.find_one({"_id": project})
		loaded = set(done.get("databases") or present) if done else set()
		todo = ((wanted or present) & present) - loaded
		if not todo:
			print("%s: %s" % (project, "not asked for (%s), skipped" % ", ".join(sorted(present)) if wanted is not None and not (wanted & present) else "already imported, skipped"))
			continue
		files = [f for f in manifest["files"] if f["database"] in todo]
		if not args.no_verify:
			for f in files + [c for c in manifest["code"] if os.path.exists(os.path.join(folder, c["file"]))]:  # the git bundles are optional
				path = os.path.join(folder, f["file"])
				if not os.path.exists(path) or os.path.getsize(path) != f["bytes"] or sha256(path) != f["sha256"]:
					sys.exit("%s: %s is missing or does not match the manifest" % (project, f["file"]))
		print("%s: %s" % (project, ", ".join(sorted(todo))))
		total = 0
		for f in files:
			name = f["database"] + "." + f["collection"]
			written, skipped = load_file(dbs[f["database"]][f["collection"]], name, lines(os.path.join(folder, f["file"])), name in manifest["sharedCollections"])
			total += written
			if skipped:
				print("  %s: %d documents were already there" % (name, skipped))
		for name, specs in manifest["indexes"].items():
			if name.split(".", 1)[0] in todo:
				indexes[name] = specs
		marker.update_one({"_id": project}, {"$set": {"imported": datetime.utcnow(), "created": manifest.get("created"), "formatVersion": manifest.get("formatVersion")}, "$inc": {"documents": total},
			"$addToSet": {"databases": {"$each": sorted(todo)}}}, upsert=True)
		print("  %d documents imported" % total)
		sys.stdout.flush()
	if not found:
		sys.exit("No package found%s." % (" for the projects asked for" if args.projects else ""))
	for name, specs in indexes.items():
		database, collection = name.split(".", 1)
		for spec in specs:
			dbs[database][collection].create_index([tuple(k) for k in spec["keys"]], unique=spec.get("unique", False))
	for n in DATABASES:
		collections = [c for c in dbs[n].list_collection_names() if not c.startswith("_")]
		print("%-18s %2d collections, %d documents" % (args.prefix + n, len(collections), sum(dbs[n][c].estimated_document_count() for c in collections)))
	print("projects loaded:", sorted(d["_id"] for d in marker.find()))


if __name__ == "__main__":
	main()
