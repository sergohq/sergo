"""Small rules with many edges: money, estimates, names, usernames, settings and presets."""

import pytest

from sergo.access.accounts import EMAIL_RE, USERNAME_RE
from sergo.core import settings
from sergo.documents import names
from sergo.processing import credits, estimates, presets

# ── Money: integers in micro units, rounded once ─────────────────────


@pytest.mark.parametrize("cost, margin, billed", [
    (100, 0, 100), (100, 10, 110), (1, 50, 2), (3, 33, 4), (0, 500, 0),
])
def test_charge_adds_the_margin_and_rounds_half_up(cost, margin, billed):
    assert credits.charge(cost, margin) == billed


def test_cost_of_rounds_once_per_job():
    # Half a micro unit rounds up, less rounds down
    assert credits.cost_of(500_000, 0, 1, 0) == 1
    assert credits.cost_of(499_999, 0, 1, 0) == 0
    # 1M tokens at 2.00 per 1M
    assert credits.cost_of(1_000_000, 0, 2_000_000, 0) == 2_000_000


def test_estimate_is_pages_times_tokens_times_price():
    # 10 pages × 1,000 in at 1.00/1M + 10 × 100 out at 2.00/1M = 0.010 + 0.002
    assert credits.estimate(10, 1000, 100, 1_000_000, 2_000_000) == 12_000


@pytest.mark.parametrize("micro, unit, text", [
    (1_500_000, "$", "$1.50"),
    (-500_000, "$", "-$0.50"),
    (1_234_000_000, "₩", "₩1,234"),
    (2_000_000, "cr", "2.00 cr"),
    (1234, "$", "$0.00"),
])
def test_money(micro, unit, text):
    assert credits.money(micro, unit) == text


def test_money_precise_shows_a_tiny_amount():
    assert credits.money(1234, "$", precise=True) == "$0.0012"
    assert credits.money(1_500_000, "$", precise=True) == "$1.50"


# ── Estimates: observed, then manual, then the processor's default ───


def test_estimate_uses_observed_once_there_are_enough_samples():
    n = estimates.MIN_SAMPLES
    assert estimates.choose((900, 80, n), (1, 1), (2, 2)) == estimates.PerPage(900, 80, "observed", n)


def test_estimate_falls_back_in_order():
    few = (900, 80, estimates.MIN_SAMPLES - 1)
    assert estimates.choose(few, (10, 5), (20, 6)).source == "manual"
    assert estimates.choose(few, None, (20, 6)) == estimates.PerPage(20, 6, "default", few[2])
    assert estimates.choose(few, None, None) == estimates.PerPage(0, 0, "none", few[2])


# ── Names: a name nobody typed gets the first free number ────────────


@pytest.mark.parametrize("name, is_file, numbered", [
    ("report.pdf", True, "report (1).pdf"),
    ("archive.tar.gz", True, "archive.tar (1).gz"),
    (".env", True, ".env (1)"),
    ("README", True, "README (1)"),
    ("v1.2", False, "v1.2 (1)"),  # a folder name stays whole
])
def test_numbered(name, is_file, numbered):
    assert names.numbered(name, 1, is_file=is_file) == numbered


# ── Usernames: a short handle or an email address, lowercase ─────────


@pytest.mark.parametrize("name", ["admin", "a.b-c_d", "x+tag", "you@company.com", "a@mail.example.com"])
def test_username_accepts(name):
    assert USERNAME_RE.match(name)


@pytest.mark.parametrize("name", ["-abc", "abc-", "Admin", "a b", "a@b", "a@-b.example.com", "a@b.c-"])
def test_username_refuses(name):
    assert not USERNAME_RE.match(name)


def test_email_needs_a_domain():
    assert EMAIL_RE.match("you@company.com")
    assert not EMAIL_RE.match("admin")


# ── Settings: what Admin › Settings accepts ──────────────────────────


@pytest.mark.parametrize("field, value", [
    ("signup", "open"), ("session_hours", 1), ("session_hours", 720), ("verify_email", False),
    ("user_storage_mb", 0),
])
def test_setting_accepts(field, value):
    assert settings.check(field, value) is None


@pytest.mark.parametrize("field, value", [
    ("signup", "maybe"), ("session_hours", 0), ("session_hours", 721),
    ("session_hours", True),  # a bool is an int in Python, but not a number of hours
    ("session_hours", "12"), ("verify_email", "yes"), ("nope", 1),
])
def test_setting_refuses(field, value):
    assert settings.check(field, value)


def test_defaults_cover_every_field():
    assert settings.defaults().keys() == settings.FIELDS.keys()


# ── Presets ──────────────────────────────────────────────────────────


@pytest.mark.parametrize("availability, role, ok", [
    ("all", None, True), ("all", "user", True), ("admins", "user", False),
    ("admins", "admin", True), ("off", "admin", False),
])
def test_preset_usable(availability, role, ok):
    assert presets.usable(availability, role) is ok


@pytest.mark.parametrize("version, release", [
    ("1.0+lo25.2.3.2", (1, 0)), ("2.3.1", (2, 3, 1)), (None, (0,)), ("", (0,)), ("x.1", (0,)),
])
def test_release(version, release):
    assert presets._release(version) == release


SCHEMA = {"type": "object", "properties": {
    "dpi": {"type": "integer", "default": 150}, "lang": {"type": "string"}}}


def test_options_error_says_where_and_why():
    assert presets.options_error({"dpi": 300}, SCHEMA) is None
    assert presets.options_error({"dpi": "high"}, SCHEMA).startswith("dpi — ")


def test_defaults_of_takes_only_defaults():
    assert presets.defaults_of(SCHEMA) == {"dpi": 150}
    assert presets.defaults_of(None) == {}
