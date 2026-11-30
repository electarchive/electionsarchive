"""Taiwan's 2026-11-28 local elections from the Central Election Commission's count site (vote.cec.gov.tw), which
publishes the counts on election night, before the Commission announces the elected candidates and the election
database (db.cec.gov.tw) carries the official files. The site is a set of HTML fragments named by a prefix and the
area codes (county, constituency, district, village, polling station); `tree-compiled.2026-local.min.json` lists the
counties and districts. Mayors and magistrates are read by township or district: each district has a page of candidate votes, and each
county's overview page gives the registered voters, ballots cast, and valid and invalid ballots of its districts. The
site also has a page for every polling station, but its server stopped answering when they were fetched together, so
the stations are left for the official files."""

import functools
import json
import re
from datetime import date
from typing import NamedTuple, cast

import polars as pl

from ea import raw
from ea.package import Package
from ea.sources.tw.cec import CEC, SOURCE, TAIWAN, Cand, Contest, area, key, text
from ea.sources.tw.cec_referendum import ANSWERS, NOTE, SYSTEM, cases, label

SITE = "https://vote.cec.gov.tw/"
LOCAL = f"{SITE}2026-local/"
TREE = f"{LOCAL}assets/def/tree-compiled.2026-local.min.json"
DAY = "2026-11-28"
SUBJECTS = ("C1", "C2")
COUNCIL = "tw.cec_local"
PREFIXES = {"rbd0": "T2", "sbd0": "T3"}
SEATS = re.compile(r"應選人數:\s*(\d+)")
REPORTED = re.compile(r"已送投票所數/總投票所數:\s*([\d,]+)/([\d,]+)")
SEX = {"男": "male", "女": "female"}

Node = dict[str, object]


@functools.cache
def tree() -> dict[str, object]:
    return cast(dict[str, object], json.loads(raw.fetch(SOURCE, TREE, suffix=".json").path.read_text("utf-8")))


def merged(base: object, extra: object) -> object:
    if isinstance(base, dict) and isinstance(extra, dict):
        return {**base, **{name: merged(base.get(name), value) for name, value in extra.items()}}
    return extra


def expand(entry: object) -> Node:
    """A tree node, unpacked from the compact `[shape, value, ...]` form the file uses for repeated nodes."""
    if isinstance(entry, dict):
        return cast(Node, entry)
    values = cast(list[object], entry)
    shape = cast(list[Node], tree()["_SHAPES"])[cast(int, values[0])]
    out: object = json.loads(json.dumps(shape["tpl"]))
    for path, value in zip(cast(list[str], shape["paths"]), values[1:], strict=True):
        nested: object = value
        for part in reversed(path.split(".")):
            nested = {part: nested}
        out = merged(out, nested)
    return cast(Node, out)


def node(name: str) -> Node:
    return expand(tree()[name])


def counties() -> list[tuple[str, str, str, list[tuple[str, str]]]]:
    """(subject, county code, name, [(district code, name)]) in the Commission's order."""
    found = []
    for name in cast(list[str], node("_AREAROOT")["next"]):
        county = node(name)
        districts = []
        for child in cast(list[str], county["next"]):
            entry = node(child)
            districts.append((str(cast(Node, entry["serial"])["d"]), text(entry["zh"])))
        found.append(
            (
                "C1" if "CM" in cast(list[str], county["tags"]) else "C2",
                str(cast(Node, county["serial"])["c"]),
                text(county["zh"]),
                districts,
            )
        )
    return found


def page(prefix: str, county: str, district: str = "000", station: str = "0000", constituency: str = "00") -> str:
    return f"{LOCAL}zh-TW/{prefix}/{county}{constituency}{district}000{station}.html"


def rows_of(html: str) -> list[list[str]]:
    return [
        [text(cell) for cell in re.findall(r"<t[dh][^>]*>(.*?)</t[dh]>", row, re.DOTALL)]
        for row in re.findall(r"<tr>(.*?)</tr>", html, re.DOTALL)
    ]


def read(url: str, source: str = SOURCE) -> list[list[str]]:
    html = raw.cached(source, url).path.read_text("utf-8")
    found = REPORTED.search(html)
    if found and found.group(1) != found.group(2):
        raise ValueError(f"{url}: only {found.group(1)} of {found.group(2)} polling stations have reported")
    return rows_of(html)


def count(value: str) -> int:
    return int(value.replace(",", ""))


def urls(subject: str) -> list[str]:
    found: list[str] = []
    for kind, code, _, districts in counties():
        if kind == subject:
            found += [page("TC", code), page("SC", code)]
            found += [page("TC", code, district) for district, _ in districts]
    return found


def fetch() -> None:
    raw.fetch(SOURCE, TREE, suffix=".json")
    raw.fetch(COUNCIL, TREE, suffix=".json")
    for subject in SUBJECTS:
        raw.fetch_many(SOURCE, urls(subject), suffix=".html", workers=4)
        raw.fetch_many(COUNCIL, council_urls(subject), suffix=".html", workers=4)
    ref_fetch()


def candidates(rows: list[list[str]]) -> list[Cand]:
    head = next(index for index, row in enumerate(rows) if row[:3] == ["註記", "號次", "姓名"])
    return [
        Cand(
            no=int(row[1]),
            name=row[2],
            sex=SEX.get(row[3]),
            birth=None,
            party=row[6],
            votes=count(row[4]),
            won=False,
            incumbent=None,
        )
        for row in rows[head + 1 :]
        if len(row) == 7
    ]


def accounting(row: list[str]) -> dict[int, int]:
    return {2: count(row[1]), 3: count(row[2]), 4: count(row[3]), 5: count(row[4])}


def balanced(where: str, votes: list[int], totals: dict[int, int]) -> None:
    """Fail on figures that cannot be the registered voters, ballots cast, and valid and invalid ballots in that
    order, which is what a change in the overview page's columns would give."""
    if sum(votes) != totals[4] or totals[4] > totals[3] or totals[3] > totals[2]:
        raise ValueError(f"{where}: the candidate votes and the overview's columns do not balance: {totals}")


@functools.cache
def contests(subject: str) -> list[Contest]:
    out: list[Contest] = []
    for kind, code, county, districts in counties():
        if kind != subject:
            continue
        cands = candidates(read(page("TC", code)))
        overview = {row[0]: row for row in read(page("SC", code))[1:]}
        rows: list[dict[str, object]] = []
        for district, district_name in districts:
            found = candidates(read(page("TC", code, district)))
            if [(c.no, c.name, c.party) for c in found] != [(c.no, c.name, c.party) for c in cands]:
                raise ValueError(f"{county} {district_name}: the candidates differ from the county's")
            have = accounting(overview[district_name])
            rows.append(
                {
                    "district": district_name,
                    "village": "",
                    "unit": "",
                    "votes": [c.votes for c in found],
                    "valid": have[4],
                    "invalid": have[5],
                    "cast": have[3],
                    "registered": have[2],
                }
            )
        totals = accounting(overview["總計"])
        balanced(county, [c.votes for c in cands], totals)
        out.append(Contest(county, cands, totals, rows))
    return out


class Constituency(NamedTuple):
    type_: str
    number: int
    code: str
    districts: list[tuple[str, str]]


def council_counties() -> list[tuple[str, str, str, list[Constituency]]]:
    """(mayoral subject, county code, name, constituencies) from the tree's council branch."""
    found = []
    for name in cast(list[str], node("_AREAROOT")["next"]):
        county = node(name)
        branch = next(
            cast(Node, override["mutations"])
            for override in cast(list[Node], county["overrides"])
            if override["conditions"] == {"ancestors": ["qbd0"]} and "next" in cast(Node, override["mutations"])
        )
        ordinals: dict[str, int] = {}
        constituencies = []
        for child in cast(list[str], branch["next"]):
            entry = node(child)
            type_ = PREFIXES.get(str(entry.get("inherit")), "T1")
            ordinals[type_] = ordinals.get(type_, 0) + 1
            number = cast(int, entry["num"]) if type_ == "T1" else ordinals[type_]
            districts = []
            for part in cast(list[str], entry["next"]):
                district = node(part)
                districts.append((str(cast(Node, district["serial"])["d"]), text(district["zh"])))
            constituencies.append(Constituency(type_, number, str(cast(Node, entry["serial"])["y"]), districts))
        found.append(
            (
                "C1" if "CM" in cast(list[str], county["tags"]) else "C2",
                str(cast(Node, county["serial"])["c"]),
                text(county["zh"]),
                constituencies,
            )
        )
    return found


def council_urls(subject: str) -> list[str]:
    found: list[str] = []
    for kind, code, _, constituencies in council_counties():
        if kind != subject:
            continue
        for c in constituencies:
            found += [page(c.type_, code, constituency=c.code), page("ST", code, constituency=c.code)]
            found += [page(c.type_, code, district, constituency=c.code) for district, _ in c.districts]
    return found


class CouncilContest(NamedTuple):
    key: tuple[str, str, int]
    seats: int
    candidates: list[dict[str, object]]
    rows: list[dict[str, object]]
    totals: dict[str, int]


@functools.cache
def council_contests(subject: str) -> list[CouncilContest]:
    out: list[CouncilContest] = []
    for kind, code, county, constituencies in council_counties():
        if kind != subject:
            continue
        for c in constituencies:
            top = page(c.type_, code, constituency=c.code)
            cands = candidates(read(top, COUNCIL))
            seats = SEATS.search(raw.cached(COUNCIL, top).path.read_text("utf-8"))
            if seats is None:
                raise ValueError(f"{top}: no number of seats")
            overview = {row[0]: row for row in read(page("ST", code, constituency=c.code), COUNCIL)[1:]}
            rows: list[dict[str, object]] = []
            for district, name in c.districts:
                found = candidates(read(page(c.type_, code, district, constituency=c.code), COUNCIL))
                if [(x.no, x.name, x.party) for x in found] != [(x.no, x.name, x.party) for x in cands]:
                    raise ValueError(f"{county} {c.type_} {c.number} {name}: the candidates differ from the county's")
                have = accounting(overview[name])
                rows.append(
                    {
                        "township": name,
                        "village": "",
                        "station": "",
                        "votes": [x.votes for x in found],
                        "valid": have[4],
                        "invalid": have[5],
                        "cast": have[3],
                        "registered": have[2],
                    }
                )
            total = accounting(overview["總計"])
            balanced(f"{county} {c.type_} {c.number}", [x.votes for x in cands], total)
            out.append(
                CouncilContest(
                    (c.type_, county, c.number),
                    int(seats.group(1)),
                    [
                        {
                            "cand_no": x.no,
                            "cand_name": x.name,
                            "party_name": x.party,
                            "cand_sex": {"male": "1", "female": "2"}.get(x.sex or ""),
                            "ticket_num": x.votes,
                            "is_victor": "",
                            "alts": [x.votes],
                        }
                        for x in cands
                    ],
                    rows,
                    {
                        "votable_population": total[2],
                        "vote_ticket": total[3],
                        "valid_ticket": total[4],
                        "invalid_ticket": total[5],
                    },
                )
            )
    return out


REF = f"{SITE}2026-ref/zh-TW/"
REF_DAY_KEY = f"RF-{DAY}"
REF_TAG = "N22"


def ref_page(code: str = "00000") -> str:
    return f"{REF}F1/{code}00000000000.html"


def ref_urls() -> list[str]:
    return [f"{REF}F1/question.html", ref_page(), *(ref_page(code) for _, code, _, _ in counties())]


def ref_fetch() -> None:
    raw.fetch_many(SOURCE, ref_urls(), suffix=".html", workers=4)


def ref_figures(url: str) -> list[int]:
    """Agree, disagree, valid, invalid, cast, and registered voters from a results page of the referendum."""
    html = raw.cached(SOURCE, url).path.read_text("utf-8")
    found = REPORTED.search(html)
    if found is None or found.group(1) != found.group(2):
        raise ValueError(f"{url}: not every polling station has reported")
    cells = [cell for row in rows_of(html) for cell in row if re.fullmatch(r"[\d,]+", cell)]
    figures = [count(cell) for cell in cells[:6]]
    agree, disagree, valid, invalid, cast, registered = figures
    if agree + disagree != valid or valid + invalid > cast or cast > registered:
        raise ValueError(f"{url}: the figures are not agree, disagree, valid, invalid, cast, and registered: {figures}")
    return figures


COUNT_NOTE = (
    " These are the counts the Commission published on its count site on election night, before it announced the "
    "result, so the set is preliminary and no outcome is stored. The site gives the results by county."
)


def question() -> str:
    html = raw.cached(SOURCE, f"{REF}F1/question.html").path.read_text("utf-8")
    found = re.search(r'<div id="vote-table-content">\s*(.+?)\s*</div>', html, re.DOTALL)
    if found is None:
        raise ValueError("the referendum question is not on its page")
    return found.group(1)


def official() -> bool:
    return any(case.day == DAY for case in cases())


def packages() -> list[str]:
    return [] if official() else [f"tw.cec/referendum-{DAY}"]


def parse() -> None:
    if not official():
        referendum().write()


def registry(p: Package) -> None:
    if official():
        return
    for url in ref_urls():
        p.artifact(raw.cached(SOURCE, url), CEC)


def referendum() -> Package:
    when = date.fromisoformat(DAY)
    p = Package(
        f"tw.cec/referendum-{DAY}",
        SOURCE,
        f"The referendum Taiwan voted on {label(DAY)}, by county from the Central Election Commission's count site",
        depends=["tw.cec/geo", "tw.cec/registry"],
    )
    p.external.add(TAIWAN)
    for url in ref_urls():
        p.uses(raw.cached(SOURCE, url))
    elect = key("election", f"RFN-{DAY}")
    path = f"tw/{DAY}-referendum"
    p.add("election", id=elect, polity_id=TAIWAN, kind="referendum", date_from=when, date_to=when, status="held")
    p.add("slug", path=path, entity_id=elect, is_current=True)
    p.name(elect, f"{label(DAY)} Taiwanese national referendum", "en", "official")
    p.name(elect, "全國性公民投票", "zh", "native", False)
    contest = key("contest", REF_DAY_KEY, REF_TAG)
    result_set = key("result_set", REF_DAY_KEY, REF_TAG)
    p.add(
        "contest",
        id=contest,
        election_id=elect,
        kind="ballot_question",
        district_area_id=key("area", "tw.nation", "TW"),
        round_number=1,
        electoral_system_id=SYSTEM,
        default_result_kind="counted",
    )
    p.add("ballot_question", contest_id=contest, type="referendum")
    p.name(contest, "2026 referendum on using nuclear power to revive the economy", "en", "official")
    p.name(contest, question(), "zh", "native", False)
    p.add("slug", path=f"{path}/case-22", entity_id=contest, is_current=True)
    options = []
    for position, (_, label_en, label_zh) in enumerate(ANSWERS, 1):
        option = key("option", REF_DAY_KEY, REF_TAG, position)
        options.append(option)
        p.add(
            "contest_option",
            id=option,
            contest_id=contest,
            kind="answer",
            ballot_position=position,
            ballot_label=label_zh,
        )
        p.name(option, label_en, "en", "english")
        p.name(option, label_zh, "zh", "native", False)
    p.add(
        "result_set",
        id=result_set,
        election_id=elect,
        contest_id=contest,
        stage="preliminary",
        kind="counted",
        source_id=CEC,
        status="active",
        is_default=True,
        completeness=1.0,
    )
    p.add(
        "note",
        id=key("note", result_set),
        entity_id=result_set,
        kind="methodology",
        body_md=NOTE.format(unit="county") + COUNT_NOTE,
        lang="en",
    )
    nation = ref_figures(ref_page())
    for option, value in zip(options, nation[:2], strict=True):
        p.add("declared", result_set_id=result_set, option_id=option, measure=1, value=value)
    for measure, value in zip((4, 5, 3, 2), nation[2:], strict=True):
        p.add("declared", result_set_id=result_set, option_id=None, measure=measure, value=value)
    units: list[dict[str, object]] = []
    values: list[tuple[str, str | None, int, int]] = []
    for _, code, county, _ in counties():
        figures = ref_figures(ref_page(code))
        unit = key("unit", f"RF:N:{DAY}:{code}")
        units.append(
            {
                "id": unit,
                "polity_id": TAIWAN,
                "scheme_code": "tw.county",
                "code": f"RF:N:{DAY}:{code}",
                "area_relation": "equals",
                "area_id": area("tw.county", county),
                "kind": "aggregate",
            }
        )
        for option, value in zip(options, figures[:2], strict=True):
            values.append((unit, option, 1, value))
        for measure, value in zip((4, 5, 3, 2), figures[2:], strict=True):
            values.append((unit, None, measure, value))
    p.frame("reporting_unit", pl.DataFrame(units))
    facts = pl.DataFrame(values, schema=["unit_id", "option_id", "measure", "value"], orient="row")
    p.frame(
        "result_value",
        facts.select(
            result_set_id=pl.lit(result_set),
            unit_id="unit_id",
            option_id="option_id",
            channel=pl.lit(0),
            measure="measure",
            count_round=pl.lit(0),
            flags=pl.lit(0),
            value="value",
        ),
    )
    return p
