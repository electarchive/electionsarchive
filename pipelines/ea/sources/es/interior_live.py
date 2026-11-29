import hashlib
import json
import time
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime
from pathlib import Path
from typing import Any

import httpx

from ea.store import Connection

BASE = "https://resultados.29neleccionesgenerales.es/backend-difu"
NATION = "00000000000000000000000b"
CHAMBERS = {"congreso": (1, 2), "senado": (2, 3)}
HEADERS = {
    "User-Agent": "Mozilla/5.0 (X11; Linux x86_64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/131.0 Safari/537.36",
    "Accept": "application/json",
    "Accept-Language": "es-ES,es;q=0.9",
}
ISLANDS = ("07", "35", "38")
VPN_USED = Path.home() / ".local" / "state" / "vpn" / "es.used"

clients: dict[str, httpx.Client] = {}
kept: dict[str, tuple[tuple[int, int], bytes]] = {}
fresh: dict[str, float] = {}
MUNI_EVERY_S = 90


def client(proxy: str | None) -> httpx.Client:
    key = proxy or ""
    if key not in clients:
        clients[key] = httpx.Client(proxy=proxy, headers=HEADERS, timeout=40, follow_redirects=True)
    return clients[key]


def scope_url(scope: str, chamber: str, level: int) -> str:
    order, election = CHAMBERS[chamber]
    return f"{BASE}/scope/data/getScopeData/{scope}/{order}/{election}/1/1/{level}"


class Challenged(Exception):
    pass


def get(http: httpx.Client, url: str) -> bytes:
    response = http.get(url)
    if response.headers.get("x-amzn-waf-action") == "challenge":
        raise Challenged(f"{url} answered HTTP {response.status_code} with an AWS WAF challenge")
    response.raise_for_status()
    content = response.content
    json.loads(content)
    return content


def progress(row: dict[str, Any]) -> tuple[int, int]:
    count = row.get("escrutinio")
    if not isinstance(count, dict):
        return (0, 0)
    sent = count.get("envio")
    tables = count.get("mesasEscrutadas")
    return (
        sent if isinstance(sent, int) else 0,
        tables.get("pro", 0) if isinstance(tables, dict) else 0,
    )


def collect(proxy: str | None) -> dict[str, tuple[bytes, str]]:
    if VPN_USED.parent.exists():
        VPN_USED.touch()
    http = client(proxy)
    pages: dict[str, tuple[bytes, str]] = {}
    for url in (f"{BASE}/web/getConfig", f"{BASE}/nomenclator/getPartidosColorAgrup"):
        pages[url] = (get(http, url), ".json")
    wanted: list[tuple[str, tuple[int, int]]] = []
    for chamber in CHAMBERS:
        url = scope_url(NATION, chamber, 30)
        content = get(http, url)
        pages[url] = (content, ".json")
        for row in json.loads(content).get("mapa") or []:
            scope = next((p["scopeId"] for p in row.get("padres") or [] if p.get("nivel") == 30), None)
            ident = row.get("id")
            scope = ident.get("scopeId") if isinstance(ident, dict) else scope
            if not isinstance(scope, str):
                continue
            if chamber == "senado" and row.get("codigo") in ISLANDS:
                isle = scope_url(scope, chamber, 70)
                pages[isle] = (get(http, isle), ".json")
            muni = scope_url(scope, chamber, 90)
            mark = progress(row)
            if muni in kept and (kept[muni][0] == mark or time.monotonic() - fresh.get(muni, 0) < MUNI_EVERY_S):
                pages[muni] = (kept[muni][1], ".json")
            else:
                wanted.append((muni, mark))
    with ThreadPoolExecutor(6) as pool:
        for (url, mark), content in zip(wanted, pool.map(lambda w: fetch_or_none(http, w[0]), wanted), strict=True):
            if content is not None:
                kept[url] = (mark, content)
                fresh[url] = time.monotonic()
                pages[url] = (content, ".json")
            elif url in kept:
                pages[url] = (kept[url][1], ".json")
    return pages


def fetch_or_none(http: httpx.Client, url: str) -> bytes | None:
    try:
        return get(http, url)
    except httpx.HTTPError, ValueError:
        return None


def digest(pages: dict[str, tuple[bytes, str]]) -> str:
    sha = hashlib.sha256()
    for url in sorted(pages):
        if url.endswith("/web/getConfig"):
            continue
        sha.update(url.encode() + b"\0" + pages[url][0])
    return sha.hexdigest()


def snapshot(folder: Path, pages: dict[str, tuple[bytes, str]]) -> dict[str, Path]:
    folder.mkdir(parents=True, exist_ok=True)
    paths: dict[str, Path] = {}
    index = {}
    for number, (url, (content, suffix)) in enumerate(sorted(pages.items())):
        paths[url] = folder / f"{number:03d}{suffix}"
        paths[url].write_bytes(content)
        index[url] = paths[url].name
    partial = folder / ".index.json.part"
    partial.write_text(json.dumps(index, indent=1))
    partial.replace(folder / "index.json")
    return paths


def stamp(text: object) -> datetime | None:
    if not isinstance(text, str):
        return None
    return datetime.fromisoformat(text)


def pro(value: object) -> int | float | None:
    if isinstance(value, dict):
        found = value.get("pro")
        return found if isinstance(found, int | float) else None
    return value if isinstance(value, int | float) else None


def tally(row: dict[str, Any]) -> dict[str, Any]:
    count = row.get("escrutinio") if isinstance(row.get("escrutinio"), dict) else {}
    assert isinstance(count, dict)
    options = []
    for party in count.get("partidos") or []:
        if party.get("codigo") in (None, "00"):
            continue
        entry: dict[str, Any] = {
            "code": str(party["codigo"]),
            "votes": pro(party.get("votos")) or 0,
            "share": pro(party.get("porcentaje")),
            "seats": pro(party.get("cargos")),
        }
        candidates = [
            {
                "code": str(c.get("codigo")),
                "name": " ".join(str(x) for x in (c.get("nombre"), c.get("apellido1"), c.get("apellido2")) if x),
                "position": c.get("orden"),
                "votes": pro(c.get("votos")) or 0,
                "elected": c.get("cargo"),
            }
            for c in party.get("candidatos") or []
        ]
        if candidates:
            entry["candidates"] = candidates
        options.append(entry)
    before = next(
        (b for b in list(row.get("escrutinioAnt") or []) if isinstance(b, dict)),
        None,
    )
    previous = None
    if before is not None:
        previous = {
            "election": before.get("convocatoria"),
            "votes": pro(before.get("votosTotales")),
            "valid": pro(before.get("votosValidos")),
            "blank": pro(before.get("votosBlancos")),
            "null": pro(before.get("votosNulos")),
            "turnout": pro(before.get("participacion")),
            "electorate": pro(before.get("censoNocheEscrutado")),
        }
    prior: dict[str, dict[str, Any]] = {}
    for party in count.get("partidos") or []:
        for old in party.get("partidosEnfrentamiento") or []:
            code = str(old.get("codigo"))
            if code not in prior:
                prior[code] = {
                    "code": code,
                    "votes": pro(old.get("votos")),
                    "share": pro(old.get("porcentaje")),
                    "seats": pro(old.get("cargos")),
                    "now": str(party.get("codigo")),
                }
    return {
        "code": str(row.get("codigo")),
        "name": row.get("nombre"),
        "level": row.get("nivel"),
        "sent": count.get("envio"),
        "at": (count.get("fecha") or {}).get("pro"),
        "tables": row.get("numMesas"),
        "tables_counted": pro(count.get("mesasEscrutadas")),
        "counted_share": pro(count.get("porcMesasEscrutadas")),
        "electorate": row.get("censoNoche"),
        "electorate_counted": pro(count.get("censoNocheEscrutado")),
        "votes": pro(count.get("votosTotales")),
        "valid": pro(count.get("votosValidos")),
        "blank": pro(count.get("votosBlancos")),
        "null": pro(count.get("votosNulos")),
        "party_votes": pro(count.get("votosPartidos")),
        "abstention": pro(count.get("abstencion")),
        "turnout": pro(count.get("participacion")),
        "magnitude": count.get("cargos"),
        "last_seat": count.get("partidoUltimoEscano"),
        "closest": count.get("partidoCercano"),
        "tied": count.get("hayEmpate"),
        "options": options,
        "previous": previous,
        "previous_options": sorted(prior.values(), key=lambda p: -(p["votes"] or 0)),
    }


def board(paths: dict[str, Path]) -> dict[str, Any]:
    read = {url: json.loads(path.read_bytes()) for url, path in paths.items()}
    labels = read.get(f"{BASE}/nomenclator/getPartidosColorAgrup") or {}
    parties: dict[str, dict[str, dict[str, Any]]] = {}
    for election in labels.get("elecciones") or []:
        chamber = next((c for c, (_, e) in CHAMBERS.items() if e == election.get("eleccion")), None)
        if chamber is None:
            continue
        for call, block in (election.get("convocatoria") or {}).items():
            parties[f"{chamber}:{call}"] = {
                code: {
                    "name": p.get("nombre"),
                    "short": p.get("siglas"),
                    "group": p.get("agrupacion"),
                    "color": p.get("color"),
                }
                for code, p in (block.get("partidos") or {}).items()
            }
    chambers: dict[str, Any] = {}
    for chamber in CHAMBERS:
        nation = read.get(scope_url(NATION, chamber, 30))
        if nation is None:
            continue
        districts = []
        for row in nation.get("mapa") or []:
            district = tally(row)
            ident = row.get("id") if isinstance(row.get("id"), dict) else {}
            muni = read.get(scope_url(str(ident.get("scopeId")), chamber, 90)) if ident else None
            district["units"] = [tally(m) for m in (muni or {}).get("mapa") or []]
            for unit in district["units"]:
                unit.pop("previous_options", None)
            districts.append(district)
        islands = [
            tally(row)
            for url, page in sorted(read.items())
            if url.endswith("/1/70") and f"/{CHAMBERS[chamber][0]}/{CHAMBERS[chamber][1]}/1/" in url
            for row in page.get("mapa") or []
        ]
        chambers[chamber] = {"nation": tally(nation["scope"]), "districts": districts, "islands": islands}
    return {"parties": parties, "chambers": chambers}


def boards(paths: dict[str, Path]) -> dict[str, dict[str, Any]]:
    found = board(paths)
    parties = found["parties"]
    assert isinstance(parties, dict)
    docs: dict[str, dict[str, Any]] = {}
    chambers = found["chambers"]
    assert isinstance(chambers, dict)
    for chamber, block in chambers.items():
        districts = []
        for district in block["districts"]:
            units = district.pop("units")
            docs[f"{chamber}/{district['code']}"] = {"chamber": chamber, "district": district["code"], "units": units}
            districts.append(district)
        docs[chamber] = {
            "chamber": chamber,
            "parties": {call.split(":")[1]: table for call, table in parties.items() if call.startswith(chamber + ":")},
            **block,
        }
    return docs


def poll(conn: Connection, feed: str, params: dict[str, str], fetched_at: datetime, raw: Path) -> str:
    from ea.live import issue, record

    pages = collect(params.get("proxy"))
    sha = digest(pages)
    last = conn.execute(
        "select sha256 from live.fetch where feed_id = %s and sha256 is not null order by id desc limit 1", [feed]
    ).fetchone()
    if last is not None and last[0] == sha:
        record(conn, feed, fetched_at, None, sha, None, "unchanged", None)
        return "unchanged"
    folder = raw / feed / f"{fetched_at:%Y%m%dT%H%M%SZ}"
    paths = snapshot(folder, pages)
    docs = boards(paths)
    nation = docs.get("congreso", {}).get("nation")
    as_of = stamp(nation.get("at")) if isinstance(nation, dict) else None
    if as_of is None or as_of > fetched_at:
        as_of = fetched_at
    written = 0
    with conn.transaction():
        fetch = record(conn, feed, fetched_at, as_of, sha, str(folder), "frame", None)
        for key, doc in sorted(docs.items()):
            text = json.dumps(doc, ensure_ascii=False, sort_keys=True)
            mark = hashlib.sha256(text.encode()).hexdigest()
            stored = conn.execute(
                "select sha256, as_of from live.board where feed_id = %s and key = %s order by as_of desc limit 1",
                [feed, key],
            ).fetchone()
            if stored is not None and stored[0] == mark:
                continue
            for line in regressions(conn, feed, key, doc):
                issue(conn, feed, "drop", line)
            conn.execute(
                """insert into live.board (feed_id, key, as_of, fetch_id, sha256, doc) values (%s, %s, %s, %s, %s, %s)
                   on conflict (feed_id, key, as_of) do update set fetch_id = excluded.fetch_id,
                     sha256 = excluded.sha256, doc = excluded.doc""",
                [feed, key, fetched_at, fetch, mark, text],
            )
            written += 1
    return f"{written} boards"


def regressions(conn: Connection, feed: str, key: str, doc: dict[str, Any]) -> list[str]:
    if "/" in key:
        return []
    stored = conn.execute(
        "select doc from live.board where feed_id = %s and key = %s order by as_of desc limit 1", [feed, key]
    ).fetchone()
    if stored is None:
        return []
    before = {d["code"]: d for d in stored[0].get("districts") or []}
    lines = []
    for district in list(doc.get("districts") or []):
        assert isinstance(district, dict)
        old = before.get(district["code"])
        if old is None:
            continue
        if (district.get("tables_counted") or 0) < (old.get("tables_counted") or 0):
            lines.append(
                f"{key} {district['code']}: tables counted fell from {old.get('tables_counted')} "
                f"to {district.get('tables_counted')}"
            )
        if (district.get("votes") or 0) < (old.get("votes") or 0):
            lines.append(f"{key} {district['code']}: votes fell from {old.get('votes')} to {district.get('votes')}")
    return lines
