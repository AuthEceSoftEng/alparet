# ALPARET: Apache Linked Project Artifacts for Repository Evolution Tracking

ALPARET is a dataset about the evolution of the projects of the Apache Software Foundation. It links **GitHub**, the ASF **Jira** and the ASF **Bugzilla** to the Apache projects and to each other: the issues, bugs, pull requests, commits, releases and people of the three systems,
the commit history down to the patches, the links between them and the foundation's own project metadata, in MongoDB. The guide with example queries is on the website, https://authecesofteng.github.io/alparet/ ;
the description of every database, collection and field and the rule of every link method is `SCHEMA.md` in the repository, https://github.com/AuthEceSoftEng/alparet , which also holds the code that builds the dataset.

## Files

One MongoDB archive (`mongodump`, gzip) per database. Each can be restored on its own.

| File | Contents |
|---|---|
| `alparet.archive.gz` | the Apache project metadata, the normalized core (issues, pull requests, commits, identities, releases), the links and a summary per project |
| `alparet-jira.archive.gz` | Jira: projects, issues, comments, change history, worklogs, users |
| `alparet-bugzilla.archive.gz` | Bugzilla: products, bugs, comments, history, users |
| `alparet-github.archive.gz` | GitHub: repos, issues, pull requests with reviews and comments, commits with their messages and files, tags, project boards |
| `alparet-git.archive.gz` | the patch of every commit (optional, the largest file) |

`alparet` alone is enough for studies of projects, trackers, commits and people; the raw databases (`alparet-jira`, `alparet-bugzilla`, `alparet-github`) hold the texts; `alparet-git` holds the patches.

## Restore

You need a running MongoDB (7 recommended) and the MongoDB Database Tools (`mongorestore`), https://www.mongodb.com/docs/database-tools/installation/installation/ . Download the archives you need into one folder and run, for each:

```
mongorestore --gzip --archive=alparet.archive.gz
mongorestore --gzip --archive=alparet-jira.archive.gz
mongorestore --gzip --archive=alparet-bugzilla.archive.gz
mongorestore --gzip --archive=alparet-github.archive.gz
mongorestore --gzip --archive=alparet-git.archive.gz
```

Each archive creates its database (with the same name) and its indexes. `--uri mongodb://host:port` selects another server; `--nsFrom 'alparet.*' --nsTo 'test-alparet.*'` restores a database under another name.

## Personal data

People are identified by one username per person. The data was copied from the databases of the project with a rule-based replacement; the original databases are not published.
- **The username** is the Apache id of the person, else their GitHub login, else their Jira username, else a generated name `user-` plus 8 hexadecimal characters of a keyed hash (HMAC-SHA256, with a secret key that is not published) of the person's lowest email. Logins and usernames of the platforms stay as they are.
- **Replaced by the username:** the names and emails of persons in the name and email fields (Apache people and rosters, project maintainers, identities, Jira display names and the display names in the Jira change history, Bugzilla real names, git author, committer and tagger names, GitHub profile names), in identifiers that were emails
  (Jira and Bugzilla users, git author ids, GitHub noreply addresses), and every email address inside the texts of commit messages, comments and descriptions. In commit messages and comments the standard trailers (`Signed-off-by`, `Co-authored-by`, `Reviewed-by`, ...), the lines that start with `Author:`, `Reviewers:`, `Reviewer:` or `From:`
  and the old-style credit `(Name via committer)` are rewritten the same way.
- **Removed:** the location, bio, company, Twitter handle and email of GitHub profiles and the maintainers' mail addresses of the project catalog.
- **Left as they are:** role and list addresses (`dev@...`, `noreply@...`), bot accounts, the original text of the commit patches, and names that appear inside running text.

For questions regarding personal data or removal requests, please contact thdiaman@issel.auth.gr .

## License and citation

The data (the collections, the links and the other derived data, and this documentation) is released under the Creative Commons Attribution 4.0 International License (CC BY 4.0, https://creativecommons.org/licenses/by/4.0/). It was collected from public systems of the Apache Software Foundation and of GitHub.
Please cite the dataset when you use it; the reference is on the website, https://authecesofteng.github.io/alparet/howtocite .
