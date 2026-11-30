"""
Downloads the GitHub metadata (issues, pull requests, commits, ...) of the repos listed in data/githubrepos.txt (or the repo
URL / list file given as argument) into MongoDB by running alparet-github-repo-downloader.

Usage:
    python scripts/s1_download_data/s1f_download_github_repos.py [github_url_or_list_file]
"""
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))  # the scripts folder, for _common
from _common import list_argument, run_project  # noqa: E402

if __name__ == "__main__":
	sys.exit(run_project("alparet-github-repo-downloader", "ghrepodownloader.py", list_argument("githubrepos.txt")))
