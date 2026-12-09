//! 一括取得の結果の並べ替え。

use std::collections::HashMap;
use std::hash::{Hash, Hasher};

use crate::types::{PointError, PointErrorKind, PointSummaries, PointValue, PointValues};

/// タグ名を持つ一括取得の成功結果。
pub trait HasPointName {
    fn point_name(&self) -> &str;
}

impl HasPointName for PointValue {
    fn point_name(&self) -> &str {
        &self.point_name
    }
}

impl HasPointName for PointValues {
    fn point_name(&self) -> &str {
        &self.point_name
    }
}

impl HasPointName for PointSummaries {
    fn point_name(&self) -> &str {
        &self.point_name
    }
}

/// ASCII の大文字・小文字を区別せずに照合するための借用キー（小文字化コピーを避ける）。
#[derive(Clone, Copy)]
struct AsciiInsensitive<'a>(&'a str);

impl PartialEq for AsciiInsensitive<'_> {
    fn eq(&self, other: &Self) -> bool {
        self.0.eq_ignore_ascii_case(other.0)
    }
}

impl Eq for AsciiInsensitive<'_> {}

impl Hash for AsciiInsensitive<'_> {
    fn hash<H: Hasher>(&self, state: &mut H) {
        for byte in self.0.bytes() {
            state.write_u8(byte.to_ascii_lowercase());
        }
        state.write_u8(0xff);
    }
}

/// 一括取得の結果を、要求したタグ名の順に並べる。
///
/// - タグ名は ASCII の大文字・小文字を区別せずに照合する
/// - 要求に重複があれば、同じ結果をそれぞれの位置に置く
/// - 結果がないタグ名は `PointError { kind: PointErrorKind::NotFound, .. }` にする
/// - 同じ名前の結果が複数あれば最初のものを使い、要求にない結果は捨てる
#[must_use]
pub fn order_results<T, S>(
    requested: &[S],
    results: &[Result<T, PointError>],
) -> Vec<Result<T, PointError>>
where
    T: HasPointName + Clone,
    S: AsRef<str>,
{
    let mut by_name: HashMap<AsciiInsensitive<'_>, &Result<T, PointError>> =
        HashMap::with_capacity(results.len());
    for result in results {
        let name = match result {
            Ok(item) => item.point_name(),
            Err(error) => &error.point_name,
        };
        by_name.entry(AsciiInsensitive(name)).or_insert(result);
    }

    requested
        .iter()
        .map(|name| {
            let name_str = name.as_ref();
            match by_name.get(&AsciiInsensitive(name_str)) {
                Some(found) => (*found).clone(),
                None => Err(PointError {
                    point_name: name_str.to_owned(),
                    kind: PointErrorKind::NotFound,
                    message: format!("PI Point not found: {name_str}"),
                }),
            }
        })
        .collect()
}

/// 要求したタグ名の順に、一致する結果のインデックス（または `NotFound`）を返す。
///
/// 照合規則は [`order_results`] と同じ。
#[must_use]
pub fn order_result_indices<S1, S2>(
    requested: &[S1],
    result_names: &[S2],
) -> Vec<Result<usize, PointError>>
where
    S1: AsRef<str>,
    S2: AsRef<str>,
{
    let mut by_name: HashMap<AsciiInsensitive<'_>, usize> =
        HashMap::with_capacity(result_names.len());
    for (index, name) in result_names.iter().enumerate() {
        by_name
            .entry(AsciiInsensitive(name.as_ref()))
            .or_insert(index);
    }

    requested
        .iter()
        .map(|name| {
            let name_str = name.as_ref();
            match by_name.get(&AsciiInsensitive(name_str)) {
                Some(&index) => Ok(index),
                None => Err(PointError {
                    point_name: name_str.to_owned(),
                    kind: PointErrorKind::NotFound,
                    message: format!("PI Point not found: {name_str}"),
                }),
            }
        })
        .collect()
}

#[cfg(test)]
mod tests {
    use std::collections::BTreeMap;

    use super::*;

    #[test]
    fn not_found_message_matches_python_spec() {
        let ordered: Vec<Result<PointValues, PointError>> = order_results(&["X"], &[]);
        assert_eq!(
            ordered,
            vec![Err(PointError {
                point_name: "X".to_owned(),
                kind: PointErrorKind::NotFound,
                message: "PI Point not found: X".to_owned(),
            })]
        );
    }

    #[test]
    fn works_with_point_summaries() {
        let summary = PointSummaries {
            point_name: "Plant.Temp".to_owned(),
            summaries: BTreeMap::new(),
        };
        let ordered = order_results(&["plant.temp", "Missing"], &[Ok(summary.clone())]);
        assert_eq!(
            ordered,
            vec![
                Ok(summary),
                Err(PointError {
                    point_name: "Missing".to_owned(),
                    kind: PointErrorKind::NotFound,
                    message: "PI Point not found: Missing".to_owned(),
                }),
            ]
        );
    }

    #[test]
    fn order_result_indices_matches_case_insensitively_for_ascii() {
        let indices = order_result_indices(&["B", "a", "Missing", "b"], &["A", "b", "A"]);
        assert_eq!(
            indices,
            vec![
                Ok(1),
                Ok(0),
                Err(PointError {
                    point_name: "Missing".to_owned(),
                    kind: PointErrorKind::NotFound,
                    message: "PI Point not found: Missing".to_owned(),
                }),
                Ok(1),
            ]
        );
    }
}
