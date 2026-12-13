//! `tests/fixtures/core/` の言語非依存 JSON による等価性検証テスト。

use std::collections::BTreeMap;
use std::fs;
use std::path::{Path, PathBuf};

use afsdk_core::{
    AssetPath, BoundaryType, CalculationBasis, ChunkCursorStep, CivilDateTime, CursorBoundary,
    PIValue, PIValueData, PageType, PointError, PointErrorKind, PointSummaries, PointType,
    PointValue, PointValues, Quality, RetrievalMode, StatusFlags, SummaryType,
    TimestampCalculation, UtcTimestamp, advance_chunk_cursor, asset_path,
    check_interpolated_window, check_monotonic_times, check_positive, check_summary_window,
    concat_point_summary_columns, order_results, plan_time_window_count_with_min_last,
    plan_time_windows, plan_time_windows_with_min_last, point_columns_batch_from_le_bytes,
    point_columns_from_le_bytes, point_columns_from_parts,
    point_summary_columns_batch_from_le_bytes, point_summary_columns_from_parts,
    point_summary_columns_from_value_parts, quality_from_status, summary_types_af_value,
    summary_types_from_af_values,
};
use serde::Deserialize;

fn fixture_path(name: &str) -> PathBuf {
    Path::new(env!("CARGO_MANIFEST_DIR"))
        .join("../../tests/fixtures/core")
        .join(format!("{name}.json"))
}

#[derive(Deserialize)]
struct FixtureFile<T> {
    cases: Vec<T>,
}

#[derive(Deserialize)]
struct QualityCase {
    name: String,
    input: QualityInput,
    expected: QualityExpected,
}

#[derive(Deserialize)]
struct QualityInput {
    status: i64,
}

#[derive(Deserialize)]
struct QualityExpected {
    quality: String,
    substituted: bool,
    annotated: bool,
}

fn parse_quality(value: &str) -> Quality {
    match value {
        "good" => Quality::Good,
        "questionable" => Quality::Questionable,
        "bad" => Quality::Bad,
        other => panic!("unexpected quality in fixture: {other}"),
    }
}

#[test]
fn quality_from_status_matches_shared_fixtures() {
    let content = fs::read_to_string(fixture_path("quality_from_status"))
        .expect("quality_from_status.json must be readable");
    let fixture: FixtureFile<QualityCase> =
        serde_json::from_str(&content).expect("quality_from_status.json must be valid JSON");
    assert!(!fixture.cases.is_empty(), "fixture cases must not be empty");

    for case in fixture.cases {
        let actual = quality_from_status(case.input.status)
            .unwrap_or_else(|err| panic!("case '{}' failed unexpectedly: {err}", case.name));
        let expected = StatusFlags {
            quality: parse_quality(&case.expected.quality),
            substituted: case.expected.substituted,
            annotated: case.expected.annotated,
        };
        assert_eq!(actual, expected, "mismatch in case '{}'", case.name);
    }
}

#[derive(Deserialize)]
struct OrderCase {
    name: String,
    input: OrderInput,
    expected: Vec<OrderEntry>,
}

#[derive(Deserialize)]
struct OrderInput {
    requested: Vec<String>,
    results: Vec<OrderEntry>,
}

#[derive(Debug, PartialEq, Eq, Deserialize)]
struct OrderEntry {
    point_name: String,
    result: String,
}

fn parse_error_kind(value: &str) -> PointErrorKind {
    match value {
        "not_found" => PointErrorKind::NotFound,
        "data_error" => PointErrorKind::DataError,
        other => panic!("unexpected error kind in fixture: {other}"),
    }
}

fn error_kind_str(kind: PointErrorKind) -> &'static str {
    match kind {
        PointErrorKind::NotFound => "not_found",
        PointErrorKind::DataError => "data_error",
    }
}

#[test]
fn order_results_values_matches_shared_fixtures() {
    let content = fs::read_to_string(fixture_path("order_results"))
        .expect("order_results.json must be readable");
    let fixture: FixtureFile<OrderCase> =
        serde_json::from_str(&content).expect("order_results.json must be valid JSON");
    assert!(!fixture.cases.is_empty(), "fixture cases must not be empty");

    for case in fixture.cases {
        let results: Vec<Result<PointValues, PointError>> = case
            .input
            .results
            .iter()
            .map(|entry| {
                if entry.result == "values" {
                    Ok(PointValues {
                        point_name: entry.point_name.clone(),
                        values: vec![],
                    })
                } else {
                    Err(PointError {
                        point_name: entry.point_name.clone(),
                        kind: parse_error_kind(&entry.result),
                        message: "error".to_owned(),
                    })
                }
            })
            .collect();

        let ordered = order_results(&case.input.requested, &results);
        let described: Vec<OrderEntry> = ordered
            .into_iter()
            .map(|item| match item {
                Ok(values) => OrderEntry {
                    point_name: values.point_name,
                    result: "values".to_owned(),
                },
                Err(error) => OrderEntry {
                    point_name: error.point_name,
                    result: error_kind_str(error.kind).to_owned(),
                },
            })
            .collect();

        assert_eq!(described, case.expected, "mismatch in case '{}'", case.name);
    }
}

#[test]
fn order_results_summaries_matches_shared_fixtures() {
    let content = fs::read_to_string(fixture_path("order_results"))
        .expect("order_results.json must be readable");
    let fixture: FixtureFile<OrderCase> =
        serde_json::from_str(&content).expect("order_results.json must be valid JSON");

    for case in fixture.cases {
        let results: Vec<Result<PointSummaries, PointError>> = case
            .input
            .results
            .iter()
            .map(|entry| {
                if entry.result == "values" {
                    Ok(PointSummaries {
                        point_name: entry.point_name.clone(),
                        summaries: BTreeMap::new(),
                    })
                } else {
                    Err(PointError {
                        point_name: entry.point_name.clone(),
                        kind: parse_error_kind(&entry.result),
                        message: "error".to_owned(),
                    })
                }
            })
            .collect();

        let ordered = order_results(&case.input.requested, &results);
        let described: Vec<OrderEntry> = ordered
            .into_iter()
            .map(|item| match item {
                Ok(summaries) => OrderEntry {
                    point_name: summaries.point_name,
                    result: "values".to_owned(),
                },
                Err(error) => OrderEntry {
                    point_name: error.point_name,
                    result: error_kind_str(error.kind).to_owned(),
                },
            })
            .collect();

        assert_eq!(described, case.expected, "mismatch in case '{}'", case.name);
    }
}

#[test]
fn order_results_value_matches_shared_fixtures() {
    let content = fs::read_to_string(fixture_path("order_results"))
        .expect("order_results.json must be readable");
    let fixture: FixtureFile<OrderCase> =
        serde_json::from_str(&content).expect("order_results.json must be valid JSON");

    for case in fixture.cases {
        let results: Vec<Result<PointValue, PointError>> = case
            .input
            .results
            .iter()
            .map(|entry| {
                if entry.result == "values" {
                    Ok(PointValue {
                        point_name: entry.point_name.clone(),
                        value: PIValue::new(UtcTimestamp::from_micros(0), PIValueData::Float(0.0)),
                    })
                } else {
                    Err(PointError {
                        point_name: entry.point_name.clone(),
                        kind: parse_error_kind(&entry.result),
                        message: "error".to_owned(),
                    })
                }
            })
            .collect();

        let ordered = order_results(&case.input.requested, &results);
        let described: Vec<OrderEntry> = ordered
            .into_iter()
            .map(|item| match item {
                Ok(value) => OrderEntry {
                    point_name: value.point_name,
                    result: "values".to_owned(),
                },
                Err(error) => OrderEntry {
                    point_name: error.point_name,
                    result: error_kind_str(error.kind).to_owned(),
                },
            })
            .collect();

        assert_eq!(described, case.expected, "mismatch in case '{}'", case.name);
    }
}

#[derive(Deserialize)]
struct TimestampFixture {
    cases: Vec<TimestampCase>,
    error_cases: Vec<TimestampErrorCase>,
    to_seconds_cases: Vec<ToSecondsCase>,
    civil_cases: Vec<CivilCase>,
    civil_error_cases: Vec<CivilErrorCase>,
}

#[derive(Deserialize)]
struct CivilCase {
    name: String,
    input: MicrosInput,
    expected: CivilExpected,
}

#[derive(Deserialize)]
struct CivilErrorCase {
    name: String,
    input: MicrosInput,
}

#[derive(Deserialize)]
struct CivilExpected {
    year: u16,
    month: u8,
    day: u8,
    hour: u8,
    minute: u8,
    second: u8,
    microsecond: u32,
}

#[derive(Deserialize)]
struct TimestampCase {
    name: String,
    input: SecondsInput,
    expected: MicrosExpected,
}

#[derive(Deserialize)]
struct SecondsInput {
    seconds: f64,
}

#[derive(Deserialize)]
struct MicrosExpected {
    micros: i64,
}

#[derive(Deserialize)]
struct TimestampErrorCase {
    name: String,
    input: SpecialSecondsInput,
}

/// JSON で表せない値（`"nan"` / `"inf"`）は文字列で表す。
#[derive(Deserialize)]
struct SpecialSecondsInput {
    seconds: serde_json::Value,
}

#[derive(Deserialize)]
struct ToSecondsCase {
    name: String,
    input: MicrosInput,
    expected: SecondsExpected,
}

#[derive(Deserialize)]
struct MicrosInput {
    micros: i64,
}

#[derive(Deserialize)]
struct SecondsExpected {
    seconds: f64,
}

fn special_seconds(value: &serde_json::Value) -> f64 {
    match value {
        serde_json::Value::String(text) => match text.as_str() {
            "nan" => f64::NAN,
            "inf" => f64::INFINITY,
            "-inf" => f64::NEG_INFINITY,
            other => panic!("unexpected special value in fixture: {other}"),
        },
        other => other
            .as_f64()
            .expect("seconds must be a number or a special string"),
    }
}

#[test]
fn utc_timestamp_matches_shared_fixtures() {
    let content = fs::read_to_string(fixture_path("utc_timestamp"))
        .expect("utc_timestamp.json must be readable");
    let fixture: TimestampFixture =
        serde_json::from_str(&content).expect("utc_timestamp.json must be valid JSON");
    assert!(!fixture.cases.is_empty(), "fixture cases must not be empty");

    for case in fixture.cases {
        let actual = UtcTimestamp::from_seconds(case.input.seconds)
            .unwrap_or_else(|err| panic!("case '{}' failed unexpectedly: {err}", case.name));
        assert_eq!(
            actual.as_micros(),
            case.expected.micros,
            "mismatch in case '{}'",
            case.name
        );
    }
    for case in fixture.error_cases {
        let seconds = special_seconds(&case.input.seconds);
        assert!(
            UtcTimestamp::from_seconds(seconds).is_err(),
            "case '{}' must be an error",
            case.name
        );
    }
    for case in fixture.civil_cases {
        let e = case.expected;
        let ts = UtcTimestamp::from_micros(case.input.micros);
        assert_eq!(
            ts.check_civil_range(),
            Ok(()),
            "mismatch in case '{}'",
            case.name
        );
        assert_eq!(
            ts.to_civil(),
            Ok(CivilDateTime {
                year: e.year,
                month: e.month,
                day: e.day,
                hour: e.hour,
                minute: e.minute,
                second: e.second,
                microsecond: e.microsecond,
            }),
            "mismatch in case '{}'",
            case.name
        );
    }
    for case in fixture.civil_error_cases {
        let ts = UtcTimestamp::from_micros(case.input.micros);
        assert!(
            ts.check_civil_range().is_err(),
            "case '{}' must be an error",
            case.name
        );
        assert!(
            ts.to_civil().is_err(),
            "case '{}' must be an error",
            case.name
        );
    }
    for case in fixture.to_seconds_cases {
        let actual = UtcTimestamp::from_micros(case.input.micros).as_seconds();
        assert_eq!(
            actual.to_bits(),
            case.expected.seconds.to_bits(),
            "mismatch in case '{}'",
            case.name
        );
    }
}

fn parse_summary_type(value: &str) -> SummaryType {
    SummaryType::ALL
        .into_iter()
        .find(|member| summary_type_name(*member) == value)
        .unwrap_or_else(|| panic!("unexpected summary type in fixture: {value}"))
}

fn summary_type_name(member: SummaryType) -> &'static str {
    match member {
        SummaryType::Total => "total",
        SummaryType::Average => "average",
        SummaryType::Minimum => "minimum",
        SummaryType::Maximum => "maximum",
        SummaryType::Range => "range",
        SummaryType::StdDev => "std_dev",
        SummaryType::PopulationStdDev => "population_std_dev",
        SummaryType::Count => "count",
        SummaryType::PercentGood => "percent_good",
    }
}

fn point_type_name(member: PointType) -> &'static str {
    match member {
        PointType::Null => "null",
        PointType::Int16 => "int16",
        PointType::Int32 => "int32",
        PointType::Float16 => "float16",
        PointType::Float32 => "float32",
        PointType::Float64 => "float64",
        PointType::Digital => "digital",
        PointType::Timestamp => "timestamp",
        PointType::String => "string",
        PointType::Blob => "blob",
    }
}

/// fixture の列挙型の名前とメンバー名から、AF SDK の値を求める。
fn af_value_of(enum_name: &str, member: &str) -> i64 {
    let value = match enum_name {
        "point_type" => PointType::ALL
            .into_iter()
            .find(|candidate| point_type_name(*candidate) == member)
            .map(PointType::af_value),
        "summary_type" => Some(parse_summary_type(member).af_value()),
        "calculation_basis" => [
            ("time_weighted", CalculationBasis::TimeWeighted),
            ("event_weighted", CalculationBasis::EventWeighted),
            (
                "time_weighted_continuous",
                CalculationBasis::TimeWeightedContinuous,
            ),
            (
                "time_weighted_discrete",
                CalculationBasis::TimeWeightedDiscrete,
            ),
            (
                "event_weighted_exclude_most_recent_event",
                CalculationBasis::EventWeightedExcludeMostRecentEvent,
            ),
            (
                "event_weighted_exclude_earliest_event",
                CalculationBasis::EventWeightedExcludeEarliestEvent,
            ),
            (
                "event_weighted_include_both_ends",
                CalculationBasis::EventWeightedIncludeBothEnds,
            ),
        ]
        .into_iter()
        .find(|(name, _)| *name == member)
        .map(|(_, basis)| basis.af_value()),
        "timestamp_calculation" => [
            ("auto", TimestampCalculation::Auto),
            ("earliest_time", TimestampCalculation::EarliestTime),
            ("most_recent_time", TimestampCalculation::MostRecentTime),
        ]
        .into_iter()
        .find(|(name, _)| *name == member)
        .map(|(_, timestamp)| timestamp.af_value()),
        "boundary_type" => [
            ("inside", BoundaryType::Inside),
            ("outside", BoundaryType::Outside),
            ("interpolated", BoundaryType::Interpolated),
        ]
        .into_iter()
        .find(|(name, _)| *name == member)
        .map(|(_, boundary)| boundary.af_value()),
        "retrieval_mode" => [
            ("auto", RetrievalMode::Auto),
            ("at_or_before", RetrievalMode::AtOrBefore),
            ("at_or_after", RetrievalMode::AtOrAfter),
            ("exact", RetrievalMode::Exact),
            ("before", RetrievalMode::Before),
            ("after", RetrievalMode::After),
        ]
        .into_iter()
        .find(|(name, _)| *name == member)
        .map(|(_, mode)| mode.af_value()),
        "page_type" => [
            ("tag_count", PageType::TagCount),
            ("event_count", PageType::EventCount),
        ]
        .into_iter()
        .find(|(name, _)| *name == member)
        .map(|(_, page_type)| page_type.af_value()),
        _ => None,
    };
    value.unwrap_or_else(|| panic!("unexpected member in fixture: {enum_name}.{member}"))
}

#[test]
fn af_enum_values_match_shared_fixtures() {
    let content = fs::read_to_string(fixture_path("af_enum_values"))
        .expect("af_enum_values.json must be readable");
    let fixture: serde_json::Value =
        serde_json::from_str(&content).expect("af_enum_values.json must be valid JSON");
    let cases = |key: &str| -> Vec<serde_json::Value> {
        fixture[key]
            .as_array()
            .unwrap_or_else(|| panic!("{key} must be an array"))
            .clone()
    };
    let text = |value: &serde_json::Value| -> String {
        value.as_str().expect("must be a string").to_owned()
    };
    let integer =
        |value: &serde_json::Value| -> i64 { value.as_i64().expect("must be an integer") };
    let members = |value: &serde_json::Value| -> Vec<SummaryType> {
        value
            .as_array()
            .expect("members must be an array")
            .iter()
            .map(|member| parse_summary_type(member.as_str().expect("must be a string")))
            .collect()
    };

    let integers = |value: &serde_json::Value| -> Vec<i64> {
        value
            .as_array()
            .expect("values must be an array")
            .iter()
            .map(|item| item.as_i64().expect("must be an integer"))
            .collect()
    };
    for case in cases("summary_result_keys_cases") {
        assert_eq!(
            summary_types_from_af_values(&integers(&case["input"]["values"])),
            Ok(members(&case["expected"]["members"])),
            "mismatch in case '{}'",
            text(&case["name"])
        );
    }

    let table = cases("cases");
    assert!(!table.is_empty(), "fixture cases must not be empty");
    for case in table {
        let name = text(&case["name"]);
        let enum_name = text(&case["input"]["enum"]);
        let member = text(&case["input"]["member"]);
        let expected = integer(&case["expected"]["value"]);
        assert_eq!(
            af_value_of(&enum_name, &member),
            expected,
            "mismatch in case '{name}'"
        );
        match enum_name.as_str() {
            "point_type" => assert_eq!(
                PointType::from_af_value(expected).map(point_type_name),
                Ok(member.as_str()),
                "mismatch in case '{name}'"
            ),
            "summary_type" => assert_eq!(
                SummaryType::from_af_value(expected).map(summary_type_name),
                Ok(member.as_str()),
                "mismatch in case '{name}'"
            ),
            _ => {}
        }
    }
    for case in cases("summary_types_cases") {
        assert_eq!(
            summary_types_af_value(members(&case["input"]["members"])),
            Ok(integer(&case["expected"]["value"])),
            "mismatch in case '{}'",
            text(&case["name"])
        );
    }
    for case in cases("error_cases") {
        let name = text(&case["name"]);
        let input = &case["input"];
        let failed = match text(&input["function"]).as_str() {
            "point_type_from_af_value" => {
                PointType::from_af_value(integer(&input["value"])).is_err()
            }
            "summary_type_from_af_value" => {
                SummaryType::from_af_value(integer(&input["value"])).is_err()
            }
            "summary_types_af_value" => summary_types_af_value(members(&input["members"])).is_err(),
            "summary_types_from_af_values" => {
                summary_types_from_af_values(&integers(&input["values"])).is_err()
            }
            other => panic!("unexpected function in fixture: {other}"),
        };
        assert!(failed, "case '{name}' must be an error");
    }
}

#[test]
fn validation_matches_shared_fixtures() {
    let content =
        fs::read_to_string(fixture_path("validation")).expect("validation.json must be readable");
    let fixture: serde_json::Value =
        serde_json::from_str(&content).expect("validation.json must be valid JSON");
    let cases = |key: &str| -> Vec<serde_json::Value> {
        fixture[key]
            .as_array()
            .unwrap_or_else(|| panic!("{key} must be an array"))
            .clone()
    };
    let text = |value: &serde_json::Value| -> String {
        value.as_str().expect("must be a string").to_owned()
    };

    let table = cases("cases");
    assert!(!table.is_empty(), "fixture cases must not be empty");
    for case in table {
        let name = text(&case["name"]);
        let path = text(&case["input"]["path"]);
        let element = text(&case["expected"]["element"]);
        let expected = match case["expected"]["attribute"].as_str() {
            None => AssetPath::Element(&element),
            Some(attribute) => AssetPath::Attribute {
                element: &element,
                attribute,
            },
        };
        assert_eq!(asset_path(&path), Ok(expected), "mismatch in case '{name}'");
    }
    for case in cases("error_cases") {
        let path = text(&case["input"]["path"]);
        assert!(
            asset_path(&path).is_err(),
            "case '{}' must be an error",
            text(&case["name"])
        );
    }
    for case in cases("positive_cases") {
        let name = text(&case["name"]);
        let result = check_positive(
            &text(&case["input"]["name"]),
            case["input"]["value"]
                .as_i64()
                .expect("value must be an integer"),
        );
        match case["expected"]["message"].as_str() {
            None => assert_eq!(result, Ok(()), "mismatch in case '{name}'"),
            Some(message) => assert_eq!(
                result,
                Err(afsdk_core::CoreError::InvalidArgument(message.to_owned())),
                "mismatch in case '{name}'"
            ),
        }
    }
}

#[test]
fn monotonic_times_matches_shared_fixtures() {
    let content =
        fs::read_to_string(fixture_path("validation")).expect("validation.json must be readable");
    let fixture: serde_json::Value =
        serde_json::from_str(&content).expect("validation.json must be valid JSON");
    let cases = fixture["monotonic_times_cases"]
        .as_array()
        .expect("monotonic_times_cases must be an array");
    assert!(!cases.is_empty());
    for case in cases {
        let name = case["name"].as_str().expect("name must be a string");
        let seconds: Vec<f64> = case["input"]["utc_seconds"]
            .as_array()
            .expect("utc_seconds must be an array")
            .iter()
            .map(special_seconds)
            .collect();
        let result = check_monotonic_times(&seconds);
        match case["expected"]["message"].as_str() {
            None => assert_eq!(result, Ok(()), "mismatch in case '{name}'"),
            Some(message) => assert_eq!(
                result,
                Err(afsdk_core::CoreError::InvalidArgument(message.to_owned())),
                "mismatch in case '{name}'"
            ),
        }
    }
}

/// `summary_columns.json` の列（`timestamps_us` / `values`、任意の `point_name`）から
/// すべて Good・数値の [`afsdk_core::PointColumns`] を作る。
fn summary_fixture_column(
    default_name: &str,
    value: &serde_json::Value,
) -> afsdk_core::PointColumns {
    let timestamps_us: Vec<i64> = value["timestamps_us"]
        .as_array()
        .expect("timestamps_us must be an array")
        .iter()
        .map(|item| item.as_i64().expect("timestamp must be i64"))
        .collect();
    let values: Vec<f64> = value["values"]
        .as_array()
        .expect("values must be an array")
        .iter()
        .map(|item| item.as_f64().expect("value must be f64"))
        .collect();
    let len = timestamps_us.len();
    afsdk_core::PointColumns {
        point_name: value["point_name"]
            .as_str()
            .unwrap_or(default_name)
            .to_owned(),
        timestamps_us,
        values,
        qualities: vec![afsdk_core::COLUMN_QUALITY_GOOD; len],
        flags: vec![afsdk_core::COLUMN_FLAG_NUMERIC; len],
    }
}

fn summary_fixture_chunk(
    value: &serde_json::Value,
) -> Result<afsdk_core::PointSummaryColumns, afsdk_core::CoreError> {
    let point_name = value["point_name"]
        .as_str()
        .expect("point_name must be a string");
    let summary_types: Vec<i64> = value["summary_types"]
        .as_array()
        .expect("summary_types must be an array")
        .iter()
        .map(|item| item.as_i64().expect("summary type must be i64"))
        .collect();
    let columns = value["columns"]
        .as_array()
        .expect("columns must be an array")
        .iter()
        .map(|column| summary_fixture_column(point_name, column))
        .collect();
    point_summary_columns_from_parts(point_name, &summary_types, columns)
}

#[test]
fn summary_columns_matches_shared_fixtures() {
    let content = fs::read_to_string(fixture_path("summary_columns"))
        .expect("summary_columns.json must be readable");
    let fixture: serde_json::Value =
        serde_json::from_str(&content).expect("summary_columns.json must be valid JSON");
    let list = |key: &str| -> Vec<serde_json::Value> {
        fixture[key]
            .as_array()
            .unwrap_or_else(|| panic!("{key} must be an array"))
            .clone()
    };

    for case in list("cases") {
        let name = case["name"].as_str().expect("name must be a string");
        let actual = summary_fixture_chunk(&case["input"])
            .unwrap_or_else(|err| panic!("case '{name}' failed unexpectedly: {err}"));
        let actual_types: Vec<&str> = actual
            .summaries
            .iter()
            .map(|(member, _)| summary_type_name(*member))
            .collect();
        let expected_types: Vec<&str> = case["expected"]["summary_types"]
            .as_array()
            .expect("summary_types must be an array")
            .iter()
            .map(|item| item.as_str().expect("summary type name"))
            .collect();
        assert_eq!(actual_types, expected_types, "mismatch in case '{name}'");
        let point_name = case["input"]["point_name"].as_str().expect("point_name");
        for ((_, column), input) in actual.summaries.iter().zip(
            case["input"]["columns"]
                .as_array()
                .expect("columns must be an array"),
        ) {
            assert_eq!(
                *column,
                summary_fixture_column(point_name, input),
                "column mismatch in case '{name}'"
            );
        }
    }

    for case in list("error_cases") {
        let name = case["name"].as_str().expect("name must be a string");
        assert!(
            summary_fixture_chunk(&case["input"]).is_err(),
            "error case '{name}' must fail"
        );
    }

    for case in list("concat_cases") {
        let name = case["name"].as_str().expect("name must be a string");
        let chunks: Vec<afsdk_core::PointSummaryColumns> = case["input"]["chunks"]
            .as_array()
            .expect("chunks must be an array")
            .iter()
            .map(|chunk| summary_fixture_chunk(chunk).expect("valid chunk"))
            .collect();
        let actual = concat_point_summary_columns(&chunks)
            .unwrap_or_else(|err| panic!("concat case '{name}' failed unexpectedly: {err}"));
        let expected = &case["expected"];
        let point_name = expected["point_name"].as_str().expect("point_name");
        let expected_summaries: Vec<(SummaryType, afsdk_core::PointColumns)> =
            expected["summary_types"]
                .as_array()
                .expect("summary_types must be an array")
                .iter()
                .map(|item| parse_summary_type(item.as_str().expect("summary type name")))
                .zip(
                    expected["columns"]
                        .as_array()
                        .expect("columns must be an array")
                        .iter()
                        .map(|column| summary_fixture_column(point_name, column)),
                )
                .collect();
        assert_eq!(actual.point_name, point_name, "mismatch in '{name}'");
        assert_eq!(
            actual.summaries, expected_summaries,
            "mismatch in concat case '{name}'"
        );
    }

    for case in list("batch_cases")
        .into_iter()
        .chain(list("batch_error_cases"))
    {
        let name = case["name"].as_str().expect("name must be a string");
        let input = &case["input"];
        let ints = |key: &str| -> Vec<i64> {
            input[key]
                .as_array()
                .unwrap_or_else(|| panic!("{key} must be an array"))
                .iter()
                .map(|item| item.as_i64().expect("integer"))
                .collect()
        };
        let names: Vec<&str> = input["point_names"]
            .as_array()
            .expect("point_names must be an array")
            .iter()
            .map(|item| item.as_str().expect("point name"))
            .collect();
        let offsets: Vec<u8> = ints("offsets")
            .iter()
            .flat_map(|v| v.to_le_bytes())
            .collect();
        let timestamps: Vec<u8> = ints("timestamps_us")
            .iter()
            .flat_map(|v| v.to_le_bytes())
            .collect();
        let values: Vec<u8> = input["values"]
            .as_array()
            .expect("values must be an array")
            .iter()
            .flat_map(|item| item.as_f64().expect("float").to_le_bytes())
            .collect();
        let count = values.len() / 8;
        let result = point_summary_columns_batch_from_le_bytes(
            &names,
            &ints("summary_types"),
            &offsets,
            &timestamps,
            &values,
            &vec![afsdk_core::COLUMN_QUALITY_GOOD; count],
            &vec![afsdk_core::COLUMN_FLAG_NUMERIC; count],
        );
        let Some(expected) = case.get("expected") else {
            assert!(result.is_err(), "batch error case '{name}' must fail");
            continue;
        };
        let actual =
            result.unwrap_or_else(|err| panic!("batch case '{name}' failed unexpectedly: {err}"));
        let expected = expected.as_array().expect("expected must be an array");
        assert_eq!(actual.len(), expected.len(), "group count in '{name}'");
        for (group, want) in actual.iter().zip(expected) {
            let point_name = want["point_name"].as_str().expect("point_name");
            assert_eq!(group.point_name, point_name, "point name in '{name}'");
            let want_summaries: Vec<(SummaryType, afsdk_core::PointColumns)> =
                want["summary_types"]
                    .as_array()
                    .expect("summary_types")
                    .iter()
                    .map(|item| parse_summary_type(item.as_str().expect("summary type name")))
                    .zip(
                        want["columns"]
                            .as_array()
                            .expect("columns")
                            .iter()
                            .map(|column| summary_fixture_column(point_name, column)),
                    )
                    .collect();
            assert_eq!(group.summaries, want_summaries, "summaries in '{name}'");
        }
    }

    for case in list("value_parts_cases")
        .into_iter()
        .chain(list("value_parts_error_cases"))
    {
        let name = case["name"].as_str().expect("name must be a string");
        let input = &case["input"];
        let array = |key: &str| -> Vec<serde_json::Value> {
            input[key]
                .as_array()
                .unwrap_or_else(|| panic!("{key} must be an array"))
                .clone()
        };
        let summary_types: Vec<i64> = array("summary_types")
            .iter()
            .map(|v| v.as_i64().expect("integer"))
            .collect();
        let counts: Vec<usize> = array("counts")
            .iter()
            .map(|v| usize::try_from(v.as_u64().expect("count")).expect("count fits usize"))
            .collect();
        let seconds: Vec<f64> = array("utc_seconds").iter().map(special_seconds).collect();
        let values: Vec<Option<f64>> = array("values")
            .iter()
            .map(serde_json::Value::as_f64)
            .collect();
        let statuses: Vec<i64> = array("statuses")
            .iter()
            .map(|v| v.as_i64().expect("integer"))
            .collect();
        let point_name = input["point_name"].as_str().expect("point_name");
        let result = point_summary_columns_from_value_parts(
            point_name,
            &summary_types,
            &counts,
            &seconds,
            &values,
            &statuses,
        );
        let Some(expected) = case.get("expected") else {
            assert!(result.is_err(), "value parts error case '{name}' must fail");
            continue;
        };
        let actual = result
            .unwrap_or_else(|err| panic!("value parts case '{name}' failed unexpectedly: {err}"));
        let names: Vec<&str> = actual
            .summaries
            .iter()
            .map(|(member, _)| summary_type_name(*member))
            .collect();
        let expected_names: Vec<&str> = expected["summary_types"]
            .as_array()
            .expect("summary_types")
            .iter()
            .map(|v| v.as_str().expect("name"))
            .collect();
        assert_eq!(names, expected_names, "types in '{name}'");
        for ((_, column), want) in actual.summaries.iter().zip(
            expected["columns"]
                .as_array()
                .expect("columns must be an array"),
        ) {
            assert_eq!(column.point_name, point_name, "point name in '{name}'");
            let ints = |key: &str| -> Vec<i64> {
                want[key]
                    .as_array()
                    .expect("array")
                    .iter()
                    .map(|v| v.as_i64().expect("integer"))
                    .collect()
            };
            assert_eq!(
                column.timestamps_us,
                ints("timestamps_us"),
                "ts in '{name}'"
            );
            let want_values: Vec<f64> = want["values"]
                .as_array()
                .expect("values")
                .iter()
                .map(special_seconds)
                .collect();
            assert_eq!(column.values.len(), want_values.len(), "len in '{name}'");
            for (a, b) in column.values.iter().zip(&want_values) {
                assert!(a == b || (a.is_nan() && b.is_nan()), "value in '{name}'");
            }
            let bytes = |key: &str| -> Vec<u8> {
                ints(key)
                    .into_iter()
                    .map(|v| u8::try_from(v).expect("u8"))
                    .collect()
            };
            assert_eq!(
                column.qualities,
                bytes("qualities"),
                "qualities in '{name}'"
            );
            assert_eq!(column.flags, bytes("flags"), "flags in '{name}'");
        }
    }

    for case in list("concat_error_cases") {
        let name = case["name"].as_str().expect("name must be a string");
        let chunks: Vec<afsdk_core::PointSummaryColumns> = case["input"]["chunks"]
            .as_array()
            .expect("chunks must be an array")
            .iter()
            .map(|chunk| summary_fixture_chunk(chunk).expect("valid chunk"))
            .collect();
        assert!(
            concat_point_summary_columns(&chunks).is_err(),
            "concat error case '{name}' must fail"
        );
    }
}

#[test]
fn point_columns_matches_shared_fixtures() {
    let content = fs::read_to_string(fixture_path("point_columns"))
        .expect("point_columns.json must be readable");
    let fixture: serde_json::Value =
        serde_json::from_str(&content).expect("point_columns.json must be valid JSON");

    let parse_seconds = |arr: &serde_json::Value| -> Vec<f64> {
        arr.as_array()
            .expect("utc_seconds must be an array")
            .iter()
            .map(special_seconds)
            .collect()
    };
    let parse_opt_values = |arr: &serde_json::Value| -> Vec<Option<f64>> {
        arr.as_array()
            .expect("values must be an array")
            .iter()
            .map(|item| {
                if item.is_null() {
                    None
                } else {
                    Some(special_seconds(item))
                }
            })
            .collect()
    };
    let parse_statuses = |arr: &serde_json::Value| -> Vec<i64> {
        arr.as_array()
            .expect("statuses must be an array")
            .iter()
            .map(|item| item.as_i64().expect("status must be an integer"))
            .collect()
    };

    for case in fixture["cases"].as_array().expect("cases must be an array") {
        let name = case["name"].as_str().expect("name must be a string");
        let input = &case["input"];
        let expected = &case["expected"];
        let actual = point_columns_from_parts(
            input["point_name"]
                .as_str()
                .expect("point_name must be a string"),
            &parse_seconds(&input["utc_seconds"]),
            &parse_opt_values(&input["values"]),
            &parse_statuses(&input["statuses"]),
        )
        .unwrap_or_else(|err| panic!("case '{name}' failed unexpectedly: {err}"));

        let expected_ts: Vec<i64> = expected["timestamps_us"]
            .as_array()
            .expect("timestamps_us must be an array")
            .iter()
            .map(|item| item.as_i64().expect("timestamp must be an integer"))
            .collect();
        let expected_vals = parse_seconds(&expected["values"]);
        let expected_qualities: Vec<u8> = expected["qualities"]
            .as_array()
            .expect("qualities must be an array")
            .iter()
            .map(|item| u8::try_from(item.as_u64().expect("u8")).expect("u8 range"))
            .collect();
        let expected_flags: Vec<u8> = expected["flags"]
            .as_array()
            .expect("flags must be an array")
            .iter()
            .map(|item| u8::try_from(item.as_u64().expect("u8")).expect("u8 range"))
            .collect();

        assert_eq!(actual.timestamps_us, expected_ts, "timestamps in '{name}'");
        assert_eq!(
            actual.qualities, expected_qualities,
            "qualities in '{name}'"
        );
        assert_eq!(actual.flags, expected_flags, "flags in '{name}'");
        assert_eq!(actual.values.len(), expected_vals.len(), "len in '{name}'");
        for (a, e) in actual.values.iter().zip(&expected_vals) {
            if e.is_nan() {
                assert!(a.is_nan(), "expected NaN in '{name}', got {a}");
            } else {
                assert_eq!(a, e, "value mismatch in '{name}'");
            }
        }

        let ts_bytes: Vec<u8> = actual
            .timestamps_us
            .iter()
            .flat_map(|v| v.to_le_bytes())
            .collect();
        let val_bytes: Vec<u8> = actual.values.iter().flat_map(|v| v.to_le_bytes()).collect();
        let decoded = point_columns_from_le_bytes(
            &actual.point_name,
            &ts_bytes,
            &val_bytes,
            &actual.qualities,
            &actual.flags,
        )
        .unwrap_or_else(|err| panic!("from_le_bytes failed in '{name}': {err}"));
        assert_eq!(decoded, actual, "from_le_bytes mismatch in '{name}'");
    }

    for case in fixture["error_cases"]
        .as_array()
        .expect("error_cases must be an array")
    {
        let name = case["name"].as_str().expect("name must be a string");
        let input = &case["input"];
        assert!(
            point_columns_from_parts(
                input["point_name"]
                    .as_str()
                    .expect("point_name must be a string"),
                &parse_seconds(&input["utc_seconds"]),
                &parse_opt_values(&input["values"]),
                &parse_statuses(&input["statuses"]),
            )
            .is_err(),
            "case '{name}' must be an error"
        );
    }

    for case in fixture["buffer_error_cases"]
        .as_array()
        .expect("buffer_error_cases must be an array")
    {
        let name = case["name"].as_str().expect("name must be a string");
        let input = &case["input"];
        let ts_bytes: Vec<u8> = input["timestamps_us"]
            .as_array()
            .expect("timestamps_us must be an array")
            .iter()
            .flat_map(|item| item.as_i64().expect("i64").to_le_bytes())
            .collect();
        let val_bytes: Vec<u8> = parse_seconds(&input["values"])
            .into_iter()
            .flat_map(f64::to_le_bytes)
            .collect();
        let q_bytes: Vec<u8> = input["qualities"]
            .as_array()
            .expect("qualities must be an array")
            .iter()
            .map(|item| u8::try_from(item.as_u64().expect("u8")).expect("u8 range"))
            .collect();
        let f_bytes: Vec<u8> = input["flags"]
            .as_array()
            .expect("flags must be an array")
            .iter()
            .map(|item| u8::try_from(item.as_u64().expect("u8")).expect("u8 range"))
            .collect();
        assert!(
            point_columns_from_le_bytes("Plant.Flow", &ts_bytes, &val_bytes, &q_bytes, &f_bytes)
                .is_err(),
            "buffer error case '{name}' must fail"
        );
    }
    assert!(point_columns_from_le_bytes("A", &[0, 1, 2], &[], &[], &[]).is_err());
    assert!(point_columns_from_le_bytes("A", &[], &[0, 1, 2], &[], &[]).is_err());
}

/// `min_last_us` があれば `plan_time_windows_with_min_last`、なければ `plan_time_windows` で計画する。
fn plan_windows(
    input: &serde_json::Value,
) -> Result<Vec<(UtcTimestamp, UtcTimestamp)>, afsdk_core::CoreError> {
    let start = UtcTimestamp::from_micros(input["start_us"].as_i64().expect("start_us"));
    let end = UtcTimestamp::from_micros(input["end_us"].as_i64().expect("end_us"));
    let window_us = i128::from(input["window_us"].as_i64().expect("window_us"));
    match input.get("min_last_us") {
        None => plan_time_windows(start, end, window_us),
        Some(min_last) => {
            let min_last_us = i128::from(min_last.as_i64().expect("min_last_us"));
            let count = plan_time_window_count_with_min_last(start, end, window_us, min_last_us);
            let windows = plan_time_windows_with_min_last(start, end, window_us, min_last_us);
            match (&count, &windows) {
                (Ok(n), Ok(w)) => assert_eq!(*n, w.len()),
                (Err(_), Err(_)) => {}
                _ => panic!("count and windows result mismatch: {count:?} vs {windows:?}"),
            }
            windows
        }
    }
}

fn parse_calculation_basis(value: &str) -> CalculationBasis {
    match value {
        "time_weighted" => CalculationBasis::TimeWeighted,
        "event_weighted" => CalculationBasis::EventWeighted,
        "time_weighted_continuous" => CalculationBasis::TimeWeightedContinuous,
        "time_weighted_discrete" => CalculationBasis::TimeWeightedDiscrete,
        "event_weighted_exclude_most_recent_event" => {
            CalculationBasis::EventWeightedExcludeMostRecentEvent
        }
        "event_weighted_exclude_earliest_event" => {
            CalculationBasis::EventWeightedExcludeEarliestEvent
        }
        "event_weighted_include_both_ends" => CalculationBasis::EventWeightedIncludeBothEnds,
        other => panic!("unknown calculation basis: {other}"),
    }
}

/// fixture の入力で `check_interpolated_window` を呼ぶ。
fn check_interpolated_window_input(input: &serde_json::Value) -> Result<(), afsdk_core::CoreError> {
    check_interpolated_window(
        UtcTimestamp::from_micros(input["start_us"].as_i64().expect("start_us")),
        UtcTimestamp::from_micros(input["end_us"].as_i64().expect("end_us")),
        i128::from(input["interval_us"].as_i64().expect("interval_us")),
        i128::from(input["window_us"].as_i64().expect("window_us")),
    )
}

#[test]
fn interpolated_window_matches_shared_fixtures() {
    let content =
        fs::read_to_string(fixture_path("chunking")).expect("chunking.json must be readable");
    let fixture: serde_json::Value =
        serde_json::from_str(&content).expect("chunking.json must be valid JSON");
    for case in fixture["interpolated_window_cases"]
        .as_array()
        .expect("interpolated_window_cases must be an array")
    {
        let name = case["name"].as_str().expect("name must be a string");
        check_interpolated_window_input(&case["input"])
            .unwrap_or_else(|err| panic!("interpolated window case '{name}' failed: {err}"));
    }
    for case in fixture["interpolated_window_error_cases"]
        .as_array()
        .expect("interpolated_window_error_cases must be an array")
    {
        let name = case["name"].as_str().expect("name must be a string");
        assert!(
            check_interpolated_window_input(&case["input"]).is_err(),
            "interpolated window error case '{name}' unexpectedly succeeded"
        );
    }
}

/// fixture の入力で `check_summary_window` を呼ぶ。
fn check_summary_window_input(
    input: &serde_json::Value,
) -> Result<Option<i128>, afsdk_core::CoreError> {
    check_summary_window(
        UtcTimestamp::from_micros(input["start_us"].as_i64().expect("start_us")),
        UtcTimestamp::from_micros(input["end_us"].as_i64().expect("end_us")),
        i128::from(input["duration_us"].as_i64().expect("duration_us")),
        i128::from(input["window_us"].as_i64().expect("window_us")),
        parse_calculation_basis(input["basis"].as_str().expect("basis")),
    )
}

#[test]
fn summary_window_matches_shared_fixtures() {
    let content =
        fs::read_to_string(fixture_path("chunking")).expect("chunking.json must be readable");
    let fixture: serde_json::Value =
        serde_json::from_str(&content).expect("chunking.json must be valid JSON");
    for case in fixture["summary_window_cases"]
        .as_array()
        .expect("summary_window_cases must be an array")
    {
        let name = case["name"].as_str().expect("name must be a string");
        let actual = check_summary_window_input(&case["input"])
            .unwrap_or_else(|err| panic!("summary window case '{name}' failed: {err}"));
        assert_eq!(
            actual,
            case["expected_min_last_us"].as_i64().map(i128::from),
            "mismatch in summary window case '{name}'"
        );
    }
    for case in fixture["summary_window_error_cases"]
        .as_array()
        .expect("summary_window_error_cases must be an array")
    {
        let name = case["name"].as_str().expect("name must be a string");
        assert!(
            check_summary_window_input(&case["input"]).is_err(),
            "summary window error case '{name}' unexpectedly succeeded"
        );
    }
}

#[test]
fn chunking_matches_shared_fixtures() {
    let content =
        fs::read_to_string(fixture_path("chunking")).expect("chunking.json must be readable");
    let fixture: serde_json::Value =
        serde_json::from_str(&content).expect("chunking.json must be valid JSON");

    let parse_boundary = |val: &serde_json::Value| -> Option<CursorBoundary> {
        if val.is_null() {
            None
        } else {
            let arr = val.as_array().expect("boundary must be [ts, count]");
            Some(CursorBoundary {
                timestamp_us: arr[0].as_i64().expect("ts must be i64"),
                count_at_timestamp: usize::try_from(arr[1].as_u64().expect("count must be u64"))
                    .expect("fits usize"),
            })
        }
    };
    let parse_timestamps = |val: &serde_json::Value| -> Vec<i64> {
        val.as_array()
            .expect("timestamps_us must be an array")
            .iter()
            .map(|item| item.as_i64().expect("timestamp must be i64"))
            .collect()
    };
    let parse_max_count = |val: &serde_json::Value| -> Option<usize> {
        if val.is_null() {
            None
        } else {
            Some(usize::try_from(val.as_u64().expect("max_count must be u64")).expect("fits usize"))
        }
    };

    for case in fixture["window_cases"]
        .as_array()
        .expect("window_cases must be an array")
    {
        let name = case["name"].as_str().expect("name must be a string");
        let input = &case["input"];
        let actual = plan_windows(input)
            .unwrap_or_else(|err| panic!("window case '{name}' failed unexpectedly: {err}"));
        let expected: Vec<(UtcTimestamp, UtcTimestamp)> = case["expected"]
            .as_array()
            .expect("expected must be an array")
            .iter()
            .map(|pair| {
                let arr = pair.as_array().expect("pair must be [start, end]");
                (
                    UtcTimestamp::from_micros(arr[0].as_i64().expect("start")),
                    UtcTimestamp::from_micros(arr[1].as_i64().expect("end")),
                )
            })
            .collect();
        assert_eq!(actual, expected, "mismatch in window case '{name}'");
    }

    for case in fixture["window_error_cases"]
        .as_array()
        .expect("window_error_cases must be an array")
    {
        let name = case["name"].as_str().expect("name must be a string");
        let input = &case["input"];
        assert!(
            plan_windows(input).is_err(),
            "window error case '{name}' must fail"
        );
    }

    for case in fixture["cursor_cases"]
        .as_array()
        .expect("cursor_cases must be an array")
    {
        let name = case["name"].as_str().expect("name must be a string");
        let input = &case["input"];
        let exp = &case["expected"];
        let actual = advance_chunk_cursor(
            &parse_timestamps(&input["timestamps_us"]),
            parse_boundary(&input["previous"]),
            input["descending"].as_bool().expect("descending"),
            parse_max_count(&input["max_count"]),
        )
        .unwrap_or_else(|err| panic!("cursor case '{name}' failed unexpectedly: {err}"));
        let expected = ChunkCursorStep {
            skip_count: usize::try_from(exp["skip_count"].as_u64().expect("skip_count"))
                .expect("fits usize"),
            next_boundary: parse_boundary(&exp["next_boundary"]),
            has_more: exp["has_more"].as_bool().expect("has_more"),
        };
        assert_eq!(actual, expected, "mismatch in cursor case '{name}'");
    }

    for case in fixture["cursor_error_cases"]
        .as_array()
        .expect("cursor_error_cases must be an array")
    {
        let name = case["name"].as_str().expect("name must be a string");
        let input = &case["input"];
        assert!(
            advance_chunk_cursor(
                &parse_timestamps(&input["timestamps_us"]),
                parse_boundary(&input["previous"]),
                input["descending"].as_bool().expect("descending"),
                parse_max_count(&input["max_count"]),
            )
            .is_err(),
            "cursor error case '{name}' must fail"
        );
    }
}

#[test]
fn point_columns_batch_matches_shared_fixtures() {
    let content = fs::read_to_string(fixture_path("point_columns_batch"))
        .expect("point_columns_batch.json must be readable");
    let fixture: serde_json::Value =
        serde_json::from_str(&content).expect("point_columns_batch.json must be valid JSON");

    let parse_strings = |val: &serde_json::Value| -> Vec<String> {
        val.as_array()
            .expect("must be string array")
            .iter()
            .map(|item| item.as_str().expect("str").to_owned())
            .collect()
    };
    let parse_i64s = |val: &serde_json::Value| -> Vec<i64> {
        val.as_array()
            .expect("must be i64 array")
            .iter()
            .map(|item| item.as_i64().expect("i64"))
            .collect()
    };
    let parse_f64s = |val: &serde_json::Value| -> Vec<f64> {
        val.as_array()
            .expect("must be f64 array")
            .iter()
            .map(special_seconds)
            .collect()
    };
    let parse_u8s = |val: &serde_json::Value| -> Vec<u8> {
        val.as_array()
            .expect("must be u8 array")
            .iter()
            .map(|item| u8::try_from(item.as_u64().expect("u8")).expect("u8 range"))
            .collect()
    };

    for case in fixture["cases"].as_array().expect("cases must be an array") {
        let name = case["name"].as_str().expect("name");
        let input = &case["input"];
        let point_names = parse_strings(&input["point_names"]);
        let offsets_bytes: Vec<u8> = parse_i64s(&input["offsets"])
            .into_iter()
            .flat_map(i64::to_le_bytes)
            .collect();
        let ts_bytes: Vec<u8> = parse_i64s(&input["timestamps_us"])
            .into_iter()
            .flat_map(i64::to_le_bytes)
            .collect();
        let val_bytes: Vec<u8> = parse_f64s(&input["values"])
            .into_iter()
            .flat_map(f64::to_le_bytes)
            .collect();
        let q_bytes = parse_u8s(&input["qualities"]);
        let f_bytes = parse_u8s(&input["flags"]);

        let actual = point_columns_batch_from_le_bytes(
            &point_names,
            &offsets_bytes,
            &ts_bytes,
            &val_bytes,
            &q_bytes,
            &f_bytes,
        )
        .unwrap_or_else(|err| panic!("batch case '{name}' failed unexpectedly: {err}"));

        let expected = case["expected"].as_array().expect("expected array");
        assert_eq!(actual.len(), expected.len(), "len in '{name}'");
        for (col, exp) in actual.iter().zip(expected) {
            assert_eq!(
                col.point_name,
                exp["point_name"].as_str().expect("point_name"),
                "point_name in '{name}'"
            );
            assert_eq!(
                col.timestamps_us,
                parse_i64s(&exp["timestamps_us"]),
                "timestamps in '{name}'"
            );
            assert_eq!(
                col.qualities,
                parse_u8s(&exp["qualities"]),
                "qualities in '{name}'"
            );
            assert_eq!(col.flags, parse_u8s(&exp["flags"]), "flags in '{name}'");
            let exp_vals = parse_f64s(&exp["values"]);
            assert_eq!(col.values.len(), exp_vals.len(), "val len in '{name}'");
            for (a, e) in col.values.iter().zip(&exp_vals) {
                if e.is_nan() {
                    assert!(a.is_nan(), "expected NaN in '{name}', got {a}");
                } else {
                    assert_eq!(a, e, "value mismatch in '{name}'");
                }
            }
        }
    }

    for case in fixture["error_cases"]
        .as_array()
        .expect("error_cases must be an array")
    {
        let name = case["name"].as_str().expect("name");
        let input = &case["input"];
        let point_names = parse_strings(&input["point_names"]);
        let offsets_bytes: Vec<u8> = parse_i64s(&input["offsets"])
            .into_iter()
            .flat_map(i64::to_le_bytes)
            .collect();
        let ts_bytes: Vec<u8> = parse_i64s(&input["timestamps_us"])
            .into_iter()
            .flat_map(i64::to_le_bytes)
            .collect();
        let val_bytes: Vec<u8> = parse_f64s(&input["values"])
            .into_iter()
            .flat_map(f64::to_le_bytes)
            .collect();
        let q_bytes = parse_u8s(&input["qualities"]);
        let f_bytes = parse_u8s(&input["flags"]);
        assert!(
            point_columns_batch_from_le_bytes(
                &point_names,
                &offsets_bytes,
                &ts_bytes,
                &val_bytes,
                &q_bytes,
                &f_bytes,
            )
            .is_err(),
            "batch error case '{name}' must fail"
        );
    }
    assert!(point_columns_batch_from_le_bytes(&["A"], &[0, 1, 2], &[], &[], &[], &[]).is_err());
    let zero_offsets = 0_i64.to_le_bytes();
    assert!(
        point_columns_batch_from_le_bytes::<&str>(&[], &zero_offsets, &[0, 1, 2], &[], &[], &[])
            .is_err()
    );
    assert!(
        point_columns_batch_from_le_bytes::<&str>(&[], &zero_offsets, &[], &[0, 1, 2], &[], &[])
            .is_err()
    );
}
