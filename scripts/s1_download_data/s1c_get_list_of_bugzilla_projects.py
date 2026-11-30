"""
Writes data/bugzillaprojects.txt: one line per product of the Apache Bugzilla (`name;description;number of bugs`), active and
inactive, by running download_project_list.py of alparet-bugzilla-downloader and copying its projects.txt.

Usage:
    python scripts/s1_download_data/s1c_get_list_of_bugzilla_projects.py
"""
import os
import shutil
import sys

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))  # the scripts folder, for _common
from _common import DATA_DIR, project_dir, run_project  # noqa: E402

if __name__ == "__main__":
	code = run_project("alparet-bugzilla-downloader", "download_project_list.py")
	if code == 0:
		os.makedirs(DATA_DIR, exist_ok=True)
		shutil.copy(os.path.join(project_dir("alparet-bugzilla-downloader"), "projects.txt"), os.path.join(DATA_DIR, "bugzillaprojects.txt"))
		print("Wrote " + os.path.join(DATA_DIR, "bugzillaprojects.txt"))
	sys.exit(code)
