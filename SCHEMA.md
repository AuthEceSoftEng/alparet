# Schema of the ALPARET databases

ALPARET lives in five MongoDB databases. The raw databases keep what the sources returned, with their own field names; the main database `alparet` holds the foundation's project metadata, a thin core that normalizes the sources, the links between things and a summary per project.
Each database can be loaded on its own.

| Database | Content |
|---|---|
| `alparet` | the Apache project metadata and everything derived from the raw databases: core entities, links, extracts |
| `alparet-jira` | raw download of the Apache Jira |
| `alparet-bugzilla` | raw download of the Apache Bugzilla |
| `alparet-github` | raw download of the GitHub repos of the `apache` organization and of its GitHub Projects boards, with the git history merged into the commits and the tags |
| `alparet-git` | the patch of every commit (large, optional) |

![The layers of the dataset: extract, links, core and the raw databases, with the collections of each layer and what refers to what](docs/assets/img/schema.svg)

# 1. `alparet` (main database)

## 1A. The Apache layer

The foundation's own metadata, one collection per entity.

### apacheProjects
One document per Apache project (PMC, committee, podling or retired project). `_id` is the project id (`kafka`). `kind` is `pmc`, `committee`, `retired`, `podling` or `other`.

| Field | Meaning |
|---|---|
| name, displayName | "Apache Kafka" (foundation), "Kafka" (Whimsy) |
| group, shortDesc, description, charter, homepage, site, mailList, rdf | descriptive fields |
| established, establishedText, establishedDate | month `YYYY-MM`; free text when Whimsy has a note; exact date (retired projects) |
| retired, retiredDate | month and exact date of the retirement |
| started, podlingStatus, sponsorPmc | podlings: start month, status (`current`, `graduated`, `retired`), sponsoring PMC |
| chair, reporting, report[], nextMeetingEpoch | board reporting |
| roster[{id, name, date}] | PMC members with the date they joined |
| committers[], pmcMembers[], ldapCreated, ldapModified, ldapModifiedBy | LDAP project group: committers and PMC members (Apache ids) |
| incubating, archived | project-level flags of the ASF Community Metrics repo map |

### apacheProducts
One document per entry of the Apache project catalog (DOAP), usually a component of a project. `_id` is the catalog id.

| Field | Meaning |
|---|---|
| name, description, shortDesc, homepage, downloadPage, mailingList, license | descriptive fields |
| pmc | the project (→ `apacheProjects`) |
| status, source, created | `active`, `retired`, `dormant` or `standing`; where the entry comes from; creation date |
| category[], programmingLanguage[] | classification |
| bugDatabase, repository[] | the issue tracker (e.g. the Jira browse URL) and the repositories |
| maintainer[{name, mbox}] | the maintainers |

### apacheRepos
One document per Apache repository. `_id` is the repository name (as in github.com/apache/<name>). Fields: `url`, `vcs` (`git` or `svn`), `project` (→ `apacheProjects`), `subRepo`, `defaultBranch`, `archived`.

### apachePeople
One document per Apache account. `_id` is the Apache id. Fields: `name`, `member` (ASF member), `groups[]` (projects the person belongs to), `ldapCreated` (account creation), `iclaSigned` (the id is in the ICLA list).

### apacheActivity
The last 12 months of a project (ASF Community Metrics), one document per project. `_id` is the project id.

| Field | Meaning |
|---|---|
| mailing | `{domain, timespan, lists[{name, listId, messages, participants, participantsPeakMonth, threads, months[...]}]}` |
| git | `{vcs, org, svnUrl, commits, committers, prsOpened, prsMerged, repoNames[], repos[{name, commits, committers, months[...]}]}` |
| trend | only for flagged projects: `{class (dormant, atRisk or declining), mailing{trendPct, recent, prior}, git{trendPct, recent, prior, total12Months}}` |

### apacheReleases
One document per release of the ASF release catalog. `_id` is `<project>/<release name>`. Fields: `project`, `name` (as published, with the version), `date`.

### downloads
The crawl log of the foundation's files, one document per file. It is not needed to use the data.

## 1B. Core, links and extracts

### Core

**issues**: one thin document per Jira issue, Bugzilla bug and GitHub issue, with the same fields, so that the three trackers can be queried and compared together. Titles, descriptions and comments stay in the raw databases (`ref`).

| Field | Meaning |
|---|---|
| `_id` | `jira:<issue id>`, `bugzilla:<bug id>`, `github-issue:<id>` |
| `source`, `kind` | `jira`, `bugzilla` or `github`; `issue` or `bug` |
| `ref` | `{coll, id}`: the document in the raw database of the source |
| `project` | the Apache project (through `linksTrackerProject`; null if unlinked) |
| `tracker`, `key` | the Jira key, Bugzilla product or GitHub `repo_name`; the issue key (`SANTUARIO-1`, the bug id, `apache_ant#123`) |
| `type`, `state`, `status`, `resolution` | the issue type; normalized `open` or `closed`; the raw status; the raw resolution |
| `created`, `updated`, `closed` | dates |
| `author`, `assignee` | `{system, id, person}` (GitHub also `bot`); `person` is the `identities._id` |
| `commentsCount`, `firstResponse`, `reopenCount` | the comments; the date of the first comment by somebody other than the author; the reopen events |

**pulls**: one thin document per GitHub pull request. Pull requests are not issues and have their own collection.

| Field | Meaning |
|---|---|
| `_id`, `ref` | `github-pull:<id>`; `{coll: "pulls", id}` |
| `project`, `tracker`, `key` | the Apache project; the `repo_name`; `apache_ant#123` |
| `state`, `status`, `resolution` | `open` or `closed` (a merged pull request is closed); the raw state; `merged` or `unmerged` (null while open) |
| `created`, `updated`, `closed`, `merged` | dates; `merged` is true or false |
| `author` | `{system "github", id, bot, person}` |
| `commentsCount`, `reviewsCount`, `firstResponse`, `reopenCount` | the comments and reviews; the date of the first comment, review or review comment by somebody other than the author; the reopen events |

**commits**: one thin document per commit; the message, names, emails and files stay in the raw document (`ref`).

| Field | Meaning |
|---|---|
| `_id` | `<repo_name>___<sha>`, also the id of the raw commit and of `alparet-git.commitCode` |
| `repo`, `sha`, `project` | the repo, the commit hash, the Apache project |
| `authoredAt`, `committedAt` | dates |
| `author` | `{system "git", id (the lower-cased email), login (the GitHub login, if GitHub resolved it), person}` |
| `committer` | `{system, id}` |
| `parents`, `merge` | the parent hashes; true for a merge commit |
| `filesChanged`, `additions`, `deletions`, `filesTruncated` | totals over the files; absent when the commit has no diff |
| `inGitHub` | false when only git has the commit |
| `ref` | `{coll: "commits", id}` |

**identities**: one document per person. Every account belongs to exactly one person; a person with a single account is a singleton.

| Field | Meaning |
|---|---|
| `_id` | `apache:<id>` when the person has an Apache account, else their first account |
| `name`, `names`, `emails` | the name, all names and all emails of the accounts |
| `accounts`, `systems` | `[{system, id}]`; the systems. Accounts are written `<system>:<id>`: `apache:<Apache id>`, `jira:<username>`, `bugzilla:<email>`, `github:<login>`, `git:<email>` |
| `apacheId` | the Apache id, if any |
| `isBot`, `botEvidence` | the bot flag and what it rests on (section 6.5) |
| `activity` | `{projects[], issues, pulls, commits, bySystem{}, firstActivity, lastActivity}`: the issues, pull requests and commits authored, and the Apache projects |

**releases**: one document per release (a version of a component of a project), joining the places that name it.

| Field | Meaning |
|---|---|
| `_id` | `<project>:<component>:<version>` (`main` for the project as a whole) |
| `project`, `component`, `version` | the version is the number in the name: `3.12.0`, `Commons Lang 3.12` and `LANG_3_12_0` are all `3.12` |
| `name`, `parsed`, `sources` | the name, how it was parsed, and the places that name the release |
| `catalog`, `jira`, `tags`, `candidateTags`, `githubReleases`, `milestones` | what each place says: the release catalog, the Jira versions, the git tags (and `candidateTags` for -rc, -m and -snapshot builds), the GitHub releases and milestones |
| `how` | how the sources were joined: `component`, `project` or `version` |
| `date`, `dateSpreadDays` | the date of the release and the days between the earliest and latest date of the sources |
| `origin` | `extracted` with two or more sources put together, `recorded` for a release named by one source |
| `fixedIssues`, `affectingIssues`, `milestoneIssues`, `milestonePulls` | the issues and pull requests that name the release |

### Links

One collection per kind of link, named `links` plus what it links. Every link has `from` and `to` (the ids of its two ends, both always set), `method` (the rule that made it) and `origin` (`recorded` or `extracted`); the tables list the other fields. Section 6 says what the links mean.

**linksTrackerProject**: a Jira project, Bugzilla product or GitHub repo to the Apache project it belongs to. A tracker has exactly one project; a project has many trackers.

| Field | Meaning |
|---|---|
| `_id`, `from` | `<platform>:<key>` |
| `to` | the Apache project (null when not linked) |
| `platform`, `key`, `name` | `jira`, `bugzilla` or `github`; the key; the name |
| `items` | the number of issues and pull requests of the tracker |

**linksCommitIssue** and **linksCommitPull**: a commit to the issue or bug (`linksCommitIssue`) or the pull request (`linksCommitPull`) it refers to.

| Field | Meaning |
|---|---|
| `_id` | `<commit>><toKey>:<method>` |
| `from`, `to` | `commits._id`; `issues._id` or `pulls._id` |
| `toKey`, `repo`, `sha`, `project`, `source` | the target's key, the commit's repo, hash and project, and where the target is |
| `evidence` | the matched text or the GitHub event |

**linksIssueIssue** and **linksPullIssue**: a link between two issues (`linksIssueIssue`), or from a pull request to the issue it fixes (`linksPullIssue`), taken from the structured records of the trackers, not from text.

| Field | Meaning |
|---|---|
| `_id` | `<from>><to>:<relation>:<method>` |
| `from`, `to` | `issues._id` or `pulls._id` |
| `fromKey`, `toKey`, `fromProject`, `toProject` | the readable keys and the projects |
| `crossProject` | true when the two projects differ |
| `relation`, `directed` | with a direction ("from relation to"): `duplicates`, `blocks`, `part-of`, `clones`, `causes`, `supersedes`, `fixes`, `split-into`, `migrated-from`; without one: `relates`, `other`. `directed` says which |
| `linkType` | the tracker's own type (Jira link type, Bugzilla field, GitHub reference) |

**linksIssueRelease** and **linksPullRelease**: an issue or pull request to a release, with a role.

| Field | Meaning |
|---|---|
| `_id` | `<from>><to>:<role>` |
| `from`, `to` | `issues._id` or `pulls._id`; `releases._id` |
| `fromProject`, `toProject` | the projects |
| `role` | `fix` (Jira `fixVersions`), `affects` (Jira `versions`) or `milestone` (the GitHub milestone) |

**linksAccountIdentity**: an account to the person it belongs to.

| Field | Meaning |
|---|---|
| `_id`, `from` | `<system>:<id>` |
| `to` | `identities._id`, the person |
| `system`, `account`, `name`, `isBot` | the account |
| `methods` | the evidence for joining the account to its person (section 6.5); empty for an account that is alone |

### Extracts

**projectSummary**: one document per Apache project with a tracker or repo, the place to start.

| Field | Meaning |
|---|---|
| `_id`, `name`, `kind`, `established`, `retired`, `podlingStatus` | the project |
| `platforms`, `platformCount` | `{github, jira, bugzilla: {keys, items, first, last}}`; how many platforms |
| `commits` | `{total, first, last}` |
| `timeline` | `[{source, kind, year, opened, closed}]`: issues, bugs and pull requests per year and kind, commits as `git` |
| `activity12m`, `community`, `releases` | mail messages, commits, committers, pull requests and trend class of the last 12 months; the community; the releases |

# 2. `alparet-jira` (Apache Jira)

Jira projects are identified by their key (`KAFKA`); `projectname` in every collection is that key. People appear as Jira usernames (no emails). Every project document has `lastcrawled` and `lastcrawlcomplete`.

| Collection | `_id` | Fields |
|---|---|---|
| `projects` | project id | key, name, description, lead, projectTypeKey, projectCategory, components[], versions[], issueTypes[], roles, archived, url, lastcrawled, lastcrawlcomplete |
| `issues` | issue id | id, key (`KAFKA-123`), projectname, summary, description, issuetype{}, status{}, priority{}, resolution{}, created, updated, resolutiondate, reporter, creator, assignee (usernames), components[], versions[], fixVersions[], votes, watches, and the many less common and project-specific fields, e.g. `bugzillaid` (the id of the bug in the old Bugzilla), labels, issuelinks, parent, subtasks, attachment |
| `comments` | comment id | id, issue (→ `issues._id`), projectname, author, body, created, updated, updateAuthor |
| `events` | change id | id, issue, projectname, author, created, items[] (the field changes of one changelog entry) |
| `worklogs` | worklog id | id, issue, issueId, projectname, author, started, timeSpent, timeSpentSeconds, comment, created, updated, updateAuthor |
| `users` | username | name, key, displayName, active, timeZone, projectname[] (the projects where the user appears) |

# 3. `alparet-bugzilla` (Apache Bugzilla)

`projectname` is the product name. People appear as emails. Every product document has `lastcrawled` and `lastcrawlcomplete`.

| Collection | `_id` | Fields |
|---|---|---|
| `projects` (products) | product id | name, description, classification, is_active, components[], versions[], milestones[], default_milestone, has_unconfirmed, lastcrawled, lastcrawlcomplete |
| `bugs` | bug id | id, product, projectname, component, summary, status, resolution, priority, severity, version, target_milestone, platform, op_sys, classification, creator, assigned_to (emails), creator_detail and assigned_to_detail (ids → `users`), creation_time, last_change_time, is_open, is_confirmed; less common: cc, keywords, depends_on, blocks, dupe_of, url |
| `comments` | comment id | id, bug_id (→ `bugs._id`), projectname, count, creator, creation_time, text, is_private |
| `events` | `<bug id>_<n>` | id, bug_id, projectname, who, when, changes[] |
| `users` | user id | id, name, real_name, email, projectname[] |

# 4. `alparet-github` (GitHub)

`repo_name` is `<owner>_<repo>` (`apache_kafka`). People appear as `{login, id, type}` (type: User, Bot, ...). The documents of a repo come from the GraphQL API except `contributors` (REST); GitHub's own totals per repo are in `stats`. Every repo document has `lastcrawled` and `lastcrawlcomplete`.

| Collection | `_id` | Fields |
|---|---|---|
| `repos` | repo id | repo_name, full_name, name, description, homepage, html_url, created_at, updated_at, pushed_at, archived, disabled, fork, private, mirror, empty, is_template, size_kb, has_issues, has_projects, has_discussions, has_wiki, discussions_count, stargazers_count, forks_count, watchers_count, language, languages{}, topics[], parent, license, default_branch, lastcrawled, lastcrawlcomplete |
| `stats` | repo id | repo_name, issues, pulls, commits, commit_comments, milestones, releases (GitHub's totals when the repo was crawled) |
| `issues` (no pull requests) | issue id | id, node_id, number, repo_name, title, body, state, state_reason, type, locked, created_at, updated_at, closed_at, user, author_association, milestone (number), labels[], assignees[], and the totals labels_total, assignees_total, comments_total, events_total |
| `issueComments` | comment id | id, node_id, issue_number, repo_name, body, created_at, updated_at, user, author_association |
| `issueEvents` | event node id | id, event (ClosedEvent, LabeledEvent, ReferencedEvent, ...), issue_number, repo_name, created_at, actor, label, assignee, previous_title, current_title, milestone_title, state_reason, closer{type, sha, number, repo}, commit{sha, repo}, source{type, number, repo}, will_close_target, subject, canonical, from_repo |
| `pulls` | PR id | id, node_id, number, repo_name, title, body, state, merged, draft, locked, created_at, updated_at, closed_at, merged_at, user, merged_by, author_association, base{ref, sha}, head{ref, sha}, merge_commit_sha, additions, deletions, changed_files, milestone, labels[], closing_issues[{number, repo}], ci_state, ci_commit, and the totals labels_total, closing_issues_total, comments_total, reviews_total, commits_total |
| `pullConversationComments` | comment id | id, pull_number, repo_name, body, created_at, updated_at, user, author_association |
| `pullReviews` | review id | id, pull_number, repo_name, state (APPROVED, CHANGES_REQUESTED, COMMENTED, DISMISSED), body, submitted_at, commit_id, user, author_association, comments_total |
| `pullComments` (review comments on code) | comment id | id, pull_number, review_id, repo_name, body, path, position, outdated, in_reply_to_id, commit_id, original_commit_id, created_at, updated_at, user, author_association |
| `pullEvents` | event node id | like `issueEvents` with pull_number, plus merge_ref, requested_reviewer (the pull request timeline: merged, ready for review, review requested, ...) |
| `pullCommits` | `<repo>___<pr>_<sha>` | id, pull_number, repo_name, sha, author{name, email, user}, committer, committed_date |
| `commits` | `<repo>___<sha>` | from GitHub: sha, repo_name, committed_date, author and committer {name, email, user{login, id}}; from git: the fields below |
| `commitComments` | comment id | id, commit_id, path, position, body, repo_name, created_at, updated_at, user, author_association |
| `contributors` (REST) | `<repo>___<user id>` | login, id, type, contributions, repo_name |
| `milestones` | node id | id, number, title, description, state, due_on, created_at, updated_at, closed_at, creator, repo_name |
| `releases` | release id | id, tag_name, tag_commit, name, body, draft, prerelease, created_at, published_at, author, repo_name |
| `tags` | `<repo_name>___<tag>` | repo_name, name, annotated, sha (the commit the tag points to), in_history (the commit is in the default-branch history of `commits`), date, tagger {name, email}, subject |
| `users` (profiles of the logins) | login | login, found, id, type, name, email, company, location, bio, website, twitter, hireable, created_at, updated_at, followers, following, public_repos, organizations[], downloaded |

**Git data in `commits`.** The git history of the repo (default branch) adds these fields to the commits of the GitHub download (same `_id`):

| Field | Meaning |
|---|---|
| `message`, `authored_date`, `parent_shas` | the full message, the author date, the hashes of the parents in order |
| `files_changed`, `additions`, `deletions` | totals; absent for commits without a diff |
| `files` | one nested entry per changed file: `path`, `old_path` (renames and copies), `status` (`A` added, `M` modified, `D` deleted, `R` renamed, `C` copied, `T` type change), `additions`, `deletions`, `binary` |
| `files_truncated` | true if there were more than 10,000 files (the totals stay exact) |
| `git_only` | true for a commit that the GitHub download did not list: the document is made from git alone |

GitHub Projects (v2) boards of the `apache` organization. A board item that is an issue or pull request stores only a reference (`content`).

| Collection | `_id` | Fields |
|---|---|---|
| `projects` (boards; not the Apache projects of `alparet`) | node id | project_key (`apache_12`), org, number, title, shortDescription, closed, public, creator, createdAt, updatedAt, url, lastcrawled, lastcrawlcomplete |
| `projectFields` | node id | project_key, name, dataType, options, iterations |
| `projectViews` | node id | project_key, name, layout, number |
| `projectItems` | node id | project_key, type, content{type, repo_name, number, content_id, in_repo_dataset} (or title and body for drafts), fieldValues, isArchived, removed, createdAt, updatedAt |
| `projectStatusUpdates` | node id | project_key, status, body, creator, createdAt, updatedAt |

# 4b. `alparet-git` (patches)

The patch (unified diff) of every commit, in a database of its own because it is large. Web-site repos and generated files are left out by default; `build_commit_code.py` of the deposit builds the collection from your own clones with another policy.

| Collection | `_id` | Fields |
|---|---|---|
| `commitCode` | `<repo_name>___<sha>`, the id of the commit in `alparet-github.commits` and `alparet.commits` | repo_name, sha, patch (unified diff, empty for merges), patch_bytes (size before filtering), omitted_files (diffs left out), truncated (a file diff or the patch was cut) |

# 5. How the databases relate

The keys that join the collections. No database joins another one: join inside `alparet`, then read the others by `_id`.

| From | To | Through |
|---|---|---|
| `alparet.apacheRepos` ↔ `alparet-github` | repo | `apacheRepos._id` is the repo name (`kafka`); `alparet-github.*.repo_name` is `apache_` + that name; `apacheRepos.project` → `apacheProjects._id` |
| Apache project ↔ Jira project, Bugzilla product, GitHub repo | project | `alparet.linksTrackerProject` (`from` = `platform:key` → `to` = the project) |
| `issues`, `pulls` → raw issue, bug, pull request | issue / pull request | `ref` (`coll`, `id`) in the raw database of `source`; the raw keys are `alparet-jira.issues.projectname`/`key`, `alparet-bugzilla.bugs.projectname`/`_id`, `alparet-github.issues`/`pulls` `repo_name` + `number` |
| `alparet-jira.issues.bugzillaid` → `alparet-bugzilla.bugs._id` | bug | the old Bugzilla id of an issue that was migrated (only a few projects still have their bugs in the Bugzilla download) |
| issue ↔ issue, pull request → issue | issue / PR | `linksIssueIssue` and `linksPullIssue`; the raw records are the Jira `issuelinks` and `parent`, the Bugzilla `dupe_of`, `blocks`, `depends_on`, GitHub `pulls.closing_issues` and the duplicate and connection events |
| release ↔ Jira version, tag, GitHub release, milestone | release | `alparet.releases` (`catalog`, `jira[].id`, `tags[]`, `githubReleases[]`, `milestones[]`); issues and pull requests to releases in `linksIssueRelease` and `linksPullRelease` |
| commit ↔ issue, pull request | commit / issue / PR | `linksCommitIssue` and `linksCommitPull`; GitHub's own links are in `issueEvents`/`pullEvents` (`closer.sha`, `commit.sha`), `pulls.merge_commit_sha`, `pulls.closing_issues`, `pullCommits.sha` |
| person across systems | person | `linksAccountIdentity` (`from` = `<system>:<id>` → `to` = the identity); the raw keys are the Apache id (`apachePeople._id`), the Jira username, the Bugzilla email, the GitHub login (`user.login`) and the git author email |
| thin commit ↔ raw commit ↔ patch | commit | `alparet.commits._id` = `alparet-github.commits._id` = `alparet-git.commitCode._id` |
| `alparet-github.tags` ↔ `alparet-github.releases` | tag / release | `repo_name` + `tag_name`; `releases.tag_commit` = `tags.sha` |
| `alparet-github.projectItems.content` → `issues` / `pulls` | issue or PR | `content.repo_name` + `content.number`, or `content.content_id` = `issues._id` / `pulls._id` |

# 6. The links: what they mean

A link **exists or it does not**: there is no score and no confidence. A link has both ends in the dataset; a rule that cannot decide makes no link. Every link says **by which method** it was made (`method`, the name of the rule) and **where it comes from** (`origin`).

| origin | Meaning |
|---|---|
| `recorded` | the source system itself stores the relationship (GitHub's records of references, closings and pull-request commits; a Jira issue link, parent or version; a Bugzilla field; the bug database a project declares; a GitHub milestone); it is copied as stored |
| `extracted` | derived by the rule that `method` names |

Filter on it: `A.linksCommitIssue.find({ origin: "recorded" })`.

## 6.1 `linksTrackerProject`: which tracker belongs to which Apache project

| Method | Origin | Rule |
|---|---|---|
| `doap` | recorded | the project's own DOAP file names this Jira project as its bug database |
| `repomap` | recorded | the ASF's lists of repositories and projects name the repo's project |
| `table` | extracted | a Bugzilla product that cannot be matched by name, checked by hand |
| `manual` | extracted | a tracker no rule links, checked by hand against its description, category and lead |
| `name` | extracted | the tracker's key or name is the project id (or, ignoring dashes, a repo of it) |
| `repo` | extracted | the key or name equals a repo name of the project |
| `prefix` | extracted | the tracker's name starts with the project id and a dash |

Jira projects are linked by `doap`, `name`, `repo` or `prefix`, Bugzilla products by `table` or `name`, GitHub repos by `repomap`; `manual` applies to any platform. A tracker that nothing links has `to: null` and no method.

## 6.2 `linksCommitIssue` and `linksCommitPull`: which issue or pull request does a commit refer to

A link means that the message **refers to** the issue (a mention counts); it does not claim that the commit fixes it. GitHub's recorded closing links say that.

| Method | Origin | Rule |
|---|---|---|
| `github-event` | recorded | GitHub's timeline recorded that the commit referenced or closed the issue or pull request |
| `merge-commit` | recorded | the commit is the merge commit of the pull request |
| `pull-commit` | recorded | the commit is one of the commits of the pull request |
| `message-jira` | extracted | a Jira key (`SANTUARIO-123`) in the message whose issue is in the dataset; the key of an issue that was moved to another Jira project is followed to the issue it became |
| `message-bugzilla` | extracted | `bug 123`, `Bugzilla 123`, `show_bug.cgi?id=123`, `PR: 123`; kept only when the bug belongs to the same Apache project as the repo |
| `message-github` | extracted | `GH-123` or a `#123` of an issue or pull request of the repo that GitHub did not record, when the title of the target is in the message or the commit was authored within 30 days of the target |

## 6.3 `linksIssueIssue` and `linksPullIssue`: how two issues relate, and which issues a pull request fixes

All of these are `origin: "recorded"`: the tracker stores the link, and `relation` is a normalization of the tracker's type; the raw type stays in `linkType`.

| Method | Note |
|---|---|
| `jira-issuelink` | Jira issue links |
| `jira-parent` | sub-task or parent of a Jira issue |
| `jira-bugzillaid` | the Jira issue was migrated from a Bugzilla bug; stored only when the bug is in the data and its summary is the same as the issue's |
| `bugzilla-field` | `dupe_of`, `blocks`, `depends_on` |
| `bugzilla-see-also` | URLs in `see_also` that name a bug, a Jira issue or a GitHub issue |
| `github-closing` | `closingIssuesReferences` of a pull request (a closing keyword or a manual link) |
| `github-connected` | manual links of the sidebar |
| `github-duplicate` | GitHub's `MarkedAsDuplicateEvent` (the issue marked as a duplicate of the canonical one) |

## 6.4 `releases`, `linksIssueRelease` and `linksPullRelease`: releases and what belongs to them

- **`linksIssueRelease`** and **`linksPullRelease`** are `origin: "recorded"`: the issue or pull request itself names the version (`jira-fixVersion`, `jira-affectsVersion`) or the milestone (`github-milestone`; the only source for pull requests).
- **`releases`** puts together the places that name a release (the catalog, the Jira versions, the git tags, the GitHub releases and milestones) by project, component and version; `how` says how the sources were joined, and `origin` is `extracted` when two or more sources were put together and `recorded` when one source names the release.

## 6.5 `linksAccountIdentity` and `identities`: which accounts are one person

Only explicit rules are used, never a name alone, and two Apache ids are never merged. `methods` lists the evidence of an account.

| Evidence | Origin | Rule |
|---|---|---|
| `commit-login` | recorded | GitHub resolved the commit's author email to this GitHub login |
| `apache-email` | extracted | an `@apache.org` email whose local part is an Apache id |
| `same-email` | extracted | the same email as git author, Bugzilla user or Jira username |
| `noreply-email` | extracted | a GitHub noreply email (`123+login@users.noreply.github.com`) is that login |
| `jira-apache-id` | extracted | the Jira username is an Apache id and the Jira user has the same display name, or works in a project the Apache id belongs to |
| `same-name-no-conflict`, `same-name-pull-request`, `same-name-committer`, `same-name-email-domain` | extracted | the same-name rules 1 to 4 below |

Identities with the same full name that the evidence above did not join are merged by these rules. A pair of identities is in *conflict* when both have an account in the same system, their active years overlap and no login or email name links them.

| # | Condition | Outcome |
|---|---|---|
| 1 | no conflict | merge, method `same-name-no-conflict` |
| 2 | conflict, and a commit of one identity belongs to a pull request opened by the other | merge, method `same-name-pull-request` |
| 3 | conflict, and a commit authored by one identity was committed by the other | merge, method `same-name-committer` |
| 4 | conflict, and the two share an email domain that is not a public mail provider | merge, method `same-name-email-domain` |
| 5 | conflict, none of 2 to 4 | not merged |

Every merged account carries the method of its rule in `methods`, so a user can keep only some rules (for example `methods: 'same-name-pull-request'`). `identities.isBot` rests on GitHub's account type, `[bot]` logins, a list of known automation accounts, mailing-list addresses and names; `botEvidence` says which.
