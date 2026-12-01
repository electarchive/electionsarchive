import io
import shutil
import zipfile
from pathlib import Path
from uuid import UUID

import polars as pl

from ea import raw
from ea.changeset import Changeset
from ea.sources.br import municipais, tse_history, tse_results
from ea.sources.br.identity import CANDIDACY, TITLES, identities, unambiguous
from ea.store import DATA, Connection, connect

SOURCE = "br.tse_people"
VERSION = "5"
PARSED = DATA / "parsed" / SOURCE
RESULTS = PARSED / "results.parquet"
MISREAD_ROWS = PARSED / "misread.parquet"
KEYED = PARSED / "keyed.parquet"
KEYS = ("br.tse_history.person", "br.municipais.person")
ROSTERS = [(year, tse_results.munzona("consulta_cand", year)) for year in tse_results.YEARS]
MOST = 200_000
DIGITS = r"^0*[1-9][0-9]*$"
MISREAD = (2002, 2006)
LAST = 4


def valid(title: str) -> bool:
    digits = title.zfill(12)
    state = int(digits[8:10])
    special = state in (1, 2)
    first = sum(int(digit) * weight for digit, weight in zip(digits[:8], range(2, 10), strict=True)) % 11
    first = 0 if first == 10 else 1 if first == 0 and special else first
    second = (int(digits[8]) * 7 + int(digits[9]) * 8 + first * 9) % 11
    second = 0 if second == 10 else 1 if second == 0 and special else second
    return len(digits) == 12 and 1 <= state <= 28 and digits[10:] == f"{first}{second}"


def parse() -> None:
    folder = PARSED / "tmp"
    folder.mkdir(parents=True, exist_ok=True)
    frames = []
    results = []
    rosters = []
    for year, url in ROSTERS:
        with zipfile.ZipFile(raw.cached(tse_results.SOURCE, url).path) as archive:
            member = next(name for name in archive.namelist() if name.endswith("_BRASIL.csv"))
            with archive.open(member) as file, (folder / member).open("w", encoding="utf-8") as target:
                shutil.copyfileobj(io.TextIOWrapper(file, encoding="latin-1"), target, 16 << 20)
        frame = pl.scan_csv(folder / member, separator=";", infer_schema=False)
        present = frame.collect_schema().names()
        place = (
            pl.when(pl.col("SG_UE").str.contains(r"^\d+$"))
            .then(pl.col("SG_UE").str.zfill(5))
            .otherwise(pl.col("SG_UE"))
        )
        office = pl.col("CD_CARGO").cast(pl.Int64)
        results.append(
            frame.filter(pl.col("SQ_CANDIDATO").is_not_null())
            .select(
                year=pl.lit(year, pl.Int32),
                place=place,
                candidate=pl.col("SQ_CANDIDATO"),
                contest=pl.format(
                    "{}:{}:{}",
                    pl.col("CD_ELEICAO").cast(pl.Int64),
                    office,
                    pl.when(office == 1)
                    .then(pl.lit("BR"))
                    .when(office.is_in(tse_results.STATE_OFFICES))
                    .then(pl.col("SG_UF"))
                    .otherwise(pl.col("SG_UE").cast(pl.Int64, strict=False).cast(pl.String)),
                ),
                number=pl.col("NR_CANDIDATO"),
            )
            .unique()
            .collect()
        )
        if year in MISREAD:
            rosters.append(
                frame.filter(pl.col("SQ_CANDIDATO").is_not_null())
                .select(
                    year=pl.lit(year, pl.Int32),
                    place=place,
                    candidate=pl.col("SQ_CANDIDATO"),
                    name=pl.col("NM_CANDIDATO").str.strip_chars(),
                    birth=pl.col("DT_NASCIMENTO").str.to_date("%d/%m/%Y", strict=False),
                    gender=pl.col("DS_GENERO").replace_strict(
                        {"MASCULINO": "male", "FEMININO": "female"}, default=None, return_dtype=pl.String
                    ),
                )
                .unique()
                .collect()
            )
        if "NR_TITULO_ELEITORAL_CANDIDATO" not in present:
            continue
        cpf = pl.col("NR_CPF_CANDIDATO") if "NR_CPF_CANDIDATO" in present else pl.lit(None, pl.String)
        frames.append(
            frame.select(
                year=pl.lit(year, pl.Int32),
                place=place,
                candidate=pl.col("SQ_CANDIDATO"),
                title=pl.col("NR_TITULO_ELEITORAL_CANDIDATO").str.strip_chars(),
                cpf=cpf.str.strip_chars(),
                name=pl.col("NM_CANDIDATO").str.strip_chars(),
                birth=pl.col("DT_NASCIMENTO").str.to_date("%d/%m/%Y", strict=False),
            )
            .filter(pl.col("title").str.contains(DIGITS))
            .with_columns(
                title=pl.col("title").str.strip_chars_start("0"),
                cpf=pl.when(pl.col("cpf").str.contains(DIGITS)).then(pl.col("cpf").str.strip_chars_start("0")),
                name=pl.col("name").map_elements(municipais.slug, return_dtype=pl.String).replace("", None),
            )
            .unique()
            .collect()
        )
        (folder / member).unlink()
    titles = pl.concat(frames).unique()
    checked = titles.select("title").unique().filter(pl.col("title").map_elements(valid, return_dtype=pl.Boolean))
    print(f"titles {titles['title'].n_unique()}, passing their check digits {checked.height}")
    titles.join(checked, on="title").write_parquet(TITLES)
    pl.concat(results).unique().select(
        *CANDIDACY,
        candidacy=pl.struct("contest", "number").map_elements(
            lambda row: tse_results.key("candidacy", row["contest"], row["number"]), return_dtype=pl.String
        ),
    ).write_parquet(RESULTS)
    pl.concat(rosters).unique(CANDIDACY, keep="none").filter(pl.col("birth").is_not_null()).with_columns(
        key=pl.struct("name", "birth").map_elements(
            lambda row: tse_history.name_key(row["name"], row["birth"]), return_dtype=pl.String
        )
    ).drop("name").write_parquet(MISREAD_ROWS)


def plan(titles: pl.DataFrame, held: pl.DataFrame) -> pl.DataFrame:
    """Group the persons of the held candidacies by identity, survivor first, and write what the merge skips."""
    candidacies = titles.select(CANDIDACY).unique().height
    titles = unambiguous(titles)
    ambiguous = candidacies - titles.select(CANDIDACY).unique().height
    joined = held.join(titles.unique(CANDIDACY, keep="first", maintain_order=True), on=CANDIDACY).join(
        identities(titles), on=CANDIDACY
    )
    people = joined.group_by("title").agg(
        identities=pl.col("identity").n_unique(),
        cpfs=pl.col("cpf").drop_nulls().n_unique(),
        years=pl.col("year").n_unique(),
        candidacies=pl.struct(CANDIDACY).n_unique(),
    )
    merging = joined.group_by("identity").agg(pl.col("person").n_unique()).filter(pl.col("person") > 1)
    split = (
        joined.group_by("person")
        .agg(pl.col("identity").n_unique(), titles=pl.col("title").n_unique())
        .filter(pl.col("identity") > 1)
    )
    skipped = people.filter(pl.col("identities") > 1)
    print(
        f"titles {people.height}, identities merging {merging.height}, "
        f"titles split between identities {skipped.height}, "
        f"of which with several tax numbers {skipped.filter(pl.col('cpfs') > 1).height}, "
        f"persons in several identities {split.height}, candidacies with two titles {ambiguous}"
    )
    PARSED.mkdir(parents=True, exist_ok=True)
    split.write_parquet(PARSED / "split.parquet")
    skipped.write_parquet(PARSED / "skipped.parquet")
    groups = (
        joined.join(merging.select("identity"), on="identity")
        .filter(~pl.col("person").is_in(split["person"].implode()))
        .group_by("identity", "person")
        .agg(pl.col("misread").all(), pl.col("rank").min(), pl.col("birth").first(), first=pl.col("year").min())
        .sort("identity", "misread", "rank", "first", "person")
    )
    births = (
        groups.filter(~pl.col("misread"))
        .group_by("identity")
        .agg(pl.col("birth").drop_nulls().n_unique())
        .filter(pl.col("birth") > 1)
    )
    print(f"merged identities whose persons' birth dates differ {births.height}")
    births.write_parquet(PARSED / "births.parquet")
    return groups


def untitled(titles: pl.DataFrame, held: pl.DataFrame) -> pl.DataFrame:
    """Pair each `br.tse_results` person with the person another pipeline holds for the same roster row.

    Only rows that carry no valid voter title count, such as every row of 1994 and 1996, since a titled row joins
    through its identity. A roster row is one candidate in one race, so the row itself identifies the person. A
    results person joins only when every row it stood on is such a row and one person holds them all.
    """
    rows = held.join(titles.select(CANDIDACY).unique(), on=CANDIDACY, how="anti")
    results = pl.col("rank") == LAST
    owners = (
        rows.filter(~results)
        .group_by(CANDIDACY)
        .agg(pl.col("person").unique())
        .filter(pl.col("person").list.len() == 1)
        .select(*CANDIDACY, owner=pl.col("person").list.first())
    )
    stood = held.filter(results).group_by("person").agg(every=pl.struct(CANDIDACY).n_unique())
    return (
        rows.filter(results)
        .join(owners, on=CANDIDACY)
        .group_by("person")
        .agg(
            pl.col("owner").unique(),
            pl.struct(CANDIDACY).n_unique().alias("rows"),
            pl.format("{}:{}:{}", *CANDIDACY).min().alias("row"),
        )
        .join(stood, on="person")
        .filter((pl.col("owner").list.len() == 1) & (pl.col("rows") == pl.col("every")))
        .select("person", owner=pl.col("owner").list.first(), row="row")
        .filter(pl.col("person") != pl.col("owner"))
        .sort("person")
    )


def keyed(conn: Connection, titles: pl.DataFrame, held: pl.DataFrame) -> pl.DataFrame:
    """Pair each person a 2002 or 2006 `br.tse_history` candidacy stands on with the holder of its corrected key.

    Until the state-and-sequence join was fixed, those candidacies took another state's candidate's birth date, so
    their persons were keyed apart from the person that holds the candidacy's own name and birth date. A pair merges
    when one live person holds that key with the same birth date, and nothing tells the two apart: no differing tax
    number, voter title, or gender, and no year both stood in. The reason column names what keeps a pair apart.
    """
    standing = (
        held.filter(pl.col("misread"))
        .select(*CANDIDACY, "person")
        .unique()
        .join(pl.read_parquet(MISREAD_ROWS), on=CANDIDACY)
        .group_by("person")
        .agg(pl.col("key").unique(), pl.col("birth").first(), pl.col("gender").drop_nulls().unique())
        .filter(pl.col("key").list.len() == 1)
        .with_columns(pl.col("key").list.first())
    )
    holders = pl.DataFrame(
        conn.execute(
            """select x.value, x.entity_id::text, p.birth_date, p.gender from external_id x
               join person p on p.id = x.entity_id
               where x.scheme = any(%s) and x.value = any(%s)
                 and not exists (select from entity_merge m where m.entity_id = x.entity_id)
                 and not exists (select from entity_retirement r where r.entity_id = x.entity_id)""",
            [list(KEYS), standing["key"].to_list()],
        ).fetchall(),
        schema={"key": pl.String, "survivor": pl.String, "held_birth": pl.Date, "held_gender": pl.String},
        orient="row",
    ).unique()
    single = holders.group_by("key").agg(pl.len()).filter(pl.col("len") == 1).select("key")
    pairs = (
        standing.join(holders.join(single, on="key"), on="key")
        .filter((pl.col("person") != pl.col("survivor")) & (pl.col("birth") == pl.col("held_birth")))
        .rename({"person": "duplicate"})
    )
    evidence = (
        held.select(*CANDIDACY, "person")
        .unique()
        .join(unambiguous(titles).select(*CANDIDACY, "title", "cpf"), on=CANDIDACY, how="left")
        .group_by("person")
        .agg(
            titles=pl.col("title").drop_nulls().unique(),
            cpfs=pl.col("cpf").drop_nulls().unique(),
            years=pl.col("year").unique(),
        )
    )

    def differ(column: str) -> pl.Expr:
        return (
            (pl.col(column).list.len() > 0)
            & (pl.col(f"{column}_held").list.len() > 0)
            & (pl.col(column).list.set_intersection(pl.col(f"{column}_held")).list.len() == 0)
        )

    pairs = (
        pairs.join(evidence, left_on="duplicate", right_on="person", how="left")
        .join(evidence, left_on="survivor", right_on="person", how="left", suffix="_held")
        .with_columns(
            shared=pl.col("titles").list.set_intersection(pl.col("titles_held")).list.len() > 0,
            reason=pl.when(pl.col("survivor").is_in(pairs["duplicate"].implode()))
            .then(pl.lit("its holder merges into another person"))
            .when(differ("cpfs"))
            .then(pl.lit("tax numbers differ"))
            .when(differ("titles"))
            .then(pl.lit("voter titles differ"))
            .when(
                pl.col("held_gender").is_not_null()
                & (pl.col("gender").list.len() > 0)
                & ~pl.col("gender").list.contains(pl.col("held_gender"))
            )
            .then(pl.lit("genders differ"))
            .when(pl.col("years").list.set_intersection(pl.col("years_held")).list.len() > 0)
            .then(pl.lit("stood in the same year")),
        )
        .sort("survivor", "duplicate")
    )
    pairs.write_parquet(KEYED)
    merging = pairs.filter(pl.col("reason").is_null())
    kept = ", ".join(f"{reason} {n}" for reason, n in pairs.drop_nulls("reason").group_by("reason").len().iter_rows())
    print(
        f"key pairs {pairs.height}, merging {merging.height}, sharing a voter title {merging['shared'].sum()}; {kept}"
    )
    return merging.select("duplicate", "survivor", "key")


def emit() -> Path:
    titles = pl.read_parquet(TITLES)
    with connect() as conn:
        held = pl.DataFrame(
            conn.execute(
                """
                with ranks as (
                    select entity_id, min(case scheme when 'br.tse.person' then 0
                        when 'br.tse_history.person' then 1 else 2 end) as rank
                    from external_id where scheme in ('br.tse.person', 'br.tse_history.person', 'br.municipais.person')
                    group by entity_id
                )
                select x.value, s.pipeline, c.person_id::text, coalesce(r.rank, 3), p.birth_date
                from external_id x
                join candidacy c on c.id = x.entity_id
                join person p on p.id = c.person_id
                join changeset s on s.id = x.changeset_id
                left join ranks r on r.entity_id = c.person_id
                where x.scheme = 'br.candidacy' and s.pipeline in ('br.municipais', 'br.tse_history', 'br.tse')
                """
            ).fetchall(),
            schema={"key": pl.String, "pipeline": pl.String, "person": pl.String, "rank": pl.Int32, "birth": pl.Date},
            orient="row",
        ).select(
            year=pl.col("key").str.slice(0, 4).cast(pl.Int32),
            place=pl.when(pl.col("key").str.count_matches(":") == 3)
            .then(pl.col("key").str.split(":").list.get(2))
            .otherwise(pl.lit("BR")),
            candidate=pl.col("key").str.extract(r":(\d+)$"),
            person="person",
            rank="rank",
            birth="birth",
            misread=(pl.col("pipeline") == tse_history.SOURCE)
            & pl.col("key").str.slice(0, 4).cast(pl.Int32).is_in(MISREAD),
        )
        results = pl.read_parquet(RESULTS)
        found = pl.DataFrame(
            conn.execute(
                """select c.id::text, c.person_id::text, p.birth_date from candidacy c
                   join changeset s on s.id = c.changeset_id join person p on p.id = c.person_id
                   where s.pipeline = %s""",
                [tse_results.SOURCE],
            ).fetchall(),
            schema={"candidacy": pl.String, "person": pl.String, "birth": pl.Date},
            orient="row",
        )
        placed = results.join(found, on="candidacy").select(
            *CANDIDACY, "person", rank=pl.lit(LAST, pl.Int32), birth="birth", misread=pl.lit(False)
        )
        print(f"{tse_results.SOURCE} candidacies {found.height}, placed on a roster row {placed['person'].n_unique()}")
        held = pl.concat([held, placed])
        pairs = keyed(conn, titles, held)
        if pairs.height:
            cs = Changeset(
                conn,
                pipeline=SOURCE,
                version=VERSION,
                summary=(
                    "Brazilian candidates of 2002 and 2006 kept apart by another state's candidate's birth date, "
                    "merged into the person who holds their own name and birth date"
                ),
                polity="BR",
            )
            for duplicate, survivor, _ in pairs.iter_rows():
                cs.merge(UUID(duplicate), UUID(survivor))
            folder = cs.write()
            pairs.select("duplicate", "survivor", rule=pl.lit("key"), evidence="key").write_csv(
                folder / "merges.tsv.gz", separator="\t", compression="gzip", check_extension=False
            )
            return folder
        rows = untitled(titles, held)
        print(f"{tse_results.SOURCE} persons on a roster row without a voter title {rows.height}")
        groups = plan(titles, held)
        cs = Changeset(
            conn,
            pipeline=SOURCE,
            version=VERSION,
            summary=(
                "Brazilian candidates recorded more than once, including once per race by the electoral court's "
                "results files, merged by their voter registration and tax numbers, and, where the roster row "
                "carries no voter title, as in 1994 and 1996, by the roster row itself"
            ),
            polity="BR",
        )
        merges: list[tuple[str, str, str, str]] = []
        for duplicate, survivor, row in rows.iter_rows():
            if len(merges) >= MOST:
                break
            cs.merge(UUID(duplicate), UUID(survivor))
            merges.append((duplicate, survivor, "row", row))
        for group in groups.partition_by("identity", maintain_order=True):
            if len(merges) + group.height - 1 > MOST:
                break
            survivor, *duplicates = group["person"]
            for duplicate in duplicates:
                cs.merge(UUID(duplicate), UUID(survivor))
                merges.append((duplicate, survivor, "identity", "voter title or tax number"))
        print(f"merged {len(merges)} of {rows.height + groups.height - groups['identity'].n_unique()}")
        folder = cs.write()
        pl.DataFrame(merges, schema=["duplicate", "survivor", "rule", "evidence"], orient="row").write_csv(
            folder / "merges.tsv.gz", separator="\t", compression="gzip", check_extension=False
        )
        return folder
