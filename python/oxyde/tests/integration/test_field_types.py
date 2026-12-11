"""Round-trip tests for all supported field types.

Tests create -> get -> assert for each Python type through the full pipeline:
Python -> msgpack IR -> Rust -> SQL -> DB -> Rust convert -> msgpack -> Python -> Pydantic
"""
from __future__ import annotations

import uuid
from datetime import date, datetime, time, timedelta, timezone
from decimal import Decimal
from uuid import UUID

import pytest
import pytest_asyncio

from oxyde.exceptions import ManagerError
from oxyde.migrations.utils import detect_dialect
from oxyde.queries import F
from oxyde.queries.raw import execute_raw

from .conftest import AllTypes, BytesModel, ConvertedValues, NullableTypes, TdModel

# ── Models for this file are defined in conftest.py ────────────────────
# AllTypes, NullableTypes, BytesModel, TdModel
# Tables created by create_tables() via conftest db fixture.


# ── Basic type round-trips ──────────────────────────────────────────────


class TestIntRoundTrip:
    @pytest.mark.asyncio
    async def test_positive(self, db):
        obj = await AllTypes.objects.create(int_val=42, using=db.name)
        fetched = await AllTypes.objects.get(id=obj.id, using=db.name)
        assert fetched.int_val == 42
        assert type(fetched.int_val) is int

    @pytest.mark.asyncio
    async def test_zero(self, db):
        obj = await AllTypes.objects.create(int_val=0, using=db.name)
        fetched = await AllTypes.objects.get(id=obj.id, using=db.name)
        assert fetched.int_val == 0

    @pytest.mark.asyncio
    async def test_negative(self, db):
        obj = await AllTypes.objects.create(int_val=-100, using=db.name)
        fetched = await AllTypes.objects.get(id=obj.id, using=db.name)
        assert fetched.int_val == -100

    @pytest.mark.asyncio
    async def test_large(self, db):
        big = 2**31 - 1  # max INTEGER (fits all dialects)
        obj = await AllTypes.objects.create(int_val=big, using=db.name)
        fetched = await AllTypes.objects.get(id=obj.id, using=db.name)
        assert fetched.int_val == big


class TestStrRoundTrip:
    @pytest.mark.asyncio
    async def test_basic(self, db):
        obj = await AllTypes.objects.create(str_val="hello world", using=db.name)
        fetched = await AllTypes.objects.get(id=obj.id, using=db.name)
        assert fetched.str_val == "hello world"
        assert type(fetched.str_val) is str

    @pytest.mark.asyncio
    async def test_empty(self, db):
        obj = await AllTypes.objects.create(str_val="", using=db.name)
        fetched = await AllTypes.objects.get(id=obj.id, using=db.name)
        assert fetched.str_val == ""

    @pytest.mark.asyncio
    async def test_unicode(self, db):
        text = "Привет мир 🌍 日本語"
        obj = await AllTypes.objects.create(str_val=text, using=db.name)
        fetched = await AllTypes.objects.get(id=obj.id, using=db.name)
        assert fetched.str_val == text

    @pytest.mark.asyncio
    async def test_special_chars(self, db):
        text = "line1\nline2\ttab\\backslash'quote\"double"
        obj = await AllTypes.objects.create(str_val=text, using=db.name)
        fetched = await AllTypes.objects.get(id=obj.id, using=db.name)
        assert fetched.str_val == text


class TestFloatRoundTrip:
    @pytest.mark.asyncio
    async def test_basic(self, db):
        obj = await AllTypes.objects.create(float_val=3.14, using=db.name)
        fetched = await AllTypes.objects.get(id=obj.id, using=db.name)
        assert fetched.float_val == pytest.approx(3.14)
        assert type(fetched.float_val) is float

    @pytest.mark.asyncio
    async def test_zero(self, db):
        obj = await AllTypes.objects.create(float_val=0.0, using=db.name)
        fetched = await AllTypes.objects.get(id=obj.id, using=db.name)
        assert fetched.float_val == 0.0

    @pytest.mark.asyncio
    async def test_negative(self, db):
        obj = await AllTypes.objects.create(float_val=-2.718, using=db.name)
        fetched = await AllTypes.objects.get(id=obj.id, using=db.name)
        assert fetched.float_val == pytest.approx(-2.718)

    @pytest.mark.asyncio
    async def test_very_small(self, db):
        obj = await AllTypes.objects.create(float_val=1e-10, using=db.name)
        fetched = await AllTypes.objects.get(id=obj.id, using=db.name)
        assert fetched.float_val == pytest.approx(1e-10)

    @pytest.mark.asyncio
    async def test_very_large(self, db):
        obj = await AllTypes.objects.create(float_val=1e15, using=db.name)
        fetched = await AllTypes.objects.get(id=obj.id, using=db.name)
        assert fetched.float_val == pytest.approx(1e15)


class TestBoolRoundTrip:
    @pytest.mark.asyncio
    async def test_true(self, db):
        obj = await AllTypes.objects.create(bool_val=True, using=db.name)
        fetched = await AllTypes.objects.get(id=obj.id, using=db.name)
        assert fetched.bool_val is True

    @pytest.mark.asyncio
    async def test_false(self, db):
        obj = await AllTypes.objects.create(bool_val=False, using=db.name)
        fetched = await AllTypes.objects.get(id=obj.id, using=db.name)
        assert fetched.bool_val is False


# ── Rich type round-trips ──────────────────────────────────────────────


class TestDatetimeRoundTrip:
    @pytest.mark.asyncio
    async def test_basic(self, db):
        dt = datetime(2024, 1, 15, 12, 30, 45)
        obj = await AllTypes.objects.create(datetime_val=dt, using=db.name)
        fetched = await AllTypes.objects.get(id=obj.id, using=db.name)
        assert fetched.datetime_val == dt
        assert type(fetched.datetime_val) is datetime

    @pytest.mark.asyncio
    async def test_midnight(self, db):
        dt = datetime(2024, 6, 1, 0, 0, 0)
        obj = await AllTypes.objects.create(datetime_val=dt, using=db.name)
        fetched = await AllTypes.objects.get(id=obj.id, using=db.name)
        assert fetched.datetime_val == dt

    @pytest.mark.asyncio
    async def test_with_microseconds(self, db):
        dt = datetime(2024, 1, 15, 12, 30, 45, 123456)
        obj = await AllTypes.objects.create(datetime_val=dt, using=db.name)
        fetched = await AllTypes.objects.get(id=obj.id, using=db.name)
        assert fetched.datetime_val == dt


class TestDateRoundTrip:
    @pytest.mark.asyncio
    async def test_basic(self, db):
        d = date(2024, 1, 15)
        obj = await AllTypes.objects.create(date_val=d, using=db.name)
        fetched = await AllTypes.objects.get(id=obj.id, using=db.name)
        assert fetched.date_val == d
        assert type(fetched.date_val) is date

    @pytest.mark.asyncio
    async def test_leap_day(self, db):
        d = date(2024, 2, 29)
        obj = await AllTypes.objects.create(date_val=d, using=db.name)
        fetched = await AllTypes.objects.get(id=obj.id, using=db.name)
        assert fetched.date_val == d


class TestTimeRoundTrip:
    @pytest.mark.asyncio
    async def test_basic(self, db):
        t = time(12, 30, 45)
        obj = await AllTypes.objects.create(time_val=t, using=db.name)
        fetched = await AllTypes.objects.get(id=obj.id, using=db.name)
        assert fetched.time_val == t
        assert type(fetched.time_val) is time

    @pytest.mark.asyncio
    async def test_midnight(self, db):
        t = time(0, 0, 0)
        obj = await AllTypes.objects.create(time_val=t, using=db.name)
        fetched = await AllTypes.objects.get(id=obj.id, using=db.name)
        assert fetched.time_val == t

    @pytest.mark.asyncio
    async def test_with_microseconds(self, db):
        t = time(12, 30, 45, 123456)
        obj = await AllTypes.objects.create(time_val=t, using=db.name)
        fetched = await AllTypes.objects.get(id=obj.id, using=db.name)
        assert fetched.time_val == t


class TestUuidRoundTrip:
    @pytest.mark.asyncio
    async def test_basic(self, db):
        u = UUID("12345678-1234-5678-1234-567812345678")
        obj = await AllTypes.objects.create(uuid_val=u, using=db.name)
        fetched = await AllTypes.objects.get(id=obj.id, using=db.name)
        assert fetched.uuid_val == u
        assert type(fetched.uuid_val) is UUID

    @pytest.mark.asyncio
    async def test_random(self, db):
        u = uuid.uuid4()
        obj = await AllTypes.objects.create(uuid_val=u, using=db.name)
        fetched = await AllTypes.objects.get(id=obj.id, using=db.name)
        assert fetched.uuid_val == u


class TestDecimalRoundTrip:
    @pytest.mark.asyncio
    async def test_basic(self, db):
        d = Decimal("123.45")
        obj = await AllTypes.objects.create(decimal_val=d, using=db.name)
        fetched = await AllTypes.objects.get(id=obj.id, using=db.name)
        assert fetched.decimal_val == d
        assert type(fetched.decimal_val) is Decimal

    @pytest.mark.asyncio
    async def test_zero(self, db):
        d = Decimal("0")
        obj = await AllTypes.objects.create(decimal_val=d, using=db.name)
        fetched = await AllTypes.objects.get(id=obj.id, using=db.name)
        assert fetched.decimal_val == d

    @pytest.mark.asyncio
    async def test_negative(self, db):
        d = Decimal("-99.99")
        obj = await AllTypes.objects.create(decimal_val=d, using=db.name)
        fetched = await AllTypes.objects.get(id=obj.id, using=db.name)
        assert fetched.decimal_val == d

    @pytest.mark.asyncio
    async def test_high_precision(self, db):
        if detect_dialect(db.url) == "sqlite":
            pytest.skip("SQLite NUMERIC keeps about 15 significant digits")
        d = Decimal("123456789.123456789")
        obj = await AllTypes.objects.create(decimal_val=d, using=db.name)
        fetched = await AllTypes.objects.get(id=obj.id, using=db.name)
        assert fetched.decimal_val == d

    @pytest.mark.asyncio
    async def test_exponent(self, db):
        # str(Decimal("1E+2")) keeps the exponent; it binds as a decimal.
        d = Decimal("1E+2")
        obj = await AllTypes.objects.create(decimal_val=d, using=db.name)
        fetched = await AllTypes.objects.get(id=obj.id, using=db.name)
        assert fetched.decimal_val == Decimal("100")
        count = await AllTypes.objects.filter(decimal_val=d).count(using=db.name)
        assert count == 1


class TestDecimalOrdering:
    """Decimal compares and sorts as a number, also on SQLite."""

    @pytest_asyncio.fixture
    async def prices(self, db):
        for d in ["19.99", "5.10", "120.00"]:
            await AllTypes.objects.create(decimal_val=Decimal(d), using=db.name)

    @pytest.mark.asyncio
    async def test_filter_gt(self, db, prices):
        rows = await AllTypes.objects.filter(decimal_val__gt=Decimal("9.5")).all(
            using=db.name
        )
        assert sorted(r.decimal_val for r in rows) == [
            Decimal("19.99"),
            Decimal("120.00"),
        ]

    @pytest.mark.asyncio
    async def test_order_by(self, db, prices):
        rows = await AllTypes.objects.order_by("decimal_val").all(using=db.name)
        assert [r.decimal_val for r in rows] == [
            Decimal("5.10"),
            Decimal("19.99"),
            Decimal("120.00"),
        ]
        assert str(rows[0].decimal_val) == "5.1000000000"

    @pytest.mark.asyncio
    async def test_max(self, db, prices):
        top = await AllTypes.objects.max("decimal_val", using=db.name)
        assert top == Decimal("120.00")


class TestDecimalFArithmetic:
    """Regression: F() arithmetic with Decimal literals must execute on the DB.

    Before the value_type fix, Decimal literals on the RHS of F() arithmetic
    were bound as String, which caused Postgres to fail with `numeric + text`
    and produced wrong results on other dialects.
    """

    @pytest.mark.asyncio
    async def test_add_decimal_literal(self, db):
        obj = await AllTypes.objects.create(
            decimal_val=Decimal("100.00"), using=db.name
        )
        affected = await AllTypes.objects.filter(id=obj.id).update(
            decimal_val=F("decimal_val") + Decimal("2.50"), using=db.name
        )
        assert affected == 1
        fetched = await AllTypes.objects.get(id=obj.id, using=db.name)
        assert fetched.decimal_val == Decimal("102.50")

    @pytest.mark.asyncio
    async def test_multiply_decimal_literal(self, db):
        obj = await AllTypes.objects.create(
            decimal_val=Decimal("10.00"), using=db.name
        )
        await AllTypes.objects.filter(id=obj.id).update(
            decimal_val=F("decimal_val") * Decimal("1.10"), using=db.name
        )
        fetched = await AllTypes.objects.get(id=obj.id, using=db.name)
        assert fetched.decimal_val == Decimal("11.00")

    @pytest.mark.asyncio
    async def test_nested_decimal_arithmetic(self, db):
        obj = await AllTypes.objects.create(
            decimal_val=Decimal("100.00"), using=db.name
        )
        # (col + 1.00) * 1.10 → (100 + 1) * 1.1 = 111.10
        await AllTypes.objects.filter(id=obj.id).update(
            decimal_val=(F("decimal_val") + Decimal("1.00")) * Decimal("1.10"),
            using=db.name,
        )
        fetched = await AllTypes.objects.get(id=obj.id, using=db.name)
        assert fetched.decimal_val == Decimal("111.10")


class TestJsonRoundTrip:
    @pytest.mark.asyncio
    async def test_basic(self, db):
        data = {"key": "value"}
        obj = await AllTypes.objects.create(json_val=data, using=db.name)
        fetched = await AllTypes.objects.get(id=obj.id, using=db.name)
        assert fetched.json_val == data
        assert type(fetched.json_val) is dict

    @pytest.mark.asyncio
    async def test_nested(self, db):
        data = {"users": [{"name": "Alice", "age": 30}], "count": 1}
        obj = await AllTypes.objects.create(json_val=data, using=db.name)
        fetched = await AllTypes.objects.get(id=obj.id, using=db.name)
        assert fetched.json_val == data

    @pytest.mark.asyncio
    async def test_empty_dict(self, db):
        obj = await AllTypes.objects.create(json_val={}, using=db.name)
        fetched = await AllTypes.objects.get(id=obj.id, using=db.name)
        assert fetched.json_val == {}


# ── NULL round-trips ────────────────────────────────────────────────────


class TestNullRoundTrip:
    """All nullable fields should survive a round-trip as None.

    Uses seeded NULL rows since create() with all-None kwargs is rejected.
    """

    @pytest_asyncio.fixture
    async def db_with_nulls(self, db):
        """Seed a row with all NULLs via raw SQL."""
        await execute_raw(
            "INSERT INTO nullable_types (int_val, str_val, float_val, bool_val, "
            "datetime_val, date_val, time_val, uuid_val, decimal_val, json_val) "
            "VALUES (NULL, NULL, NULL, NULL, NULL, NULL, NULL, NULL, NULL, NULL)",
            using=db.name,
        )
        return db

    @pytest.mark.asyncio
    async def test_all_nulls(self, db_with_nulls):
        fetched = await NullableTypes.objects.first(using=db_with_nulls.name)
        assert fetched.int_val is None
        assert fetched.str_val is None
        assert fetched.float_val is None
        assert fetched.bool_val is None
        assert fetched.datetime_val is None
        assert fetched.date_val is None
        assert fetched.time_val is None
        assert fetched.uuid_val is None
        assert fetched.decimal_val is None
        assert fetched.json_val is None


# ── bytes & timedelta round-trips ──────────────────────────────────────


class TestBytesRoundTrip:
    """bytes round-trip through native msgpack binary."""

    @pytest.mark.asyncio
    async def test_basic(self, db):
        obj = await BytesModel.objects.create(data=b"\x00\x01\x02\xff", using=db.name)
        fetched = await BytesModel.objects.get(id=obj.id, using=db.name)
        assert fetched.data == b"\x00\x01\x02\xff"
        assert type(fetched.data) is bytes


class TestTimedeltaRoundTrip:
    """timedelta round-trip: stored as BIGINT microseconds."""

    @pytest.mark.asyncio
    async def test_basic(self, db):
        td = timedelta(hours=1, minutes=30)
        obj = await TdModel.objects.create(duration=td, using=db.name)
        fetched = await TdModel.objects.get(id=obj.id, using=db.name)
        assert fetched.duration == td


class TestArrayRoundTrip:
    @pytest.mark.asyncio
    async def test_str_list(self, db):
        obj = await AllTypes.objects.create(
            str_list=["alpha", "beta", "gamma"], using=db.name
        )
        fetched = await AllTypes.objects.get(id=obj.id, using=db.name)
        assert fetched.str_list == ["alpha", "beta", "gamma"]
        assert type(fetched.str_list) is list

    @pytest.mark.asyncio
    async def test_int_list(self, db):
        obj = await AllTypes.objects.create(int_list=[1, 2, 3], using=db.name)
        fetched = await AllTypes.objects.get(id=obj.id, using=db.name)
        assert fetched.int_list == [1, 2, 3]
        assert type(fetched.int_list) is list

    @pytest.mark.asyncio
    async def test_empty_list(self, db):
        obj = await AllTypes.objects.create(str_list=[], using=db.name)
        fetched = await AllTypes.objects.get(id=obj.id, using=db.name)
        assert fetched.str_list == []

    @pytest.mark.asyncio
    async def test_decimal_list(self, db):
        vals = [Decimal("1.50"), Decimal("99.99")]
        obj = await AllTypes.objects.create(decimal_list=vals, using=db.name)
        fetched = await AllTypes.objects.get(id=obj.id, using=db.name)
        assert fetched.decimal_list == vals

    @pytest.mark.asyncio
    async def test_decimal_list_with_exponent(self, db):
        # Was stored as NULL on PostgreSQL.
        vals = [Decimal("1E+2"), Decimal("1.5")]
        obj = await AllTypes.objects.create(decimal_list=vals, using=db.name)
        fetched = await AllTypes.objects.get(id=obj.id, using=db.name)
        assert fetched.decimal_list == [Decimal("100"), Decimal("1.5")]

    @pytest.mark.asyncio
    async def test_datetime_list_with_mixed_timezones(self, db):
        # An aware element of a naive list is stored as naive UTC.
        cest = timezone(timedelta(hours=2))
        obj = await ConvertedValues.objects.create(
            times=[datetime(2024, 1, 1, 10, 0, tzinfo=cest), datetime(2024, 1, 2)],
            using=db.name,
        )
        fetched = await ConvertedValues.objects.get(id=obj.id, using=db.name)
        assert fetched.times == [datetime(2024, 1, 1, 8, 0), datetime(2024, 1, 2)]

    @pytest.mark.asyncio
    async def test_json_list_strings_round_trip(self, db):
        # String elements are JSON strings, never parsed. Text that is not
        # JSON was stored as NULL on PostgreSQL, and JSON text ("123",
        # '{"a": 1}') was parsed into another type on every backend.
        items = ['"hello"', "world", "123", "true", "null", '{"a": 1}', {"a": 1}]
        obj = await ConvertedValues.objects.create(items=items, using=db.name)
        fetched = await ConvertedValues.objects.get(id=obj.id, using=db.name)
        assert fetched.items == items

    @pytest.mark.asyncio
    async def test_json_list_with_mixed_elements(self, db):
        # Numbers and booleans were stored as NULL on PostgreSQL.
        mixed = [{"a": 1}, 5, True]
        obj = await ConvertedValues.objects.create(mixed=mixed, using=db.name)
        fetched = await ConvertedValues.objects.get(id=obj.id, using=db.name)
        assert fetched.mixed == mixed

    @pytest.mark.asyncio
    async def test_integers_in_float_and_decimal_list_filters(self, db):
        # Integer elements were bound as NULL on PostgreSQL, and as JSON
        # integers on SQLite, so these filters never matched.
        if detect_dialect(db.url) == "mysql":
            pytest.skip("array equality filters do not match on MySQL")
        await ConvertedValues.objects.create(
            ratios=[1.0, 2.5], amounts=[Decimal("1"), Decimal("2.5")], using=db.name
        )
        query = ConvertedValues.objects.filter(ratios=[1, 2.5])
        assert await query.count(using=db.name) == 1
        query = ConvertedValues.objects.filter(amounts=[1, Decimal("2.5")])
        assert await query.count(using=db.name) == 1

    @pytest.mark.asyncio
    @pytest.mark.parametrize(
        "filters",
        [
            {"amounts": [1.5]},
            {"ratios": [Decimal("2.5")]},
            {"amounts__in": [[Decimal("1")], [1.5]]},
        ],
    )
    async def test_list_filter_elements_of_another_type(self, db, filters):
        # PostgreSQL bound such elements as NULL, and NULL elements compare
        # equal there, so the filter matched rows holding [None]; it now
        # raises. JSON arrays (MySQL, SQLite) compare each element as given.
        query = ConvertedValues.objects.filter(**filters)
        if detect_dialect(db.url) == "postgres":
            with pytest.raises(RuntimeError, match="does not match the array's element type"):
                await query.count(using=db.name)
        else:
            assert await query.count(using=db.name) == 0

    @pytest.mark.asyncio
    async def test_union_list_filter(self, db):
        dialect = detect_dialect(db.url)
        if dialect == "mysql":
            pytest.skip("array equality filters do not match on MySQL")
        query = ConvertedValues.objects.filter(labels=["a", 1])
        if dialect == "postgres":
            # TEXT[] cannot hold the 1: it would bind as NULL.
            with pytest.raises(RuntimeError, match="does not match the array's element type"):
                await query.count(using=db.name)
            return
        # A JSON array keeps each element's own type, as saved.
        await ConvertedValues.objects.create(labels=["a", 1], using=db.name)
        assert await query.count(using=db.name) == 1

    @pytest.mark.asyncio
    async def test_union_list_write(self, db):
        # PostgreSQL stores the list as VARCHAR[]: the 1 was written as NULL.
        # It now raises; a JSON array keeps each element's own type.
        labels = ["a", 1]
        if detect_dialect(db.url) == "postgres":
            with pytest.raises(ManagerError, match="does not match the array's element type"):
                await ConvertedValues.objects.create(labels=labels, using=db.name)
            obj = await ConvertedValues.objects.create(labels=["a"], using=db.name)
            query = ConvertedValues.objects.filter(id=obj.id)
            with pytest.raises(RuntimeError, match="does not match the array's element type"):
                await query.update(labels=labels, using=db.name)
            return
        obj = await ConvertedValues.objects.create(labels=labels, using=db.name)
        fetched = await ConvertedValues.objects.get(id=obj.id, using=db.name)
        assert fetched.labels == labels

    @pytest.mark.asyncio
    async def test_str_list_filter(self, db):
        # The column is VARCHAR(n)[] on PostgreSQL, which has no = with the
        # text[] strings bind as: values are cast to the column's type.
        if detect_dialect(db.url) == "mysql":
            pytest.skip("array equality filters do not match on MySQL")
        await AllTypes.objects.create(str_list=["alpha", "beta"], using=db.name)
        await AllTypes.objects.create(str_list=["beta"], using=db.name)

        async def count(**filters) -> int:
            return await AllTypes.objects.filter(**filters).count(using=db.name)

        assert await count(str_list=["alpha", "beta"]) == 1
        assert await count(str_list=["beta", "alpha"]) == 0
        assert await count(str_list__in=[["beta"], ["gamma"]]) == 1

    @pytest.mark.asyncio
    async def test_null_list(self, db):
        obj = await AllTypes.objects.create(str_list=None, using=db.name)
        fetched = await AllTypes.objects.get(id=obj.id, using=db.name)
        assert fetched.str_list is None
