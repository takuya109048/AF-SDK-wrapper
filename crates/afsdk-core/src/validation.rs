//! 引数と AF のパスの検査（`src/afsdk_wrapper/core/README.md` の「純粋関数」）。
//!
//! AF のパスは AF データベースからの相対パス。要素は `\` で区切り、属性は要素のパスに `|` で続ける
//! （AF SDK の Path Syntax Overview）。

use crate::errors::CoreError;

const ELEMENT_SEPARATOR: char = '\\';
const ATTRIBUTE_SEPARATOR: char = '|';

/// 検査した AF のパス（要素、または要素と属性）。
#[derive(Debug, Clone, Copy, PartialEq, Eq)]
pub enum AssetPath<'a> {
    /// 要素のパス（`Area1\Pump01`）。
    Element(&'a str),
    /// 要素のパスと、その要素からの属性のパス（`Area1\Pump01|Flow|High Limit`）。
    Attribute {
        element: &'a str,
        attribute: &'a str,
    },
}

/// 正の整数であることを検査する。
///
/// # Errors
///
/// 0 以下は `CoreError::InvalidArgument`（`<name> must be positive`）。
pub fn check_positive(name: &str, value: i64) -> Result<(), CoreError> {
    if value > 0 {
        Ok(())
    } else {
        Err(CoreError::InvalidArgument(format!(
            "{name} must be positive"
        )))
    }
}

/// 時刻の列（UNIX エポックからの秒）が単調（非減少または非増加）か検査する。
///
/// 同じ時刻の連続は許す。空と 1 件の列は単調とみなす。
/// `InterpolatedValuesAtTimes` の時刻の列を分割して要求する前に、列全体の単調性を確かめるために使う。
///
/// # Errors
///
/// 有限でない値を含む場合、または増加と減少が混在する場合に `CoreError::InvalidArgument`。
pub fn check_monotonic_times(utc_seconds: &[f64]) -> Result<(), CoreError> {
    if utc_seconds.iter().any(|value| !value.is_finite()) {
        return Err(CoreError::InvalidArgument(
            "times must be finite".to_owned(),
        ));
    }
    let mut direction = std::cmp::Ordering::Equal;
    for pair in utc_seconds.windows(2) {
        // 有限値どうしのため partial_cmp は常に Some（-0.0 と 0.0 は等しい）
        let step = pair[0]
            .partial_cmp(&pair[1])
            .unwrap_or(std::cmp::Ordering::Equal);
        if step == std::cmp::Ordering::Equal {
            continue;
        }
        if direction == std::cmp::Ordering::Equal {
            direction = step;
        } else if step != direction {
            return Err(CoreError::InvalidArgument(
                "times must be monotonic".to_owned(),
            ));
        }
    }
    Ok(())
}

/// 空の名前・先頭の `\`・`.`・`|` を含まない相対パスか検査する。
fn check_relative(path: &str, separator: char, kind: &str) -> Result<(), CoreError> {
    let starts_badly = path.starts_with([ELEMENT_SEPARATOR, '.', ATTRIBUTE_SEPARATOR]);
    if starts_badly || path.split(separator).any(str::is_empty) {
        return Err(CoreError::InvalidArgument(format!(
            "invalid {kind} path: {path:?}"
        )));
    }
    Ok(())
}

/// 要素のパスを検査する。
///
/// # Errors
///
/// 相対パスでない（空、空の名前、先頭が `\`・`.`・`|`）、または `|` を含めば `CoreError::InvalidArgument`。
pub fn element_path(path: &str) -> Result<&str, CoreError> {
    check_relative(path, ELEMENT_SEPARATOR, "element")?;
    if path.contains(ATTRIBUTE_SEPARATOR) {
        return Err(CoreError::InvalidArgument(format!(
            "element path must not contain '|': {path:?}"
        )));
    }
    Ok(path)
}

/// 属性のパス（`要素|属性`）を、検査した要素のパスと属性のパスに分ける。
///
/// # Errors
///
/// `|` がない、属性のパスが空、または要素・属性のパスが相対パスでなければ `CoreError::InvalidArgument`。
pub fn attribute_path(path: &str) -> Result<(&str, &str), CoreError> {
    let Some((element, attribute)) = path
        .split_once(ATTRIBUTE_SEPARATOR)
        .filter(|(_, attribute)| !attribute.is_empty())
    else {
        return Err(CoreError::InvalidArgument(format!(
            "attribute path must be 'element|attribute': {path:?}"
        )));
    };
    check_relative(attribute, ATTRIBUTE_SEPARATOR, "attribute")?;
    Ok((element_path(element)?, attribute))
}

/// `|` を含めば属性のパス、含まなければ要素のパスとして検査する。
///
/// # Errors
///
/// `element_path` / `attribute_path` と同じ。
pub fn asset_path(path: &str) -> Result<AssetPath<'_>, CoreError> {
    if path.contains(ATTRIBUTE_SEPARATOR) {
        let (element, attribute) = attribute_path(path)?;
        Ok(AssetPath::Attribute { element, attribute })
    } else {
        element_path(path).map(AssetPath::Element)
    }
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn monotonic_times() {
        assert_eq!(check_monotonic_times(&[]), Ok(()));
        assert_eq!(check_monotonic_times(&[1.0]), Ok(()));
        assert_eq!(check_monotonic_times(&[1.0, 1.0, 2.0, 3.0, 3.0]), Ok(()));
        assert_eq!(check_monotonic_times(&[3.0, 3.0, 2.0, -0.0, 0.0]), Ok(()));
        assert!(check_monotonic_times(&[1.0, 3.0, 2.0]).is_err());
        assert!(check_monotonic_times(&[2.0, 2.0, 1.0, 1.5]).is_err());
        assert!(check_monotonic_times(&[1.0, f64::NAN]).is_err());
        assert!(check_monotonic_times(&[f64::INFINITY]).is_err());
    }

    #[test]
    fn positive_values_pass() {
        assert_eq!(check_positive("count", 1), Ok(()));
        assert_eq!(
            check_positive("count", 0),
            Err(CoreError::InvalidArgument(
                "count must be positive".to_owned()
            ))
        );
    }

    #[test]
    fn element_paths() {
        assert_eq!(element_path("Area1\\Pump01"), Ok("Area1\\Pump01"));
        for path in [
            "",
            "\\Area1",
            ".\\Area1",
            "|Flow",
            "Area1\\",
            "A\\\\B",
            "Area1|Flow",
        ] {
            assert!(element_path(path).is_err(), "{path:?} must be rejected");
        }
    }

    #[test]
    fn attribute_paths() {
        assert_eq!(
            attribute_path("Area1\\Pump01|Flow|High Limit"),
            Ok(("Area1\\Pump01", "Flow|High Limit"))
        );
        for path in [
            "Area1",
            "Area1|",
            "Area1|Flow|",
            "Area1|.Flow",
            "|Flow",
            "\\A|Flow",
        ] {
            assert!(attribute_path(path).is_err(), "{path:?} must be rejected");
        }
    }

    #[test]
    fn asset_paths_choose_by_separator() {
        assert_eq!(asset_path("Area1"), Ok(AssetPath::Element("Area1")));
        assert_eq!(
            asset_path("Area1|Flow"),
            Ok(AssetPath::Attribute {
                element: "Area1",
                attribute: "Flow"
            })
        );
    }
}
