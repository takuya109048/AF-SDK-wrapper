//! core のエラー型（Python 版の `AfsdkWrapperError` / `InvalidArgumentError` に対応）。

use std::fmt;

/// `afsdk-core` の純粋関数が返すドメインエラー。
#[derive(Debug, Clone, PartialEq, Eq)]
pub enum CoreError {
    /// 引数の不正（Python 版の `InvalidArgumentError` に対応）。
    InvalidArgument(String),
}

impl fmt::Display for CoreError {
    fn fmt(&self, f: &mut fmt::Formatter<'_>) -> fmt::Result {
        match self {
            Self::InvalidArgument(message) => write!(f, "{message}"),
        }
    }
}

impl std::error::Error for CoreError {}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn display_shows_error_message() {
        let err = CoreError::InvalidArgument("bad value".to_owned());
        assert_eq!(err.to_string(), "bad value");
    }
}
