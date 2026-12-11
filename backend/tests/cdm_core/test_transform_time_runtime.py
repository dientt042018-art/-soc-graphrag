from unittest.mock import patch
from zoneinfo import ZoneInfo

from soc_graphrag.cdm_core.mapping_engine.transform_runtime_types import (
    TransformContext,
    TransformInput,
    TransformStatus,
)
from soc_graphrag.cdm_core.mapping_engine.transforms import INT64_MAX, INT64_MIN

from ._transform_runtime import TransformRuntimeCase


class TimeTransformTests(TransformRuntimeCase):
    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        cls.zone_context = TransformContext(
            time_zones={
                name: ZoneInfo(name)
                for name in ("America/New_York", "Asia/Ho_Chi_Minh")
            }
        )

    def test_iso_offset_precision_and_negative_epoch(self):
        for text, expected in (
            ("1970-01-01T00:00:00Z", 0),
            ("1970-01-01T07:00:00.123456789+0700", 123),
            ("1969-12-31T23:59:59.999999999Z", -1),
            ("1969-12-31T19:00:00-05:00", 0),
        ):
            with self.subTest(text=text):
                self.assert_value(self.transform("iso_to_epoch_ms", text), expected)

    def test_iso_rejects_invalid_date_missing_offset_and_boundary_overflow(self):
        for text in (
            "2023-02-29T00:00:00Z",
            "1970-01-01T00:00:00",
            "1970-01-01 00:00:00Z",
            "1970-01-01T00:00:60Z",
            "1970-01-01T00:00:00+00:60",
            "1970-01-01T00:00:00+2400",
            "0001-01-01T00:00:00+00:01",
            "9999-12-31T23:59:59-0001",
        ):
            with self.subTest(text=text):
                self.assert_failed(
                    self.transform("iso_to_epoch_ms", text),
                    TransformStatus.INVALID,
                    "INVALID_TIMESTAMP",
                )

    def test_unix_seconds_are_scaled_exactly_and_checked_for_overflow(self):
        for value, expected in (
            (0, 0),
            (-1, -1000),
            (INT64_MAX // 1000, (INT64_MAX // 1000) * 1000),
        ):
            with self.subTest(value=value):
                self.assert_value(self.transform("unix_seconds_to_ms", value), expected)
        for value in (INT64_MAX // 1000 + 1, INT64_MIN // 1000, False, "1", 1.0):
            with self.subTest(value=value):
                self.assert_failed(
                    self.transform("unix_seconds_to_ms", value), TransformStatus.INVALID
                )
        self.assert_value(
            self.transform("unix_seconds_to_ms", -1, min_ms=-1000, max_ms=-1000), -1000
        )
        self.assert_failed(
            self.transform("unix_seconds_to_ms", 1, max_ms=999),
            TransformStatus.INVALID,
            "TIMESTAMP_RANGE",
        )

    def test_unix_milliseconds_stay_in_their_original_unit(self):
        for value in (INT64_MIN, INT64_MAX, 0, 1770000000):
            with self.subTest(value=value):
                self.assert_value(self.transform("unix_ms_validate", value), value)
        for value in (INT64_MIN - 1, INT64_MAX + 1, False, "0"):
            with self.subTest(value=value):
                self.assert_failed(
                    self.transform("unix_ms_validate", value), TransformStatus.INVALID
                )
        self.assert_value(
            self.transform("unix_ms_validate", 12, min_ms=12, max_ms=12), 12
        )
        self.assert_failed(
            self.transform("unix_ms_validate", 12, min_ms=13, max_ms=12),
            TransformStatus.INVALID,
            "INVALID_TRANSFORM_PARAMETERS",
        )

    def test_apache_accepts_explicit_offset_with_or_without_matched_brackets(self):
        for timestamp in ("01/Jan/1970:07:00:00 +0700", "[01/Jan/1970:07:00:00 +0700]"):
            with self.subTest(timestamp=timestamp):
                self.assert_value(self.transform("apache_to_epoch_ms", timestamp), 0)
        self.assert_value(
            self.transform("apache_to_epoch_ms", "31/Dec/1969:18:59:59 -0500"), -1000
        )

    def test_apache_rejects_unmatched_brackets_invalid_dates_and_offsets(self):
        for timestamp in (
            "[01/Jan/1970:00:00:00 +0000",
            "29/Feb/2023:00:00:00 +0000",
            "01/Jan/1970:00:00:00 Z",
            "01/Jan/1970:00:00:00 +2460",
        ):
            with self.subTest(timestamp=timestamp):
                self.assert_failed(
                    self.transform("apache_to_epoch_ms", timestamp),
                    TransformStatus.INVALID,
                    "INVALID_TIMESTAMP",
                )

    def test_syslog_requires_trusted_legacy_context_and_supports_fixed_offset(self):
        evidence = {"year": 1970, "utc_offset": "+07:00"}
        trusted = TransformContext(
            trusted_time_context={"year": 1970, "utc_offset": "+0700"}
        )
        self.assert_value(
            self.transform(
                "syslog_to_epoch_ms", "Jan  1 07:00:00", evidence, context=trusted
            ),
            0,
        )
        self.assert_failed(
            self.transform("syslog_to_epoch_ms", "Jan 1 07:00:00", {"year": 1970}),
            TransformStatus.MISSING,
            "TIME_CONTEXT_MISSING",
        )
        self.assert_failed(
            self.transform("syslog_to_epoch_ms", "Jan 1 07:00:00", {}, context=trusted),
            TransformStatus.MISSING,
            "TIME_CONTEXT_MISSING",
        )
        for slot, status in (
            (TransformInput.missing(1), TransformStatus.MISSING),
            (None, TransformStatus.NULL),
        ):
            with self.subTest(status=status):
                self.assert_failed(
                    self.transform("syslog_to_epoch_ms", "Jan 1 07:00:00", slot), status
                )
                self.assert_failed(
                    self.transform("syslog_to_epoch_ms", slot, evidence), status
                )

    def test_syslog_distinguishes_wrong_context_from_conflicting_evidence(self):
        for evidence in (
            {"year": True, "utc_offset": "+0000"},
            {"year": 2024, "utc_offset": "+0060"},
            {"year": 2024, "iana_zone": "No/Such_Zone"},
            {"year": 2023, "utc_offset": "Z"},
        ):
            with self.subTest(evidence=evidence):
                self.assert_failed(
                    self.transform(
                        "syslog_to_epoch_ms",
                        "Feb 29 00:00:00",
                        evidence,
                        context=self.zone_context,
                    ),
                    TransformStatus.INVALID,
                )
        trusted = TransformContext(
            trusted_time_context={"year": 2025, "utc_offset": "+0000"}
        )
        for evidence, context in (
            ({"year": 2024, "utc_offset": "+0000"}, trusted),
            ({"year": 2024, "iana_zone": "UTC", "utc_offset": "+0100"}, None),
        ):
            with self.subTest(evidence=evidence):
                self.assert_failed(
                    self.transform(
                        "syslog_to_epoch_ms",
                        "Jan 1 00:00:00",
                        evidence,
                        context=context,
                    ),
                    TransformStatus.CONFLICT,
                    "TIME_CONTEXT_CONFLICT",
                )

    def test_syslog_dst_ambiguous_time_requires_fold_and_folds_differ(self):
        evidence = {"year": 2024, "iana_zone": "America/New_York"}
        text = "Nov  3 01:30:00"
        self.assert_failed(
            self.transform(
                "syslog_to_epoch_ms", text, evidence, context=self.zone_context
            ),
            TransformStatus.CONFLICT,
            "AMBIGUOUS_LOCAL_TIME",
        )
        for fold, expected in ((0, 1730611800000), (1, 1730615400000)):
            with self.subTest(fold=fold):
                result = self.transform(
                    "syslog_to_epoch_ms",
                    text,
                    {**evidence, "fold": fold},
                    context=self.zone_context,
                )
                self.assert_value(result, expected)

    def test_syslog_dst_gap_rejects_both_folds(self):
        for fold in (0, 1):
            with self.subTest(fold=fold):
                evidence = {"year": 2024, "iana_zone": "America/New_York", "fold": fold}
                self.assert_failed(
                    self.transform(
                        "syslog_to_epoch_ms",
                        "Mar 10 02:30:00",
                        evidence,
                        context=self.zone_context,
                    ),
                    TransformStatus.INVALID,
                    "NONEXISTENT_LOCAL_TIME",
                )

    def test_preloaded_iana_conversion_performs_no_file_or_network_io(self):
        evidence = {"year": 2024, "iana_zone": "Asia/Ho_Chi_Minh"}
        with (
            patch("builtins.open", side_effect=AssertionError("file I/O")),
            patch("os.open", side_effect=AssertionError("file I/O")),
            patch("pathlib.Path.open", side_effect=AssertionError("file I/O")),
            patch("socket.socket", side_effect=AssertionError("network I/O")),
            patch("zoneinfo.ZoneInfo", side_effect=AssertionError("timezone loading")),
        ):
            result = self.transform(
                "syslog_to_epoch_ms",
                "Jan 01 07:00:00",
                evidence,
                context=self.zone_context,
            )
        self.assert_value(result, 1704067200000)

    def test_unloaded_iana_zone_does_not_fall_back_to_the_machine_timezone(self):
        evidence = {"year": 2024, "iana_zone": "America/New_York"}
        self.assert_failed(
            self.transform("syslog_to_epoch_ms", "Jan 1 00:00:00", evidence),
            TransformStatus.INVALID,
            "IANA_ZONE_UNAVAILABLE",
        )
