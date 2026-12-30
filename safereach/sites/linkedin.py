"""LinkedIn: job search (internal Voyager interface) and one job page."""

import re
import time
from datetime import datetime, timezone
from urllib.parse import quote, urlencode, urlsplit

from ..errors import BAD_INPUT, BLOCKED, NEED_LOGIN, SITE_CHANGED, ReachError
from . import dig, json_reply

HOME = "/jobs/"
_DECORATION = "com.linkedin.voyager.dash.deco.jobs.search.JobSearchCardsCollection-220"

# Reads the page. It does not click.
_READ_JOB = """() => {
  const clean = s => String(s || '').replace(/[\\u00a0\\u202f]/g, ' ').replace(/[ \\t]+/g, ' ').trim();
  const pick = (...list) => { for (const s of list) { const e = document.querySelector(s); const t = clean(e && e.textContent); if (t) return t; } return ''; };
  let description = pick('#job-details', '.jobs-description-content__text', '.jobs-box__html-content', '.jobs-description__content');
  if (!description) {
    const head = [...document.querySelectorAll('h1,h2,h3,h4')].find(e => /^about the job$/i.test(clean(e.textContent)));
    for (let e = head && head.parentElement; e && !description; e = e.parentElement) {
      const t = clean(e.textContent);
      if (t.length > 40) description = t;
    }
  }
  return {
    title: pick('.job-details-jobs-unified-top-card__job-title', '[class*="top-card"] h1', 'h1'),
    company: pick('.job-details-jobs-unified-top-card__company-name', 'a[href*="/company/"]'),
    details: pick('.job-details-jobs-unified-top-card__primary-description-container', '.job-details-jobs-unified-top-card__tertiary-description-container'),
    description: description.replace(/^about the job\\s*/i, ''),
  };
}"""


def check_landing(path: str) -> None:
    if re.match(r"/(?:checkpoint|captcha)", path):
        raise ReachError(BLOCKED, "LinkedIn wants a verification. The user must do it: safereach login linkedin")
    if re.match(r"/(?:login|uas|authwall|signup)", path):
        raise ReachError(NEED_LOGIN, "LinkedIn needs a login. The user must run: safereach login linkedin")


def _session(browser) -> str:
    session = browser.cookies()
    if not session.get("li_at") or not session.get("JSESSIONID"):
        raise ReachError(NEED_LOGIN, "LinkedIn needs a login. The user must run: safereach login linkedin")
    return session["JSESSIONID"].strip('"')


def _escape(value: str) -> str:
    """Rest.li escape: user text cannot change the structure of the query."""
    return quote(value, safe="").replace("(", "%28").replace(")", "%29").replace("'", "%27")


def search_path(query: str, location: str | None, limit: int) -> str:
    parts = ["origin:JOB_SEARCH_PAGE_OTHER_ENTRY", "keywords:" + _escape(query)]
    if location:
        parts.append(f"locationUnion:(seoLocation:(location:{_escape(location)}))")
    parts.append("spellCorrectionEnabled:true")
    head = urlencode({"decorationId": _DECORATION, "count": limit, "q": "jobSearch"})
    return f"/voyager/api/voyagerJobsDashJobCards?{head}&query=({','.join(parts)})&start=0"


def parse_jobs(payload, limit: int) -> list:
    elements = payload.get("elements") if isinstance(payload, dict) else None
    if not isinstance(elements, list):
        raise ReachError(SITE_CHANGED, "LinkedIn: the job list has an unknown format")
    rows = []
    for element in elements:
        card = dig(element, "jobCardUnion", "jobPostingCard")
        if not isinstance(card, dict):
            continue
        urns = (card.get("jobPostingUrn"), dig(card, "jobPosting", "entityUrn"), card.get("entityUrn"))
        number = next((m[0] for u in urns if u and (m := re.search(r"[0-9]+", str(u)))), None)
        listed = next((i.get("timeAt") for i in card.get("footerItems") or [] if i.get("type") == "LISTED_DATE"), None)
        rows.append({
            "id": number,
            "title": card.get("jobPostingTitle") or dig(card, "title", "text"),
            "company": dig(card, "primaryDescription", "text"),
            "location": dig(card, "secondaryDescription", "text"),
            "salary": dig(card, "tertiaryDescription", "text"),
            "listed": datetime.fromtimestamp(listed / 1000, timezone.utc).date().isoformat() if listed else None,
            "url": f"https://www.linkedin.com/jobs/view/{number}/" if number else None,
        })
    return rows[:limit]


def jobs(browser, query: str, limit: int, location: str | None = None) -> list:
    headers = {"csrf-token": _session(browser), "x-restli-protocol-version": "2.0.0"}
    reply = browser.fetch("GET", search_path(query, location, limit), headers=headers)
    return parse_jobs(json_reply(reply, "LinkedIn jobs"), limit)


def job_id(target: str) -> str:
    target = target.strip()
    if re.fullmatch(r"[0-9]{1,15}", target):
        return target
    parts = urlsplit(target)
    host = (parts.hostname or "").lower()
    match = re.fullmatch(r"/jobs/view/(?:[^/]+-)?([0-9]{1,15})/?", parts.path)
    if parts.scheme == "https" and (host == "linkedin.com" or host.endswith(".linkedin.com")) and match:
        return match[1]
    raise ReachError(BAD_INPUT, "Give a LinkedIn /jobs/view/ link or a job id")


def read(browser, target: str, wait: float = 12) -> list:
    number = job_id(target)
    _session(browser)
    check_landing(browser.open(f"/jobs/view/{number}/"))
    deadline = time.monotonic() + wait
    while True:
        row = browser.evaluate(_READ_JOB)
        if row["title"] and row["description"]:
            return [{"id": number, **row, "url": f"https://www.linkedin.com/jobs/view/{number}/"}]
        if time.monotonic() > deadline:
            raise ReachError(SITE_CHANGED, "LinkedIn: the job page has an unknown format, or the job is not available")
        time.sleep(0.5)
