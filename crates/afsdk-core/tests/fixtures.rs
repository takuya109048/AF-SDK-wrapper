//! `tests/fixtures/core/` の言語非依存 JSON による等価性検証テスト。

use std::collections::BTreeMap;
use std::fs;
use std::path::{Path, PathBuf};

use afsdk_core::{
    PIValue, PIValueData, PointError, PointErrorKind, PointSummaries, PointValue, PointValues,
    Quality, StatusFlags, UtcTimestamp, check_element_path, order_results, quality_from_status,
    split_attribute_path,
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

#[derive(Deserialize)]
struct AfPathFixture {
    cases: Vec<ElementPathCase>,
    attribute_cases: Vec<AttributePathCase>,
}

#[derive(Deserialize)]
struct PathInput {
    path: String,
}

#[derive(Deserialize)]
struct ElementPathCase {
    name: String,
    input: PathInput,
    expected: ElementPathExpected,
}

#[derive(Deserialize)]
struct ElementPathExpected {
    valid: bool,
}

#[derive(Deserialize)]
struct AttributePathCase {
    name: String,
    input: PathInput,
    expected: AttributePathExpected,
}

#[derive(Deserialize)]
struct AttributePathExpected {
    parts: Option<(String, String)>,
}

#[test]
fn af_paths_match_shared_fixtures() {
    let content =
        fs::read_to_string(fixture_path("af_path")).expect("af_path.json must be readable");
    let fixture: AfPathFixture =
        serde_json::from_str(&content).expect("af_path.json must be valid JSON");
    assert!(!fixture.cases.is_empty(), "fixture cases must not be empty");
    for case in fixture.cases {
        assert_eq!(
            check_element_path(&case.input.path).is_ok(),
            case.expected.valid,
            "mismatch in case '{}'",
            case.name
        );
    }
    for case in fixture.attribute_cases {
        let actual = split_attribute_path(&case.input.path)
            .ok()
            .map(|(element, attribute)| (element.to_owned(), attribute.to_owned()));
        assert_eq!(
            actual, case.expected.parts,
            "mismatch in case '{}'",
            case.name
        );
    }
}
