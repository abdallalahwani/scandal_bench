"""Use only corporate PSC fields from authenticated Companies House observations."""

from html.parser import HTMLParser
import re

from ._records import _require


class _Fields(HTMLParser):
    def __init__(self, wanted):
        super().__init__()
        self.wanted = wanted
        self.values = {}
        self.current = None

    def handle_starttag(self, tag, attrs):
        key = dict(attrs).get("id")
        if key in self.wanted:
            _require(key not in self.values and self.current is None, "ambiguous selector")
            self.current = (tag, key)
            self.values[key] = ""

    def handle_endtag(self, tag):
        if self.current and tag == self.current[0]:
            self.current = None

    def handle_data(self, data):
        if self.current:
            self.values[self.current[1]] += data


FIELDS = ("company-number", "psc-status-tag-1", "psc-registration-number-1",
          "psc-country-registered-1", "psc-notified-on-1",
          "psc-noc-1-ownership-of-shares-75-to-100-percent",
          "psc-noc-1-voting-rights-75-to-100-percent")


def corporate(raw: bytes, number: str, notified: str) -> str:
    """One pinned active corporate entry per page. A notification is not an onset."""
    parser = _Fields(FIELDS)
    parser.feed(raw.decode("utf-8"))
    parser.close()
    _require(set(parser.values) == set(FIELDS), "missing register field")
    subject, status, parent, country, date, ownership, votes = (
        " ".join(parser.values[key].split()) for key in FIELDS)
    _require(subject == "Company number " + number and status == "Active", "wrong subject/status")
    _require(country in {"England", "United Kingdom", "United Kingdom (England & Wales)"}
             and re.fullmatch("[0-9]{8}", parent) and parent != number, "ambiguous registration")
    _require(date == notified and "75% or more" in ownership and "75% or more" in votes,
             "unexpected notification or control band")
    return "GB-COH-" + parent
