"""
Downloads the Jira projects listed in data/jiraprojects.txt (or the project key / list file given as argument) into MongoDB
by running alparet-jira-downloader (its own .env holds the settings).

Usage:
    python scripts/s1_download_data/s1d_download_jira.py [project_key_or_list_file]
"""
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))  # the scripts folder, for _common
from _common import list_argument, run_project  # noqa: E402

if __name__ == "__main__":
	sys.exit(run_project("alparet-jira-downloader", "jidownloader.py", list_argument("jiraprojects.txt")))
