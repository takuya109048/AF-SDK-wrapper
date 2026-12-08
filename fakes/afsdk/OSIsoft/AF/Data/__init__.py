"""疑似 OSIsoft.AF.Data 名前空間（データ取得に関する列挙型）。

値はリファレンスに記載の値と同じ。
"""

from enum import IntEnum, IntFlag

# メンバー名 None は Python の予約語のため、関数形式で定義する。
# 参照は本物の pythonnet と同様に getattr(AFSummaryTypes, "None") で行う。
AFSummaryTypes = IntFlag(
    "AFSummaryTypes",
    [
        ("None", 0),
        ("Total", 1),
        ("Average", 2),
        ("Minimum", 4),
        ("Maximum", 8),
        ("Range", 16),
        ("StdDev", 32),
        ("PopulationStdDev", 64),
        ("Count", 128),
        ("PercentGood", 8192),
        ("TotalWithUOM", 16384),
        ("All", 24831),
        ("AllForNonNumeric", 8320),
    ],
)


class AFCalculationBasis(IntEnum):
    TimeWeighted = 0
    EventWeighted = 1
    TimeWeightedContinuous = 2
    TimeWeightedDiscrete = 3
    EventWeightedExcludeMostRecentEvent = 4
    EventWeightedExcludeEarliestEvent = 5
    EventWeightedIncludeBothEnds = 6


class AFTimestampCalculation(IntEnum):
    Auto = 0
    EarliestTime = 1
    MostRecentTime = 2


class AFBoundaryType(IntEnum):
    Inside = 0
    Outside = 1
    Interpolated = 2


class AFRetrievalMode(IntEnum):
    Auto = 0
    AtOrBefore = 1
    AtOrAfter = 2
    Exact = 4
    Before = 6
    After = 7


__all__ = [
    "AFBoundaryType",
    "AFCalculationBasis",
    "AFRetrievalMode",
    "AFSummaryTypes",
    "AFTimestampCalculation",
]
