"""
Writes data/jiraprojects.txt: one line per Jira project of the Apache Jira (`key;name;number of issues`), by running
download_project_list.py of alparet-jira-downloader (one request per project to count issues: slow) and copying its projects.txt.

Usage:
    python scripts/s1_download_data/s1b_get_list_of_jira_projects.py
"""
import os
import shutil
import sys

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))  # the scripts folder, for _common
from _common import DATA_DIR, project_dir, run_project  # noqa: E402

if __name__ == "__main__":
	code = run_project("alparet-jira-downloader", "download_project_list.py")
	if code == 0:
		os.makedirs(DATA_DIR, exist_ok=True)
		shutil.copy(os.path.join(project_dir("alparet-jira-downloader"), "projects.txt"), os.path.join(DATA_DIR, "jiraprojects.txt"))
		print("Wrote " + os.path.join(DATA_DIR, "jiraprojects.txt"))
	sys.exit(code)
