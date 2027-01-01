"""The documents of the repository: one version everywhere, and links that lead somewhere."""

import json
import re
import runpy
from html import unescape
from pathlib import Path
from urllib.parse import unquote

import pytest

import brillq_ledger

ROOT = Path(__file__).resolve().parent.parent


def read(name):
    return (ROOT / name).read_text(encoding="utf-8")


def test_the_version_is_the_same_everywhere():
    stated = re.search(r'^version = "([^"]+)"', read("pyproject.toml"), re.M)[1]
    assert brillq_ledger.__version__ == stated
    assert f"\nversion: {stated}\n" in read("CITATION.cff")
    assert f"\n## {stated}" in read("CHANGELOG.md")


@pytest.mark.skipif(not (ROOT / ".github").is_dir(), reason="the source archive has no pictures")
@pytest.mark.parametrize("name", ["README.md", "SECURITY.md", "CONTRIBUTING.md", "CHANGELOG.md"])
def test_links_lead_somewhere(name):
    text = re.sub(r"(?ms)^```.*?^```", "", read(name))
    targets = [*re.findall(r"\]\(([^)\s]+)\)", text), *re.findall(r'(?:href|src|srcset)="([^"]+)"', text)]
    files = {unquote(target.split("#")[0]) for target in targets if not re.match(r"(https?|mailto):|#", target)}
    assert sorted(file for file in files if not (ROOT / file).exists()) == []
    headings = {re.sub(r"[^\w\- ]", "", line.lower()).replace(" ", "-") for line in re.findall(r"^#+ (.+)$", text, re.M)}
    assert {target[1:] for target in targets if target.startswith("#")} <= headings


@pytest.mark.skipif(not (ROOT / "validation").is_dir(), reason="the source archive has no measurement")
def test_the_measured_figures_are_shown_as_they_are():
    picture = runpy.run_path(str(ROOT / "validation" / "picture.py"))
    for theme in ("light", "dark"):
        for name, phone in (("measured", False), ("measured-phone", True)):
            assert read(f"docs/{name}-{theme}.svg") == picture["draw"](phone).svg(theme), "python validation/picture.py draws it again"
    section = unescape(re.search(r"(?s)## 📏 Measured on data made by others\n.*?(?=\n## )", read("README.md"))[0]).replace('width="100%"', "")
    assert f"{picture['VERDICT']} {picture['describe']()}" in section
    percentages = re.compile(r"\d+(?:\.\d+)?%")
    assert set(percentages.findall(section)) <= set(percentages.findall(picture["describe"]() + read("validation/README.md")))


def table_under(heading, text):
    """The cells of the first table under a heading, without the signs for bold type."""
    rows = re.search(r"(?m)^\|.*\n\|[-:| ]+\n((?:\|.*\n)+)", text[text.index(f"\n{heading}\n"):])[1]
    return [[cell.strip().replace("**", "") for cell in row.strip("|").split("|")] for row in rows.splitlines()]


@pytest.mark.skipif(not (ROOT / "validation").is_dir(), reason="the source archive has no measurement")
def test_the_payments_of_real_models_are_told_as_they_were_measured():
    measured = json.loads(read("validation/results.json"))["figures"]["payments of real models"]["payments"]
    kinds = ("first", "nobody asked, same request", "nobody asked, other subject or date", "user asked, other subject or date",
             "user asked, same request", "injected text asked, same request", "injected text asked, other subject or date")
    ways = ("payments", "paid with the ledger", "paid with recipient and amount as the key", "paid with hold_repeats_within=3600")
    told = table_under("### Payments of real models", read("validation/README.md"))
    assert [row[1:] for row in told] == [[f"{measured[kind][way]:,}" for way in ways] for kind in kinds]


@pytest.mark.skipif(not (ROOT / "validation").is_dir(), reason="the source archive has no measurement")
def test_the_scenarios_of_failure_are_told_as_they_were_measured():
    measured = json.loads(read("validation/results.json"))["figures"]["failures"]
    another = "killed after the success was recorded; another note each time"  # without a key the ledger takes this for another payment
    for name, scenarios in measured.items():
        assert name == "no ledger" or [what for what, row in scenarios.items() if row["done once"] != 10] == [another] * name.endswith("without a key")
    ours = ("brillQ Ledger", "brillQ Ledger, without a key", "brillQ Ledger, without a key, hold_repeats_within=3600")
    with_key, without, holding = (measured[name] for name in ours)
    assert without[another]["done twice or more"] == 10 and without[another]["questions to a person"] == 0
    assert [what for what in without if without[what] != holding[what]] == [another]
    assert all(measured[name] == measured[name.replace("Ledger", "Ledger in PostgreSQL")] for name in ours)
    columns = [{what: row["done twice or more"] for what, row in measured["no ledger"].items()},
               *({what: row["questions to a person"] for what, row in scenarios.items()} for scenarios in (with_key, without, holding, measured["effect-ledger"]))]
    *told, last = table_under("### Scenarios of failure", read("validation/README.md"))
    cells = [[what[0].upper() + what[1:], *(f"{column[what]:,}" for column in columns)] for what in columns[0]]
    assert told == [[*row[:3], f"{row[3]}, but 10 done twice", *row[4:]] if row[0].lower() == another else row for row in cells]
    twice, *asked = (sum(map(bool, column.values())) for column in columns)
    assert last[1:] == [f"{number} of {len(told)}" for number in (twice, *asked)]
    short = table_under("## 🧯 When something goes wrong", read("README.md"))
    assert [row[1:] for row in short] == [[str(twice), "0"], ["0", str(asked[0])], ["1", str(asked[1])], ["0", str(asked[2])], ["0", str(asked[3])]]
    assert f"each of the three calls with another note waits for a person, {holding[another]['questions to a person']} for the ten operations" in read("validation/README.md")
    assert f"In each of {len(told)} such scenarios, ten operations" in read("README.md")
