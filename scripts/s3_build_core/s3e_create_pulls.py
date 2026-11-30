"""
Creates the collection pulls of the main database: one thin, normalized document per GitHub pull request. A pull request is not an issue (it carries code, reviews and a merge), so it has its own
collection next to issues (s3d). The text, the branches, the reviews and all other fields stay in the raw database alparet-github, reachable through ref.

    _id            "github-pull:<id>"
    ref            {coll: "pulls", id}: the document in alparet-github
    project        Apache project of the repo (collection linksTrackerProject), or null
    tracker        the repo_name
    key            apache_ant#123
    state          open | closed (a merged pull request is closed)
    status         the raw GitHub state
    resolution     merged | unmerged; null while open
    created, updated, closed     UTC dates
    author         {system github, id (the login), bot true | false}
    commentsCount  comments of the conversation
    reviewsCount   reviews
    firstResponse  date of the first comment, review or review comment by somebody other than the author, or null
    reopenCount    how many times it was reopened
    merged         true | false

Only GitHub repos whose download is complete are included (lastcrawlcomplete); a repo is replaced as a whole. Needs s2a (linksTrackerProject) and the GitHub download.

Usage:
    python scripts/s3_build_core/s3e_create_pulls.py [repo_name ...]
"""
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))  # the scripts folder, for _common
from _common import main_database, raw_database  # noqa: E402
from thin_common import account, comment_stats, count_by, date, first_response, login  # noqa: E402

REPOS = sys.argv[1:]  # only these repos (for tests)


def main():
	adb, gdb = main_database(), raw_database("github")
	links = {d["key"]: d["to"] for d in adb["linksTrackerProject"].find({"platform": "github"}, {"key": 1, "to": 1})}
	if not links:
		sys.exit("The collection linksTrackerProject is empty: run s2a_create_project_links.py first.")
	repos = sorted(d["repo_name"] for d in gdb["repos"].find({"lastcrawlcomplete": True}, {"repo_name": 1}) if not REPOS or d["repo_name"] in REPOS)
	total = 0

	def stats(coll, who, when, repo):
		return comment_stats(gdb[coll].aggregate([{"$match": {"repo_name": repo}}, {"$group": {"_id": {"i": "$pull_number", "a": "$" + who}, "n": {"$sum": 1}, "first": {"$min": "$" + when}}}], allowDiskUse=True))

	for k, repo in enumerate(repos, 1):
		project = links.get(repo)
		conv = stats("pullConversationComments", "user.login", "created_at", repo)
		revs = stats("pullReviews", "user.login", "submitted_at", repo)
		code = stats("pullComments", "user.login", "created_at", repo)
		reopened = count_by(gdb["pullEvents"].aggregate([{"$match": {"repo_name": repo, "event": "ReopenedEvent"}}, {"$group": {"_id": "$pull_number", "n": {"$sum": 1}}}]))
		docs = []
		for d in gdb["pulls"].find({"repo_name": repo}, {"number": 1, "state": 1, "merged": 1, "created_at": 1, "updated_at": 1, "closed_at": 1, "user": 1, "comments_total": 1, "reviews_total": 1}):
			closed = d.get("state") != "open"
			author = login(d.get("user"))
			by = {}
			for src in (conv, revs, code):
				for a, when in src.get(d["number"], [0, {}])[1].items():
					if when and (a not in by or when < by[a]):
						by[a] = when
			docs.append(dict(_id="github-pull:%s" % d["_id"], ref=dict(coll="pulls", id=d["_id"]), project=project, tracker=repo, key="%s#%d" % (repo, d["number"]),
				state="closed" if closed else "open", status=d.get("state"), resolution=("merged" if d.get("merged") else "unmerged") if closed else None,
				created=date(d.get("created_at")), updated=date(d.get("updated_at")), closed=date(d.get("closed_at")) if closed else None,
				author=account("github", author, bot=(d.get("user") or {}).get("type") == "Bot"), commentsCount=max(conv.get(d["number"], [0])[0], d.get("comments_total") or 0),
				reviewsCount=d.get("reviews_total") or 0, firstResponse=first_response(by, author), reopenCount=reopened.get(d["number"], 0), merged=bool(d.get("merged"))))
		adb["pulls"].delete_many({"tracker": repo})
		for i in range(0, len(docs), 5000):
			adb["pulls"].insert_many(docs[i:i + 5000], ordered=False)
		total += len(docs)
		print("github %d/%d %s: %d (total %d)" % (k, len(repos), repo, len(docs), total))
		sys.stdout.flush()
	for field in (["project", "created"], ["tracker"], ["author.id"], ["state"], ["closed"], ["key"]):
		adb["pulls"].create_index([(f, 1) for f in field])
	print("pulls: %d documents" % adb["pulls"].estimated_document_count())


if __name__ == "__main__":
	main()
