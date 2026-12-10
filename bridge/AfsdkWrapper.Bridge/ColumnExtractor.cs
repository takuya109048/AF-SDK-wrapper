using System;
using System.Collections.Generic;
using System.Runtime.InteropServices;
using OSIsoft.AF.Asset;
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
    /// </summary>
    public sealed class BatchColumnPackResult
    {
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
            Marshal.Copy(_offsetsBytes, 0, new IntPtr(offsetsPtr), _offsetsBytes.Length);
            if (_totalEventCount == 0)
            {
                return;
            }
            if (timestampsPtr == 0 || valuesPtr == 0 || qualitiesPtr == 0 || flagsPtr == 0)
            {
                throw new ArgumentException(
                    "Column destination pointers must be non-zero when TotalEventCount > 0.");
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
    /// </summary>
    internal sealed class BatchAccumulator
    {
        private static readonly byte[] EmptyBytes = new byte[0];
        private static readonly string[] EmptyStrings = new string[0];

        private readonly long[] _tsScratch;
        private readonly double[] _valScratch;
        private readonly List<string> _pointNames;
        private readonly List<long> _offsets;
        private readonly List<string> _errorPointNames;
        private readonly List<string> _errorMessages;

        private byte[] _tsBuf;
        private byte[] _valBuf;
        private byte[] _qBuf;
        private byte[] _fBuf;
        private int _eventCount;

        public BatchAccumulator()
        {
            _tsScratch = new long[ColumnExtractor.ScratchChunkLength];
            _valScratch = new double[ColumnExtractor.ScratchChunkLength];
            _pointNames = new List<string>();
            _offsets = new List<long>();
            _offsets.Add(0L);
            _errorPointNames = new List<string>();
            _errorMessages = new List<string>();
            _tsBuf = EmptyBytes;
            _valBuf = EmptyBytes;
            _qBuf = EmptyBytes;
            _fBuf = EmptyBytes;
            _eventCount = 0;
        }

        public int TagCount { get { return _pointNames.Count; } }
        public int ErrorCount { get { return _errorPointNames.Count; } }
        public int TotalItems { get { return _pointNames.Count + _errorPointNames.Count; } }
        public int TotalEventCount { get { return _eventCount; } }
        public bool HasData { get { return _pointNames.Count > 0 || _errorPointNames.Count > 0; } }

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

            int count = values.Count;
            if (count == 1)
            {
                AFValue first = values[0];
                if (first != null && first.Value is Exception && !first.IsGood)
                {
                    PIPoint owner = values.PIPoint != null ? values.PIPoint : first.PIPoint;
                    string errName = (owner != null && owner.Name != null) ? owner.Name : string.Empty;
                    Exception ex = (Exception)first.Value;
                    string msg = !string.IsNullOrEmpty(ex.Message) ? ex.Message : ex.ToString();
                    _errorPointNames.Add(errName);
                    _errorMessages.Add(msg);
                    return;
                }
            }

            PIPoint point = values.PIPoint;
            if (point == null)
            {
                throw new ArgumentException("AFValues is not linked to a PI Point", "values");
            }
            string pointName = point.Name ?? string.Empty;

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
                errMsgs);
        }

        public void Reset()
        {
            _pointNames.Clear();
            _offsets.Clear();
            _offsets.Add(0L);
            _errorPointNames.Clear();
            _errorMessages.Clear();
            _eventCount = 0;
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
    /// IEnumerable&lt;AFValues&gt; を遅延反復しながら CSR バッチ単位で返すリーダー。
    /// </summary>
    public sealed class BatchColumnReader : IDisposable
    {
        private readonly IEnumerator<AFValues> _enumerator;
        private readonly int _maxTags;
        private readonly int _maxEvents;
        private readonly BatchAccumulator _accumulator;
        private AFValues _pending;
        private bool _exhausted;
        private bool _disposed;

        internal BatchColumnReader(IEnumerator<AFValues> enumerator, int maxTags, int maxEvents)
        {
            _enumerator = enumerator;
            _maxTags = maxTags;
            _maxEvents = maxEvents;
            _accumulator = new BatchAccumulator();
            _pending = null;
            _exhausted = false;
            _disposed = false;
        }

        public BatchColumnPackResult ReadNextBatch()
        {
            if (_disposed)
            {
                throw new ObjectDisposedException("BatchColumnReader");
            }
            if (_exhausted && _pending == null)
            {
                return null;
            }

            if (_pending != null)
            {
                AFValues first = _pending;
                _pending = null;
                _accumulator.Append(first);
                if (_accumulator.TotalItems >= _maxTags || _accumulator.TotalEventCount >= _maxEvents)
                {
                    return _accumulator.Flush(0);
                }
            }

            while (!_exhausted)
            {
                if (!_enumerator.MoveNext())
                {
                    _exhausted = true;
                    break;
                }
                AFValues current = _enumerator.Current;
                if (current == null)
                {
                    throw new ArgumentException("AFValues stream contains null entry");
                }
                int incoming = current.Count;
                if (_accumulator.WouldExceedLimits(incoming, _maxTags, _maxEvents))
                {
                    _pending = current;
                    return _accumulator.Flush(0);
                }
                _accumulator.Append(current);
                if (_accumulator.TotalItems >= _maxTags || _accumulator.TotalEventCount >= _maxEvents)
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
                _enumerator.Dispose();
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
        internal const int MaxEventsPerBuffer = int.MaxValue / sizeof(long);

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
            return new BatchColumnReader(stream.GetEnumerator(), maxTags, maxEvents);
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
                    AFValue item = values[srcIdx];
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
                    long micros = (long)rounded;
                    if (micros < MinCivilMicros || micros > MaxCivilMicros)
                    {
                        throw new ArgumentOutOfRangeException(
                            "values",
                            string.Format("time out of range: {0} microseconds from the epoch", micros));
                    }
                    tsScratch[k] = micros;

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
                        qualities[dstIdx] = QualityBad;
                    }
                    else if (qBits == Questionable)
                    {
                        qualities[dstIdx] = QualityQuestionable;
                    }
                    else
                    {
                        qualities[dstIdx] = QualityGood;
                    }

                    byte flag = 0;
                    if ((status & SubstatusMask) != 0)
                    {
                        flag |= FlagSubstituted;
                    }
                    if ((status & AnnotatedMask) != 0)
                    {
                        flag |= FlagAnnotated;
                    }

                    double numeric;
                    if (TryToDouble(item.Value, out numeric))
                    {
                        valScratch[k] = numeric;
                        flag |= FlagNumeric;
                    }
                    else
                    {
                        valScratch[k] = double.NaN;
                    }
                    flags[dstIdx] = flag;
                }

                int dstByteOffset = (dstEventOffset + i) * sizeof(long);
                int byteLen = chunkLen * sizeof(long);
                Buffer.BlockCopy(tsScratch, 0, tsBytes, dstByteOffset, byteLen);
                Buffer.BlockCopy(valScratch, 0, valBytes, dstByteOffset, byteLen);
                i += chunkLen;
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
