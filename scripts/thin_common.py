"""
Helpers shared by the builders of the thin core collections of the main database (issues, pulls): dates, accounts, first responses and the counting of comments.
"""
from datetime import datetime


def date(s):
	"""A GitHub / Bugzilla ISO string (2020-05-14T07:41:38Z) or a datetime as a naive UTC datetime."""
	if not s:
		return None
	if isinstance(s, datetime):
		return s
	return datetime.strptime(s[:19], "%Y-%m-%dT%H:%M:%S")


def account(system, ident, **extra):
	return dict(system=system, id=ident.lower() if system == "bugzilla" else ident, **extra) if ident else None


def first_response(by_author, author):
	"""by_author: {account: date of its first comment}; the earliest one of somebody other than the author."""
	dates = [d for a, d in by_author.items() if a != author and d]
	return min(dates) if dates else None


def comment_stats(cursor):
	"""Groups of {_id: {i: item, a: account}, n, first} -> item -> (number of comments, {account: first date})."""
	stats = {}
	for g in cursor:
		n, by = stats.setdefault(g["_id"]["i"], [0, {}])
		stats[g["_id"]["i"]][0] = n + g["n"]
		by[g["_id"].get("a")] = date(g["first"])  # a is missing for comments without author
	return stats


def count_by(cursor):
	return {g["_id"]: g["n"] for g in cursor}


def login(user):
	return (user or {}).get("login")
