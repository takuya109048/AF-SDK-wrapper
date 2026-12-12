using System;
using System.Collections.Generic;
using System.Threading;
using OSIsoft.AF.Asset;
using OSIsoft.AF.Data;
using OSIsoft.AF.PI;
using OSIsoft.AF.Time;

// 開発環境でのローカル単体テスト用最小スタブ。
// 型名・名前空間・構造体/クラス区分・プロパティ型・メソッド署名は AVEVA AF SDK 公式リファレンスに一致させる。

namespace OSIsoft.AF.Time
{
    public struct AFTime
    {
        private readonly double _utcSeconds;

        public AFTime(double utcSeconds)
        {
            _utcSeconds = utcSeconds;
        }

        public double UtcSeconds
        {
            get { return _utcSeconds; }
        }
    }

    public struct AFTimeRange
    {
        private readonly AFTime _startTime;
        private readonly AFTime _endTime;

        public AFTimeRange(AFTime startTime, AFTime endTime)
        {
            _startTime = startTime;
            _endTime = endTime;
        }

        public AFTime StartTime { get { return _startTime; } }
        public AFTime EndTime { get { return _endTime; } }
    }

    public struct AFTimeSpan
    {
        private readonly double _seconds;

        public AFTimeSpan(double seconds)
        {
            _seconds = seconds;
        }

        public double Seconds { get { return _seconds; } }
    }
}

namespace OSIsoft.AF.Data
{
    public enum AFBoundaryType
    {
        Inside = 0,
        Outside = 1,
        Interpolated = 2
    }

    [Flags]
    public enum AFSummaryTypes
    {
        None = 0,
        Total = 1,
        Average = 2,
        Minimum = 4,
        Maximum = 8,
        Range = 16,
        StdDev = 32,
        PopulationStdDev = 64,
        Count = 128,
        PercentGood = 8192,
        TotalWithUOM = 16384,
        All = 24831,
        AllForNonNumeric = 8320
    }

    public enum AFCalculationBasis
    {
        TimeWeighted = 0,
        EventWeighted = 1,
        TimeWeightedContinuous = 2,
        TimeWeightedDiscrete = 3,
        EventWeightedExcludeMostRecentEvent = 4,
        EventWeightedExcludeEarliestEvent = 5,
        EventWeightedIncludeBothEnds = 6
    }

    public enum AFTimestampCalculation
    {
        Auto = 0,
        EarliestTime = 1,
        MostRecentTime = 2
    }
}

namespace OSIsoft.AF.Asset
{
    [Flags]
    public enum AFValueStatus
    {
        Bad = 0,
        Questionable = 64,
        Good = 192,
        Substituted = 24,
        Annotated = 32768
    }

    public sealed class AFEnumerationValue
    {
        private readonly string _name;
        private readonly int _value;

        public AFEnumerationValue(string name, int value)
        {
            _name = name;
            _value = value;
        }

        public string Name { get { return _name; } }
        public int Value { get { return _value; } }
    }

    public sealed class AFValue
    {
        public AFTime Timestamp { get; set; }
        public object Value { get; set; }
        public AFValueStatus Status { get; set; }
        public PIPoint PIPoint { get; set; }

        public bool IsGood
        {
            get { return (((int)Status) & 192) != 0; }
        }

        public AFValue(object value, AFTime timestamp, AFValueStatus status)
        {
            Value = value;
            Timestamp = timestamp;
            Status = status;
        }
    }

    public sealed class AFValues : List<AFValue>
    {
        public PIPoint PIPoint { get; set; }
    }
}

namespace OSIsoft.AF.PI
{
    public enum PIPageType
    {
        TagCount = 0,
        EventCount = 2
    }

    public class PIException : Exception
    {
        public PIException(string message) : base(message)
        {
        }
    }

    public class PIPagingConfiguration
    {
        public PIPageType PageType { get; set; }
        public int PageSize { get; set; }
        public TimeSpan? OperationTimeoutOverride { get; set; }
        public Exception Error { get; internal set; }

        public PIPagingConfiguration(PIPageType pageType, int pageSize)
        {
            PageType = pageType;
            PageSize = pageSize;
        }
    }

    /// <summary>
    /// テスト用フック。スタブの PIPointList 呼び出し時の遅延・並列数計測・エラー注入を制御する。
    /// </summary>
    public sealed class StubQueryHooks
    {
        public Func<PIPointList, AFTimeRange, PIPagingConfiguration, IEnumerable<AFValues>> RecordedHandler;
        public Func<PIPointList, AFTimeRange, AFTimeSpan, PIPagingConfiguration, IEnumerable<AFValues>> InterpolatedHandler;
        public Func<PIPointList, AFTimeRange, int, PIPagingConfiguration, IEnumerable<AFValues>> PlotHandler;
        public Func<PIPointList, AFTimeRange, PIPagingConfiguration, IEnumerable<IDictionary<AFSummaryTypes, AFValues>>> SummariesHandler;
        public Func<PIPointList, IList<AFTime>, PIPagingConfiguration, IEnumerable<AFValues>> AtTimesHandler;
    }

    public sealed class PIPoint
    {
        public string Name { get; set; }
        public List<AFValue> StubEvents { get; private set; }
        public Exception StubPointError { get; set; }
        public StubQueryHooks StubHooks { get; set; }

        public PIPoint(string name)
        {
            Name = name;
            StubEvents = new List<AFValue>();
        }
    }

    public sealed class PIPointList : List<PIPoint>
    {
        private StubQueryHooks FindHooks()
        {
            for (int i = 0; i < Count; i++)
            {
                if (this[i] != null && this[i].StubHooks != null)
                {
                    return this[i].StubHooks;
                }
            }
            return null;
        }

        public IEnumerable<AFValues> RecordedValues(
            AFTimeRange timeRange,
            AFBoundaryType boundaryType,
            string filterExpression,
            bool includeFilteredValues,
            PIPagingConfiguration pagingConfig,
            int maxCount = 0)
        {
            if (pagingConfig == null)
            {
                throw new ArgumentNullException("pagingConfig");
            }
            StubQueryHooks hooks = FindHooks();
            if (hooks != null && hooks.RecordedHandler != null)
            {
                return hooks.RecordedHandler(this, timeRange, pagingConfig);
            }
            return DefaultStream(timeRange, maxCount);
        }

        public IEnumerable<AFValues> InterpolatedValues(
            AFTimeRange timeRange,
            AFTimeSpan interval,
            string filterExpression,
            bool includeFilteredValues,
            PIPagingConfiguration pagingConfig)
        {
            if (pagingConfig == null)
            {
                throw new ArgumentNullException("pagingConfig");
            }
            StubQueryHooks hooks = FindHooks();
            if (hooks != null && hooks.InterpolatedHandler != null)
            {
                return hooks.InterpolatedHandler(this, timeRange, interval, pagingConfig);
            }
            return DefaultStream(timeRange, 0);
        }

        public IEnumerable<AFValues> PlotValues(
            AFTimeRange timeRange,
            int intervals,
            PIPagingConfiguration pagingConfig)
        {
            if (pagingConfig == null)
            {
                throw new ArgumentNullException("pagingConfig");
            }
            if (intervals <= 0)
            {
                throw new ArgumentOutOfRangeException("intervals");
            }
            StubQueryHooks hooks = FindHooks();
            if (hooks != null && hooks.PlotHandler != null)
            {
                return hooks.PlotHandler(this, timeRange, intervals, pagingConfig);
            }
            return DefaultStream(timeRange, 0);
        }

        public IEnumerable<IDictionary<AFSummaryTypes, AFValues>> Summaries(
            AFTimeRange timeRange,
            AFTimeSpan summaryDuration,
            AFSummaryTypes summaryType,
            AFCalculationBasis calcBasis,
            AFTimestampCalculation timeType,
            PIPagingConfiguration pagingConfig)
        {
            if (pagingConfig == null)
            {
                throw new ArgumentNullException("pagingConfig");
            }
            StubQueryHooks hooks = FindHooks();
            if (hooks != null && hooks.SummariesHandler != null)
            {
                return hooks.SummariesHandler(this, timeRange, pagingConfig);
            }
            return DefaultSummaries(timeRange, summaryDuration, summaryType);
        }

        public IEnumerable<IDictionary<AFSummaryTypes, AFValue>> Summary(
            AFTimeRange timeRange,
            AFSummaryTypes summaryType,
            AFCalculationBasis calcBasis,
            AFTimestampCalculation timeType,
            PIPagingConfiguration pagingConfig)
        {
            if (pagingConfig == null)
            {
                throw new ArgumentNullException("pagingConfig");
            }
            return DefaultSummary(timeRange, summaryType);
        }

        public IEnumerable<AFValues> RecordedValuesByCount(
            AFTime startTime,
            int count,
            bool forward,
            AFBoundaryType boundaryType,
            string filterExpression,
            bool includeFilteredValues,
            PIPagingConfiguration pagingConfig)
        {
            if (pagingConfig == null)
            {
                throw new ArgumentNullException("pagingConfig");
            }
            double lo = forward ? startTime.UtcSeconds : double.MinValue;
            double hi = forward ? double.MaxValue : startTime.UtcSeconds;
            return DefaultStreamBetween(lo, hi, count, !forward);
        }

        public IEnumerable<AFValues> InterpolatedValuesByCount(
            AFTimeRange timeRange,
            int numberOfValues,
            string filterExpression,
            bool includeFilteredValues,
            PIPagingConfiguration pagingConfig)
        {
            if (pagingConfig == null)
            {
                throw new ArgumentNullException("pagingConfig");
            }
            List<AFTime> times = new List<AFTime>();
            double start = timeRange.StartTime.UtcSeconds;
            double end = timeRange.EndTime.UtcSeconds;
            for (int k = 0; k < numberOfValues; k++)
            {
                double t = numberOfValues == 1 ? start : start + (end - start) * k / (numberOfValues - 1);
                times.Add(new AFTime(t));
            }
            return DefaultAtTimes(times);
        }

        public IEnumerable<AFValues> InterpolatedValuesAtTimes(
            IList<AFTime> times,
            string filterExpression,
            bool includeFilteredValues,
            PIPagingConfiguration pagingConfig)
        {
            if (pagingConfig == null)
            {
                throw new ArgumentNullException("pagingConfig");
            }
            if (times == null)
            {
                throw new ArgumentNullException("times");
            }
            StubQueryHooks hooks = FindHooks();
            if (hooks != null && hooks.AtTimesHandler != null)
            {
                return hooks.AtTimesHandler(this, times, pagingConfig);
            }
            return DefaultAtTimes(times);
        }

        /// <summary>
        /// 要求した種別（ビットの小さい順）ごとに、区間 k の値を (種別の値 * 1000 + k)、
        /// 時刻を区間の始まりにした AFValues を返す（正の間隔は早い方の端から刻む）。
        /// </summary>
        private IEnumerable<IDictionary<AFSummaryTypes, AFValues>> DefaultSummaries(
            AFTimeRange range,
            AFTimeSpan duration,
            AFSummaryTypes summaryType)
        {
            double lo = Math.Min(range.StartTime.UtcSeconds, range.EndTime.UtcSeconds);
            double hi = Math.Max(range.StartTime.UtcSeconds, range.EndTime.UtcSeconds);
            double step = Math.Abs(duration.Seconds);
            int intervals = step > 0.0 ? (int)Math.Floor((hi - lo) / step) : 0;
            List<AFSummaryTypes> types = RequestedTypes(summaryType);
            for (int i = 0; i < Count; i++)
            {
                PIPoint point = this[i];
                Dictionary<AFSummaryTypes, AFValues> result = new Dictionary<AFSummaryTypes, AFValues>();
                foreach (AFSummaryTypes type in types)
                {
                    AFValues vals = new AFValues();
                    vals.PIPoint = point;
                    if (point.StubPointError != null)
                    {
                        AFValue errVal = new AFValue(point.StubPointError, new AFTime(0.0), AFValueStatus.Bad);
                        errVal.PIPoint = point;
                        vals.Add(errVal);
                    }
                    else
                    {
                        for (int k = 0; k < intervals; k++)
                        {
                            vals.Add(new AFValue(
                                (int)type * 1000.0 + k,
                                new AFTime(lo + k * step),
                                AFValueStatus.Good));
                        }
                    }
                    result.Add(type, vals);
                }
                yield return result;
            }
        }

        /// <summary>要求した種別ごとに、値を (種別の値 + タグの位置 / 10)、時刻を範囲の始まりにする。</summary>
        private IEnumerable<IDictionary<AFSummaryTypes, AFValue>> DefaultSummary(
            AFTimeRange range,
            AFSummaryTypes summaryType)
        {
            List<AFSummaryTypes> types = RequestedTypes(summaryType);
            for (int i = 0; i < Count; i++)
            {
                PIPoint point = this[i];
                Dictionary<AFSummaryTypes, AFValue> result = new Dictionary<AFSummaryTypes, AFValue>();
                foreach (AFSummaryTypes type in types)
                {
                    AFValue value = point.StubPointError != null
                        ? new AFValue(point.StubPointError, new AFTime(0.0), AFValueStatus.Bad)
                        : new AFValue((int)type + i / 10.0, range.StartTime, AFValueStatus.Good);
                    value.PIPoint = point;
                    result.Add(type, value);
                }
                yield return result;
            }
        }

        private static List<AFSummaryTypes> RequestedTypes(AFSummaryTypes summaryType)
        {
            List<AFSummaryTypes> types = new List<AFSummaryTypes>();
            foreach (int bit in new int[] { 1, 2, 4, 8, 16, 32, 64, 128, 8192 })
            {
                if (((int)summaryType & bit) != 0)
                {
                    types.Add((AFSummaryTypes)bit);
                }
            }
            return types;
        }

        /// <summary>指定した時刻ごとに、値を時刻の秒にした AFValues を返す。</summary>
        private IEnumerable<AFValues> DefaultAtTimes(IList<AFTime> times)
        {
            for (int i = 0; i < Count; i++)
            {
                PIPoint point = this[i];
                AFValues vals = new AFValues();
                vals.PIPoint = point;
                if (point.StubPointError != null)
                {
                    AFValue errVal = new AFValue(point.StubPointError, new AFTime(0.0), AFValueStatus.Bad);
                    errVal.PIPoint = point;
                    vals.Add(errVal);
                }
                else
                {
                    for (int k = 0; k < times.Count; k++)
                    {
                        vals.Add(new AFValue(times[k].UtcSeconds, times[k], AFValueStatus.Good));
                    }
                }
                yield return vals;
            }
        }

        public static void SetPagingError(PIPagingConfiguration pagingConfig, Exception error)
        {
            pagingConfig.Error = error;
        }

        private IEnumerable<AFValues> DefaultStream(AFTimeRange range, int maxCount)
        {
            double lo = range.StartTime.UtcSeconds <= range.EndTime.UtcSeconds
                ? range.StartTime.UtcSeconds
                : range.EndTime.UtcSeconds;
            double hi = range.StartTime.UtcSeconds <= range.EndTime.UtcSeconds
                ? range.EndTime.UtcSeconds
                : range.StartTime.UtcSeconds;
            return DefaultStreamBetween(lo, hi, maxCount, false);
        }

        private IEnumerable<AFValues> DefaultStreamBetween(double lo, double hi, int maxCount, bool reverse)
        {
            for (int i = 0; i < Count; i++)
            {
                PIPoint point = this[i];
                AFValues vals = new AFValues();
                vals.PIPoint = point;
                if (point.StubPointError != null)
                {
                    AFValue errVal = new AFValue(point.StubPointError, new AFTime(0.0), AFValueStatus.Bad);
                    errVal.PIPoint = point;
                    vals.Add(errVal);
                    yield return vals;
                    continue;
                }
                int taken = 0;
                for (int n = 0; n < point.StubEvents.Count; n++)
                {
                    int j = reverse ? point.StubEvents.Count - 1 - n : n;
                    AFValue ev = point.StubEvents[j];
                    double t = ev.Timestamp.UtcSeconds;
                    if (t >= lo && t <= hi)
                    {
                        vals.Add(ev);
                        taken++;
                        if (maxCount > 0 && taken >= maxCount)
                        {
                            break;
                        }
                    }
                }
                yield return vals;
            }
        }
    }
}
