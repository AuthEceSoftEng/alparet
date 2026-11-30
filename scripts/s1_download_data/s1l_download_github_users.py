"""
Downloads the profile (name, public email, company, location, creation date, organizations) of every GitHub login that appears in the
downloaded repo data into the collection `users` of MongoDB, by running ghusersdownloader.py of alparet-github-repo-downloader.
Run it after the repos are downloaded (s1f). Resumable: logins already in `users` are skipped.

Usage:
    python scripts/s1_download_data/s1l_download_github_users.py [max_number_of_logins]
"""
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))  # the scripts folder, for _common
from _common import run_project  # noqa: E402

if __name__ == "__main__":
    sys.exit(run_project("alparet-github-repo-downloader", "ghusersdownloader.py", *sys.argv[1:]))
