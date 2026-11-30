"""
Downloads the Bugzilla products listed in data/bugzillaprojects.txt (or the product name / list file given as argument) into
MongoDB by running alparet-bugzilla-downloader (its own .env holds the settings).

Usage:
    python scripts/s1_download_data/s1e_download_bugzilla.py [product_name_or_list_file]
"""
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))  # the scripts folder, for _common
from _common import list_argument, run_project  # noqa: E402

if __name__ == "__main__":
	sys.exit(run_project("alparet-bugzilla-downloader", "bzdownloader.py", list_argument("bugzillaprojects.txt")))
