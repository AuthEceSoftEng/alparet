"""
The rules that link the Jira projects and Bugzilla products to the Apache projects of the main database. Used by s2a (the collection linksTrackerProject).

  - Jira: a Jira project is linked to a project (1) by the Jira key in the project's DOAP bug-database ("doap"), else (2) when its key or name is a
    project id ("name") or a repo name of the project ("repo"), also ignoring dashes, else (3) when its name starts with the project id and a dash ("prefix")
  - Bugzilla: by the hand-checked table BUGZILLA_REPOS ("table"), or by the product name ("name")
  - whatever is still unlinked: by the hand-checked table MANUAL ("manual"), see apply_manual
"""
import re

# Bugzilla products that cannot be linked by name, checked by hand: product -> a GitHub repo of its project
BUGZILLA_REPOS = {
	"BCEL - Now in Jira": "commons-bcel", "Batik - Now in Jira": "xmlgraphics-batik", "Fop - Now in Jira": "xmlgraphics-fop",
	"XMLGraphicsCommons - Now in Jira": "xmlgraphics-commons", "XmlCommons - Now in JIRA": "xmlgraphics-commons", "XalanJ1": "xalan-j",
	"Xerces-J": "xerces-j", "Log4j - Now in Jira": "logging-log4j2", "Security - Now in JIRA": "santuario-java",
	"Tomcat Connectors": "tomcat-connectors", "Tomcat Native": "tomcat-native", "Tomcat Modules": "tomcat", "Apache httpd-test": "httpd-tests",
	"Taglibs": "tomcat-taglibs-standard", "Rivet": "tcl-rivet", "WebSH": "tcl-websh", "JMeter - Now in Github": "jmeter", "Lenya": "lenya",
}


# Trackers that no rule links, checked by hand against the tracker's description, category and lead, the history of the project and the repo's name:
# "<platform>:<key>" -> project: the tracker clearly belongs to the project (renamed, merged, a sub-project, a module) or is the tracker of the team or area (e.g. foundation
# services and test projects of the infrastructure team). Trackers not in the table stay unlinked on purpose.
MANUAL = {
	"jira:AXIS2C": "axis", "jira:SANDESHA2C": "axis", "jira:TRANSPORTS": "axis",
	"jira:JS1": "portals", "jira:JS2": "portals",
	"jira:XW": "struts", "jira:CASSSIDECAR": "cassandra", "jira:TORQUEOLD": "db", "jira:OJB": "db",
	"jira:MEECROWAVE": "openwebbeans", "jira:XBEAN": "geronimo", "jira:GSHELL": "geronimo", "jira:DAYTRADER": "geronimo",
	"jira:GBUILD": "geronimo", "jira:DOSGI": "cxf", "jira:CACTUS": "jakarta", "jira:ECS": "jakarta",
	"jira:MODPYTHON": "httpd", "jira:SCOUT": "juddi",
	"jira:WSCOMMONS": "ws", "jira:XMLRPC": "ws", "jira:SOAP": "ws", "jira:ADDR": "ws", "jira:EWS": "ws",
	"jira:SCIMPLE": "directory", "jira:MAVIBOT": "directory", "jira:DIRTSEC": "directory", "jira:ESCIMO": "directory",
	"jira:TENTACLES": "creadur", "jira:ASYNCWEB": "mina", "jira:DBF": "velocity", "jira:DVSL": "velocity",
	"jira:ORP": "lucene", "jira:OWC": "ode", "jira:KI": "shiro", "jira:MMETRIC": "maven", "jira:CUSTOS": "airavata",
	"jira:STOMP": "activemq", "jira:BLAZE": "activemq", "jira:PODLINGNAMESEARCH": "incubator",
	"jira:ASFSITE": "www", "jira:PRC": "marketingandpublicity",
	"jira:CS": "infrastructure", "jira:TST": "infrastructure", "jira:INFRACLOUD1": "infrastructure", "jira:AAR": "infrastructure",
	"jira:GAVTESTY": "infrastructure", "jira:TESTTTTT": "infrastructure",
	"bugzilla:Crimson": "xml", "bugzilla:Xindice": "xml", "bugzilla:ORO": "jakarta", "bugzilla:Regexp": "jakarta",
	"bugzilla:Slide": "jakarta", "bugzilla:Watchdog": "jakarta",
	"github:apache_infrastructure-actions": "infrastructure", "github:apache_infrastructure-ezmlm-idx": "infrastructure",
	"github:apache_infrastructure-pypubsub": "infrastructure", "github:apache_infrastructure-duo_unix": "infrastructure",
	"github:apache_infrastructure-ldifdiff": "infrastructure", "github:apache_infrastructure-oraclejava": "infrastructure",
	"github:apache_infrastructure-viewvc": "infrastructure", "github:apache_couchdb_INFRA-24179": "couchdb",
	"github:apache_apachecon-acasia": "apachecon", "github:apache_security-vulnogram": "security", "github:apache_resilientdb": "resilientdb",
	"github:apache_dubbo-getty": "dubbo", "github:apache_grails-data-hibernate6": "grails", "github:apache_predictionio-sdk-swift": "predictionio",
	"github:apache_tooling-gofannon-fork": "tooling",
	"github:apache_puppet-postfix": "puppet", "github:apache_puppet-datadog-agent": "puppet", "github:apache_puppet-etherpad_lite": "puppet",
	"github:apache_puppet-fail2ban": "puppet", "github:apache_puppet-module-ssh": "puppet", "github:apache_voxpupuli-puppet-fail2ban": "puppet",
}
# every repo of the casbin podling is named apache_casbin-<something>
MANUAL.update({"github:apache_casbin-" + r: "casbin" for r in (
	"rust-semantic-release-action-rust", "docker_auth", "3rd-party-casbin-pg-adapter", "lego", "node-casbin-nestjs-casbin-module", "jcasbin-aviatorscript", "jcasbin-vertx-auth",
	"rust-dufs-with-casbin", "minio-adapter", "nats-watcher")})


def apply_manual(platform, key, ids):
	"""Returns the project of the hand-checked table for a tracker that no rule linked, or None (also when the project is not in the main database)."""
	hit = MANUAL.get("%s:%s" % (platform, key))
	return hit if hit in ids else None


def slug(s):
	s = re.sub(r"\(.*?\)", "", s or "")
	s = re.sub(r"^apache[\s-]+", "", s.strip(), flags=re.I)
	return re.sub(r"[^a-z0-9]+", "-", s.lower()).strip("-")


def bz_slug(s):
	s = re.sub(r"\s*-\s*now in.*$", "", s, flags=re.I)
	s = re.sub(r"[\s-]*\d+(\.\d+)*$", "", re.sub(r"^apache\s+", "", s, flags=re.I))
	return re.sub(r"[^a-z0-9]+", "-", s.lower()).strip("-")


def link_jira(ids, doap, repo2proj, jira):
	"""ids: project ids; doap: catalog entries (collection products); repo2proj: repo name -> project; jira: key -> Jira project name.
	Returns key -> (project, evidence)."""
	links = {}
	for did, d in doap.items():
		m = re.search(r"/(?:browse|projects)/([A-Za-z0-9_]+)", d.get("bugDatabase") or "")
		key = m.group(1).upper() if m and "jira" in (d.get("bugDatabase") or "").lower() else None
		target = did if did in ids else (d.get("pmc") if d.get("pmc") in ids and d.get("pmc") != "attic" else None)
		if key in jira and target:
			links[key] = (target, "doap")
	by_len = sorted((i for i in ids if len(i) >= 4), key=len, reverse=True)
	compact_ids = {i.replace("-", ""): i for i in ids if len(i) >= 3}
	compact_repos = {r.replace("-", ""): p for r, p in repo2proj.items() if len(r) >= 3}
	for key, name in jira.items():
		if key in links:
			continue
		for how, s in (("name", slug(key)), ("name", slug(name))):
			if s in ids:
				links[key] = (s, how)
				break
			if s in repo2proj:
				links[key] = (repo2proj[s], "repo")
				break
		else:
			compact_hit = None
			for s in (slug(key), slug(name)):  # same name ignoring dashes: "Traffic Server" -> trafficserver
				c = s.replace("-", "")
				compact_hit = (compact_ids[c], "name") if c in compact_ids else ((compact_repos[c], "repo") if c in compact_repos else None)
				if compact_hit:
					break
			if compact_hit:
				links[key] = compact_hit
				continue
			s = slug(name)
			for i in by_len:
				if s.startswith(i + "-"):
					links[key] = (i, "prefix")
					break
	return links


def link_bugzilla(ids, repo2proj, products):
	"""products: Bugzilla product names. Returns product -> (project, evidence)."""
	links = {}
	for prod in products:
		if prod in BUGZILLA_REPOS and BUGZILLA_REPOS[prod] in repo2proj:
			links[prod] = (repo2proj[BUGZILLA_REPOS[prod]], "table")
		elif bz_slug(prod) in ids:
			links[prod] = (bz_slug(prod), "name")
	return links
