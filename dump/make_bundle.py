"""
Assembles the folder of the deposit: the per-project packages made by export_project.py, put together into one zip per database (all the projects in it), the tools to load them
(import_projects.py, run_examples.py, build_commit_code.py), the documentation (README, SCHEMA), the license note (CC BY 4.0, in the README), the list of projects and a list of
checksums. The git bundles of a package (only present if it was exported with --code) are not part of the bundle: the repositories are not distributed, the recipient clones them from GitHub.

    <name>/    (flat: Zenodo has no folders)
      alparet.zip  alparet-jira.zip  alparet-bugzilla.zip  alparet-github.zip  alparet-git.zip   (a database that no project has is left out)
      README.md  SCHEMA.md  schema.svg  projects.csv  requirements.txt  SHA256SUMS.txt
      import_projects.py  run_examples.py  build_commit_code.py  websiterepos.txt

Inside a zip every project has its own folder with a manifest.json (the files of that database only), so the importer loads any zip, in any order, and can take single projects out of it.

Usage:
    python dump/make_bundle.py NAME [PROJECT ...] [--release DIR] [--out DIR]
The packages are read from --release (default ALPARET_RELEASE_FOLDER, alparet-dataset/release next to the alparet folder; export them first); without PROJECT every exported project is used.
The bundle is written to --out (default <release>\\bundles).
"""
import argparse
import csv
import hashlib
import json
import os
import shutil
import sys
import zipfile

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(HERE)
sys.path.insert(0, os.path.join(ROOT, "scripts"))
from _common import DEFAULT_RELEASE_FOLDER, setting  # noqa: E402

TOOLS = ["import_projects.py", "run_examples.py", "build_commit_code.py"]
DATABASES = ["alparet", "alparet-jira", "alparet-bugzilla", "alparet-github", "alparet-git"]
DOCS = [(os.path.join(ROOT, "SCHEMA.md"), "SCHEMA.md")]

README = """# ALPARET: Apache Linked Project Artifacts for Repository Evolution Tracking

The ALPARET dataset: {count} Apache Software Foundation projects with their Jira, Bugzilla and GitHub data, the commit history down to the patches, the links between them
(issues, bugs, pull requests, commits, people) and the foundation's project metadata. `SCHEMA.md` describes every collection and the rules of the links; the guide with example queries is on the website, https://authecesofteng.github.io/alparet/developerresources.

## Contents

`projects.csv` lists the projects, with their Jira projects, Bugzilla products, number of GitHub repos and documents. The data is in five zips, one per database with all the projects in it,
so that you download only the databases you need. The zips do not overlap: load them together or one by one, in any order. `alparet` alone is enough for studies of projects, trackers, commits and people; the raw databases hold the texts
(`alparet-jira`, `alparet-bugzilla`, `alparet-github`); `alparet-git` holds the patches. Sizes:

{sizes}

## Load the data

Download all the files of the record into one folder and run the commands there. You need MongoDB (7 recommended, 6 works), Python 3.9 or newer and `pip install -r requirements.txt` (only `pymongo`).

```
python import_projects.py .                                                              # every zip in this folder
python import_projects.py alparet.zip alparet-github.zip                                  # only these databases
python import_projects.py alparet.zip alparet-github.zip --projects {first} --prefix test-   # only some projects, into separate databases
python run_examples.py --project {first} --prefix test-                                   # checks the installation and runs example queries
```

The importer checks the checksums, creates the databases `alparet`, `alparet-jira`, `alparet-bugzilla`, `alparet-github` and `alparet-git` as needed and the indexes, and skips what was loaded already
(`--projects` loads only some projects, `--databases` only some databases, `--prefix test-` loads into separate databases, `--uri` selects another server; the website has the details).

## The code

The git repositories themselves are not included. The patch of every commit is in `alparet-git`; for the content of a file at any revision clone `https://github.com/apache/<name>` and use the `sha`
of the commit (the website, section 5 of Developer Resources). `build_commit_code.py` builds the patches with another policy.

## License

The data (the collections, the links and the other derived data, and this documentation) is released under the Creative Commons Attribution 4.0 International License (CC BY 4.0,
https://creativecommons.org/licenses/by/4.0/). It was collected from public systems of the Apache Software Foundation and of GitHub. Individuals are identified by their existing usernames (login names) where available; where no username was available, a consistent username was generated. In the dump, real names and email addresses of persons are replaced by that username, and profile details (location, bio, company, twitter, email) are removed; the original text of commit patches is retained.
For questions regarding personal data or removal requests, please contact thdiaman@issel.auth.gr. Please cite the dataset when you use it.

`SHA256SUMS.txt` has the checksum of every file (`sha256sum -c SHA256SUMS.txt`).
"""


def sha256(path):
	h = hashlib.sha256()
	with open(path, "rb") as f:
		for block in iter(lambda: f.read(1 << 20), b""):
			h.update(block)
	return h.hexdigest()


CONTENTS = {"alparet": "the Apache layer, the core, the links, the extracts", "alparet-jira": "Jira: projects, issues, comments, change history, worklogs, users",
	"alparet-bugzilla": "Bugzilla: products, bugs, comments, history, users", "alparet-github": "GitHub: repos, issues, pull requests, commits with their files, tags, project boards",
	"alparet-git": "the patch of every commit (optional, the largest)"}


def short(database):
	return "alparet" if database == "alparet" else database.replace("alparet-", "")


def zip_databases(release, projects, target_folder):
	"""Writes one zip per database with the folder of every project in it (the files of that database and a manifest.json of that database only); files are stored: they are
	compressed already. Returns ({database: path of the zip}, {project: manifest})."""
	manifests = {}
	for project in projects:
		path = os.path.join(release, project, "manifest.json")
		if not os.path.exists(path):
			sys.exit("%s: no exported package in %s (run dump/export_project.py %s first)" % (project, release, project))
		manifests[project] = json.load(open(path, encoding="utf-8"))
	zips = {}
	for database in DATABASES:
		members = [p for p in projects if any(f["database"] == database for f in manifests[p]["files"])]
		if not members:
			continue
		target = os.path.join(target_folder, database + ".zip")
		with zipfile.ZipFile(target, "w", zipfile.ZIP_STORED, allowZip64=True) as z:
			for project in members:
				manifest = manifests[project]
				part = dict(manifest, files=[f for f in manifest["files"] if f["database"] == database], code=[], part=short(database),
					indexes={k: v for k, v in manifest["indexes"].items() if k.split(".", 1)[0] == database})
				z.writestr(project + "/manifest.json", json.dumps(part, indent=1, default=str, sort_keys=True))
				for f in part["files"]:
					z.write(os.path.join(release, project, f["file"]), project + "/" + f["file"])
		zips[database] = target
		print("%s: %d projects, %.2f GB" % (os.path.basename(target), len(members), os.path.getsize(target) / 1e9))
	return zips, manifests


def main():
	a = argparse.ArgumentParser(description="Assembles the folder of the deposit: one zip per database, tools, documentation, license, checksums.")
	a.add_argument("name", help="name of the bundle (folder name), e.g. alparet")
	a.add_argument("projects", nargs="*", help="projects, already exported with export_project.py (default: all exported projects)")
	a.add_argument("--release", default=setting("ALPARET_RELEASE_FOLDER", DEFAULT_RELEASE_FOLDER))
	a.add_argument("--out")
	args = a.parse_args()
	projects = sorted(args.projects or [n for n in os.listdir(args.release) if os.path.exists(os.path.join(args.release, n, "manifest.json"))])
	out = args.out or os.path.join(args.release, "bundles")
	folder = os.path.join(out, args.name)
	if os.path.exists(folder):
		shutil.rmtree(folder)
	os.makedirs(folder)
	zips, manifests = zip_databases(args.release, projects, folder)
	with open(os.path.join(folder, "projects.csv"), "w", encoding="utf-8", newline="") as f:
		w = csv.writer(f, lineterminator="\n")
		w.writerow(["project", "jira_projects", "bugzilla_products", "github_repos", "documents"])
		for project in projects:
			m = manifests[project]
			w.writerow([project, " ".join(m["selection"]["jira"]), " ".join(m["selection"]["bugzilla"]), len(m["selection"]["github"]), sum(x["documents"] for x in m["files"])])
	sizes = "| Zip | Contents | Size (GB) |\n|---|---|---:|\n" + "\n".join("| `%s` | %s | %.1f |" % (os.path.basename(z), CONTENTS[d], os.path.getsize(z) / 1e9) for d, z in zips.items())
	for tool in TOOLS:
		shutil.copy(os.path.join(HERE, tool), os.path.join(folder, tool))
	shutil.copy(os.path.join(ROOT, "data", "websiterepos.txt"), os.path.join(folder, "websiterepos.txt"))  # the list of web site repos, read by build_commit_code.py from its own folder
	for source, name in DOCS:
		with open(source, encoding="utf-8", newline="") as f:
			text = f.read().replace("docs/assets/img/schema.svg", "schema.svg")  # the picture that SCHEMA.md shows, next to it
		with open(os.path.join(folder, name), "w", encoding="utf-8", newline="") as f:
			f.write(text)
	shutil.copy(os.path.join(ROOT, "docs", "assets", "img", "schema.svg"), os.path.join(folder, "schema.svg"))
	with open(os.path.join(folder, "requirements.txt"), "w", encoding="utf-8") as f:
		f.write("pymongo>=4.0\n")
	with open(os.path.join(folder, "README.md"), "w", encoding="utf-8") as f:
		f.write(README.replace("{name}", args.name).replace("{count}", str(len(projects))).replace("{sizes}", sizes).replace("{first}", "zookeeper" if "zookeeper" in projects else projects[0]))
	sums = []
	for root, _, files in os.walk(folder):
		for f in sorted(files):
			path = os.path.join(root, f)
			rel = os.path.relpath(path, folder).replace(os.sep, "/")
			if rel != "SHA256SUMS.txt":
				sums.append("%s  %s" % (sha256(path), rel))
	with open(os.path.join(folder, "SHA256SUMS.txt"), "w", encoding="utf-8", newline="\n") as f:
		f.write("\n".join(sorted(sums, key=lambda s: s.split("  ", 1)[1])) + "\n")
	print("bundle:", folder)


if __name__ == "__main__":
	main()
