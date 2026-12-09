using System;
using OSIsoft.AF.Asset;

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
    }

    /// <summary>
    /// AFValues を .NET 側の 1 パス JIT ループで列指向バイト列へ変換する静的ヘルパー。
    /// Windows 標準の .NET Framework 4.x コンパイラ（csc.exe）でビルドできるよう C# 5 互換構文で記述する。
    /// </summary>
    public static class ColumnExtractor
    {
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

        public static ColumnPackResult ExtractColumns(AFValues values)
        {
            if (!BitConverter.IsLittleEndian)
            {
                throw new NotSupportedException(
                    "AfsdkWrapper.Bridge requires a little-endian architecture.");
            }
            if (values == null)
            {
                throw new ArgumentNullException("values");
            }

            int count = values.Count;
            long[] timestamps = new long[count];
            double[] nums = new double[count];
            byte[] qualities = new byte[count];
            byte[] flags = new byte[count];

            for (int i = 0; i < count; i++)
            {
                AFValue item = values[i];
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
                timestamps[i] = micros;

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
                    qualities[i] = QualityBad;
                }
                else if (qBits == Questionable)
                {
                    qualities[i] = QualityQuestionable;
                }
                else
                {
                    qualities[i] = QualityGood;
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
                    nums[i] = numeric;
                    flag |= FlagNumeric;
                }
                else
                {
                    nums[i] = double.NaN;
                }
                flags[i] = flag;
            }

            byte[] tsBytes = new byte[count * sizeof(long)];
            byte[] valBytes = new byte[count * sizeof(double)];
            if (count > 0)
            {
                Buffer.BlockCopy(timestamps, 0, tsBytes, 0, tsBytes.Length);
                Buffer.BlockCopy(nums, 0, valBytes, 0, valBytes.Length);
            }
            return new ColumnPackResult(count, tsBytes, valBytes, qualities, flags);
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
