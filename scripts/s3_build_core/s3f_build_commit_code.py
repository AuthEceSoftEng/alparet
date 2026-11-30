"""
Builds the collection commitCode of the database alparet-git: the patch of every commit (unified diff) read from the clones of step 1. The commits come from the main database.
This runs the tool dump/build_commit_code.py (the same one the users of the dataset get, to build the collection from their own clones), with the clones of
ALPARET_CODE_FOLDER, the main database of the .env and the database alparet-git (ALPARET_GIT_DATABASE), so everything after the script name is passed on to it:

    python scripts/s3_build_core/s3f_build_commit_code.py [--project zookeeper ...] [--repo apache_zookeeper ...] [--skip-repo ...] [--source-only | --all] [--refresh]

Default policy: the repos of web sites (data/websiterepos.txt) and the diffs of generated, minified, lock and vendored files are left out and the diff of a file is cut at 100 KB
(see the top of the tool: --source-only keeps only source code and documentation, --all keeps everything). The patches are part of the packages of dump/export_project.py (alparet-git),
unless it is run with --no-patches.

Needs the commits (s3a, s3c) and the clones. Resumable: a repo that was built with the same policy is skipped. The patches are large and reading all the history is slow: it can be split over several processes, each with its own --repo list.
"""
import os
import subprocess
import sys

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))  # the scripts folder, for _common
from _common import DEFAULT_CODE_FOLDER, ROOT, setting  # noqa: E402

TOOL = os.path.join(ROOT, "dump", "build_commit_code.py")


def main():
	code = setting("ALPARET_CODE_FOLDER", DEFAULT_CODE_FOLDER)
	cmd = [sys.executable, "-u", TOOL, "--clones", code, "--uri", setting("ALPARET_MONGO_URI", "mongodb://localhost:27017/"), "--database", setting("ALPARET_DATABASE", "alparet"), "--code-database", setting("ALPARET_GIT_DATABASE", "alparet-git")] + sys.argv[1:]
	sys.exit(subprocess.call(cmd))


if __name__ == "__main__":
	main()
