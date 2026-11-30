"""Shared paths and helpers of the step scripts. The scripts call the downloader projects, which live next to the alparet folder."""
import os
import subprocess
import sys

from dotenv import load_dotenv

SCRIPTS_DIR = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(SCRIPTS_DIR)  # the alparet folder
DATA_DIR = os.path.join(ROOT, "data")  # lists of repos/projects and other generated files
WORKSPACE = os.path.dirname(ROOT)  # contains the alparet-*-downloader projects

load_dotenv(os.path.join(ROOT, ".env"), interpolate=False)


def setting(name, default=""):
	"""A setting of the alparet folder, from the environment or the .env file next to the README (see .env.example)."""
	return os.environ.get(name, default)


DEFAULT_CODE_FOLDER = os.path.join(WORKSPACE, "alparet-dataset", "alparet-github-code")  # the git clones of step 1 (ALPARET_CODE_FOLDER)
DEFAULT_RELEASE_FOLDER = os.path.join(WORKSPACE, "alparet-dataset", "release")  # the exported packages (ALPARET_RELEASE_FOLDER)


def main_database():
	"""The main MongoDB database of alparet (the one with the derived data, not the raw downloads of the downloaders)."""
	import pymongo
	return pymongo.MongoClient(setting("ALPARET_MONGO_URI", "mongodb://localhost:27017/"))[setting("ALPARET_DATABASE", "alparet")]


RAW_DATABASES = {"jira": "alparet-jira", "bugzilla": "alparet-bugzilla", "github": "alparet-github", "git": "alparet-git"}


def raw_database(source):
	"""A raw database of a downloader ('jira', 'bugzilla', 'github' or 'git'), read-only by convention: the derived data goes to main_database()."""
	import pymongo
	return pymongo.MongoClient(setting("ALPARET_MONGO_URI", "mongodb://localhost:27017/"))[setting("ALPARET_%s_DATABASE" % source.upper(), RAW_DATABASES[source])]


def project_dir(name):
	path = os.path.join(WORKSPACE, name)
	if not os.path.isdir(path):
		sys.exit("Project not found: " + path)
	return path


def run_project(project, script, *args):
	"""Runs a script of a downloader project (from the project's own folder, so it reads its own .env) and returns its exit code."""
	cmd = [sys.executable, "-u", script] + [str(a) for a in args]
	print("Running in " + project_dir(project) + ": " + " ".join(cmd[2:]))
	sys.stdout.flush()
	return subprocess.call(cmd, cwd=project_dir(project))


def list_argument(default_file):
	"""The first command line argument (a file is made absolute, since the project runs from its own folder), or the default list in data/."""
	arg = sys.argv[1] if len(sys.argv) > 1 else os.path.join(DATA_DIR, default_file)
	return os.path.abspath(arg) if os.path.exists(arg) else arg
