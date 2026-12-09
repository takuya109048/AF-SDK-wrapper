using System;
using System.Diagnostics;
using AfsdkWrapper.Bridge;
using OSIsoft.AF.Asset;
using OSIsoft.AF.Time;

internal static class ColumnExtractorTests
{
    private static int Main()
    {
        TestMixedNumericAndNonNumeric();
        TestEvenRoundingAndBoundaryTimestamps();
        TestEmptyValues();
        TestAllNumericTypes();
        TestErrorCases();
        Benchmark100k();
        Console.WriteLine("ALL C# BRIDGE TESTS PASSED");
        return 0;
    }

    private static void Assert(bool condition, string message)
    {
        if (!condition)
        {
            throw new InvalidOperationException("Assertion failed: " + message);
        }
    }

    private static void AssertThrows<TException>(Action action, string label)
        where TException : Exception
    {
        try
        {
            action();
        }
        catch (TException)
        {
            return;
        }
        throw new InvalidOperationException("Expected " + typeof(TException).Name + " in " + label);
    }

    private static void TestMixedNumericAndNonNumeric()
    {
        AFValues values = new AFValues();
        values.Add(new AFValue(12.5, new AFTime(0.0), AFValueStatus.Good));
        values.Add(new AFValue(new AFEnumerationValue("No Data", 248), new AFTime(1.5), AFValueStatus.Bad));
        values.Add(new AFValue(0, new AFTime(2.0000005), AFValueStatus.Questionable));
        values.Add(new AFValue(42.0, new AFTime(-0.5), (AFValueStatus)(192 | 24 | 32768)));
        values.Add(new AFValue("text", new AFTime(3.0), (AFValueStatus)128));
        values.Add(new AFValue(null, new AFTime(4.0), AFValueStatus.Bad));

        ColumnPackResult packed = ColumnExtractor.ExtractColumns(values);
        Assert(packed.Count == 6, "count == 6");
        Assert(packed.TimestampsUsBytes.Length == 48, "ts byte len");
        Assert(packed.ValuesBytes.Length == 48, "val byte len");
        Assert(packed.QualitiesBytes.Length == 6, "q len");
        Assert(packed.FlagsBytes.Length == 6, "f len");

        long[] expectedTs = new long[] { 0L, 1500000L, 2000000L, -500000L, 3000000L, 4000000L };
        for (int i = 0; i < expectedTs.Length; i++)
        {
            long actualTs = BitConverter.ToInt64(packed.TimestampsUsBytes, i * 8);
            Assert(actualTs == expectedTs[i], "ts[" + i + "] mismatch: " + actualTs);
        }

        Assert(BitConverter.ToDouble(packed.ValuesBytes, 0) == 12.5, "val[0]");
        Assert(double.IsNaN(BitConverter.ToDouble(packed.ValuesBytes, 8)), "val[1] NaN");
        Assert(BitConverter.ToDouble(packed.ValuesBytes, 16) == 0.0, "val[2]");
        Assert(BitConverter.ToDouble(packed.ValuesBytes, 24) == 42.0, "val[3]");
        Assert(double.IsNaN(BitConverter.ToDouble(packed.ValuesBytes, 32)), "val[4] NaN");
        Assert(double.IsNaN(BitConverter.ToDouble(packed.ValuesBytes, 40)), "val[5] NaN");

        byte[] expectedQ = new byte[] { 2, 0, 1, 2, 2, 0 };
        byte[] expectedF = new byte[] { 4, 0, 4, 7, 0, 0 };
        for (int i = 0; i < 6; i++)
        {
            Assert(packed.QualitiesBytes[i] == expectedQ[i], "q[" + i + "]");
            Assert(packed.FlagsBytes[i] == expectedF[i], "f[" + i + "]");
        }
    }

    private static void TestEvenRoundingAndBoundaryTimestamps()
    {
        AFValues values = new AFValues();
        values.Add(new AFValue(1.0, new AFTime(0.0000005), AFValueStatus.Good));    // -> 0
        values.Add(new AFValue(1.0, new AFTime(0.0000015), AFValueStatus.Good));    // -> 2
        values.Add(new AFValue(1.0, new AFTime(-0.0000005), AFValueStatus.Good));   // -> 0
        values.Add(new AFValue(1.0, new AFTime(-0.0000015), AFValueStatus.Good));   // -> -2
        values.Add(new AFValue(-1.25, new AFTime(-62135596800.0), (AFValueStatus)216));
        values.Add(new AFValue(99.5, new AFTime(253402300799.0), (AFValueStatus)32768));

        ColumnPackResult packed = ColumnExtractor.ExtractColumns(values);
        long[] expected = new long[]
        {
            0L, 2L, 0L, -2L, -62135596800000000L, 253402300799000000L
        };
        for (int i = 0; i < expected.Length; i++)
        {
            long actual = BitConverter.ToInt64(packed.TimestampsUsBytes, i * 8);
            Assert(actual == expected[i], "boundary/rounding ts[" + i + "] = " + actual);
        }
        Assert(packed.QualitiesBytes[4] == 2 && packed.FlagsBytes[4] == 5, "substituted good");
        Assert(packed.QualitiesBytes[5] == 0 && packed.FlagsBytes[5] == 6, "annotated bad");
    }

    private static void TestEmptyValues()
    {
        ColumnPackResult packed = ColumnExtractor.ExtractColumns(new AFValues());
        Assert(packed.Count == 0, "empty count");
        Assert(packed.TimestampsUsBytes.Length == 0, "empty ts");
        Assert(packed.ValuesBytes.Length == 0, "empty val");
        Assert(packed.QualitiesBytes.Length == 0, "empty q");
        Assert(packed.FlagsBytes.Length == 0, "empty f");
    }

    private static void TestAllNumericTypes()
    {
        AFValues values = new AFValues();
        values.Add(new AFValue((double)1.5, new AFTime(0.0), AFValueStatus.Good));
        values.Add(new AFValue((float)2.5f, new AFTime(1.0), AFValueStatus.Good));
        values.Add(new AFValue((int)-3, new AFTime(2.0), AFValueStatus.Good));
        values.Add(new AFValue((long)4L, new AFTime(3.0), AFValueStatus.Good));
        values.Add(new AFValue((short)5, new AFTime(4.0), AFValueStatus.Good));
        values.Add(new AFValue(true, new AFTime(5.0), AFValueStatus.Good));
        values.Add(new AFValue(false, new AFTime(6.0), AFValueStatus.Good));
        values.Add(new AFValue((uint)7U, new AFTime(7.0), AFValueStatus.Good));
        values.Add(new AFValue((ulong)8UL, new AFTime(8.0), AFValueStatus.Good));
        values.Add(new AFValue((ushort)9, new AFTime(9.0), AFValueStatus.Good));
        values.Add(new AFValue((byte)10, new AFTime(10.0), AFValueStatus.Good));
        values.Add(new AFValue((sbyte)-11, new AFTime(11.0), AFValueStatus.Good));
        values.Add(new AFValue((decimal)12.25m, new AFTime(12.0), AFValueStatus.Good));

        ColumnPackResult packed = ColumnExtractor.ExtractColumns(values);
        double[] expected = new double[]
        {
            1.5, 2.5, -3.0, 4.0, 5.0, 1.0, 0.0, 7.0, 8.0, 9.0, 10.0, -11.0, 12.25
        };
        for (int i = 0; i < expected.Length; i++)
        {
            double actual = BitConverter.ToDouble(packed.ValuesBytes, i * 8);
            Assert(actual == expected[i], "numeric[" + i + "] = " + actual);
            Assert(packed.FlagsBytes[i] == 4, "flag numeric[" + i + "]");
        }
    }

    private static void TestErrorCases()
    {
        AssertThrows<ArgumentNullException>(
            delegate { ColumnExtractor.ExtractColumns(null); },
            "null AFValues");

        AFValues withNull = new AFValues();
        withNull.Add(null);
        AssertThrows<ArgumentException>(
            delegate { ColumnExtractor.ExtractColumns(withNull); },
            "null AFValue element");

        AFValues withNanTs = new AFValues();
        withNanTs.Add(new AFValue(1.0, new AFTime(double.NaN), AFValueStatus.Good));
        AssertThrows<ArgumentOutOfRangeException>(
            delegate { ColumnExtractor.ExtractColumns(withNanTs); },
            "NaN timestamp");

        AFValues withOutOfRangeTs = new AFValues();
        withOutOfRangeTs.Add(new AFValue(1.0, new AFTime(253402300800.0), AFValueStatus.Good));
        AssertThrows<ArgumentOutOfRangeException>(
            delegate { ColumnExtractor.ExtractColumns(withOutOfRangeTs); },
            "timestamp > 9999");

        AFValues withNegStatus = new AFValues();
        withNegStatus.Add(new AFValue(1.0, new AFTime(0.0), (AFValueStatus)(-1)));
        AssertThrows<ArgumentOutOfRangeException>(
            delegate { ColumnExtractor.ExtractColumns(withNegStatus); },
            "negative status");
    }

    private static void Benchmark100k()
    {
        const int n = 100000;
        AFValues values = new AFValues();
        for (int i = 0; i < n; i++)
        {
            values.Add(new AFValue(i * 0.5, new AFTime(1735689600.0 + i), AFValueStatus.Good));
        }

        // ウォームアップ
        ColumnExtractor.ExtractColumns(values);

        double minMs = double.MaxValue;
        for (int r = 0; r < 7; r++)
        {
            Stopwatch sw = Stopwatch.StartNew();
            ColumnPackResult res = ColumnExtractor.ExtractColumns(values);
            sw.Stop();
            Assert(res.Count == n, "bench count");
            if (sw.Elapsed.TotalMilliseconds < minMs)
            {
                minMs = sw.Elapsed.TotalMilliseconds;
            }
        }
        Console.WriteLine(string.Format("C# ExtractColumns (100k): {0:F2} ms", minMs));
    }
}
