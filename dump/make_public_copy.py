"""
Copies the ALPARET databases into a second MongoDB server, collection by collection, and replaces the names and emails of persons by one username per person on the way
(pseudonymize.py): the copy is what is published. The databases that are read are never changed. The patches (alparet-git) are copied as they are.

The copy is then written to one archive per database with mongodump, which anyone can restore with mongorestore:

    mongodump --uri mongodb://localhost:27018 --db alparet-jira --archive=alparet-jira.archive.gz --gzip
    mongorestore --gzip --archive=alparet-jira.archive.gz

Collections whose name starts with "_" (bookkeeping of the scripts) and the crawl log `downloads` are not copied. Indexes are copied after the documents.
A collection that is already in the target is not copied again (--drop replaces it); to use several processes, give each its own --database and --collections.

Usage:
    python dump/make_public_copy.py [--target mongodb://localhost:27018/] [--database NAME ...] [--collections NAME ...] [--drop]
"""
import argparse
import os
import sys
import time

import pymongo
from pymongo.errors import BulkWriteError
from bson.codec_options import CodecOptions
from bson.raw_bson import RawBSONDocument

sys.path.insert(0, os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "scripts"))  # the scripts folder of alparet, for _common
from _common import main_database, raw_database, setting  # noqa: E402
from pseudonymize import Pseudonymizer  # noqa: E402

DATABASES = ["alparet", "alparet-jira", "alparet-bugzilla", "alparet-github", "alparet-git"]
NOT_COPIED = {"downloads"}
BATCH = 500
RAW_BATCH = 200


def merge(target, doc):
	"""Two accounts of one person can get the same id once their names are replaced by the username: the second document is merged into the first (lists are united)."""
	new = target.find_one({"_id": doc["_id"]})
	for key, value in doc.items():
		if key not in new:
			new[key] = value
		elif isinstance(value, list) and isinstance(new[key], list):
			new[key] = new[key] + [x for x in value if x not in new[key]]
	target.replace_one({"_id": doc["_id"]}, new)


def insert(target, batch):
	"""Inserts a batch; returns how many documents were merged into another one (same _id)."""
	try:
		target.insert_many(batch, ordered=False)
		return 0
	except BulkWriteError as e:
		errors = e.details["writeErrors"]
		if any(x["code"] != 11000 for x in errors):
			raise
		for x in errors:
			merge(target, batch[x["index"]])
		return len(errors)


def copy_collection(source, target, pseudonyms, database, name, drop):
	if target.estimated_document_count():
		if not drop:
			print("%s.%s: already in the target, skipped" % (database, name), flush=True)
			return
		target.drop()
	started = time.time()
	raw = database == "alparet-git" and name == "commitCode"  # the patches are not changed: copied as raw bson, without decoding
	src = source.with_options(codec_options=CodecOptions(document_class=RawBSONDocument)) if raw else source
	cursor = src.find({}, no_cursor_timeout=True).batch_size(RAW_BATCH if raw else BATCH)
	batch, total, merged = [], 0, 0
	try:
		for doc in cursor:
			batch.append(doc if raw else pseudonyms.apply(database, name, doc))
			if len(batch) >= (RAW_BATCH if raw else BATCH):
				merged += insert(target, batch)
				total += len(batch)
				batch = []
				if total % 100000 < BATCH:
					print("  %s.%s: %d documents, %d s" % (database, name, total, time.time() - started), flush=True)
		if batch:
			merged += insert(target, batch)
			total += len(batch)
	finally:
		cursor.close()
	for ix in source.list_indexes():
		if ix["name"] == "_id_":
			continue
		opts = {k: v for k, v in ix.items() if k not in ("v", "key", "ns")}
		target.create_index(list(ix["key"].items()), **opts)
	print("%s.%s: %d documents read, %d merged into others (same id), %d indexes, %d s" % (database, name, total, merged, len(list(target.list_indexes())) - 1, time.time() - started), flush=True)


def main():
	p = argparse.ArgumentParser(description="Copies the databases into a second MongoDB, replacing names and emails of persons by usernames.")
	p.add_argument("--target", default="mongodb://localhost:27018/", help="the MongoDB server that receives the copy (never the one that is read)")
	p.add_argument("--database", nargs="+", choices=DATABASES, default=DATABASES)
	p.add_argument("--collections", nargs="+", help="only these collections (of the given databases)")
	p.add_argument("--drop", action="store_true", help="replace a collection that is already in the target")
	args = p.parse_args()
	source_uri = setting("ALPARET_MONGO_URI", "mongodb://localhost:27017/")
	if args.target.rstrip("/") == source_uri.rstrip("/"):
		sys.exit("The target must be another server than the one that is read.")
	write = pymongo.MongoClient(args.target)
	pseudonyms = Pseudonymizer(main_database())
	for database in args.database:
		source_db = main_database() if database == "alparet" else raw_database(database.replace("alparet-", ""))
		names = [n for n in sorted(source_db.list_collection_names()) if not n.startswith(("_", "system.")) and n not in NOT_COPIED]
		for name in names:
			if args.collections and name not in args.collections:
				continue
			copy_collection(source_db[name], write[database][name], pseudonyms, database, name, args.drop)
	print("done", flush=True)


if __name__ == "__main__":
	main()
