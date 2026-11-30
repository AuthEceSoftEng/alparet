"""
Downloads the GitHub Projects (v2) of the organizations set in alparet-github-projects-downloader's .env (default: apache), or of
the organization / list file given as argument, by running alparet-github-projects-downloader.

Usage:
    python scripts/s1_download_data/s1h_download_github_projects.py [organization_or_list_file]
"""
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))  # the scripts folder, for _common
from _common import run_project  # noqa: E402

if __name__ == "__main__":
	args = [os.path.abspath(a) if os.path.exists(a) else a for a in sys.argv[1:]]
	sys.exit(run_project("alparet-github-projects-downloader", "ghprojectsdownloader.py", *args))
