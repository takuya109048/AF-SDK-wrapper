using System;
using System.Collections.Generic;
using System.Runtime.InteropServices;
using OSIsoft.AF.Asset;
using OSIsoft.AF.Data;
using OSIsoft.AF.PI;

namespace AfsdkWrapper.Bridge
{
    /// <summary>
    /// 4 本のリトルエンディアン連続バイト配列（i64 / f64 / u8 / u8）を保持する不変結果。
    /// afsdk_wrapper.core.point_columns_from_buffers のバイナリ契約と 1 対 1 で一致する。
    /// </summary>
    public sealed class ColumnPackResult
    {
        private readonly int _count;
        private readonly byte[] _timestampsUsBytes;
        private readonly byte[] _valuesBytes;
        private readonly byte[] _qualitiesBytes;
        private readonly byte[] _flagsBytes;

        public ColumnPackResult(
            int count,
            byte[] timestampsUsBytes,
            byte[] valuesBytes,
            byte[] qualitiesBytes,
            byte[] flagsBytes)
        {
            _count = count;
            _timestampsUsBytes = timestampsUsBytes;
            _valuesBytes = valuesBytes;
            _qualitiesBytes = qualitiesBytes;
            _flagsBytes = flagsBytes;
        }

        public int Count { get { return _count; } }
        public byte[] TimestampsUsBytes { get { return _timestampsUsBytes; } }
        public byte[] ValuesBytes { get { return _valuesBytes; } }
        public byte[] QualitiesBytes { get { return _qualitiesBytes; } }
        public byte[] FlagsBytes { get { return _flagsBytes; } }

        /// <summary>
        /// 4 本の連続バイト配列を呼び出し側が確保したネイティブバッファへ Marshal.Copy で一括転送する。
        /// Count == 0 の場合はポインタを参照せず即座に戻る。
        /// </summary>
        public void CopyTo(long timestampsPtr, long valuesPtr, long qualitiesPtr, long flagsPtr)
        {
            if (_count == 0)
            {
                return;
            }
            if (timestampsPtr == 0 || valuesPtr == 0 || qualitiesPtr == 0 || flagsPtr == 0)
            {
                throw new ArgumentException("Destination pointers must be non-zero when Count > 0.");
            }
            Marshal.Copy(_timestampsUsBytes, 0, new IntPtr(timestampsPtr), _timestampsUsBytes.Length);
            Marshal.Copy(_valuesBytes, 0, new IntPtr(valuesPtr), _valuesBytes.Length);
            Marshal.Copy(_qualitiesBytes, 0, new IntPtr(qualitiesPtr), _qualitiesBytes.Length);
            Marshal.Copy(_flagsBytes, 0, new IntPtr(flagsPtr), _flagsBytes.Length);
        }
    }

    /// <summary>
    /// 複数タグ分の列指向データを CSR（Compressed Sparse Row）結合形式で保持する不変バッチ結果。
    /// afsdk_wrapper.core.point_columns_batch_from_buffers のバイナリ契約と 1 対 1 で一致する。
    /// サマリーのバッチ（Summaries / Summary）では 1 タグにつき種別の数だけエントリーを持ち、
    /// EntryKeys にエントリーごとの AFSummaryTypes の値を入れる（それ以外のバッチでは空）。
    /// </summary>
    public sealed class BatchColumnPackResult
    {
        private static readonly int[] NoEntryKeys = new int[0];

        private readonly int _windowIndex;
        private readonly int _totalEventCount;
        private readonly string[] _pointNames;
        private readonly byte[] _offsetsBytes;
        private readonly byte[] _timestampsUsBytes;
        private readonly byte[] _valuesBytes;
        private readonly byte[] _qualitiesBytes;
        private readonly byte[] _flagsBytes;
        private readonly string[] _errorPointNames;
        private readonly string[] _errorMessages;
        private readonly int[] _entryKeys;

        public BatchColumnPackResult(
            int windowIndex,
            int totalEventCount,
            string[] pointNames,
            byte[] offsetsBytes,
            byte[] timestampsUsBytes,
            byte[] valuesBytes,
            byte[] qualitiesBytes,
            byte[] flagsBytes,
            string[] errorPointNames,
            string[] errorMessages)
            : this(
                windowIndex,
                totalEventCount,
                pointNames,
                offsetsBytes,
                timestampsUsBytes,
                valuesBytes,
                qualitiesBytes,
                flagsBytes,
                errorPointNames,
                errorMessages,
                NoEntryKeys)
        {
        }

        public BatchColumnPackResult(
            int windowIndex,
            int totalEventCount,
            string[] pointNames,
            byte[] offsetsBytes,
            byte[] timestampsUsBytes,
            byte[] valuesBytes,
            byte[] qualitiesBytes,
            byte[] flagsBytes,
            string[] errorPointNames,
            string[] errorMessages,
            int[] entryKeys)
        {
            _windowIndex = windowIndex;
            _totalEventCount = totalEventCount;
            _pointNames = pointNames;
            _offsetsBytes = offsetsBytes;
            _timestampsUsBytes = timestampsUsBytes;
            _valuesBytes = valuesBytes;
            _qualitiesBytes = qualitiesBytes;
            _flagsBytes = flagsBytes;
            _errorPointNames = errorPointNames;
            _errorMessages = errorMessages;
            _entryKeys = entryKeys ?? NoEntryKeys;
        }

        public int WindowIndex { get { return _windowIndex; } }
        public int TagCount { get { return _pointNames.Length; } }
        public int TotalEventCount { get { return _totalEventCount; } }
        public string[] PointNames { get { return _pointNames; } }
        public byte[] OffsetsBytes { get { return _offsetsBytes; } }
        public byte[] TimestampsUsBytes { get { return _timestampsUsBytes; } }
        public byte[] ValuesBytes { get { return _valuesBytes; } }
        public byte[] QualitiesBytes { get { return _qualitiesBytes; } }
        public byte[] FlagsBytes { get { return _flagsBytes; } }
        public string[] ErrorPointNames { get { return _errorPointNames; } }
        public string[] ErrorMessages { get { return _errorMessages; } }

        /// <summary>
        /// エントリー（PointNames と同じ順）ごとのサマリー種別（AFSummaryTypes の 1 つのフラグの値）。
        /// サマリー以外のバッチでは空配列。
        /// </summary>
        public int[] EntryKeys { get { return _entryKeys; } }

        /// <summary>
        /// CSR オフセットおよび 4 本の列バイト配列を呼び出し側バッファへ Marshal.Copy で一括転送する。
        /// OffsetsBytes は常に 8 バイト以上（先頭 0）のため offsetsPtr は非ゼロ必須。
        /// TotalEventCount == 0 の場合は列ポインタを参照しない。
        /// </summary>
        public void CopyTo(
            long offsetsPtr,
            long timestampsPtr,
            long valuesPtr,
            long qualitiesPtr,
            long flagsPtr)
        {
            if (offsetsPtr == 0)
            {
                throw new ArgumentException("offsetsPtr must be non-zero.", "offsetsPtr");
            }
            if (_totalEventCount > 0
                && (timestampsPtr == 0 || valuesPtr == 0 || qualitiesPtr == 0 || flagsPtr == 0))
            {
                throw new ArgumentException(
                    "Column destination pointers must be non-zero when TotalEventCount > 0.");
            }
            Marshal.Copy(_offsetsBytes, 0, new IntPtr(offsetsPtr), _offsetsBytes.Length);
            if (_totalEventCount == 0)
            {
                return;
            }
            Marshal.Copy(_timestampsUsBytes, 0, new IntPtr(timestampsPtr), _timestampsUsBytes.Length);
            Marshal.Copy(_valuesBytes, 0, new IntPtr(valuesPtr), _valuesBytes.Length);
            Marshal.Copy(_qualitiesBytes, 0, new IntPtr(qualitiesPtr), _qualitiesBytes.Length);
            Marshal.Copy(_flagsBytes, 0, new IntPtr(flagsPtr), _flagsBytes.Length);
        }
    }

    /// <summary>
    /// 複数タグの AFValues を再利用可能な作業配列へ蓄積し CSR バッチを生成する内部アキュムレーター。
    /// 1024 件（8 KB、SOH）の小さな作業配列を介して直接 byte[] へ書き込むことで LOH 二重確保を避ける。
    /// タグ数の上限は 1 タグの結果（サマリーなら種別の数だけのエントリー）を 1 件として数え、
    /// 1 タグの結果を複数のバッチに分けない。
    /// </summary>
    internal sealed class BatchAccumulator
    {
        private static readonly byte[] EmptyBytes = new byte[0];
        private static readonly string[] EmptyStrings = new string[0];
        private static readonly int[] EmptyInts = new int[0];

        private readonly long[] _tsScratch;
        private readonly double[] _valScratch;
        private readonly List<string> _pointNames;
        private readonly List<long> _offsets;
        private readonly List<string> _errorPointNames;
        private readonly List<string> _errorMessages;
        private readonly List<int> _entryKeys;
        private readonly int _maxRetainedEvents;

        private byte[] _tsBuf;
        private byte[] _valBuf;
        private byte[] _qBuf;
        private byte[] _fBuf;
        private int _eventCount;
        private int _groupCount;

        public BatchAccumulator(int maxRetainedEvents)
        {
            _tsScratch = new long[ColumnExtractor.ScratchChunkLength];
            _valScratch = new double[ColumnExtractor.ScratchChunkLength];
            _pointNames = new List<string>();
            _offsets = new List<long>();
            _offsets.Add(0L);
            _errorPointNames = new List<string>();
            _errorMessages = new List<string>();
            _entryKeys = new List<int>();
            _maxRetainedEvents = maxRetainedEvents > 0
                ? maxRetainedEvents
                : ColumnExtractor.ScratchChunkLength;
            _tsBuf = EmptyBytes;
            _valBuf = EmptyBytes;
            _qBuf = EmptyBytes;
            _fBuf = EmptyBytes;
            _eventCount = 0;
            _groupCount = 0;
        }

        public int TagCount { get { return _pointNames.Count; } }
        public int ErrorCount { get { return _errorPointNames.Count; } }
        public int TotalItems { get { return _groupCount + _errorPointNames.Count; } }
        public int TotalEventCount { get { return _eventCount; } }
        public bool HasData { get { return _pointNames.Count > 0 || _errorPointNames.Count > 0; } }

        public bool IsFull(int maxTags, int maxEvents)
        {
            return TotalItems >= maxTags || _eventCount >= maxEvents;
        }

        public bool WouldExceedLimits(int incomingEvents, int maxTags, int maxEvents)
        {
            if (!HasData)
            {
                return false;
            }
            if (TotalItems >= maxTags)
            {
                return true;
            }
            if (incomingEvents > 0 && ((long)_eventCount + incomingEvents) > maxEvents)
            {
                return true;
            }
            return false;
        }

        public void Append(AFValues values)
        {
            if (values == null)
            {
                throw new ArgumentNullException("values");
            }

            if (TryAppendWrappedError(values, null))
            {
                return;
            }
            AppendEntry(RequirePointName(values), values);
            _groupCount++;
        }

        /// <summary>
        /// PIPointList.Summaries の 1 タグ分の結果を、種別ごとの CSR エントリーとして追加する。
        /// いずれかの種別がエラーを包んだ AFValues なら、そのタグをエラー 1 件として追加する
        /// （Data Call Error Handling: Summary の失敗は要求した各種別にエラーの値が入る）。
        /// </summary>
        public void AppendSummaries(IDictionary<AFSummaryTypes, AFValues> summaries)
        {
            if (summaries == null)
            {
                throw new ArgumentNullException("summaries");
            }
            if (summaries.Count == 0)
            {
                throw new ArgumentException("summary result must not be empty", "summaries");
            }
            PIPoint fallbackPoint = null;
            AFValue firstError = null;
            PIPoint firstErrorOwner = null;
            foreach (KeyValuePair<AFSummaryTypes, AFValues> pair in summaries)
            {
                AFValues vals = pair.Value;
                if (vals == null)
                {
                    throw new ArgumentException("summary result contains null AFValues", "summaries");
                }
                if (fallbackPoint == null && vals.PIPoint != null)
                {
                    fallbackPoint = vals.PIPoint;
                }
                if (firstError == null && vals.Count == 1)
                {
                    AFValue candidate = vals[0];
                    if (candidate != null && IsErrorValue(candidate))
                    {
                        firstError = candidate;
                        firstErrorOwner = vals.PIPoint;
                    }
                }
            }
            if (firstError != null)
            {
                AppendErrorValue(firstError, firstErrorOwner, fallbackPoint);
                return;
            }
            if (fallbackPoint == null)
            {
                throw new ArgumentException("AFValues is not linked to a PI Point", "summaries");
            }
            string pointName = fallbackPoint.Name ?? string.Empty;
            EnsureCapacity(ColumnExtractor.CountSummaryEvents(summaries));
            foreach (KeyValuePair<AFSummaryTypes, AFValues> pair in summaries)
            {
                AppendEntry(pointName, pair.Value);
                _entryKeys.Add((int)pair.Key);
            }
            _groupCount++;
        }

        /// <summary>
        /// PIPointList.Summary の 1 タグ分の結果を、種別ごとの 1 件の CSR エントリーとして追加する。
        /// いずれかの種別がエラーを包んだ AFValue なら、そのタグをエラー 1 件として追加する。
        /// </summary>
        public void AppendSummary(IDictionary<AFSummaryTypes, AFValue> summary)
        {
            if (summary == null)
            {
                throw new ArgumentNullException("summary");
            }
            if (summary.Count == 0)
            {
                throw new ArgumentException("summary result must not be empty", "summary");
            }
            PIPoint fallbackPoint = null;
            AFValue firstError = null;
            foreach (KeyValuePair<AFSummaryTypes, AFValue> pair in summary)
            {
                AFValue value = pair.Value;
                if (value == null)
                {
                    throw new ArgumentException("summary result contains null AFValue", "summary");
                }
                if (fallbackPoint == null && value.PIPoint != null)
                {
                    fallbackPoint = value.PIPoint;
                }
                if (firstError == null && IsErrorValue(value))
                {
                    firstError = value;
                }
            }
            if (firstError != null)
            {
                AppendErrorValue(firstError, null, fallbackPoint);
                return;
            }
            if (fallbackPoint == null)
            {
                throw new ArgumentException("AFValue is not linked to a PI Point", "summary");
            }
            string pointName = fallbackPoint.Name ?? string.Empty;
            EnsureCapacity(summary.Count);
            foreach (KeyValuePair<AFSummaryTypes, AFValue> pair in summary)
            {
                ColumnExtractor.PackSingleIntoByteBuffers(
                    pair.Value,
                    _tsBuf,
                    _valBuf,
                    _qBuf,
                    _fBuf,
                    _eventCount,
                    _tsScratch,
                    _valScratch);
                _eventCount++;
                _pointNames.Add(pointName);
                _offsets.Add(_eventCount);
                _entryKeys.Add((int)pair.Key);
            }
            _groupCount++;
        }

        private static bool IsErrorValue(AFValue value)
        {
            return (value.Value is Exception) && !value.IsGood;
        }

        private bool TryAppendWrappedError(AFValues values, PIPoint fallbackPoint)
        {
            if (values.Count != 1)
            {
                return false;
            }
            AFValue first = values[0];
            if (first == null || !IsErrorValue(first))
            {
                return false;
            }
            AppendErrorValue(first, values.PIPoint, fallbackPoint);
            return true;
        }

        private void AppendErrorValue(AFValue value, PIPoint owner, PIPoint fallbackPoint)
        {
            PIPoint point = owner != null ? owner : (value.PIPoint != null ? value.PIPoint : fallbackPoint);
            string errName = (point != null && point.Name != null) ? point.Name : string.Empty;
            Exception ex = (Exception)value.Value;
            string msg = !string.IsNullOrEmpty(ex.Message) ? ex.Message : ex.ToString();
            _errorPointNames.Add(errName);
            _errorMessages.Add(msg);
        }

        private static string RequirePointName(AFValues values)
        {
            PIPoint point = values.PIPoint;
            if (point == null)
            {
                throw new ArgumentException("AFValues is not linked to a PI Point", "values");
            }
            return point.Name ?? string.Empty;
        }

        private void AppendEntry(string pointName, AFValues values)
        {
            int count = values.Count;
            if (count > 0)
            {
                int newTotal = EnsureCapacity(count);
                ColumnExtractor.PackIntoByteBuffers(
                    values,
                    _tsBuf,
                    _valBuf,
                    _qBuf,
                    _fBuf,
                    _eventCount,
                    _tsScratch,
                    _valScratch);
                _eventCount = newTotal;
            }

            _pointNames.Add(pointName);
            _offsets.Add(_eventCount);
        }

        public BatchColumnPackResult Flush(int windowIndex)
        {
            string[] names = _pointNames.Count == 0 ? EmptyStrings : _pointNames.ToArray();
            string[] errNames = _errorPointNames.Count == 0 ? EmptyStrings : _errorPointNames.ToArray();
            string[] errMsgs = _errorMessages.Count == 0 ? EmptyStrings : _errorMessages.ToArray();
            int[] keys = _entryKeys.Count == 0 ? EmptyInts : _entryKeys.ToArray();

            long[] offsetArr = _offsets.ToArray();
            byte[] offsetsBytes = new byte[offsetArr.Length * sizeof(long)];
            Buffer.BlockCopy(offsetArr, 0, offsetsBytes, 0, offsetsBytes.Length);

            int total = _eventCount;
            byte[] tsOut;
            byte[] valOut;
            byte[] qOut;
            byte[] fOut;
            if (total == 0)
            {
                tsOut = EmptyBytes;
                valOut = EmptyBytes;
                qOut = EmptyBytes;
                fOut = EmptyBytes;
            }
            else
            {
                int byteLen8 = total * sizeof(long);
                tsOut = new byte[byteLen8];
                valOut = new byte[byteLen8];
                qOut = new byte[total];
                fOut = new byte[total];
                Buffer.BlockCopy(_tsBuf, 0, tsOut, 0, byteLen8);
                Buffer.BlockCopy(_valBuf, 0, valOut, 0, byteLen8);
                Buffer.BlockCopy(_qBuf, 0, qOut, 0, total);
                Buffer.BlockCopy(_fBuf, 0, fOut, 0, total);
            }

            Reset();
            return new BatchColumnPackResult(
                windowIndex,
                total,
                names,
                offsetsBytes,
                tsOut,
                valOut,
                qOut,
                fOut,
                errNames,
                errMsgs,
                keys);
        }

        public void Reset()
        {
            _pointNames.Clear();
            _offsets.Clear();
            _offsets.Add(0L);
            _errorPointNames.Clear();
            _errorMessages.Clear();
            _entryKeys.Clear();
            _eventCount = 0;
            _groupCount = 0;
            if (_qBuf.Length > _maxRetainedEvents)
            {
                _tsBuf = EmptyBytes;
                _valBuf = EmptyBytes;
                _qBuf = EmptyBytes;
                _fBuf = EmptyBytes;
            }
        }

        public void ReleaseBuffers()
        {
            Reset();
            _tsBuf = EmptyBytes;
            _valBuf = EmptyBytes;
            _qBuf = EmptyBytes;
            _fBuf = EmptyBytes;
        }

        private int EnsureCapacity(int additional)
        {
            long requiredLong = (long)_eventCount + additional;
            if (requiredLong > ColumnExtractor.MaxEventsPerBuffer)
            {
                throw new ArgumentOutOfRangeException(
                    "values",
                    "Batch event count exceeds maximum supported buffer length.");
            }
            int required = (int)requiredLong;
            if (_qBuf.Length >= required)
            {
                return required;
            }

            long grownLong = _qBuf.Length == 0 ? 1024L : (long)_qBuf.Length * 2L;
            if (grownLong < requiredLong)
            {
                grownLong = requiredLong;
            }
            if (grownLong > ColumnExtractor.MaxEventsPerBuffer)
            {
                grownLong = ColumnExtractor.MaxEventsPerBuffer;
            }
            int newCap = (int)grownLong;

            byte[] newTs = new byte[newCap * sizeof(long)];
            byte[] newVal = new byte[newCap * sizeof(double)];
            byte[] newQ = new byte[newCap];
            byte[] newF = new byte[newCap];
            if (_eventCount > 0)
            {
                Buffer.BlockCopy(_tsBuf, 0, newTs, 0, _eventCount * sizeof(long));
                Buffer.BlockCopy(_valBuf, 0, newVal, 0, _eventCount * sizeof(double));
                Buffer.BlockCopy(_qBuf, 0, newQ, 0, _eventCount);
                Buffer.BlockCopy(_fBuf, 0, newF, 0, _eventCount);
            }
            _tsBuf = newTs;
            _valBuf = newVal;
            _qBuf = newQ;
            _fBuf = newF;
            return required;
        }
    }

    /// <summary>
    /// AF SDK の一括取得の結果（1 タグ分ずつ）を BatchAccumulator へ追加する反復の共通契約。
    /// </summary>
    internal interface IBatchSource : IDisposable
    {
        /// <summary>次のタグの結果へ進む。null の要素は ArgumentException。</summary>
        bool MoveNext();

        /// <summary>現在のタグの結果のイベント数（バッチの上限の判定に使う）。</summary>
        int CurrentEventCount { get; }

        /// <summary>現在のタグの結果を追加する。</summary>
        void AppendCurrent(BatchAccumulator accumulator);
    }

    /// <summary>IEnumerable&lt;AFValues&gt;（RecordedValues など）の反復。</summary>
    internal sealed class ValuesBatchSource : IBatchSource
    {
        private readonly IEnumerator<AFValues> _enumerator;

        public ValuesBatchSource(IEnumerable<AFValues> stream)
        {
            _enumerator = stream.GetEnumerator();
        }

        public bool MoveNext()
        {
            if (!_enumerator.MoveNext())
            {
                return false;
            }
            if (_enumerator.Current == null)
            {
                throw new ArgumentException("AFValues stream contains null entry");
            }
            return true;
        }

        public int CurrentEventCount { get { return _enumerator.Current.Count; } }

        public void AppendCurrent(BatchAccumulator accumulator)
        {
            accumulator.Append(_enumerator.Current);
        }

        public void Dispose()
        {
            _enumerator.Dispose();
        }
    }

    /// <summary>IEnumerable&lt;IDictionary&lt;AFSummaryTypes, AFValues&gt;&gt;（Summaries）の反復。</summary>
    internal sealed class SummariesBatchSource : IBatchSource
    {
        private readonly IEnumerator<IDictionary<AFSummaryTypes, AFValues>> _enumerator;

        public SummariesBatchSource(IEnumerable<IDictionary<AFSummaryTypes, AFValues>> stream)
        {
            _enumerator = stream.GetEnumerator();
        }

        public bool MoveNext()
        {
            if (!_enumerator.MoveNext())
            {
                return false;
            }
            if (_enumerator.Current == null)
            {
                throw new ArgumentException("summary stream contains null entry");
            }
            return true;
        }

        public int CurrentEventCount
        {
            get { return ColumnExtractor.CountSummaryEvents(_enumerator.Current); }
        }

        public void AppendCurrent(BatchAccumulator accumulator)
        {
            accumulator.AppendSummaries(_enumerator.Current);
        }

        public void Dispose()
        {
            _enumerator.Dispose();
        }
    }

    /// <summary>IEnumerable&lt;IDictionary&lt;AFSummaryTypes, AFValue&gt;&gt;（Summary）の反復。</summary>
    internal sealed class SummaryBatchSource : IBatchSource
    {
        private readonly IEnumerator<IDictionary<AFSummaryTypes, AFValue>> _enumerator;

        public SummaryBatchSource(IEnumerable<IDictionary<AFSummaryTypes, AFValue>> stream)
        {
            _enumerator = stream.GetEnumerator();
        }

        public bool MoveNext()
        {
            if (!_enumerator.MoveNext())
            {
                return false;
            }
            if (_enumerator.Current == null)
            {
                throw new ArgumentException("summary stream contains null entry");
            }
            return true;
        }

        public int CurrentEventCount { get { return _enumerator.Current.Count; } }

        public void AppendCurrent(BatchAccumulator accumulator)
        {
            accumulator.AppendSummary(_enumerator.Current);
        }

        public void Dispose()
        {
            _enumerator.Dispose();
        }
    }

    /// <summary>
    /// AF SDK の一括取得の結果を遅延反復しながら CSR バッチ単位で返すリーダー。
    /// </summary>
    public sealed class BatchColumnReader : IDisposable
    {
        private readonly IBatchSource _source;
        private readonly int _maxTags;
        private readonly int _maxEvents;
        private readonly BatchAccumulator _accumulator;
        private bool _hasPending;
        private bool _exhausted;
        private bool _disposed;

        internal BatchColumnReader(IBatchSource source, int maxTags, int maxEvents)
        {
            _source = source;
            _maxTags = maxTags;
            _maxEvents = maxEvents;
            _accumulator = new BatchAccumulator(ColumnExtractor.ComputeMaxRetainedEvents(maxEvents));
            _hasPending = false;
            _exhausted = false;
            _disposed = false;
        }

        public BatchColumnPackResult ReadNextBatch()
        {
            if (_disposed)
            {
                throw new ObjectDisposedException("BatchColumnReader");
            }
            if (_exhausted && !_hasPending)
            {
                return null;
            }

            if (_hasPending)
            {
                // 上限で持ち越した現在の要素（列挙子の Current は次の MoveNext まで有効）
                _hasPending = false;
                _source.AppendCurrent(_accumulator);
                if (_accumulator.IsFull(_maxTags, _maxEvents))
                {
                    return _accumulator.Flush(0);
                }
            }

            while (!_exhausted)
            {
                if (!_source.MoveNext())
                {
                    _exhausted = true;
                    break;
                }
                if (_accumulator.WouldExceedLimits(_source.CurrentEventCount, _maxTags, _maxEvents))
                {
                    _hasPending = true;
                    return _accumulator.Flush(0);
                }
                _source.AppendCurrent(_accumulator);
                if (_accumulator.IsFull(_maxTags, _maxEvents))
                {
                    return _accumulator.Flush(0);
                }
            }

            if (_accumulator.HasData)
            {
                return _accumulator.Flush(0);
            }
            return null;
        }

        public void Dispose()
        {
            if (!_disposed)
            {
                _disposed = true;
                _accumulator.ReleaseBuffers();
                _source.Dispose();
            }
        }
    }

    /// <summary>
    /// AFValues を .NET 側の 1 パス JIT ループで列指向バイト列へ変換する静的ヘルパー。
    /// Windows 標準の .NET Framework 4.x コンパイラ（csc.exe）でビルドできるよう C# 5 互換構文で記述する。
    /// </summary>
    public static class ColumnExtractor
    {
        internal const int ScratchChunkLength = 1024;
        internal const int MaxRetainedBatchEvents = 262144;
        internal const int MaxEventsPerBuffer = int.MaxValue / sizeof(long);

        internal static int ComputeMaxRetainedEvents(int maxEvents)
        {
            long desired = (long)maxEvents * 2L;
            if (desired < ScratchChunkLength)
            {
                return ScratchChunkLength;
            }
            if (desired > MaxRetainedBatchEvents)
            {
                return MaxRetainedBatchEvents;
            }
            return (int)desired;
        }

        private static readonly byte[] EmptyBytes = new byte[0];

        private const int QualityMask = 192;
        private const int Questionable = 64;
        private const int SubstatusMask = 60;
        private const int AnnotatedMask = 32768;

        private const byte QualityBad = 0;
        private const byte QualityQuestionable = 1;
        private const byte QualityGood = 2;

        private const byte FlagSubstituted = 1;
        private const byte FlagAnnotated = 2;
        private const byte FlagNumeric = 4;

        // afsdk-core の UtcTimestamp::from_seconds / check_civil_range と同じ境界定数
        private const double MicrosLimit = 9223372036854775808.0; // 2^63
        private const long MinCivilMicros = -62135596800000000L;  // 0001-01-01T00:00:00Z
        private const long MaxCivilMicros = 253402300799999999L;  // 9999-12-31T23:59:59.999999Z

        internal static void EnsureLittleEndian()
        {
            if (!BitConverter.IsLittleEndian)
            {
                throw new NotSupportedException(
                    "AfsdkWrapper.Bridge requires a little-endian architecture.");
            }
        }

        /// <summary>
        /// 単一 AFValues を 4 本のリトルエンディアンバイト配列へ変換する。
        /// 1024 件（8 KB）の小さな Gen0 SOH 作業配列を介して直接 byte[] へ書き込むことで、
        /// 従来の long[]/double[] と byte[] の LOH 二重確保を避ける。
        /// </summary>
        public static ColumnPackResult ExtractColumns(AFValues values)
        {
            EnsureLittleEndian();
            if (values == null)
            {
                throw new ArgumentNullException("values");
            }

            int count = values.Count;
            if (count == 0)
            {
                return new ColumnPackResult(0, EmptyBytes, EmptyBytes, EmptyBytes, EmptyBytes);
            }
            if (count > MaxEventsPerBuffer)
            {
                throw new ArgumentOutOfRangeException(
                    "values",
                    "AFValues count exceeds maximum supported buffer length.");
            }

            byte[] tsBytes = new byte[count * sizeof(long)];
            byte[] valBytes = new byte[count * sizeof(double)];
            byte[] qualities = new byte[count];
            byte[] flags = new byte[count];

            int scratchLen = count < ScratchChunkLength ? count : ScratchChunkLength;
            long[] tsScratch = new long[scratchLen];
            double[] valScratch = new double[scratchLen];

            PackIntoByteBuffers(
                values,
                tsBytes,
                valBytes,
                qualities,
                flags,
                0,
                tsScratch,
                valScratch);

            return new ColumnPackResult(count, tsBytes, valBytes, qualities, flags);
        }

        /// <summary>
        /// IEnumerable&lt;AFValues&gt; から CSR 結合バッチを遅延読み出しする BatchColumnReader を開く。
        /// </summary>
        public static BatchColumnReader OpenBatchStream(
            IEnumerable<AFValues> stream,
            int maxTags,
            int maxEvents)
        {
            CheckBatchStreamArguments(stream, maxTags, maxEvents);
            return new BatchColumnReader(new ValuesBatchSource(stream), maxTags, maxEvents);
        }

        /// <summary>
        /// PIPointList.Summaries の結果から、1 タグにつき種別の数だけのエントリーを持つ CSR バッチ
        /// （EntryKeys 付き）を遅延読み出しする BatchColumnReader を開く。
        /// </summary>
        public static BatchColumnReader OpenSummariesBatchStream(
            IEnumerable<IDictionary<AFSummaryTypes, AFValues>> stream,
            int maxTags,
            int maxEvents)
        {
            CheckBatchStreamArguments(stream, maxTags, maxEvents);
            return new BatchColumnReader(new SummariesBatchSource(stream), maxTags, maxEvents);
        }

        /// <summary>
        /// PIPointList.Summary の結果から、1 タグにつき種別の数だけの 1 件のエントリーを持つ CSR バッチ
        /// （EntryKeys 付き）を遅延読み出しする BatchColumnReader を開く。
        /// </summary>
        public static BatchColumnReader OpenSummaryBatchStream(
            IEnumerable<IDictionary<AFSummaryTypes, AFValue>> stream,
            int maxTags,
            int maxEvents)
        {
            CheckBatchStreamArguments(stream, maxTags, maxEvents);
            return new BatchColumnReader(new SummaryBatchSource(stream), maxTags, maxEvents);
        }

        private static void CheckBatchStreamArguments(object stream, int maxTags, int maxEvents)
        {
            EnsureLittleEndian();
            if (stream == null)
            {
                throw new ArgumentNullException("stream");
            }
            if (maxTags <= 0)
            {
                throw new ArgumentOutOfRangeException("maxTags", "maxTags must be positive");
            }
            if (maxEvents <= 0)
            {
                throw new ArgumentOutOfRangeException("maxEvents", "maxEvents must be positive");
            }
        }

        internal static int CountSummaryEvents(IDictionary<AFSummaryTypes, AFValues> summaries)
        {
            long total = 0;
            foreach (KeyValuePair<AFSummaryTypes, AFValues> pair in summaries)
            {
                if (pair.Value != null)
                {
                    total += pair.Value.Count;
                }
            }
            return total > int.MaxValue ? int.MaxValue : (int)total;
        }

        /// <summary>1 件の AFValue を 4 本のバイト配列の dstIdx の位置へ書き込む（Summary 用）。</summary>
        internal static void PackSingleIntoByteBuffers(
            AFValue item,
            byte[] tsBytes,
            byte[] valBytes,
            byte[] qualities,
            byte[] flags,
            int dstIdx,
            long[] tsScratch,
            double[] valScratch)
        {
            byte quality;
            byte flag;
            ConvertItem(item, out tsScratch[0], out valScratch[0], out quality, out flag);
            qualities[dstIdx] = quality;
            flags[dstIdx] = flag;
            Buffer.BlockCopy(tsScratch, 0, tsBytes, dstIdx * sizeof(long), sizeof(long));
            Buffer.BlockCopy(valScratch, 0, valBytes, dstIdx * sizeof(double), sizeof(double));
        }

        internal static void PackIntoByteBuffers(
            AFValues values,
            byte[] tsBytes,
            byte[] valBytes,
            byte[] qualities,
            byte[] flags,
            int dstEventOffset,
            long[] tsScratch,
            double[] valScratch)
        {
            int count = values.Count;
            int chunkCap = tsScratch.Length;
            int i = 0;

            while (i < count)
            {
                int chunkLen = count - i;
                if (chunkLen > chunkCap)
                {
                    chunkLen = chunkCap;
                }

                for (int k = 0; k < chunkLen; k++)
                {
                    int srcIdx = i + k;
                    int dstIdx = dstEventOffset + srcIdx;
                    byte quality;
                    byte flag;
                    ConvertItem(values[srcIdx], out tsScratch[k], out valScratch[k], out quality, out flag);
                    qualities[dstIdx] = quality;
                    flags[dstIdx] = flag;
                }

                int dstByteOffset = (dstEventOffset + i) * sizeof(long);
                int byteLen = chunkLen * sizeof(long);
                Buffer.BlockCopy(tsScratch, 0, tsBytes, dstByteOffset, byteLen);
                Buffer.BlockCopy(valScratch, 0, valBytes, dstByteOffset, byteLen);
                i += chunkLen;
            }
        }

        /// <summary>
        /// 1 件の AFValue を時刻（マイクロ秒）・値・品質・フラグに変換する
        /// （afsdk-core の UtcTimestamp::from_seconds / quality_from_status と同じ規則）。
        /// </summary>
        private static void ConvertItem(
            AFValue item,
            out long micros,
            out double value,
            out byte quality,
            out byte flag)
        {
            if (item == null)
            {
                throw new ArgumentException("AFValues contains null entry", "values");
            }

            double utcSeconds = item.Timestamp.UtcSeconds;
            double rounded = Math.Round(utcSeconds * 1000000.0, MidpointRounding.ToEven);
            if (double.IsNaN(rounded) || double.IsInfinity(rounded)
                || rounded < -MicrosLimit || rounded >= MicrosLimit)
            {
                throw new ArgumentOutOfRangeException(
                    "values",
                    string.Format("UTC seconds out of range: {0}", utcSeconds));
            }
            micros = (long)rounded;
            if (micros < MinCivilMicros || micros > MaxCivilMicros)
            {
                throw new ArgumentOutOfRangeException(
                    "values",
                    string.Format("time out of range: {0} microseconds from the epoch", micros));
            }

            int status = (int)item.Status;
            if (status < 0)
            {
                throw new ArgumentOutOfRangeException(
                    "values",
                    string.Format("status must not be negative: {0}", status));
            }

            int qBits = status & QualityMask;
            if (qBits == 0)
            {
                quality = QualityBad;
            }
            else if (qBits == Questionable)
            {
                quality = QualityQuestionable;
            }
            else
            {
                quality = QualityGood;
            }

            flag = 0;
            if ((status & SubstatusMask) != 0)
            {
                flag |= FlagSubstituted;
            }
            if ((status & AnnotatedMask) != 0)
            {
                flag |= FlagAnnotated;
            }

            if (TryToDouble(item.Value, out value))
            {
                flag |= FlagNumeric;
            }
            else
            {
                value = double.NaN;
            }
        }

        private static bool TryToDouble(object raw, out double result)
        {
            if (raw is double)
            {
                result = (double)raw;
                return true;
            }
            if (raw is float)
            {
                result = (float)raw;
                return true;
            }
            if (raw is int)
            {
                result = (int)raw;
                return true;
            }
            if (raw is long)
            {
                result = (long)raw;
                return true;
            }
            if (raw is short)
            {
                result = (short)raw;
                return true;
            }
            if (raw is bool)
            {
                result = ((bool)raw) ? 1.0 : 0.0;
                return true;
            }
            if (raw is uint)
            {
                result = (uint)raw;
                return true;
            }
            if (raw is ulong)
            {
                result = (ulong)raw;
                return true;
            }
            if (raw is ushort)
            {
                result = (ushort)raw;
                return true;
            }
            if (raw is byte)
            {
                result = (byte)raw;
                return true;
            }
            if (raw is sbyte)
            {
                result = (sbyte)raw;
                return true;
            }
            if (raw is decimal)
            {
                result = (double)(decimal)raw;
                return true;
            }
            result = double.NaN;
            return false;
        }
    }
}
