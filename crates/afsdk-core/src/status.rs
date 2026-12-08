//! 値の状態（`AFValueStatus` のビット値）の解釈。

use crate::errors::CoreError;
use crate::types::{Quality, StatusFlags};

const QUALITY_MASK: i64 = 192;
const QUESTIONABLE: i64 = 64;
const SUBSTATUS_MASK: i64 = 60;
const ANNOTATED: i64 = 32_768;

/// `AFValueStatus` のビット値から品質とフラグを求める。
///
/// 品質ビットが 0 なら `Quality::Bad`、64 なら `Quality::Questionable`、
/// それ以外（192 と未定義の 128）は `Quality::Good`。
///
/// # Errors
///
/// `status` が負の値の場合に [`CoreError::InvalidArgument`] を返す。
pub fn quality_from_status(status: i64) -> Result<StatusFlags, CoreError> {
    if status < 0 {
        return Err(CoreError::InvalidArgument(format!(
            "status must not be negative: {status}"
        )));
    }
    let quality = match status & QUALITY_MASK {
        0 => Quality::Bad,
        QUESTIONABLE => Quality::Questionable,
        _ => Quality::Good,
    };
    Ok(StatusFlags {
        quality,
        substituted: (status & SUBSTATUS_MASK) != 0,
        annotated: (status & ANNOTATED) != 0,
    })
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn negative_status_returns_invalid_argument() {
        assert!(matches!(
            quality_from_status(-1),
            Err(CoreError::InvalidArgument(_))
        ));
        assert!(matches!(
            quality_from_status(i64::MIN),
            Err(CoreError::InvalidArgument(_))
        ));
    }

    #[test]
    fn max_i64_status_is_handled_without_overflow() {
        let flags = quality_from_status(i64::MAX).expect("non-negative status should succeed");
        assert_eq!(
            flags,
            StatusFlags {
                quality: Quality::Good,
                substituted: true,
                annotated: true,
            }
        );
    }
}
