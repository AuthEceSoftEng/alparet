# ALPARET

ALPARET (Apache Linked Project Artifacts for Repository Evolution Tracking) is a dataset about the evolution of Apache Software Foundation projects. It links **GitHub**, the ASF **Jira** and the ASF **Bugzilla**
to the Apache projects and to each other, and resolves people across the systems they appear in. The data is stored in MongoDB.

**To use the data**, see the website, https://authecesofteng.github.io/alparet/: where to download it, how to load it, example queries. `SCHEMA.md` describes every database, collection and field and the rule of every link method.
**To build it from scratch**, read on: this repository holds the scripts.

| What | Where |
|---|---|
| `SCHEMA.md` | the databases, collections, fields, keys and link rules |
| `scripts/` | the pipeline, one folder per step (`s0` to `s6`), plus `link_origin.py` (the origin of every link method), `project_matching.py` (the rules that assign trackers to projects) and `_common.py` (settings) |
| `dump/` | the publication of the data: `make_public_copy.py` and `pseudonymize.py` (a copy of the databases without names and emails of persons), `deposit_README.md` (the README of the deposit); the example queries (`run_examples.py`) and the patch builder (`build_commit_code.py`) |
| `data/` | the lists of repos, Jira projects and Bugzilla products that the scripts read, and the web-site repos whose patches are left out |
| `docs/` | the website (Jekyll, served by GitHub Pages) |

## Prerequisites
1. Python 3.10+, `git` and a MongoDB instance (default `mongodb://localhost:27017/`, no authentication). `pip install -r requirements.txt` here and in each downloader project.
2. The downloader projects (`alparet-jira-downloader`, `alparet-bugzilla-downloader`, `alparet-github-repo-downloader`, `alparet-github-code-downloader`, `alparet-github-projects-downloader`) next to this folder; the scripts call them and do not modify them.
   In each, copy `.env.example` to `.env` and fill in the secrets: a Jira account, a Bugzilla account with an API key, a GitHub token (repos and code) and a classic GitHub token with the `read:project` scope (Projects v2). The same file holds the other settings of that downloader.
3. In this folder copy `.env.example` to `.env` (MongoDB URI, main database name, the contact for the Apache servers).

## Build the dataset
The scripts are named `s<step><letter>_<name>.py` and run in order from this folder, e.g. `python scripts/s1_download_data/s1a_get_list_of_github_repos.py`. The top of every script says what it reads, what it writes and which arguments it takes
(most can rebuild only some repos, trackers or projects). The principles: the raw databases keep what the sources returned and are never modified (the git history is added to the GitHub commits as new fields); everything derived goes to the main
database `alparet`; every derivation is a re-runnable script; every link says by which `method` it was made and its `origin` (`recorded` by the source, `extracted` by a rule), and a link exists or it does not (`SCHEMA.md`, section 6).

| Step | Scripts | What they do | Writes |
|---|---|---|---|
| 0 | `s0a` | downloads the foundation's own metadata: committees, podlings, repositories, catalog, people, releases, activity (resumable) | `alparet`: `apache*`, `downloads` |
| 1 | `s1a` `s1b` `s1c` | list the GitHub repos of the `apache` organization (with statistics), the Jira projects and the Bugzilla products | `data/githubrepos.txt`, `jiraprojects.txt`, `bugzillaprojects.txt` |
| 1 | `s1d` `s1e` `s1f` `s1h` `s1l` | download Jira, Bugzilla, the GitHub repos (issues, pull requests, commits, ...), the GitHub Projects boards and the profiles of the GitHub logins | `alparet-jira`, `alparet-bugzilla`, `alparet-github` |
| 1 | `s1g` `s1i` | clone (or pull) the git history of every repo (`DATA_FOLDER_PATH` of the code downloader); create the indexes (best before the downloads) | the clones, the indexes |
| 2 | `s2a` | assigns every Jira project, Bugzilla product and repo to an Apache project (`project_matching.py`) | `linksTrackerProject` |
| 3 | `s3a` `s3b` | merge the history of each clone into the GitHub commits (message, parents, files); load the tags | `alparet-github`: `commits`, `tags` |
| 3 | `s3c` `s3d` `s3e` | thin normalized documents: commits, issues (Jira, Bugzilla, GitHub), pull requests | `commits`, `issues`, `pulls` |
| 3 | `s3f` | the patch of every commit (optional, large) | `alparet-git.commitCode` |
| 4 | `s4a` `s4b` | the links that the sources record: commit to issue or pull request, issue to issue, pull request to issue | `linksCommitIssue`, `linksCommitPull`, `linksIssueIssue`, `linksPullIssue` |
| 5 | `s5a` | the links found in commit messages (Jira keys, Bugzilla numbers, GitHub references) | `linksCommitIssue`, `linksCommitPull` |
| 5 | `s5b` `s5c` | group the accounts into persons by explicit evidence; merge identities with the same name by five rules | `identities`, `linksAccountIdentity`, `person` fields |
| 5 | `s5d` | releases from the catalog, Jira versions, tags, GitHub releases and milestones, and the links to them | `releases`, `linksIssueRelease`, `linksPullRelease` |
| 6 | `s6a` | one summary per project | `projectSummary` |

**Order.** `s0a`; `s1a` to `s1c` and `s1i`; the downloaders `s1d` to `s1h` (independent of each other), then `s1l` (after `s1f`); `s2a`; `s3a` before `s3b` and `s3c`, `s3c` before `s3f`; `s4a`, `s4b`; `s5a` (needs `s4a`), `s5b`, `s5c` (needs `s5b`), `s5d` (needs `s3b`); `s6a`.
`s1f` and `s1g` default to `data/githubrepos.txt`, the public repos of the `apache` organization (written by `s1a`; one repo, renamed on GitHub from `incubator-resilientdb` to `resilientdb`, is listed under its old name, which the data uses).
The downloaders are resumable (`lastcrawled`, `lastcrawlcomplete`; run one instance of each). The GitHub repo downloader crawls the repos that are not downloaded yet with `UPDATE_EXISTING_REPOS=false` and refreshes finished ones with `true`. Only repos with `lastcrawlcomplete` enter the core and the links.

**Rerunning.** Every script can be rerun and rebuilds only its own collection (or the repos, trackers or projects given). After more GitHub data was downloaded, rerun `s3a` to `s6a` in order; after a change of a rule (`project_matching.py`, `link_origin.py`), rerun that script and the ones after it.
`s5c` changes `identities` and `linksAccountIdentity` in place: run `s5b` again before a second `s5c`. `s5b --commits-only` only adds `person` to the commits that `s3c` built since.

**Updating to a new snapshot.** `s1f` with `UPDATE_EXISTING_REPOS=true`, `s1d` with `UPDATE_EXISTING_PROJECTS=true`, `s1l` and `s1g`; optionally `s0a`; then `s2a`; `s3d jira`, `s3a --refresh`, `s3b --refresh`, `s3c`, `s3d`, `s3e`; `s3f --refresh --repo ...` for the repos whose commits changed
(without `--refresh` it skips repos that were built before); then `s4a` to `s6a`.

## The dump
The databases keep what the sources returned, with the names and emails of persons. What is published is a copy: `python dump/make_public_copy.py` copies every database into a second MongoDB server (another port; the databases it reads are never changed), passing each document through
`pseudonymize.py`, which replaces the names and emails of persons by one username per person (the rules are at the top of that file; the secret key and the mapping are in `private/`, which is not committed). Then one archive per database is written with the standard tool,
for example `mongodump --uri mongodb://localhost:27018 --db alparet-jira --archive=alparet-jira.archive.gz --gzip`, and users restore it with `mongorestore --gzip --archive=alparet-jira.archive.gz`. `dump/deposit_README.md` is the README of the deposit;
`dump/run_examples.py` runs example queries on restored databases (`--prefix` for databases restored under another name).

## Citation and license
How to cite: see the website. The data is released under CC BY 4.0; each downloader project has its own `LICENSE.md`.
