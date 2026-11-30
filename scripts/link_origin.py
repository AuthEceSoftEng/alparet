"""
The origin of a link: how it came to be, in two words that mean the same in every link collection (SCHEMA.md, section 6, defines them and describes every method).

    recorded    the source system itself states the relationship (GitHub's own records of references, closings and pull request commits; Jira links, parents and versions; Bugzilla fields;
                the project's declared bug database; a GitHub milestone). It is copied as stored, so it is as reliable as the source.
    extracted   derived by a rule: a deterministic rule on identifiers (the same email, an email equal to an Apache id, a key equal to a project name), a pattern in free text (a Jira key
                or #123 in a commit message), a hand-checked table, or a similarity (the start of a name, the normalized version of a release). The field method names the rule.

There is no score and no confidence: a link exists or it does not. ORIGINS is the one table that maps the method of every kind of link (the keys name the kind: linksCommit stands for linksCommitIssue
and linksCommitPull, linksItem for linksIssueIssue and linksPullIssue, linksRelease for linksIssueRelease and linksPullRelease) to its origin; the builders of the links set the field origin from it
when they create a link.
"""

ORDER = ["recorded", "extracted"]  # from the more to the less certain

ORIGINS = {
	# linksTrackerProject.method
	"linksTrackerProject": {"doap": "recorded", "repomap": "recorded", "table": "extracted", "manual": "extracted", "name": "extracted", "repo": "extracted", "prefix": "extracted"},
	# linksCommitIssue.method and linksCommitPull.method
	"linksCommit": {"github-event": "recorded", "merge-commit": "recorded", "pull-commit": "recorded", "message-jira": "extracted", "message-bugzilla": "extracted", "message-github": "extracted"},
	# linksIssueIssue.method and linksPullIssue.method
	"linksItem": {"jira-issuelink": "recorded", "jira-parent": "recorded", "jira-bugzillaid": "recorded", "bugzilla-field": "recorded", "bugzilla-see-also": "recorded",
		"github-closing": "recorded", "github-connected": "recorded", "github-duplicate": "recorded"},
	# linksIssueRelease.method and linksPullRelease.method (the issue names the version itself; which release that version is, is the decision of releases)
	"linksRelease": {"jira-fixVersion": "recorded", "jira-affectsVersion": "recorded", "github-milestone": "recorded"},
	# linksAccountIdentity.methods (each kind of evidence of an account; the same-name ones are made by s5c, see SCHEMA.md, section 6.5)
	"linksAccountIdentity": {"commit-login": "recorded", "apache-email": "extracted", "same-email": "extracted", "noreply-email": "extracted", "jira-apache-id": "extracted",
		"same-name-no-conflict": "extracted", "same-name-pull-request": "extracted", "same-name-committer": "extracted", "same-name-email-domain": "extracted"},
}


def origin_of(collection, value):
	"""The origin of a link of the collection with this method or evidence; None when the value is not in the table (a link must not get an invented origin)."""
	return ORIGINS[collection].get(value)


def weakest(collection, values):
	"""The least certain origin of a list of evidence (linksAccountIdentity); None for an empty list."""
	origins = [ORIGINS[collection][v] for v in values if v in ORIGINS[collection]]
	return max(origins, key=ORDER.index) if origins else None
