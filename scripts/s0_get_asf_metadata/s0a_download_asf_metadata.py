"""
Downloads the Apache project metadata (the source of truth for what an Apache project is) into the main database (ALPARET_DATABASE in .env,
default `alparet`), in the collections apacheProjects, apacheProducts, apacheRepos, apachePeople, apacheActivity and apacheReleases (see SCHEMA.md), and logs every file in the
collection `downloads`. Names and Apache ids appear as in the public files.

Sources (all public static JSON, converted by asf_converters.py):
  - projects.apache.org/json/foundation/: committees, committees-retired, podlings, repositories, projects, people
  - whimsy.apache.org/public/: committee-retired, committee-info, public_podling_status, public_ldap_projects, public_ldap_people, icla-info
  - projects.apache.org/metrics/data/ (ASF Community Metrics, https://github.com/apache/comdev-metrics): _project_map (repo -> project),
    _foundation, _cache/releases, _cache/activity_trends, and for every PMC {project} (mailing lists) and {project}_git (commits, committers
    and pull requests per repo and month) of the last 12 months.

Requests are sequential, ASF_WAIT_SECONDS (default 6) apart, with a User-Agent that names this project. A file that is already
in `downloads` is skipped, so a rerun resumes (use --refresh to download everything again).

Usage:
    python scripts/s0_get_asf_metadata/s0a_download_asf_metadata.py [--refresh] [--foundation-only]

--foundation-only skips the per-project metrics files (for adding new sources quickly).
"""
import os
import sys
import time
from datetime import datetime, timezone

import requests

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))  # the scripts folder, for _common
from _common import main_database, setting  # noqa: E402
import asf_converters as conv  # noqa: E402

FOUNDATION = "https://projects.apache.org/json/foundation/"
WHIMSY = "https://whimsy.apache.org/public/"
METRICS = "https://projects.apache.org/metrics/data/"
SOURCES = [  # (key in `downloads`, url, converter)
	("foundation/committees", FOUNDATION + "committees.json", conv.foundation_committees),
	("foundation/committees-retired", FOUNDATION + "committees-retired.json", conv.foundation_committees_retired),
	("foundation/podlings", FOUNDATION + "podlings.json", conv.foundation_podlings),
	("foundation/repositories", FOUNDATION + "repositories.json", conv.foundation_repositories),
	("foundation/projects", FOUNDATION + "projects.json", conv.foundation_projects),
	("foundation/people", FOUNDATION + "people.json", conv.foundation_people),
	("whimsy/committee-retired", WHIMSY + "committee-retired.json", conv.whimsy_committee_retired),
	("whimsy/committee-info", WHIMSY + "committee-info.json", conv.whimsy_committee_info),
	("whimsy/podling-status", WHIMSY + "public_podling_status.json", conv.whimsy_podling_status),
	("whimsy/ldap-projects", WHIMSY + "public_ldap_projects.json", conv.whimsy_ldap_projects),
	("whimsy/ldap-people", WHIMSY + "public_ldap_people.json", conv.whimsy_ldap_people),
	("whimsy/icla-info", WHIMSY + "icla-info.json", conv.whimsy_icla_info),
	("metrics/project-map", METRICS + "_project_map.json", conv.metrics_project_map),
	("metrics/foundation", METRICS + "_foundation.json", conv.metrics_foundation),
	("metrics/releases", METRICS + "_cache/releases.json", conv.metrics_releases),
	("metrics/activity-trends", METRICS + "_cache/activity_trends.json", conv.metrics_activity_trends),
]
REFRESH = "--refresh" in sys.argv
FOUNDATION_ONLY = "--foundation-only" in sys.argv
WAIT = float(setting("ASF_WAIT_SECONDS", "6"))
HEADERS = {"User-Agent": "alparet-research/1.0 (academic dataset of Apache projects" + ("; contact: " + setting("ASF_CONTACT") if setting("ASF_CONTACT") else "") + ")"}
db = main_database()


def fetch(url):
	"""Returns (HTTP status, parsed JSON or None, bytes). Retries transient errors with a growing pause; waits WAIT seconds afterwards."""
	for attempt in range(4):
		try:
			r = requests.get(url, headers=HEADERS, timeout=180)
		except requests.exceptions.RequestException as e:
			print("   %s on %s, retrying" % (type(e).__name__, url))
			time.sleep(30 * 2 ** attempt)
			continue
		if r.status_code in (429, 500, 502, 503, 504):
			print("   HTTP %d on %s, retrying" % (r.status_code, url))
			time.sleep(int(r.headers.get("Retry-After", 30 * 2 ** attempt)))
			continue
		time.sleep(WAIT)
		if r.status_code != 200:
			return r.status_code, None, len(r.content)
		try:
			return 200, r.json(), len(r.content)
		except ValueError:
			return 200, None, len(r.content)
	raise RuntimeError("giving up on " + url)


def done(key):
	return not REFRESH and db["downloads"].count_documents({"_id": key, "status": {"$in": [200, 404]}}, limit=1) > 0


def log(key, url, status, nbytes, counts, info):
	db["downloads"].replace_one({"_id": key}, {"_id": key, "url": url, "status": status, "fetched": datetime.now(timezone.utc).replace(microsecond=0),
		"bytes": nbytes, "counts": counts, "info": info}, upsert=True)


def process(key, url, convert, project=None):
	"""Downloads one file, merges its documents into the collections and logs it. Returns the HTTP status."""
	status, payload, nbytes = fetch(url)
	docs, info = ([], {})
	if payload is not None:
		docs, info = convert(project, payload) if project else convert(payload)
	counts = conv.write(db, docs)
	log(key, url, status, nbytes, counts, info)
	return status, counts


def main():
	print("Downloading %d foundation, Whimsy and metrics files..." % len(SOURCES))
	for key, url, convert in SOURCES:
		if done(key):
			print("%-32s already downloaded" % key)
			continue
		status, counts = process(key, url, convert)
		print("%-32s HTTP %s -> %s" % (key, status, counts))
	conv.finalize(db)
	if FOUNDATION_ONLY:
		print("Foundation files done.")
		return

	# the per-project metrics files of every PMC (and of the projects of the activity trends)
	projects = {d["_id"] for d in db["apacheProjects"].find({"kind": "pmc"}, {"_id": 1})} | {d["_id"] for d in db["apacheActivity"].find({"trend": {"$exists": True}}, {"_id": 1})}
	projects = sorted(projects)
	print("\nDownloading the mailing-list and git metrics of %d projects (2 files each)..." % len(projects))
	files = missing = 0
	for i, project in enumerate(projects, 1):
		for key, name, convert in (("metrics/%s" % project, "%s.json" % project, conv.metrics_project_mail), ("metrics/%s_git" % project, "%s_git.json" % project, conv.metrics_project_git)):
			if done(key):
				continue
			status, _ = process(key, METRICS + name, convert, project)
			files += 1
			missing += 0 if status == 200 else 1
		if i % 25 == 0:
			print("  %d of %d projects (%d files, %d not found)" % (i, len(projects), files, missing))
	print("Done: %d files downloaded this run (%d not found)." % (files, missing))


if __name__ == "__main__":
	main()
