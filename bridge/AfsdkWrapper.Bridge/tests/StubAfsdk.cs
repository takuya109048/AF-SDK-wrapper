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
                for (int j = 0; j < point.StubEvents.Count; j++)
                {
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
