//! 大規模データ取得向けの時間窓分割計画・カーソル境界重複除去・進行判定。
//!
//! 仕様の正は `src/afsdk_wrapper/core/README.md`、テストデータは `tests/fixtures/core/chunking.json`。

use crate::errors::CoreError;
use crate::types::{CalculationBasis, UtcTimestamp};

/// `plan_time_windows` が 1 回の呼び出しで生成を許可する最大時間窓数。
///
/// 誤って極端に小さい窓幅（例: 100 年に対して 1 µs）を指定した場合の OOM を防ぐ。
pub const MAX_TIME_WINDOWS: usize = 1_000_000;

/// チャンク・カーソル分割における出力済み境界状態。
///
/// 前回チャンク末尾のタイムスタンプ（UNIX エポックからのマイクロ秒）と、
/// そのタイムスタンプで既に出力済みのイベント件数（1 以上）を保持する。
#[derive(Debug, Clone, Copy, PartialEq, Eq, Hash)]
pub struct CursorBoundary {
    pub timestamp_us: i64,
    pub count_at_timestamp: usize,
}

impl CursorBoundary {
    /// 境界状態を作る。`count_at_timestamp` が 0 の場合は [`CoreError::InvalidArgument`]。
    ///
    /// # Errors
    ///
    /// `count_at_timestamp == 0` の場合に [`CoreError::InvalidArgument`] を返す。
    pub fn new(timestamp_us: i64, count_at_timestamp: usize) -> Result<Self, CoreError> {
        if count_at_timestamp == 0 {
            return Err(CoreError::InvalidArgument(
                "count_at_timestamp must be positive".to_owned(),
            ));
        }
        Ok(Self {
            timestamp_us,
            count_at_timestamp,
        })
    }
}

/// 1 チャンク分の境界重複除去およびカーソル進行判定の結果。
#[derive(Debug, Clone, Copy, PartialEq, Eq, Hash)]
pub struct ChunkCursorStep {
    /// このチャンクの先頭からスキップすべき重複要素数。
    pub skip_count: usize,
    /// このチャンク処理後の新しい境界状態（まだ 1 件も出力していなければ `None`）。
    pub next_boundary: Option<CursorBoundary>,
    /// `max_count` 上限に達し、後続ページを取得すべきか。
    pub has_more: bool,
}

/// 時間範囲 `[start, end]` を幅 `window_us`（マイクロ秒）で分割したときの窓数を検証付きで求める。
///
/// # Errors
///
/// - `start` または `end` が `datetime` の範囲（1 年〜9999 年）外の場合
/// - `window_us <= 0` の場合
/// - 生成される窓数が [`MAX_TIME_WINDOWS`] を超える場合
pub fn plan_time_window_count(
    start: UtcTimestamp,
    end: UtcTimestamp,
    window_us: i128,
) -> Result<usize, CoreError> {
    start.check_civil_range()?;
    end.check_civil_range()?;
    if window_us <= 0 {
        return Err(CoreError::InvalidArgument(
            "window must be positive".to_owned(),
        ));
    }
    let start_us = start.as_micros();
    let end_us = end.as_micros();
    if start_us == end_us {
        return Ok(1);
    }
    let span = u128::from(start_us.abs_diff(end_us));
    let step_u128 = u128::try_from(window_us).expect("window_us is positive");
    let window_count = span.div_ceil(step_u128);
    if window_count > MAX_TIME_WINDOWS as u128 {
        return Err(CoreError::InvalidArgument(format!(
            "too many time windows: {window_count} exceeds maximum {MAX_TIME_WINDOWS}"
        )));
    }
    Ok(usize::try_from(window_count).expect("bounded by MAX_TIME_WINDOWS"))
}

/// [`plan_time_windows_with_min_last`] で生成される最終窓数を O(1) の整数算術で求める。
///
/// 結合前の窓数上限（[`MAX_TIME_WINDOWS`]）も [`plan_time_window_count`] と同じ条件で検査する。
///
/// # Errors
///
/// - `min_last_us <= 0` の場合
/// - [`plan_time_window_count`] と同じ条件
pub fn plan_time_window_count_with_min_last(
    start: UtcTimestamp,
    end: UtcTimestamp,
    window_us: i128,
    min_last_us: i128,
) -> Result<usize, CoreError> {
    if min_last_us <= 0 {
        return Err(CoreError::InvalidArgument(
            "min_last_window must be positive".to_owned(),
        ));
    }
    let raw_count = plan_time_window_count(start, end, window_us)?;
    if raw_count <= 1 {
        return Ok(1);
    }
    let span = u128::from(start.as_micros().abs_diff(end.as_micros()));
    let step = u128::try_from(window_us).expect("window_us is positive");
    let min_last = u128::try_from(min_last_us).expect("min_last_us is positive");
    let full_windows = (raw_count as u128) - 1;
    let rem = span - full_windows * step;
    if rem >= min_last {
        return Ok(raw_count);
    }
    let merges = (min_last - rem).div_ceil(step).min(full_windows);
    let merges_usize = usize::try_from(merges).expect("bounded by raw_count");
    Ok(raw_count - merges_usize)
}

/// 検証済みの窓数 `count` に従い、先頭 `count - 1` 窓を固定幅 `window_us`・最終窓を `end` までとして構築する。
fn build_windows_for_count(
    start: UtcTimestamp,
    end: UtcTimestamp,
    window_us: i128,
    count: usize,
) -> Vec<(UtcTimestamp, UtcTimestamp)> {
    if count <= 1 {
        return vec![(start, end)];
    }
    let start_us = start.as_micros();
    let end_us = end.as_micros();
    let descending = start_us > end_us;
    let mut windows = Vec::with_capacity(count);
    let mut current = i128::from(start_us);
    for _ in 0..(count - 1) {
        let next = if descending {
            current - window_us
        } else {
            current + window_us
        };
        let a = i64::try_from(current).expect("within civil timestamp range");
        let b = i64::try_from(next).expect("within civil timestamp range");
        windows.push((UtcTimestamp::from_micros(a), UtcTimestamp::from_micros(b)));
        current = next;
    }
    let last_start = i64::try_from(current).expect("within civil timestamp range");
    windows.push((UtcTimestamp::from_micros(last_start), end));
    windows
}

/// 時間範囲 `[start, end]` を固定幅 `window_us`（マイクロ秒）の連続した部分時間範囲に分割する。
///
/// - `start < end`（昇順）: `start` から `end` へ向かって昇順の窓を返す
/// - `start > end`（降順）: `start` から `end` へ向かって降順の窓を返す
/// - `start == end`: `[(start, end)]` の 1 窓を返す
///
/// # Errors
///
/// - `start` または `end` が `datetime` の範囲（1 年〜9999 年）外の場合
/// - `window_us <= 0` の場合
/// - 生成される窓数が [`MAX_TIME_WINDOWS`] を超える場合
pub fn plan_time_windows(
    start: UtcTimestamp,
    end: UtcTimestamp,
    window_us: i128,
) -> Result<Vec<(UtcTimestamp, UtcTimestamp)>, CoreError> {
    let count = plan_time_window_count(start, end, window_us)?;
    Ok(build_windows_for_count(start, end, window_us, count))
}

/// [`plan_time_windows`] と同じ分割を行い、最後の窓の幅が `min_last_us` 未満なら直前の窓に結合する。
///
/// 結合後も最後の窓が `min_last_us` 未満で窓が 2 つ以上ある間は結合を繰り返す。
/// サマリーのイベント重み付けで各窓に 2 区間以上を含めるために使う。
///
/// # Errors
///
/// - [`plan_time_windows`] と同じ条件
/// - `min_last_us <= 0` の場合
pub fn plan_time_windows_with_min_last(
    start: UtcTimestamp,
    end: UtcTimestamp,
    window_us: i128,
    min_last_us: i128,
) -> Result<Vec<(UtcTimestamp, UtcTimestamp)>, CoreError> {
    let count = plan_time_window_count_with_min_last(start, end, window_us, min_last_us)?;
    Ok(build_windows_for_count(start, end, window_us, count))
}

/// 内挿値の時間窓分割（`window`）の条件を検査する。
///
/// 窓幅を間隔 `interval_us` の整数倍にし、時間の向きを間隔の符号とそろえると、
/// 各窓のグリッド点が分割しない呼び出しと一致する。
///
/// # Errors
///
/// - `start` または `end` が `datetime` の範囲（1 年〜9999 年）外の場合
/// - `window_us <= 0` の場合
/// - `interval_us == 0` の場合
/// - 正の `interval_us` で `start > end`、負の `interval_us` で `start < end` の場合
/// - `window_us` が `|interval_us|` の整数倍でない場合
pub fn check_interpolated_window(
    start: UtcTimestamp,
    end: UtcTimestamp,
    interval_us: i128,
    window_us: i128,
) -> Result<(), CoreError> {
    start.check_civil_range()?;
    end.check_civil_range()?;
    if window_us <= 0 {
        return Err(CoreError::InvalidArgument(
            "window must be positive".to_owned(),
        ));
    }
    if interval_us == 0 {
        return Err(CoreError::InvalidArgument(
            "interval must not be zero".to_owned(),
        ));
    }
    if interval_us > 0 && start.as_micros() > end.as_micros() {
        return Err(CoreError::InvalidArgument(
            "window with positive timedelta interval requires start <= end".to_owned(),
        ));
    }
    if interval_us < 0 && start.as_micros() < end.as_micros() {
        return Err(CoreError::InvalidArgument(
            "window with negative timedelta interval requires start >= end".to_owned(),
        ));
    }
    let step = interval_us.unsigned_abs();
    let window = window_us.unsigned_abs();
    if !window.is_multiple_of(step) {
        return Err(CoreError::InvalidArgument(
            "window must be an exact multiple of interval".to_owned(),
        ));
    }
    Ok(())
}

/// サマリーの時間窓分割（`window`）の条件を検査し、最後の窓の最小幅を返す。
///
/// 区間ごとのサマリーは、正の間隔を早い方の端から、負の間隔を遅い方の端から刻む。
/// 窓幅を間隔の整数倍にし、時間の向きを間隔の符号とそろえると、各窓の区間が分割しない
/// 呼び出しの区間と一致する。イベント重み付けは区間が 1 つだけの呼び出しで規則が変わるため、
/// 各窓に 2 区間以上を含める。
///
/// 戻り値は、イベント重み付けなら `Some(2 * |duration_us|)`（[`plan_time_windows_with_min_last`]
/// に渡す最後の窓の最小幅）、それ以外は `None`。
///
/// # Errors
///
/// - `start` または `end` が `datetime` の範囲（1 年〜9999 年）外の場合
/// - `window_us <= 0` の場合
/// - `duration_us == 0` の場合
/// - 正の `duration_us` で `start > end`、負の `duration_us` で `start < end` の場合
/// - `window_us` が `|duration_us|` の整数倍でない場合
/// - イベント重み付けで `window_us < 2 * |duration_us|` の場合
pub fn check_summary_window(
    start: UtcTimestamp,
    end: UtcTimestamp,
    duration_us: i128,
    window_us: i128,
    basis: CalculationBasis,
) -> Result<Option<i128>, CoreError> {
    start.check_civil_range()?;
    end.check_civil_range()?;
    if window_us <= 0 {
        return Err(CoreError::InvalidArgument(
            "window must be positive".to_owned(),
        ));
    }
    if duration_us == 0 {
        return Err(CoreError::InvalidArgument(
            "duration must not be zero".to_owned(),
        ));
    }
    if duration_us > 0 && start.as_micros() > end.as_micros() {
        return Err(CoreError::InvalidArgument(
            "window with positive duration requires start <= end".to_owned(),
        ));
    }
    if duration_us < 0 && start.as_micros() < end.as_micros() {
        return Err(CoreError::InvalidArgument(
            "window with negative duration requires start >= end".to_owned(),
        ));
    }
    let step = duration_us.unsigned_abs();
    let window = window_us.unsigned_abs();
    if !window.is_multiple_of(step) {
        return Err(CoreError::InvalidArgument(
            "window must be an exact multiple of duration".to_owned(),
        ));
    }
    if !basis.is_event_weighted() {
        return Ok(None);
    }
    match step.checked_mul(2) {
        Some(twice) if window >= twice => Ok(Some(
            i128::try_from(twice).expect("twice the duration is at most the window"),
        )),
        _ => Err(CoreError::InvalidArgument(
            "window must be at least twice duration for an event-weighted calculation basis"
                .to_owned(),
        )),
    }
}

/// 1 チャンクのタイムスタンプ列に対して境界重複スキップ件数・次境界・継続判定を計算する。
///
/// - `previous` が `Some(prev)` の場合、前回境界より過去（`descending=true` なら未来）の要素と、
///   `prev.timestamp_us` に一致する先頭最大 `prev.count_at_timestamp` 件をスキップする。
/// - `max_count` が `Some(limit)` の場合、`timestamps_us.len() >= limit` かつ
///   新要素が 0 件または次境界の累計件数が `limit` 以上でカーソルが進行不能なときは
///   [`CoreError::InvalidArgument`] を返す。
///
/// # Errors
///
/// - `max_count == Some(0)` の場合
/// - `previous` の `count_at_timestamp == 0` の場合
/// - 同一タイムスタンプの累計件数が `usize::MAX` を超えて桁あふれする場合
/// - `max_count` 指定時に同一タイムスタンプが `max_count` 件以上連続してカーソルが進行できない場合
pub fn advance_chunk_cursor(
    timestamps_us: &[i64],
    previous: Option<CursorBoundary>,
    descending: bool,
    max_count: Option<usize>,
) -> Result<ChunkCursorStep, CoreError> {
    if max_count == Some(0) {
        return Err(CoreError::InvalidArgument(
            "max_count must be positive".to_owned(),
        ));
    }
    if let Some(prev) = previous
        && prev.count_at_timestamp == 0
    {
        return Err(CoreError::InvalidArgument(
            "count_at_timestamp must be positive".to_owned(),
        ));
    }

    let skip_count = match previous {
        None => 0,
        Some(prev) => {
            let mut idx = 0;
            while idx < timestamps_us.len() {
                let ts = timestamps_us[idx];
                let already_passed = if descending {
                    ts > prev.timestamp_us
                } else {
                    ts < prev.timestamp_us
                };
                if already_passed {
                    idx += 1;
                } else {
                    break;
                }
            }
            let mut skipped_at_boundary = 0;
            while idx < timestamps_us.len()
                && timestamps_us[idx] == prev.timestamp_us
                && skipped_at_boundary < prev.count_at_timestamp
            {
                idx += 1;
                skipped_at_boundary += 1;
            }
            idx
        }
    };

    let remaining = &timestamps_us[skip_count..];
    let next_boundary = if let Some(&last_ts) = remaining.last() {
        let tail_count = remaining
            .iter()
            .rev()
            .take_while(|&&ts| ts == last_ts)
            .count();
        let count_at_timestamp = match previous {
            Some(prev) if prev.timestamp_us == last_ts => prev
                .count_at_timestamp
                .checked_add(tail_count)
                .ok_or_else(|| {
                    CoreError::InvalidArgument("count_at_timestamp overflow".to_owned())
                })?,
            _ => tail_count,
        };
        Some(CursorBoundary {
            timestamp_us: last_ts,
            count_at_timestamp,
        })
    } else {
        previous
    };

    let has_more = match max_count {
        None => false,
        Some(limit) => {
            if timestamps_us.len() < limit {
                false
            } else if remaining.is_empty()
                || next_boundary.is_some_and(|b| b.count_at_timestamp >= limit)
            {
                let stalled_ts = next_boundary
                    .map(|b| b.timestamp_us)
                    .or_else(|| timestamps_us.last().copied())
                    .unwrap_or(0);
                return Err(CoreError::InvalidArgument(format!(
                    "cursor cannot advance: at least {limit} events share timestamp {stalled_ts} us"
                )));
            } else {
                true
            }
        }
    };

    Ok(ChunkCursorStep {
        skip_count,
        next_boundary,
        has_more,
    })
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn plans_ascending_descending_and_zero_width_windows() {
        let start = UtcTimestamp::from_micros(0);
        let end = UtcTimestamp::from_micros(10);
        assert_eq!(
            plan_time_windows(start, end, 4),
            Ok(vec![
                (UtcTimestamp::from_micros(0), UtcTimestamp::from_micros(4)),
                (UtcTimestamp::from_micros(4), UtcTimestamp::from_micros(8)),
                (UtcTimestamp::from_micros(8), UtcTimestamp::from_micros(10)),
            ])
        );
        assert_eq!(
            plan_time_windows(end, start, 4),
            Ok(vec![
                (UtcTimestamp::from_micros(10), UtcTimestamp::from_micros(6)),
                (UtcTimestamp::from_micros(6), UtcTimestamp::from_micros(2)),
                (UtcTimestamp::from_micros(2), UtcTimestamp::from_micros(0)),
            ])
        );
        assert_eq!(plan_time_windows(start, start, 4), Ok(vec![(start, start)]));
        // i64::MAX を超える timedelta.max 相当の窓幅も 1 窓として処理できる
        let huge_window = 86_399_999_999_999_999_999_i128;
        assert_eq!(
            plan_time_windows(start, end, huge_window),
            Ok(vec![(start, end)])
        );
    }

    #[test]
    fn merges_short_last_windows() {
        let start = UtcTimestamp::from_micros(0);
        let end = UtcTimestamp::from_micros(10);
        // 窓 4: [0,4] [4,8] [8,10]。最後の幅 2 < 3 なので直前に結合する
        assert_eq!(
            plan_time_windows_with_min_last(start, end, 4, 3),
            Ok(vec![
                (UtcTimestamp::from_micros(0), UtcTimestamp::from_micros(4)),
                (UtcTimestamp::from_micros(4), UtcTimestamp::from_micros(10)),
            ])
        );
        // 降順でも同じ
        assert_eq!(
            plan_time_windows_with_min_last(end, start, 4, 3),
            Ok(vec![
                (UtcTimestamp::from_micros(10), UtcTimestamp::from_micros(6)),
                (UtcTimestamp::from_micros(6), UtcTimestamp::from_micros(0)),
            ])
        );
        // 最後の窓が十分な幅なら変えない
        assert_eq!(
            plan_time_windows_with_min_last(start, end, 4, 2),
            plan_time_windows(start, end, 4)
        );
        // 窓幅より大きい最小幅は 1 窓になるまで結合を繰り返す
        assert_eq!(
            plan_time_windows_with_min_last(start, end, 4, 100),
            Ok(vec![(start, end)])
        );
        assert!(plan_time_windows_with_min_last(start, end, 4, 0).is_err());

        // O(1) 窓数計算が各種境界値（余りあり・割り切れ・多数結合）で正確に一致する
        for span in 0_i64..=20 {
            let e = UtcTimestamp::from_micros(span);
            for w in 1_i128..=7 {
                for m in 1_i128..=25 {
                    let count = plan_time_window_count_with_min_last(start, e, w, m).expect("ok");
                    let windows = plan_time_windows_with_min_last(start, e, w, m).expect("ok");
                    assert_eq!(count, windows.len());
                    assert_eq!(windows.first().unwrap().0, start);
                    assert_eq!(windows.last().unwrap().1, e);
                    if windows.len() >= 2 {
                        let last = windows.last().unwrap();
                        assert!(
                            u128::from(last.0.as_micros().abs_diff(last.1.as_micros()))
                                >= m as u128
                        );
                    }
                }
            }
        }
    }

    #[test]
    fn rejects_invalid_window_parameters() {
        let start = UtcTimestamp::from_micros(0);
        let end = UtcTimestamp::from_micros(10);
        assert!(plan_time_windows(start, end, 0).is_err());
        assert!(plan_time_windows(start, end, -1).is_err());
        // 上限超過
        let far = UtcTimestamp::from_micros(i64::try_from(MAX_TIME_WINDOWS + 1).expect("fits i64"));
        assert!(plan_time_windows(start, far, 1).is_err());
        // 暦の範囲外は check_summary_window / check_interpolated_window でも拒否する
        let out_of_range = UtcTimestamp::from_micros(i64::MAX);
        assert!(
            check_summary_window(start, out_of_range, 10, 10, CalculationBasis::TimeWeighted)
                .is_err()
        );
        assert!(check_interpolated_window(start, out_of_range, 10, 10).is_err());
    }

    #[test]
    fn cursor_handles_duplicate_timestamps_and_detects_stall_and_overflow() {
        // [10, 20, 20, 30, 40] を max_count=3 で巡回
        let p1 = advance_chunk_cursor(&[10, 20, 20], None, false, Some(3)).expect("page 1");
        assert_eq!(
            p1,
            ChunkCursorStep {
                skip_count: 0,
                next_boundary: Some(CursorBoundary {
                    timestamp_us: 20,
                    count_at_timestamp: 2,
                }),
                has_more: true,
            }
        );

        let p2 =
            advance_chunk_cursor(&[20, 20, 30], p1.next_boundary, false, Some(3)).expect("page 2");
        assert_eq!(
            p2,
            ChunkCursorStep {
                skip_count: 2,
                next_boundary: Some(CursorBoundary {
                    timestamp_us: 30,
                    count_at_timestamp: 1,
                }),
                has_more: true,
            }
        );

        let p3 = advance_chunk_cursor(&[30, 40], p2.next_boundary, false, Some(3)).expect("page 3");
        assert_eq!(
            p3,
            ChunkCursorStep {
                skip_count: 1,
                next_boundary: Some(CursorBoundary {
                    timestamp_us: 40,
                    count_at_timestamp: 1,
                }),
                has_more: false,
            }
        );

        // 同一タイムスタンプが max_count 件並ぶと停滞エラー
        assert!(advance_chunk_cursor(&[20, 20, 20], p1.next_boundary, false, Some(3)).is_err());
        assert!(advance_chunk_cursor(&[20, 20, 20], None, false, Some(3)).is_err());

        // 累計件数の桁あふれはパニックやラップアラウンドではなくエラー
        let max_boundary = CursorBoundary::new(10, usize::MAX).expect("valid max boundary");
        assert!(advance_chunk_cursor(&[20, 10], Some(max_boundary), false, None).is_err());
    }
}
