import json

import pytest

from app import db
from app.adapters import comeet, detect, greenhouse, lever, workday
from app.filters import KeywordFilter
from app.models import Job


# ---------- keyword filter ----------
@pytest.fixture
def kw():
    return KeywordFilter()


@pytest.mark.parametrize("title", [
    "Software Engineer Student",
    "Data Science Intern",
    "Summer Internship 2027",
    "Junior QA Engineer",
    "סטודנט/ית לפיתוח תוכנה",
    "דרוש/ה סטודנטית למחלקת כספים",
    "Student - Hardware Verification (Part time)",
])
def test_filter_matches(kw, title):
    assert kw.matches(title)


@pytest.mark.parametrize("title", [
    "Internal Audit Manager",          # 'intern' must not match 'internal'
    "International Sales Director",
    "Senior Software Engineer",
    "Senior Student Success Manager",  # excluded by 'senior'
    "מהנדס תוכנה בכיר",
])
def test_filter_rejects(kw, title):
    assert not kw.matches(title)


def test_filter_description_option():
    desc = "<p>This position is suitable for סטודנטים</p>"
    assert not KeywordFilter().matches("Data Analyst", desc)
    assert KeywordFilter(search_description=True).matches("Data Analyst", desc)


# ---------- database ----------
@pytest.fixture
def tmpdb(tmp_path):
    db.set_db_path(tmp_path / "t.db")
    db.init_db()
    yield
    db.set_db_path(db.DB_PATH)


def _job(i, **kw):
    return Job(company="Acme", external_id=str(i), title=f"Student {i}", **kw)


def test_upsert_keeps_status_and_no_duplicates(tmpdb):
    assert db.upsert_jobs("Acme", [_job(1), _job(2)], seen_at="2026-01-01T00:00:00Z") == 2
    jid = db.list_jobs("new")[0]["id"]
    db.set_status(jid, "applied")
    # Rescan with the same jobs: no new ones and the status is unchanged.
    assert db.upsert_jobs("Acme", [_job(1), _job(2)], seen_at="2026-01-02T00:00:00Z") == 0
    assert db.get_job(jid)["status"] == "applied"
    assert len(db.list_jobs("new")) + len(db.list_jobs("applied")) == 2


def test_missing_jobs_become_inactive(tmpdb):
    db.upsert_jobs("Acme", [_job(1), _job(2)], seen_at="2026-01-01T00:00:00Z")
    db.upsert_jobs("Acme", [_job(1)], seen_at="2026-01-02T00:00:00Z")
    rows = {r["external_id"]: r for r in db.list_jobs("new")}
    assert rows["1"]["is_active"] == 1 and rows["2"]["is_active"] == 0
    assert db.counts()["new"] == 1  # inactive new jobs are not counted


def test_description_is_sanitized_and_not_erased(tmpdb):
    db.upsert_jobs("Acme", [_job(1, description_html="<p>Hi</p><script>alert(1)</script>")], seen_at="2026-01-01T00:00:00Z")
    db.upsert_jobs("Acme", [_job(1)], seen_at="2026-01-02T00:00:00Z")  # no description this time
    desc = db.list_jobs("new")[0]["description_html"]
    assert "<p>Hi</p>" in desc and "script" not in desc


# ---------- ATS detection ----------
@pytest.mark.parametrize("text,expected", [
    ("https://boards.greenhouse.io/acme", {"ats": "greenhouse", "board": "acme"}),
    ("https://job-boards.greenhouse.io/acme/jobs/123", {"ats": "greenhouse", "board": "acme"}),
    ('<script src="https://boards.greenhouse.io/embed/job_board/js?for=acme">', {"ats": "greenhouse", "board": "acme"}),
    ("https://jobs.lever.co/acme", {"ats": "lever", "site": "acme", "eu": False}),
    ("https://jobs.smartrecruiters.com/Acme1", {"ats": "smartrecruiters", "company_id": "Acme1"}),
    ("https://nvidia.wd5.myworkdayjobs.com/en-US/NVIDIAExternalCareerSite",
     {"ats": "workday", "tenant": "nvidia", "wd": "wd5", "site": "NVIDIAExternalCareerSite"}),
    ("https://www.comeet.com/jobs/acme/28.000", {"ats": "comeet", "uid": "28.000"}),
])
def test_detect(text, expected):
    assert detect(text) == expected


def test_detect_comeet_with_token():
    html = '<a href="https://www.comeet.co/careers-api/2.0/company/28.000/positions/0C.172?token=82030C028A0186041001860186038E030C030C0">'
    assert detect(html) == {"ats": "comeet", "uid": "28.000", "token": "82030C028A0186041001860186038E030C030C0"}


def test_detect_unknown():
    assert detect("<html>our own careers page</html>") is None


# ---------- parsers ----------
def test_parse_comeet():
    data = [{
        "uid": "0C.172", "name": "R&D Student", "location": {"name": "Tel Aviv, IL"},
        "time_updated": "2026-10-12T21:13:42Z", "experience_level": "Entry-level",
        "url_active_page": "https://acme.com/careers/x",
        "details": [{"name": "Requirements", "value": "<p>B</p>", "order": 2},
                    {"name": "Description", "value": "<p>A</p>", "order": 1}],
    }, {"uid": "X", "name": "Internal only", "is_internal": True}]
    jobs = comeet.parse(data, "Acme")
    assert len(jobs) == 1
    j = jobs[0]
    assert (j.external_id, j.location, j.posted_at) == ("0C.172", "Tel Aviv, IL", "2026-10-12")
    assert j.description_html.index("Description") < j.description_html.index("Requirements")
    assert j.apply_url == "https://acme.com/careers/x"


def test_parse_greenhouse():
    data = {"jobs": [{"id": 5, "title": "Intern", "location": {"name": "Haifa"},
                      "updated_at": "2026-09-01T10:00:00-04:00", "absolute_url": "https://x/5",
                      "content": "&lt;p&gt;Hello&lt;/p&gt;"}]}
    j = greenhouse.parse(data, "Acme")[0]
    assert (j.external_id, j.location, j.posted_at, j.description_html) == ("5", "Haifa", "2026-09-01", "<p>Hello</p>")


def test_parse_lever():
    data = [{"id": "abc", "text": "Student", "categories": {"location": "Herzliya"}, "createdAt": 1767225600000,
             "hostedUrl": "https://jobs.lever.co/acme/abc", "description": "<p>D</p>",
             "lists": [{"text": "Requirements", "content": "<li>Python</li>"}]}]
    j = lever.parse(data, "Acme")[0]
    assert j.posted_at == "2026-01-01" and "<li>Python</li>" in j.description_html


def test_parse_workday():
    cfg = {"name": "Acme", "tenant": "acme", "wd": "wd1", "site": "Ext"}
    data = {"total": 1, "jobPostings": [{"title": "Student", "externalPath": "/job/Israel/Student_JR1",
                                         "locationsText": "Israel, Yokneam", "postedOn": "Posted Today",
                                         "bulletFields": ["JR1"]}]}
    j = workday.parse_list(data, cfg)[0]
    assert j.external_id == "JR1"
    assert j.apply_url == "https://acme.wd1.myworkdayjobs.com/Ext/job/Israel/Student_JR1"
    assert j.posted_at


# ---------- location filter ----------
def test_location_filter():
    kw = KeywordFilter(locations=["Israel", "Tel Aviv", "חיפה"])
    assert kw.location_ok("Tel Aviv-Yafo")
    assert kw.location_ok("Israel, Yokneam")
    assert KeywordFilter(locations=["Petah Tikva"]).location_ok("Israel, Petah-Tikva")
    assert kw.location_ok("חיפה")
    assert kw.location_ok("")              # unknown location is kept
    assert kw.location_ok("3 Locations")   # Workday multi-location is kept
    assert not kw.location_ok("Santa Clara, CA")
    assert KeywordFilter().location_ok("Anywhere")  # no filter configured


def test_comeet_israel_country_code():
    j = comeet.parse([{"uid": "1", "name": "Student", "location": {"name": "Petah Tikva", "country": "IL"}}], "A")[0]
    assert j.location == "Petah Tikva, Israel"


def test_workday_location_facets():
    facets = [{"facetParameter": "locationMainGroup", "values": [
        {"facetParameter": "locations", "values": [{"id": "a", "descriptor": "Israel, Tel Aviv"},
                                                   {"id": "b", "descriptor": "US, CA, Santa Clara"}]},
        {"facetParameter": "locationHierarchy1", "values": [{"id": "il", "descriptor": "Israel"},
                                                            {"id": "us", "descriptor": "United States"}]},
    ]}]
    kw = KeywordFilter(locations=["Israel"])
    assert workday.location_facets(facets, kw.location_ok) == {"locationHierarchy1": ["il"]}


# ---------- site-specific adapters ----------
from app.adapters import amazon, apple, elbit, google  # noqa: E402


@pytest.mark.parametrize("url,ats", [
    ("https://www.google.com/about/careers/applications/jobs/results/?location=Israel", "google"),
    ("https://amazon.jobs/content/en/teams/annapurna-labs?country%5B%5D=IL", "amazon"),
    ("https://jobs.apple.com/en-il/search?search=student", "apple"),
    ("https://elbitsystemscareer.com/jobs/?expertise=6", "elbit"),
])
def test_detect_sites(url, ats):
    assert detect(url)["ats"] == ats


def test_workday_url_facets():
    url = "https://intel.wd1.myworkdayjobs.com/External?locations=a1&locations=b2&q=x"
    assert workday.url_facets(url) == {"locations": ["a1", "b2"]}


def test_amazon_parse_and_country():
    assert amazon.country_from_url("https://amazon.jobs/x?country%5B%5D=IL") == "ISR"
    data = {"hits": 1, "jobs": [{"id_icims": "105", "title": "Chip  Design Student ", "normalized_location": "Haifa, ISR",
                                 "posted_date": "November  5, 2026", "description": "Line1\nLine2",
                                 "basic_qualifications": "- BSc", "job_path": "/en/jobs/105/x"}]}
    j = amazon.parse(data, "Amazon")[0]
    assert (j.title, j.posted_at, j.apply_url) == ("Chip Design Student", "2026-11-05", "https://www.amazon.jobs/en/jobs/105/x")
    assert "Line1<br>Line2" in j.description_html and "Basic qualifications" in j.description_html


def test_elbit_parse_category_filter():
    data = [
        {"jobId": 1, "jobCode": "71", "jobTitle": "Software Engineer Student", "categoryIds": [6], "area": "North",
         "description": "&lt;p&gt;Hi&lt;/p&gt;", "updateDate": "2026-11-05T12:53:00", "status": 1},
        {"jobId": 2, "jobCode": "72", "jobTitle": "Physicist", "categoryIds": [3], "area": "Shfela", "status": 1},
    ]
    jobs = elbit.parse(data, {"name": "Elbit", "url": "https://elbitsystemscareer.com/jobs/?expertise=6"})
    assert len(jobs) == 1
    j = jobs[0]
    assert (j.external_id, j.location, j.posted_at) == ("71", "North, Israel", "2026-11-05")
    assert j.description_html == "<p>Hi</p>" and j.apply_url.endswith("jid=1")


def test_google_parse_page():
    row = ["123", "Hardware Intern, 2027", "x", [None, "<ul><li>Do</li></ul>"], [None, "<h3>Minimum qualifications:</h3>"],
           "c", None, "Google", "en", [["Haifa, Israel", [], "Haifa", None, "", "IL"]], [None, "<p>About</p>"], [], [1791205785, 0]]
    page = ("<script>AF_initDataCallback({key: 'ds:1', hash: '2', data:" + json.dumps([[row], None, 1, 20])
            + ", sideChannel: {}});</script>")
    jobs, total = google.parse_page(page, "Google")
    assert total == 1
    j = jobs[0]
    assert (j.external_id, j.location, j.posted_at) == ("123", "Haifa, Israel", "2026-10-05")
    assert j.apply_url.endswith("/123-hardware-intern-2027") and "Responsibilities" in j.description_html


def test_apple_parse_search():
    data = {"search": {"totalRecords": 1, "searchResults": [{
        "id": "200676938-1451", "postingTitle": "Hardware Engineering Student", "transformedPostingTitle": "hardware-engineering-student",
        "postDateInGMT": "2026-09-23T09:14:25.208Z", "locations": [{"name": "Haifa", "countryName": "Israel"}]}]}}
    jobs, total = apple.parse_search(data, {"name": "Apple", "url": "https://jobs.apple.com/en-il/search?search=student"})
    j = jobs[0]
    assert total == 1 and j.location == "Haifa, Israel" and j.posted_at == "2026-09-23"
    assert j.apply_url == "https://jobs.apple.com/en-il/details/200676938-1451/hardware-engineering-student"


# ---------- application notes & progress ----------
def test_notes_crud_and_list_summary(tmpdb):
    db.upsert_jobs("Acme", [_job(1)], seen_at="2026-01-01T00:00:00Z")
    jid = db.list_jobs("new")[0]["id"]
    db.set_status(jid, "applied")
    assert db.get_job(jid)["progress"] == "applied"
    assert db.add_note(jid, "note", "", "", "   ") is None           # empty notes are ignored
    n1 = db.add_note(jid, "interview", "1", "2026-02-01", "First interview went well")
    n2 = db.add_note(jid, "questions", "2", "2026-02-10", "Asked about FIFO design")
    db.add_note(jid, "bogus-kind", "abc", "", "Recruiter called")    # bad kind / number are cleaned
    notes = db.list_notes(jid)
    assert [n["body"] for n in notes][1:] == ["Asked about FIFO design", "First interview went well"]
    assert notes[0]["kind"] == "note" and notes[0]["interview_no"] is None
    db.update_note(n2, "questions", "2", "2026-02-10", "Asked about FIFO and CDC")
    assert db.get_note(n2)["body"] == "Asked about FIFO and CDC" and db.get_note(n2)["updated_at"]
    db.delete_note(n1)
    row = db.list_jobs("applied")[0]
    assert row["note_count"] == 2
    db.set_progress(jid, "interviewing")
    assert db.progress_counts() == {"interviewing": 1}
    assert len(db.list_jobs("applied", progress="interviewing")) == 1
    assert len(db.list_jobs("applied", progress="offer")) == 0
    assert len(db.list_jobs("applied", q="CDC")) == 1                 # search also looks in notes
    with pytest.raises(ValueError):
        db.set_progress(jid, "nope")


def test_rescan_keeps_notes_and_progress(tmpdb):
    db.upsert_jobs("Acme", [_job(1)], seen_at="2026-01-01T00:00:00Z")
    jid = db.list_jobs("new")[0]["id"]
    db.set_status(jid, "applied"); db.set_progress(jid, "offer")
    db.add_note(jid, "result", "", "", "Got the offer!")
    db.upsert_jobs("Acme", [_job(1)], seen_at="2026-01-05T00:00:00Z")
    db.upsert_jobs("Acme", [], seen_at="2026-01-09T00:00:00Z")          # job removed from the site
    job = db.get_job(jid)
    assert (job["status"], job["progress"], job["is_active"]) == ("applied", "offer", 0)
    assert len(db.list_notes(jid)) == 1


def test_migration_adds_progress_column(tmp_path):
    import sqlite3
    path = tmp_path / "old.db"
    c = sqlite3.connect(path)
    c.executescript(db.SCHEMA.split("CREATE TABLE IF NOT EXISTS notes")[0])  # first-version schema
    c.execute("INSERT INTO jobs (company, external_id, title, first_seen_at, last_seen_at, status) "
              "VALUES ('A','1','Student','x','x','applied')")
    c.commit(); c.close()
    db.set_db_path(path)
    try:
        db.init_db()
        assert db.list_jobs("applied")[0]["progress"] == "applied"
    finally:
        db.set_db_path(db.DB_PATH)


# ---------- jobs added manually ----------
def _manual(**kw):
    f = {"company": "Google", "title": "HW Engineer Student", "external_id": "", "location": "Haifa",
         "posted_at": "", "apply_url": "https://careers.google.com/x", "description_html": "<p>Desc</p>"}
    f.update(kw)
    return f


def test_manual_job_survives_scans(tmpdb):
    jid = db.create_manual_job(_manual(), "applied", "interviewing", "2026-09-01")
    job = db.get_job(jid)
    assert job["is_manual"] == 1 and job["external_id"].startswith("manual-")
    assert (job["status"], job["progress"], job["status_changed_at"][:10]) == ("applied", "interviewing", "2026-09-01")
    # A scan of the same company that doesn't include this job must not mark it expired.
    db.upsert_jobs("Google", [Job(company="Google", external_id="99", title="Intern")], seen_at="2027-01-01T00:00:00Z")
    assert db.get_job(jid)["is_active"] == 1


def test_manual_job_duplicate_edit_delete(tmpdb):
    jid = db.create_manual_job(_manual(external_id="R123"), "new", "applied", "")
    with pytest.raises(db.DuplicateJob) as e:
        db.create_manual_job(_manual(external_id="R123"), "applied", "applied", "")
    assert e.value.job_id == jid
    db.update_manual_job(jid, _manual(external_id="R123", title="Renamed"))
    assert db.get_job(jid)["title"] == "Renamed"
    db.add_note(jid, "note", "", "", "hello")
    db.delete_job(jid)  # status 'new': one confirmation is enough
    assert db.get_job(jid) is None and db.list_notes(jid) == []


def test_active_scanned_jobs_cannot_be_edited_or_deleted(tmpdb):
    db.upsert_jobs("Acme", [_job(1)], seen_at="2026-01-01T00:00:00Z")
    jid = db.list_jobs("new")[0]["id"]
    with pytest.raises(db.CannotDelete):
        db.delete_job(jid, confirmed_applied=True)
    with pytest.raises(ValueError):
        db.update_manual_job(jid, _manual())


def test_safe_url_and_html_to_text():
    from app.main import html_to_text, safe_url
    assert safe_url("careers.google.com/jobs/1") == "https://careers.google.com/jobs/1"
    assert safe_url("http://x.com") == "http://x.com"
    assert safe_url("javascript:alert(1)") == ""
    assert safe_url("") == ""
    from app.adapters.util import text_to_html
    text = "Line 1\nLine 2\n\nPara <2> & more"
    assert html_to_text(text_to_html(text)) == text



# ---------- deleting expired jobs ----------
def _expire_two(status_for_first="applied"):
    db.upsert_jobs("Acme", [_job(1), _job(2), _job(3)], seen_at="2026-01-01T00:00:00Z")
    ids = {r["external_id"]: r["id"] for r in db.list_jobs("new")}
    db.set_status(ids["1"], status_for_first)
    db.upsert_jobs("Acme", [_job(3)], seen_at="2026-01-02T00:00:00Z")  # 1 and 2 disappear
    return ids


def test_show_expired_on_new(tmpdb):
    ids = _expire_two()
    assert [r["external_id"] for r in db.list_jobs("new", include_inactive=False)] == ["3"]
    assert {r["external_id"] for r in db.list_jobs("new", include_inactive=True)} == {"2", "3"}
    assert db.expired_count("new") == 1 and db.expired_count("applied") == 1


def test_applied_expired_job_needs_second_confirmation(tmpdb):
    ids = _expire_two()
    db.add_note(ids["1"], "interview", "1", "", "went well")
    with pytest.raises(db.NeedsConfirmation):
        db.delete_job(ids["1"])                      # first confirmation only -> refused
    assert db.get_job(ids["1"]) is not None and len(db.list_notes(ids["1"])) == 1
    db.delete_job(ids["1"], confirmed_applied=True)  # second confirmation -> deleted
    assert db.get_job(ids["1"]) is None and db.list_notes(ids["1"]) == []


def test_deleted_job_does_not_come_back(tmpdb):
    ids = _expire_two()
    db.delete_job(ids["2"])
    # The company re-posts job 2: it must not reappear as a new job.
    assert db.upsert_jobs("Acme", [_job(2), _job(3)], seen_at="2026-01-03T00:00:00Z") == 0
    assert {r["external_id"] for r in db.list_jobs("new")} == {"3"}


def test_bulk_delete_expired_never_touches_applied(tmpdb):
    ids = _expire_two()
    assert db.delete_expired("new") == 1
    assert db.get_job(ids["2"]) is None
    assert db.get_job(ids["1"]) is not None          # applied + expired: untouched
    assert db.get_job(ids["3"]) is not None          # still listed: untouched
    with pytest.raises(db.CannotDelete):
        db.delete_expired("applied")


def test_workday_cloudflare_challenge_fails_fast():
    import asyncio
    import httpx
    from app.adapters.util import BotBlocked

    calls = []

    def handler(request):
        calls.append(1)
        return httpx.Response(429, headers={"cf-mitigated": "challenge"}, text="<html>_cf_chl_opt</html>")

    async def go():
        async with httpx.AsyncClient(transport=httpx.MockTransport(handler)) as c:
            await workday._request(c, "POST", "https://x.wd1.myworkdayjobs.com/wday/cxs/x/y/jobs")

    with pytest.raises(BotBlocked):
        asyncio.run(go())
    assert len(calls) == 1  # no retries
