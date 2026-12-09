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
