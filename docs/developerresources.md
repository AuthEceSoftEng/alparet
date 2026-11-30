---
layout: page
title: Developer Resources
---
How to install the data, where to start, and six worked examples. The queries are written for `mongosh`; the equivalent `pymongo` aggregations are in `tools/run_examples.py` of the deposit.

{% raw %}
## 1. Install

The data comes as five zips (download them from [Dataset Releases](datasetreleases)), one per database (`alparet.zip`, `alparet-jira.zip`, `alparet-bugzilla.zip`, `alparet-github.zip` and `alparet-git.zip` with the patches), each with all the projects in it, together with three small Python tools
and `projects.csv`, the list of the projects. The zips do not overlap, so you download and load only the databases you need, all projects or only some of them (the table below says what each database is for). You need a running MongoDB (7 recommended, 6 works), Python 3.9+ with `pip install pymongo` (and optionally `pandas`), and `git` only if you want the code.

```
python tools/import_projects.py packages                                          # creates the databases and loads every zip in the folder
python tools/import_projects.py packages/alparet-git.zip                          # later: adds one more zip (another database) to the same databases
python tools/import_projects.py packages/alparet.zip --projects zookeeper kafka   # only some projects of a zip
python tools/run_examples.py --project zookeeper                                  # checks the installation and runs the examples below
```

- The importer verifies the checksum of every file, loads the collections, merges the few collections that projects share (users, people, identities, boards) and creates the indexes.
  It refuses to write into databases that already exist and were not made by it; `--prefix test-` loads into separate databases (then pass the same `--prefix` to the other tools),
  `--uri` selects another MongoDB server. A package that was loaded already is skipped.
- The zips are `alparet` (the Apache metadata, the core, link and summary collections), `alparet-jira`, `alparet-bugzilla`, `alparet-github` (the raw GitHub data of the repos, with the commits' messages and files,
  and the tags) and `alparet-git` (the patches of the commits). The patches are by far the largest part. The importer unpacks one project at a time, so it needs no extra disk for a big zip.
- Check that it works: `mongosh --quiet --eval 'db.getSiblingDB("alparet").projectSummary.countDocuments({})'`.
- The data is licensed CC BY 4.0. The git repositories themselves (the clones) are not included: section 5 shows how to get them.
- `--projects` loads only some projects and `--databases` only some of the databases of the zips you have (`python tools/import_projects.py packages --databases alparet github`); load a zip later (or run with `--databases git`) to add the others for the same projects.

**Which databases to load.** Load any of them: each one is a source on its own, and a later run of the importer can add the others for the same projects.

| Database | Stands alone? | What you can do with it alone | What needs another database |
|---|---|---|---|
| `alparet` | Yes | everything in section 4: projects with their trackers and repos, issues and pull requests (state, dates, authors), thin commits, the links between commits and issues or pull requests, people across the five systems, timelines, project summaries | the texts (issue titles and comments, commit messages), the file lists and the patches: they are in the databases below, reached through `ref` or the same `_id` |
| `alparet-jira`, `alparet-bugzilla` | Yes, as the raw tracker data | all issues or bugs with their comments, history, worklogs and users | the Apache project they belong to, the links to commits and the people across systems: `alparet` |
| `alparet-github` | Yes, as the raw GitHub data | issues, pull requests, reviews, comments, events, boards, and the commits with their messages and files, and the tags | the Apache project, the normalized issues and pull requests, the commit links and the people: `alparet` |
| `alparet-git` | Partly | the patches, keyed by `repo_name` and `sha`: enough to search code changes | who, when and why: the author, date and project (thin `commits` in `alparet`) and the message and files (`commits` in `alparet-github`) |

Typical choices: `alparet` alone for studies of projects, trackers, commits and people; add the raw databases of the sources whose text you read; for code-level work, `alparet` with `alparet-git` (and `alparet-github` for the messages and files of the commits).


## 2. The map

The collections of every database and how they relate (a diagram, the keys that join them) are in [SCHEMA.md](https://github.com/AuthEceSoftEng/alparet/blob/main/SCHEMA.md), sections 1 and 5; the rules of every link method are in section 6. In short:

- A **project** is an Apache project (`kafka`, `santuario`). It has repos (GitHub), Jira projects (key `SANTUARIO`) and Bugzilla products (`Security - Now in JIRA`), linked in `linksTrackerProject`.
- An **issue** is a Jira issue, a Bugzilla bug or a GitHub issue: `issues` has them all with the same fields; a **pull request** is another thing and has its own collection, `pulls`; in both, `ref` points to the raw document with the text.
- A **person** (`identities`) groups the accounts of one human: Apache id, Jira username, Bugzilla email, GitHub login, git author email (`linksAccountIdentity`).
- A **link** connects two things, and its collection is named `links` plus what it connects (from, to): `linksTrackerProject` (tracker and project), `linksCommitIssue` and `linksCommitPull` (commit and issue, commit and pull request), `linksIssueIssue` and `linksPullIssue` (two issues: duplicate, blocks, part of, ...; a pull request and the issue it fixes),
  `linksIssueRelease` and `linksPullRelease` (an issue or pull request and its release; the releases themselves are in `releases`, with where each is named), `linksAccountIdentity` (account and person). Every link has `from`, `to`, `method` (the rule that made it) and `origin`;
  filter on them: `origin: "recorded"` links are copies of what the sources record, `origin: "extracted"` links were derived by the rule that `method` names. A link exists or it does not: there is no score.

## 3. Start here

```js
const A = db.getSiblingDB("alparet");
A.projectSummary.find({ platformCount: 3 }, { name: 1, "platforms.jira.keys": 1, "platforms.bugzilla.keys": 1, "platforms.github.keys": 1 })    // the projects in all three platforms
A.projectSummary.findOne({ _id: "santuario" })     // one project: platforms, counts, first/last dates, a timeline per year, last-12-months activity, community, releases
```

`projectSummary` has one document per project and is the best first look. From a project you go to its
repos, trackers, issues and pull requests:

```js
A.linksTrackerProject.find({ to: "santuario" })                            // every Jira project, Bugzilla product, GitHub repo of the project, with the method
A.issues.find({ project: "santuario" })                                    // all its issues and bugs
A.pulls.find({ project: "santuario" })                                     // all its pull requests
A.commits.find({ project: "santuario" })                                   // all its commits (thin; the message and files are in alparet-github.commits)
A.identities.find({ "activity.projects": "santuario", isBot: false })      // the people who authored issues, pull requests or commits there
```

Conventions: dates are real dates (UTC); `project` is the id in `alparet.apacheProjects`; accounts are written `<system>:<id>` (`jira:coheigea`); emails are lower-cased.

## 4. Six examples

Each shows the question, the collections it needs, a query and what to watch for.

### A2. Does moving to GitHub Issues change how a project works?
*Needs `projectSummary` (which projects moved) and `issues` (what happened).*

```js
// projects that used a tracker (Jira or Bugzilla) and also GitHub issues or pull requests, most items first
A.projectSummary.find({ "platforms.github": { $exists: true }, $or: [{ "platforms.jira": { $exists: true } }, { "platforms.bugzilla": { $exists: true } }] },
  { name: 1, "platforms.github.items": 1, "platforms.jira.items": 1, "platforms.bugzilla.items": 1 }).sort({ "platforms.github.items": -1 })

// per year and source for one project: volume and average days to close
A.issues.aggregate([
  { $match: { project: "poi" } },
  { $group: { _id: { source: "$source", year: { $year: "$created" } }, opened: { $sum: 1 },
              avgDaysToClose: { $avg: { $cond: [{ $eq: ["$state", "closed"] }, { $divide: [{ $subtract: ["$closed", "$created"] }, 86400000] }, null] } },
              authors: { $addToSet: "$author.person" } } },
  { $project: { opened: 1, avgDaysToClose: 1, authors: { $size: "$authors" } } },
  { $sort: { "_id.source": 1, "_id.year": 1 } }])
```
Compare the years before and after the switch: volume, time to close, number of distinct authors (`authors`) and the pull requests of GitHub (`pulls`, counted the same way). Watch for: a project often uses two trackers
at the same time for a while; use the `timeline` of `projectSummary` to find the overlap. Items are counted by the date they were created, so the last year of a tracker is cut by the snapshot.

### B1. How many commits reference an issue?
*Needs `commits`, `linksCommitIssue` and `linksCommitPull`.*

```js
// commits per year, and how many of them refer to a Jira issue, Bugzilla bug or GitHub issue / PR (in the message, or recorded by GitHub as a reference or closing)
A.commits.aggregate([{ $match: { project: "santuario" } }, { $group: { _id: { $year: "$authoredAt" }, commits: { $sum: 1 } } }, { $sort: { _id: 1 } }])
const messageLinks = { $match: { project: "santuario", method: /^(message-|github-event$)/ } };
A.linksCommitIssue.aggregate([
  messageLinks, { $project: { from: 1 } }, { $unionWith: { coll: "linksCommitPull", pipeline: [messageLinks, { $project: { from: 1 } }] } },   // links to issues and to pull requests
  { $group: { _id: "$from" } },
  { $lookup: { from: "commits", localField: "_id", foreignField: "_id", as: "c" } },
  { $group: { _id: { $year: { $first: "$c.authoredAt" } }, linked: { $sum: 1 } } }, { $sort: { _id: 1 } }])
```
Divide the two lists for the share per year. To compare conventions, group the links by `source` and `method` (`message-jira`: `SANTUARIO-123`, `message-bugzilla`: `bug 123`, `message-github`: `#123`, `GH-123`, `github-event`: GitHub recorded the reference).
What to watch for: this is a lower bound: only references that follow a convention are found, and a key without an issue in the dataset is not a link. Merge commits (`parents >= 2`)
usually carry no reference: filter them out (`commits.parents: 1`) before computing a share. `github-event`, `merge-commit` and `pull-commit` links are GitHub's own records, useful as ground truth.

### C2. Do people move across trackers and projects?
*Needs `identities` (and `issues`, `pulls`, `commits` for the details).*

```js
// in how many Apache projects are people active, and with how many systems (Jira, Bugzilla, GitHub, git)
A.identities.aggregate([{ $match: { isBot: false, $or: [{ "activity.issues": { $gt: 0 } }, { "activity.pulls": { $gt: 0 } }, { "activity.commits": { $gt: 0 } }] } },
  { $group: { _id: { projects: { $size: "$activity.projects" }, systems: { $size: "$systems" } }, people: { $sum: 1 } } }, { $sort: { "_id.projects": 1, "_id.systems": 1 } }])

// people who were active in several projects, with their first and last activity
A.identities.find({ isBot: false, "activity.projects.2": { $exists: true } }, { name: 1, systems: 1, "activity.projects": 1, "activity.firstActivity": 1, "activity.lastActivity": 1 }).limit(20)

// one person across systems: every account and all their issues per source (the pull requests are in the collection pulls, the same way)
const p = A.identities.findOne({ _id: "apache:coheigea" });
p.accounts
A.issues.aggregate([{ $match: { "author.person": p._id } }, { $group: { _id: { source: "$source", project: "$project" }, n: { $sum: 1 } } }, { $sort: { n: -1 } }])
```
For the path of a newcomer (first issue, first commit, committer) combine `activity.firstActivity` with the Apache account data: `A.apachePeople.findOne({ _id: "coheigea" })` (account creation date) and the
rosters in `apacheProjects` (`roster.date`, when somebody joined the PMC). What to watch for: accounts are linked only by strong evidence (shared emails, Apache emails, GitHub's login for a commit, Jira name equal
to an Apache id), so the same human can still be several `identities` (especially people who only appear in Jira, which has no emails); the counts of multi-system people are a lower bound.
`activity` counts authored issues, pull requests and commits, not comments.

### C3. How much work do bots do?
*Needs `identities` (`isBot`), `issues`, `pulls` and `commits`.*

```js
// pull requests and issues of GitHub by bots vs people, per year
A.issues.aggregate([{ $match: { source: "github" } }, { $project: { created: 1, "author.bot": 1 } }, { $unionWith: { coll: "pulls", pipeline: [{ $project: { created: 1, "author.bot": 1 } }] } },
  { $group: { _id: { year: { $year: "$created" }, bot: "$author.bot" }, n: { $sum: 1 } } }, { $sort: { "_id.year": 1 } }])
// everything done by accounts flagged as bots, and the biggest ones
A.identities.aggregate([{ $match: { isBot: true } }, { $group: { _id: null, accounts: { $sum: 1 }, issues: { $sum: "$activity.issues" }, pulls: { $sum: "$activity.pulls" }, commits: { $sum: "$activity.commits" } } }])
A.identities.find({ isBot: true }, { name: 1, accounts: 1, botEvidence: 1, activity: 1 }).sort({ "activity.commits": -1 }).limit(15)
```
Bots are flagged by GitHub's account type, `[bot]` logins, a short list of known automation accounts (`asfgit`, `githubbot`, `hudson`, ...), names with "bot" and similar and mailing-list addresses (`botEvidence` says which).
It is a heuristic; check the top of the list for your question. Note that `asfgit` is the ASF's git bot that pushes and merges on behalf of committers, so counting it as a bot or as a person changes results.

### D3. Do the projects at risk show it in their trackers?
*Needs `projectSummary` (the 12-month trend classes), `issues`.* The ASF Community Metrics label each project's last twelve months `dormant`, `atRisk` or `declining` (the others are not flagged).

```js
A.issues.aggregate([
  { $match: { project: { $ne: null }, state: "closed", created: { $gte: ISODate("2023-01-01") } } },
  { $group: { _id: "$project", closed: { $sum: 1 }, avgDaysToClose: { $avg: { $divide: [{ $subtract: ["$closed", "$created"] }, 86400000] } }, avgReopens: { $avg: "$reopenCount" } } },
  { $lookup: { from: "projectSummary", localField: "_id", foreignField: "_id", as: "s" } }, { $unwind: "$s" },
  { $group: { _id: { $ifNull: ["$s.activity12m.trend", { $cond: [{ $ne: ["$s.activity12m.commits", null] }, "notFlagged", "noMetrics"] }] },
              projects: { $sum: 1 }, avgDaysToClose: { $avg: "$avgDaysToClose" }, avgReopens: { $avg: "$avgReopens" } } }])
```
Replace the date and the measures (first response time, share of closed items, bug share) to taste. What to watch for: the trend classes describe only the last year before the snapshot, so this is a cross-section,
not a prediction; only 217 projects have metrics, and the tracker data of the dormant ones may stop before 2023. Check the group sizes before comparing averages.

### E1. How do issue lifecycles differ across the three trackers?
*Needs `issues`.*

```js
A.issues.aggregate([
  { $match: { created: { $gte: ISODate("2015-01-01") } } },
  { $group: { _id: { source: "$source", kind: "$kind" }, items: { $sum: 1 },
              closedShare: { $avg: { $cond: [{ $eq: ["$state", "closed"] }, 1, 0] } },
              answeredShare: { $avg: { $cond: [{ $ne: ["$firstResponse", null] }, 1, 0] } },
              reopenedShare: { $avg: { $cond: [{ $gt: ["$reopenCount", 0] }, 1, 0] } },
              medianDaysToClose: { $median: { input: { $cond: [{ $eq: ["$state", "closed"] }, { $divide: [{ $subtract: ["$closed", "$created"] }, 86400000] }, null] }, method: "approximate" } },
              medianHoursToFirstResponse: { $median: { input: { $cond: [{ $ne: ["$firstResponse", null] }, { $divide: [{ $subtract: ["$firstResponse", "$created"] }, 3600000] }, null] }, method: "approximate" } } } }])
```
(`$median` needs MongoDB 7; on older versions use `$avg` or export to pandas.) The fields are normalized so the trackers can be compared, but the processes differ: a Jira issue goes through a workflow, Bugzilla has `RESOLVED` before `CLOSED`, GitHub issues are simply open or closed (pull requests, closed by merging or rejecting, are in `pulls`). Compare like with like (`kind`), look at `resolution` and `type`, and restrict to the same
projects when you compare trackers (the three groups come from different projects and eras otherwise). `firstResponse` is the first comment by somebody other than the author (in `pulls`: comment, review or review comment).

## 5. Commits, files and the code

The dataset describes the git history of every repository down to the patch of each commit; the clones themselves are not included. A commit exists in three places, from thin to heavy:

| Where | Collection | One document per | Has |
|---|---|---|---|
| `alparet` | `commits` | commit | thin, for joins and counts: `project`, dates, `author` (`git:<email>`, GitHub login, `person`), `parents`, `merge`, the totals `filesChanged`, `additions`, `deletions`, `ref` |
| `alparet-github` | `commits` | commit | GitHub's data (author and committer with GitHub's login) plus from git: the **message**, `parent_shas`, and the **files** the commit changed, nested in `files` (`path`, `old_path` for renames and copies, `status` A/M/D/R/C/T, `additions`, `deletions`, `binary`; at most 10,000 per commit, then `files_truncated`) |
| `alparet-github` | `tags` | tag | the tag, `annotated`, the commit it points to (`sha`), `in_history` (that commit is on the default branch), date, tagger; GitHub's `releases` of the same database join by `repo_name` and `tag_name` |
| `alparet-git` | `commitCode` | commit | the patch (see below); a database of its own, which you can load or leave out |

All three commit collections use the same `_id`, `<repo_name>___<sha>`. A database cannot join another one inside an aggregation, so work in two steps when you need both sides:

```js
const G = db.getSiblingDB("alparet-github");
// the files of a commit, the commits that changed a file, the files that change together with it
G.commits.findOne({ _id: "apache_zookeeper___<sha>" }, { message: 1, files: 1 })
G.commits.find({ repo_name: "apache_zookeeper", "files.path": "zookeeper-server/src/main/java/org/apache/zookeeper/server/DataTree.java" }, { sha: 1, message: 1 })
G.commits.aggregate([{ $match: { repo_name: "apache_zookeeper", "files.path": /DataTree\.java$/ } }, { $unwind: "$files" },
  { $group: { _id: "$files.path", commits: { $sum: 1 } } }, { $sort: { commits: -1 } }, { $limit: 10 }])
// the tags of a project
G.tags.find({ repo_name: "apache_zookeeper", annotated: true }, { name: 1, date: 1, sha: 1, in_history: 1 }).sort({ date: -1 }).limit(5)
// the files changed to fix an issue: find the commits in alparet (links), then read them in alparet-github
const ids = A.linksCommitIssue.find({ to: "jira:12492273" }).map(l => l.from);
G.commits.find({ _id: { $in: ids } }, { message: 1, "files.path": 1 })
```

**The patches in `alparet-git`.** One document per commit, with the same `_id` as the commits: `repo_name`, `sha`, `patch` (the unified diff, empty for merges), `patch_bytes` (its size before filtering), `omitted_files` and `truncated`.
They were built with a default policy that keeps the collection to a manageable size: the repositories of web sites (`tools/websiterepos.txt`: generated pages) are left out, so are the diffs of generated, minified, lock and vendored files (a one-line note
in the patch says so), and the diff of a file is cut at 100 KB and of a commit at 4 MB.
```js
// alparet-git.commitCode
const C = db.getSiblingDB("alparet-git");
C.commitCode.find({ repo_name: "apache_zookeeper", patch: /ConcurrentHashMap/ }, { sha: 1 })       // commits whose patch mentions a word
const c = G.commits.findOne({ repo_name: "apache_zookeeper", message: /ZOOKEEPER-1234/ });
C.commitCode.findOne({ _id: c._id }, { patch: 1 })                                                   // the patch of the commit that mentions an issue
```

**Getting the complete files, or another policy.** For the content of a file at any revision, clone the repository: the repo `apache_<name>` is `https://github.com/apache/<name>`, and every commit `sha` is a commit of it:
```
git clone https://github.com/apache/zookeeper.git
git -C zookeeper show <sha>                 # message and patch of a commit
git -C zookeeper show <sha>:<path>          # a file as it was after that commit
git -C zookeeper log -p --follow -- <path>  # the history of a file with its patches
```
(The same commit hash identifies the commit in the Software Heritage archive: `swh:1:rev:<sha>`. If a repository was rewritten or removed on GitHub after the snapshot, some hashes may no longer exist there.)
`tools/build_commit_code.py` builds the collection `commitCode` from clones that you make yourself, for example with another policy (`--source-only` keeps only source code and documentation, `--all` everything including the web site repos and no cut per file) or for projects you added:
```
python tools/build_commit_code.py --clones clones --clone --project zookeeper --source-only   # clones what is missing into ./clones, then builds alparet-git.commitCode
python tools/build_commit_code.py --clones /data/my-clones --repo apache_zookeeper --all      # uses clones you already have (<owner>_<repo>, <owner>_<repo>/sourcecode or <owner>_<repo>.git)
```
The patches are by far the largest part of the data.
With `--all`, the repositories of generated web sites make the collection much larger.

## 6. More recipes

**The text of an issue or pull request.** `issues` and `pulls` are thin; follow `ref` into the raw database (needs that layer):
```js
const w = A.issues.findOne({ key: "SANTUARIO-100" });
db.getSiblingDB("alparet-jira").issues.findOne({ _id: w.ref.id }, { summary: 1, description: 1 })
db.getSiblingDB("alparet-jira").comments.find({ issue: w.ref.id }).sort({ created: 1 })          // comments; events = every field change, worklogs = time spent
// GitHub: db.getSiblingDB("alparet-github").issues / pulls .findOne({ _id: w.ref.id }); comments: issueComments / pullConversationComments / pullReviews / pullComments / pullEvents by repo_name + number
// Bugzilla: db.getSiblingDB("alparet-bugzilla").bugs.findOne({ _id: w.ref.id }); comments and events by bug_id
```

**What changed in a commit's issue, who closed what.**
```js
A.linksCommitIssue.find({ from: "apache_ant___<sha>" })           // the issues and bugs this commit refers to (linksCommitPull: the pull requests)
A.linksCommitIssue.find({ to: "jira:12492273" })                  // the commits that refer to this issue
```

**Duplicates, blockers, sub-tasks and migrations.** `linksIssueIssue` has one document per link between two issues, with a normalized `relation` (`duplicates`, `blocks`, `part-of`, `clones`, `causes`, `supersedes`, `fixes`, `split-into`, `migrated-from`, `relates`) and the `linkType` of the tracker; `from` and `to` are `issues._id` (both ends are in the data); `linksPullIssue` has the pull requests that fix an issue:
```js
A.linksIssueIssue.find({ relation: "duplicates", toKey: "SANTUARIO-100" })           // what was reported as a duplicate of an issue
A.linksIssueIssue.aggregate([{ $match: { crossProject: true } }, { $group: { _id: { from: "$fromProject", to: "$toProject" }, links: { $sum: 1 } } }, { $sort: { links: -1 } }])   // which projects depend on each other
A.linksPullIssue.find({ relation: "fixes", method: "github-closing", to: "github-issue:306035100" })   // the pull request that closes a GitHub issue
```

**Releases.** `releases` has one document per release of a component of a project, with what names it (`catalog`, `jira`, `tags`, `githubReleases`, `milestones`); `linksIssueRelease` says which issues were fixed in it (`role: "fix"`), affect it (`affects`) or have it as milestone (`linksPullRelease`: the pull requests with the milestone):
```js
A.releases.find({ project: "accumulo", sources: { $all: ["catalog", "jira", "tag"] } }).sort({ date: -1 })   // releases known to the catalog, Jira and git
A.linksIssueRelease.find({ to: "accumulo:main:2", role: "fix" })                         // the issues fixed in Accumulo 2.0
const r = A.releases.findOne({ _id: "accumulo:main:2" }); r.tags[0].sha                   // the commit of its tag: commits._id is "apache_accumulo___" + sha
```

**GitHub project boards.** The boards are in the raw GitHub database (`projects`, `projectItems`; an item refers to an issue or pull request by `content.repo_name` and `content.number`).

**From Python.**
```python
import pandas as pd
from pymongo import MongoClient
a = MongoClient("mongodb://localhost:27017")["alparet"]
items = pd.DataFrame(a["issues"].find({"project": "santuario"}, {"source": 1, "kind": 1, "state": 1, "created": 1, "closed": 1, "author.person": 1}))
```
Always pass a projection, and filter on an indexed field first (`project`, `source`+`tracker`, `author.person`, `created`, `from`, `to`).
{% endraw %}

## 7. Rebuilding the dataset

Every derivation is a script. The [README](https://github.com/AuthEceSoftEng/alparet/blob/main/README.md) lists the scripts in run order, what each one reads and writes, and how to rerun them for a new snapshot.
