"""
Pseudonymization of the published copy of the databases (used by make_public_copy.py; the databases themselves are never changed).

Every person (an identity of the collection identities) gets one username: the Apache id, else the GitHub login, else the Jira username (a handle without spaces or "@"),
else a generated name "user-" plus 8 hexadecimal characters of a keyed hash (HMAC-SHA256) of the person's lowest email. Names and emails of persons are then replaced by that username:

  - the name fields (real names of the Apache people and roster, project maintainers, identities, Jira display names, Bugzilla real names, git author, committer and tagger names,
    GitHub profile names; also the display names in the Jira change history) become the username;
  - every email (as an id, a field or inside a text) becomes the username; as a whole value (an id) a further email of the same person gets a suffix, username#2, so that ids stay unique;
    Jira usernames and Bugzilla ids that are emails or contain spaces are treated the same way;
  - in texts (commit messages, comments, descriptions) three fixed conventions are rewritten: the standard trailers (Signed-off-by, Co-authored-by, Reviewed-by, ...) keep their key and carry
    the username; lines that start with Author:, Reviewers:, Reviewer: or From: keep only the login of "Name <login>" (a known full name without a login becomes its username); and the credit
    "(Name via committer)" of the old SVN commits becomes "(username via committer)";
  - the profile details (location, bio, company, twitter, email) of GitHub profiles, the profile urls of Jira users (they contain the username), the emails of project maintainers and the field emails of identities are removed.
Logins and usernames that are handles stay as they are. Role and list addresses (dev@..., noreply@...), the accounts of bots and the patches are left untouched; names inside free text stay.

The key and the mapping are kept together in the folder private/ of the repository (it is in .gitignore and never goes into a dump): private/pseudonym.key (created on first use) and
private/pseudonyms.csv (person, email and account, as type;key;value). The mapping is read back on later copies, so the usernames stay the same when the databases change.
"""
import csv
import hashlib
import hmac
import os
import re
import secrets
from collections import defaultdict

HERE = os.path.dirname(os.path.abspath(__file__))
PRIVATE = os.path.join(os.path.dirname(HERE), "private")
KEY_FILE = os.path.join(PRIVATE, "pseudonym.key")
MAP_FILE = os.path.join(PRIVATE, "pseudonyms.csv")

SYSTEMS = ("apache", "jira", "bugzilla", "github", "git")
EMAIL = re.compile(r"(?<![A-Za-z0-9._%+\-])[A-Za-z0-9._%+\-]+@[A-Za-z0-9\-]+(?:\.[A-Za-z0-9\-]+)+")  # starts only at the start of a run of such characters: linear on a long text without emails
WHOLE = re.compile(r"^(?:(apache|jira|bugzilla|github|git):)?(" + EMAIL.pattern + r")$")
SPACE = re.compile(r"\s")
WORDS = re.compile(r"[^\W\d_]+(?:['\u2019.-][^\W\d_]+)*", re.U)
AUTHOR_LINE = re.compile(r"^([ \t>*-]*(?:authors?|reviewers?|from)[ \t]*:[ \t]*)(.+)$", re.I | re.M)
ITEM = re.compile(r"([ \t]*)[^<>,\n]*?<([^<>\s]+)>")
VIA = re.compile(r"\(([^()\n]{3,60}?) via ([A-Za-z0-9_.\-]{2,30})\)")
PERSON_NAME = re.compile(r"^[A-Z][\w'\u2019.-]+(?: [A-Z][\w'\u2019.-]+){1,3}$")
TRAILER = re.compile(r"^(signed-off-by|co-authored-by|reviewed-by|reported-by|tested-by|acked-by|suggested-by|helped-by|submitted-by|patch-by|requested-by)[ \t]*:[ \t]*(.*?)[ \t]*$", re.I | re.M)
ROLE_LOCALS = {"dev", "user", "users", "commits", "notifications", "issues", "private", "general", "jira", "bugs", "announce", "cvs", "svn", "builds", "infra", "root", "webmaster", "nobody",
	"admin", "noreply", "no-reply", "git", "support", "info", "security", "legal", "board", "members", "priv", "reviews", "site-dev", "builds", "operations", "press", "trademarks"}
PERSON_ITEM_FIELDS = {"assignee", "reporter", "reviewer", "reviewers", "authors", "author", "shepherd", "committer", "developer", "tester", "owner"}  # fields of the Jira change history that hold users
JIRA_USER_FIELDS = {"issues": ("assignee", "reporter", "creator", "reviewer"), "comments": ("author", "updateAuthor"), "events": ("author",), "worklogs": ("author", "updateAuthor")}


class Pseudonymizer:
	def __init__(self, adb):
		os.makedirs(PRIVATE, exist_ok=True)
		self.key = self._key()
		self.saved = self._read()
		self.person_user = {}  # person id -> username (not for bots)
		self.person_of = {}  # (system, id) -> person id
		self.keep_accounts = set()  # accounts of bots
		self.keep_emails = set()
		self.tokens = {}  # ("email", email) or ("account", "system:id") -> the value that replaces it as an id
		self.email_user = {}  # email -> username
		self.name_user = {}  # a full name (lower case words) -> username; "" when two persons have the name
		self._build(adb)

	# ---------------------------------------------------------------- key and mapping
	def _key(self):
		if os.path.exists(KEY_FILE):
			return bytes.fromhex(open(KEY_FILE, encoding="utf-8").read().strip())
		key = secrets.token_bytes(32)
		with open(KEY_FILE, "w", encoding="utf-8") as f:
			f.write(key.hex() + "\n")
		print("  pseudonyms: created the key", KEY_FILE)
		return key

	def _read(self):
		saved = {}
		if os.path.exists(MAP_FILE):
			with open(MAP_FILE, encoding="utf-8", newline="") as f:
				for row in csv.reader(f, delimiter=";"):
					if len(row) == 3 and row[0] != "type":
						saved[(row[0], row[1])] = row[2]
		return saved

	def mac(self, text, n=8):
		return hmac.new(self.key, text.encode("utf-8"), hashlib.sha256).hexdigest()[:n]

	def generated(self, text):
		"""A username made from a text (an email, an account or a name), the same text always gives the same username."""
		return "user-" + self.mac(text.lower())

	@staticmethod
	def name_key(name):
		return " ".join(w.lower() for w in WORDS.findall(name or ""))

	def user_of_name(self, name):
		"""The username of a person's full name (a generated one for a name that no identity has or that two have)."""
		return self.name_user.get(self.name_key(name)) or self.generated(self.name_key(name) or name)

	@staticmethod
	def clean(handle):
		return bool(handle) and "@" not in handle and not SPACE.search(handle) and "#" not in handle and len(handle) <= 60

	def _choose(self, pid, accounts, used):
		cand = None
		for system in ("apache", "github", "jira"):
			found = sorted(i for s, i in accounts if s == system and self.clean(i))
			if found:
				cand = found[0]
				break
		if cand is None:
			base = sorted(i.lower() for s, i in accounts if "@" in i) or sorted(i for s, i in accounts)
			cand = self.generated(base[0])
		user, n = cand, 4
		while user.lower() in used:
			user, n = cand + "-" + self.mac(pid, n), n + 2
		return user

	def _build(self, adb):
		persons, person_names, candidates = [], {}, {}
		for d in adb["identities"].find({}, {"accounts": 1, "isBot": 1, "names": 1, "name": 1}).sort("_id", 1):
			persons.append((d["_id"], bool(d.get("isBot")), sorted((a["system"], a["id"]) for a in d.get("accounts") or [])))
			person_names[d["_id"]] = (d.get("names") or []) + ([d["name"]] if d.get("name") else [])
		used = {v.lower() for (t, _), v in self.saved.items() if t == "person"}
		new = []
		for pid, bot, accounts in persons:
			for a in accounts:
				self.person_of[a] = pid
			if bot:
				self.keep_accounts.update(accounts)
				self.keep_emails.update(i.lower() for _, i in accounts if "@" in i)
				continue
			user = self.saved.get(("person", pid))
			if user is None:
				user = self._choose(pid, accounts, used)
				new.append(("person", pid, user))
			used.add(user.lower())
			self.person_user[pid] = user
			for n in person_names.get(pid, ()):
				key = self.name_key(n)
				if key and " " in key:
					candidates.setdefault(key, {})[user] = pid.startswith("apache:")
		for key, users in candidates.items():  # a name of two persons belongs to the one with an Apache id, if only one has
			committers = [u for u, apache in users.items() if apache]
			self.name_user[key] = next(iter(users)) if len(users) == 1 else (committers[0] if len(committers) == 1 else "")
		used_tokens = {v for (t, _), v in self.saved.items() if t in ("email", "account")}  # tokens with a "#" cannot be the username of another person
		for pid, bot, accounts in persons:
			if bot:
				continue
			user = self.person_user[pid]
			for s, i in accounts:
				if "@" in i:
					key = ("email", i.lower())
				elif SPACE.search(i):
					key = ("account", s + ":" + i)
				else:
					continue
				if key in self.tokens:
					continue
				tok = self.saved.get(key)
				if tok is None:
					k, tok = 1, user
					while tok in used_tokens:
						k, tok = k + 1, "%s#%d" % (user, k + 1)
					used_tokens.add(tok)
					new.append((key[0], key[1], tok))
				self.tokens[key] = tok
				if key[0] == "email":
					self.email_user[key[1]] = user
		if new:
			fresh = not os.path.exists(MAP_FILE)
			with open(MAP_FILE, "a", encoding="utf-8", newline="") as f:
				w = csv.writer(f, delimiter=";", lineterminator="\n")
				if fresh:
					w.writerow(["type", "key", "value"])
				w.writerows(new)
			print("  pseudonyms: %d new entries in %s" % (len(new), MAP_FILE))

	# ---------------------------------------------------------------- lookups
	@staticmethod
	def is_role(email):
		"""A role or list address: a role name at apache.org, any address at a project domain of apache.org (lists), a role name at github.com (noreply@...)."""
		local, _, domain = email.partition("@")
		if domain == "apache.org" or domain.endswith(".apache.org"):
			return local in ROLE_LOCALS or domain != "apache.org"
		return domain == "github.com" and local in ROLE_LOCALS

	def keep_email(self, email):
		"""An email that stays: the email of a bot, or a role or list address that no person owns."""
		return email in self.keep_emails or (email not in self.email_user and self.is_role(email))

	def email_name(self, email):
		"""The username for an email (the person's, or a generated one for an email that no identity has)."""
		email = email.lower()
		return self.email_user.get(email) or self.generated(email)

	def email_token(self, email):
		"""The value that replaces an email that is a whole id or field; None when the email stays (a role, a list or a bot)."""
		email = email.lower()
		if self.keep_email(email):
			return None
		return self.tokens.get(("email", email)) or self.generated(email)

	def username_of_account(self, system, ident):
		"""The username of the person that owns the account, None for a bot or an unknown account."""
		return self.person_user.get(self.person_of.get((system, ident)))

	def account_value(self, system, value):
		"""An id of an account of the system: emails and ids with spaces are replaced, handles stay."""
		if not isinstance(value, str) or not value or (system, value) in self.keep_accounts:
			return value
		if "@" in value:
			return self.email_token(value) or value
		if SPACE.search(value):
			return self.tokens.get(("account", "%s:%s" % (system, value))) or self.generated("%s:%s" % (system, value))
		return value

	def map_key(self, key):
		"""An id of the form system:id (the id of an identity or of an account link)."""
		if not isinstance(key, str):
			return key
		system, _, rest = key.partition(":")
		return system + ":" + self.account_value(system, rest) if system in SYSTEMS else key

	def name_for(self, system, ident, name):
		"""The replacement of the name of an account (the username; the name stays for a bot)."""
		if (system, ident) in self.keep_accounts:
			return name
		return self.username_of_account(system, ident) or (self.generated(name) if name else name)

	# ---------------------------------------------------------------- text
	def _author_line(self, m):
		prefix, rest = m.group(1), m.group(2)
		if "<" in rest:
			return prefix + ITEM.sub(lambda i: i.group(1) + i.group(2), rest)
		parts = [part.strip() for part in rest.split(",")]
		return prefix + ", ".join(self.name_user.get(self.name_key(part)) or part if " " in part else part for part in parts)

	def _via(self, m):
		name = m.group(1).strip()
		if PERSON_NAME.match(name) or self.name_user.get(self.name_key(name)):
			return "(%s via %s)" % (self.user_of_name(name), m.group(2))
		return m.group(0)

	def _texts(self, s):
		"""The three conventions of a text: trailers, Author/Reviewers/From lines, and (Name via committer)."""
		if ":" in s:
			s = TRAILER.sub(self._trailer, s)
			s = AUTHOR_LINE.sub(self._author_line, s)
		if " via " in s:
			s = VIA.sub(self._via, s)
		return s

	def _trailer(self, m):
		key, value = m.group(1), m.group(2)
		em = EMAIL.search(value)
		if em:
			if self.keep_email(em.group(0).lower()):
				return m.group(0)
			return "%s: %s" % (key, self.email_name(em.group(0)))
		return "%s: %s" % (key, self.generated(value)) if value else m.group(0)

	def _scan(self, x):
		"""Replaces the emails in every string of a document."""
		if isinstance(x, str):
			if len(x) > 24 and ("\n" in x or " via " in x):
				x = self._texts(x)
			if "@" not in x:
				return x
			m = WHOLE.match(x)
			if m:
				token = self.email_token(m.group(2))
				return x if token is None else (m.group(1) + ":" if m.group(1) else "") + token
			for _ in range(3):  # a garbled text can form an email again after the replacement ("a@b.org@b.org")
				y = EMAIL.sub(lambda e: e.group(0) if self.keep_email(e.group(0).lower()) else self.email_name(e.group(0)), x)
				if y == x:
					break
				x = y
			return x
		if isinstance(x, dict):
			for k in list(x):
				x[k] = self._scan(x[k])
		elif isinstance(x, list):
			for i, v in enumerate(x):
				x[i] = self._scan(v)
		return x

	# ---------------------------------------------------------------- the collections
	def apply(self, database, collection, doc):
		"""The document as it goes into the dump (changed in place)."""
		if collection == "commitCode":
			return doc  # the patches are code: they stay as they are
		rule = self.RULES.get((database, collection))
		if rule:
			rule(self, doc)
		return self._scan(doc)

	def _apache_people(self, d):
		if "name" in d:
			d["name"] = d["_id"]

	def _apache_projects(self, d):
		for m in d.get("roster") or []:
			if "name" in m:
				m["name"] = m.get("id") or self.generated(str(m["name"]))

	def _apache_products(self, d):
		for m in d.get("maintainer") or []:
			mbox = m.pop("mbox", None)
			if "name" in m:
				m["name"] = self.email_name(mbox) if mbox else self.generated(str(m["name"]))

	def _identities(self, d):
		pid = d.get("_id")
		user = self.person_user.get(pid)
		if user is not None:
			if "name" in d:
				d["name"] = user
			if "names" in d:
				d["names"] = [user]
			d.pop("emails", None)
		d["_id"] = self.map_key(pid)
		for a in d.get("accounts") or []:
			a["id"] = self.account_value(a["system"], a["id"])

	def _links_account(self, d):
		user = self.person_user.get(d.get("to"))
		if "name" in d and user is not None:
			d["name"] = user
		for k in ("_id", "from", "to"):
			d[k] = self.map_key(d[k])
		d["account"] = self.account_value(d["system"], d["account"])

	def _thin_commits(self, d):
		for f in ("author", "committer"):
			x = d.get(f)
			if isinstance(x, dict):
				x["id"] = self.account_value("git", x.get("id"))
				if x.get("person"):
					x["person"] = self.map_key(x["person"])
		if isinstance(d.get("message"), str):
			d["message"] = TRAILER.sub(self._trailer, d["message"])

	def _items(self, d):
		for f in ("author", "assignee"):
			x = d.get(f)
			if isinstance(x, dict):
				x["id"] = self.account_value(x.get("system"), x.get("id"))
				if x.get("person"):
					x["person"] = self.map_key(x["person"])

	def _git_person(self, x):
		if not isinstance(x, dict):
			return
		email = (x.get("email") or "").lower()
		if email and SPACE.search(email):  # a field that is not an email (a name, or an email with a name around it)
			found = EMAIL.search(email)
			user = self.email_name(found.group(0)) if found and not self.keep_email(found.group(0)) else self.generated(email)
			x["email"] = user
			if "name" in x:
				x["name"] = user
			return
		if "name" in x and not (email and self.keep_email(email)):
			if email:
				x["name"] = self.email_name(email)
			else:
				login = (x.get("user") or {}).get("login")
				x["name"] = self.name_for("github", login, x["name"]) if login else self.generated(str(x["name"]))

	def _github_commits(self, d):
		for f in ("author", "committer"):
			self._git_person(d.get(f))
		if isinstance(d.get("message"), str):
			d["message"] = TRAILER.sub(self._trailer, d["message"])

	def _pull_commits(self, d):
		for f in ("author", "committer"):
			self._git_person(d.get(f))

	def _tags(self, d):
		self._git_person(d.get("tagger"))

	def _github_users(self, d):
		login = d.get("login") or d.get("_id")
		if "name" in d:
			d["name"] = self.name_for("github", login, d["name"])
		for f in ("location", "bio", "company", "twitter", "email"):
			d.pop(f, None)

	def _jira_person(self, x):
		"""A Jira user object (name, displayName, key)."""
		if not isinstance(x, dict):
			return
		orig = x.get("name")
		if "displayName" in x:
			x["displayName"] = self.name_for("jira", orig, x["displayName"])
		for f in ("name", "key"):
			if isinstance(x.get(f), str):
				x[f] = self.account_value("jira", x[f])
		for f in ("self", "avatarUrls"):  # urls with the username
			x.pop(f, None)

	def _jira_users(self, d):
		orig = d.get("name") or d.get("_id")
		if "displayName" in d:
			d["displayName"] = self.name_for("jira", orig, d["displayName"])
		for f in ("_id", "name", "id", "key"):
			if isinstance(d.get(f), str):
				d[f] = self.account_value("jira", d[f])
		for f in ("self", "avatarUrls"):  # urls with the username
			d.pop(f, None)

	def _jira_projects(self, d):
		self._jira_person(d.get("lead"))
		self._jira_person(d.get("lastUpdatedBy"))

	def _jira_user_fields(self, collection):
		fields = JIRA_USER_FIELDS[collection]

		def rule(self, d):
			for f in fields:
				if isinstance(d.get(f), str):
					d[f] = self.account_value("jira", d[f])
			for f in ("reviewers", "authors"):
				if isinstance(d.get(f), list):
					d[f] = [self.account_value("jira", v) for v in d[f]]
			for a in d.get("attachment") or []:
				self._jira_person(a.get("author"))
			if collection == "events":
				for it in d.get("items") or []:
					if str(it.get("field", "")).lower() in PERSON_ITEM_FIELDS:
						for k in ("from", "to"):
							value, text = it.get(k), it.get(k + "String")
							if isinstance(value, str) and value:
								parts = [p.strip() for p in value.split(",") if p.strip()]
								if text is not None:
									it[k + "String"] = ", ".join(self.name_for("jira", p, p) for p in parts)
								it[k] = ", ".join(self.account_value("jira", p) for p in parts)
							elif isinstance(text, str) and text:
								it[k + "String"] = self.generated(text)
		return rule

	def _bugzilla_users(self, d):
		email = (d.get("email") or d.get("name") or "").lower()
		if "real_name" in d and not (email and self.keep_email(email)):
			d["real_name"] = self.email_name(email) if email else self.generated(str(d["real_name"]))

	RULES = {}


Pseudonymizer.RULES = {
	("alparet", "apachePeople"): Pseudonymizer._apache_people,
	("alparet", "apacheProjects"): Pseudonymizer._apache_projects,
	("alparet", "apacheProducts"): Pseudonymizer._apache_products,
	("alparet", "identities"): Pseudonymizer._identities,
	("alparet", "linksAccountIdentity"): Pseudonymizer._links_account,
	("alparet", "commits"): Pseudonymizer._thin_commits,
	("alparet", "issues"): Pseudonymizer._items,
	("alparet", "pulls"): Pseudonymizer._items,
	("alparet-github", "commits"): Pseudonymizer._github_commits,
	("alparet-github", "pullCommits"): Pseudonymizer._pull_commits,
	("alparet-github", "tags"): Pseudonymizer._tags,
	("alparet-github", "users"): Pseudonymizer._github_users,
	("alparet-jira", "users"): Pseudonymizer._jira_users,
	("alparet-jira", "projects"): Pseudonymizer._jira_projects,
	("alparet-jira", "issues"): Pseudonymizer._jira_user_fields(None, "issues"),
	("alparet-jira", "comments"): Pseudonymizer._jira_user_fields(None, "comments"),
	("alparet-jira", "events"): Pseudonymizer._jira_user_fields(None, "events"),
	("alparet-jira", "worklogs"): Pseudonymizer._jira_user_fields(None, "worklogs"),
	("alparet-bugzilla", "users"): Pseudonymizer._bugzilla_users,
}
