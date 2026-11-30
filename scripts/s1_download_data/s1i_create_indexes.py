"""
Creates the MongoDB indexes of the Jira, Bugzilla, GitHub repo and GitHub Projects collections by running the create_indexes.py of
the four downloader projects. Best run before the first download (the GitHub repo downloader reads by repo_name), and safe to rerun.

Usage:
    python scripts/s1_download_data/s1i_create_indexes.py
"""
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))  # the scripts folder, for _common
from _common import run_project  # noqa: E402

if __name__ == "__main__":
	codes = [run_project(project, "create_indexes.py") for project in
			("alparet-jira-downloader", "alparet-bugzilla-downloader", "alparet-github-repo-downloader",
				"alparet-github-projects-downloader")]
	sys.exit(max(codes))
