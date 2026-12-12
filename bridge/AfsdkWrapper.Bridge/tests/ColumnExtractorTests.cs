using System;
using System.Collections.Generic;
using System.Diagnostics;
using System.Reflection;
using System.Runtime.InteropServices;
using System.Threading;
using AfsdkWrapper.Bridge;
using OSIsoft.AF.Asset;
using OSIsoft.AF.Data;
using OSIsoft.AF.PI;
using OSIsoft.AF.Time;

internal static class ColumnExtractorTests
{
    private static int Main()
    {
        TestMixedNumericAndNonNumeric();
        TestEvenRoundingAndBoundaryTimestamps();
        TestEmptyValues();
        TestAllNumericTypes();
        TestLargeSingleTagExceedsScratchChunk();
        TestColumnPackCopyTo();
        TestErrorCases();
        TestBatchStreamMixedErrorsAndLimits();
        TestBatchCopyTo();
        TestParallelTagBucketsAndConcurrencyBound();
        TestParallelMultiWindowStrictOrderingAndBackpressure();
        TestParallelInterpolatedAndPlot();
        TestParallelErrorPropagationAndPagingError();
        TestParallelEarlyDisposeCancellation();
        TestParallelValidationAndEmptyPoints();
        TestSummariesBatchStream();
        TestSummaryBatchStream();
        TestParallelSummariesAndSummary();
        TestParallelByCountAndAtTimes();
        TestErrorTagCountsAsOneItem();
        TestParallelUsesDistinctPointListInstances();
        TestParallelWindowTransitionStressNoUseAfterDispose();
        TestBatchAccumulatorReleasesOversizedBuffer();
        TestOperationTimeoutBoundsAndSubMillisecond();
        TestParallelCancellationChecksBeforeMoveNext();
        TestSummaryPartialErrorPointNameFallback();
        TestBatchCopyToValidatesAllPointersBeforeCopying();
        Benchmark100kAndParallel();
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
        values.Add(new AFValue(1.0, new AFTime(0.0000005), AFValueStatus.Good));
        values.Add(new AFValue(1.0, new AFTime(0.0000015), AFValueStatus.Good));
        values.Add(new AFValue(1.0, new AFTime(-0.0000005), AFValueStatus.Good));
        values.Add(new AFValue(1.0, new AFTime(-0.0000015), AFValueStatus.Good));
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
        // Count == 0 ではポインタ 0 で安全に終了する
        packed.CopyTo(0L, 0L, 0L, 0L);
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

    private static void TestLargeSingleTagExceedsScratchChunk()
    {
        // ScratchChunkLength (1024) の整数倍でない件数（2505 件）で境界の欠落・ずれがないことを検証
        const int n = 2505;
        AFValues values = new AFValues();
        for (int i = 0; i < n; i++)
        {
            values.Add(new AFValue(i * 1.25, new AFTime(1000.0 + i), AFValueStatus.Good));
        }
        ColumnPackResult packed = ColumnExtractor.ExtractColumns(values);
        Assert(packed.Count == n, "chunked count");
        for (int i = 0; i < n; i++)
        {
            long ts = BitConverter.ToInt64(packed.TimestampsUsBytes, i * 8);
            double v = BitConverter.ToDouble(packed.ValuesBytes, i * 8);
            Assert(ts == (1000L + i) * 1000000L, "chunked ts[" + i + "]");
            Assert(v == i * 1.25, "chunked val[" + i + "]");
            Assert(packed.QualitiesBytes[i] == 2, "chunked q[" + i + "]");
            Assert(packed.FlagsBytes[i] == 4, "chunked f[" + i + "]");
        }
    }

    private static void TestColumnPackCopyTo()
    {
        AFValues values = new AFValues();
        values.Add(new AFValue(10.5, new AFTime(1.0), AFValueStatus.Good));
        values.Add(new AFValue("bad", new AFTime(2.0), AFValueStatus.Bad));
        ColumnPackResult packed = ColumnExtractor.ExtractColumns(values);

        AssertThrows<ArgumentException>(
            delegate { packed.CopyTo(0L, 1L, 1L, 1L); },
            "CopyTo zero pointer");

        IntPtr tsPtr = Marshal.AllocHGlobal(packed.TimestampsUsBytes.Length);
        IntPtr valPtr = Marshal.AllocHGlobal(packed.ValuesBytes.Length);
        IntPtr qPtr = Marshal.AllocHGlobal(packed.QualitiesBytes.Length);
        IntPtr fPtr = Marshal.AllocHGlobal(packed.FlagsBytes.Length);
        try
        {
            packed.CopyTo(tsPtr.ToInt64(), valPtr.ToInt64(), qPtr.ToInt64(), fPtr.ToInt64());
            byte[] tsOut = new byte[packed.TimestampsUsBytes.Length];
            byte[] valOut = new byte[packed.ValuesBytes.Length];
            byte[] qOut = new byte[packed.QualitiesBytes.Length];
            byte[] fOut = new byte[packed.FlagsBytes.Length];
            Marshal.Copy(tsPtr, tsOut, 0, tsOut.Length);
            Marshal.Copy(valPtr, valOut, 0, valOut.Length);
            Marshal.Copy(qPtr, qOut, 0, qOut.Length);
            Marshal.Copy(fPtr, fOut, 0, fOut.Length);

            AssertBytesEqual(packed.TimestampsUsBytes, tsOut, "CopyTo ts");
            AssertBytesEqual(packed.ValuesBytes, valOut, "CopyTo val");
            AssertBytesEqual(packed.QualitiesBytes, qOut, "CopyTo q");
            AssertBytesEqual(packed.FlagsBytes, fOut, "CopyTo f");
        }
        finally
        {
            Marshal.FreeHGlobal(tsPtr);
            Marshal.FreeHGlobal(valPtr);
            Marshal.FreeHGlobal(qPtr);
            Marshal.FreeHGlobal(fPtr);
        }
    }

    private static void AssertBytesEqual(byte[] expected, byte[] actual, string label)
    {
        Assert(expected.Length == actual.Length, label + " len");
        for (int i = 0; i < expected.Length; i++)
        {
            Assert(expected[i] == actual[i], label + "[" + i + "]");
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

    private static AFValues MakePointValues(string name, params double[] vals)
    {
        PIPoint p = new PIPoint(name);
        AFValues list = new AFValues();
        list.PIPoint = p;
        for (int i = 0; i < vals.Length; i++)
        {
            list.Add(new AFValue(vals[i], new AFTime(100.0 + i), AFValueStatus.Good));
        }
        return list;
    }

    private static void TestBatchStreamMixedErrorsAndLimits()
    {
        PIPoint errPoint = new PIPoint("Plant.Broken");
        AFValues errVals = new AFValues();
        errVals.PIPoint = errPoint;
        errVals.Add(new AFValue(new PIException("bad filter"), new AFTime(0.0), AFValueStatus.Bad));

        List<AFValues> stream = new List<AFValues>();
        stream.Add(MakePointValues("Empty1"));
        stream.Add(MakePointValues("TagA", 1.0, 2.0));
        stream.Add(errVals);
        // 次のタグは 4 件 → maxEvents=3 を超えるため直前でフラッシュされ、単体バッチになる
        stream.Add(MakePointValues("BigTag", 10.0, 20.0, 30.0, 40.0));
        stream.Add(MakePointValues("TagB", 5.0));

        List<BatchColumnPackResult> batches = new List<BatchColumnPackResult>();
        using (BatchColumnReader reader = ColumnExtractor.OpenBatchStream(stream, 10, 3))
        {
            BatchColumnPackResult batch;
            while ((batch = reader.ReadNextBatch()) != null)
            {
                batches.Add(batch);
            }
        }

        Assert(batches.Count == 3, "expected 3 batches, got " + batches.Count);

        // バッチ 0: Empty1 (0 件), TagA (2 件), Broken (エラー)
        BatchColumnPackResult b0 = batches[0];
        Assert(b0.WindowIndex == 0, "b0 windowIndex");
        Assert(b0.TagCount == 2, "b0 tagCount");
        Assert(b0.TotalEventCount == 2, "b0 totalEvents");
        Assert(b0.PointNames[0] == "Empty1" && b0.PointNames[1] == "TagA", "b0 names");
        Assert(BitConverter.ToInt64(b0.OffsetsBytes, 0) == 0L, "b0 off[0]");
        Assert(BitConverter.ToInt64(b0.OffsetsBytes, 8) == 0L, "b0 off[1]");
        Assert(BitConverter.ToInt64(b0.OffsetsBytes, 16) == 2L, "b0 off[2]");
        Assert(b0.ErrorPointNames.Length == 1 && b0.ErrorPointNames[0] == "Plant.Broken", "b0 err name");
        Assert(b0.ErrorMessages.Length == 1 && b0.ErrorMessages[0] == "bad filter", "b0 err msg");
        Assert(b0.EntryKeys.Length == 0, "non-summary batch has no entry keys");

        // バッチ 1: BigTag (4 件、単体で maxEvents=3 を超えるが欠落させず全件返す)
        BatchColumnPackResult b1 = batches[1];
        Assert(b1.TagCount == 1 && b1.PointNames[0] == "BigTag", "b1 BigTag");
        Assert(b1.TotalEventCount == 4, "b1 totalEvents == 4");
        Assert(BitConverter.ToDouble(b1.ValuesBytes, 24) == 40.0, "b1 val[3]");

        // バッチ 2: TagB (1 件)
        BatchColumnPackResult b2 = batches[2];
        Assert(b2.TagCount == 1 && b2.PointNames[0] == "TagB", "b2 TagB");
        Assert(b2.TotalEventCount == 1, "b2 totalEvents == 1");

        // エラーのみのバッチ（OffsetsBytes は 8 バイト = [0L]）
        List<AFValues> errOnly = new List<AFValues>();
        errOnly.Add(errVals);
        using (BatchColumnReader reader = ColumnExtractor.OpenBatchStream(errOnly, 10, 100))
        {
            BatchColumnPackResult eb = reader.ReadNextBatch();
            Assert(eb != null, "error-only batch not null");
            Assert(eb.TagCount == 0 && eb.TotalEventCount == 0, "error-only counts");
            Assert(eb.OffsetsBytes.Length == 8 && BitConverter.ToInt64(eb.OffsetsBytes, 0) == 0L, "error-only offsets");
            Assert(eb.ErrorPointNames.Length == 1 && eb.ErrorPointNames[0] == "Plant.Broken", "error-only name");
            Assert(reader.ReadNextBatch() == null, "error-only EOF");
        }

        // 空ストリームは null
        using (BatchColumnReader reader = ColumnExtractor.OpenBatchStream(new List<AFValues>(), 10, 100))
        {
            Assert(reader.ReadNextBatch() == null, "empty stream EOF");
        }

        // 不正引数・Dispose 後の読み出し
        AssertThrows<ArgumentNullException>(
            delegate { ColumnExtractor.OpenBatchStream(null, 1, 1); },
            "OpenBatchStream null");
        AssertThrows<ArgumentOutOfRangeException>(
            delegate { ColumnExtractor.OpenBatchStream(stream, 0, 1); },
            "OpenBatchStream maxTags=0");
        AssertThrows<ArgumentOutOfRangeException>(
            delegate { ColumnExtractor.OpenBatchStream(stream, 1, 0); },
            "OpenBatchStream maxEvents=0");

        BatchColumnReader disposedReader = ColumnExtractor.OpenBatchStream(stream, 10, 100);
        disposedReader.Dispose();
        AssertThrows<ObjectDisposedException>(
            delegate { disposedReader.ReadNextBatch(); },
            "ReadNextBatch after Dispose");
    }

    private static void TestBatchCopyTo()
    {
        List<AFValues> stream = new List<AFValues>();
        stream.Add(MakePointValues("A", 1.5, 2.5));
        stream.Add(MakePointValues("B", 3.5));

        BatchColumnPackResult batch;
        using (BatchColumnReader reader = ColumnExtractor.OpenBatchStream(stream, 10, 100))
        {
            batch = reader.ReadNextBatch();
        }
        Assert(batch != null, "batch not null");

        AssertThrows<ArgumentException>(
            delegate { batch.CopyTo(0L, 1L, 1L, 1L, 1L); },
            "Batch CopyTo zero offsetsPtr");

        IntPtr offPtr = Marshal.AllocHGlobal(batch.OffsetsBytes.Length);
        IntPtr tsPtr = Marshal.AllocHGlobal(batch.TimestampsUsBytes.Length);
        IntPtr valPtr = Marshal.AllocHGlobal(batch.ValuesBytes.Length);
        IntPtr qPtr = Marshal.AllocHGlobal(batch.QualitiesBytes.Length);
        IntPtr fPtr = Marshal.AllocHGlobal(batch.FlagsBytes.Length);
        try
        {
            batch.CopyTo(
                offPtr.ToInt64(),
                tsPtr.ToInt64(),
                valPtr.ToInt64(),
                qPtr.ToInt64(),
                fPtr.ToInt64());
            byte[] offOut = new byte[batch.OffsetsBytes.Length];
            byte[] tsOut = new byte[batch.TimestampsUsBytes.Length];
            byte[] valOut = new byte[batch.ValuesBytes.Length];
            byte[] qOut = new byte[batch.QualitiesBytes.Length];
            byte[] fOut = new byte[batch.FlagsBytes.Length];
            Marshal.Copy(offPtr, offOut, 0, offOut.Length);
            Marshal.Copy(tsPtr, tsOut, 0, tsOut.Length);
            Marshal.Copy(valPtr, valOut, 0, valOut.Length);
            Marshal.Copy(qPtr, qOut, 0, qOut.Length);
            Marshal.Copy(fPtr, fOut, 0, fOut.Length);

            AssertBytesEqual(batch.OffsetsBytes, offOut, "Batch CopyTo offsets");
            AssertBytesEqual(batch.TimestampsUsBytes, tsOut, "Batch CopyTo ts");
            AssertBytesEqual(batch.ValuesBytes, valOut, "Batch CopyTo val");
            AssertBytesEqual(batch.QualitiesBytes, qOut, "Batch CopyTo q");
            AssertBytesEqual(batch.FlagsBytes, fOut, "Batch CopyTo f");
        }
        finally
        {
            Marshal.FreeHGlobal(offPtr);
            Marshal.FreeHGlobal(tsPtr);
            Marshal.FreeHGlobal(valPtr);
            Marshal.FreeHGlobal(qPtr);
            Marshal.FreeHGlobal(fPtr);
        }
    }

    private static void TestParallelTagBucketsAndConcurrencyBound()
    {
        int active = 0;
        int peak = 0;
        int pagingChecked = 0;

        StubQueryHooks hooks = new StubQueryHooks();
        hooks.RecordedHandler = delegate(PIPointList bucket, AFTimeRange range, PIPagingConfiguration paging)
        {
            if (paging.PageType == PIPageType.EventCount
                && paging.PageSize == 500
                && paging.OperationTimeoutOverride.HasValue
                && Math.Abs(paging.OperationTimeoutOverride.Value.TotalSeconds - 15.0) < 0.001)
            {
                Interlocked.Increment(ref pagingChecked);
            }
            int cur = Interlocked.Increment(ref active);
            while (true)
            {
                int prevPeak = Volatile.Read(ref peak);
                if (cur <= prevPeak || Interlocked.CompareExchange(ref peak, cur, prevPeak) == prevPeak)
                {
                    break;
                }
            }
            try
            {
                Thread.Sleep(25);
                List<AFValues> result = new List<AFValues>();
                for (int i = 0; i < bucket.Count; i++)
                {
                    AFValues v = new AFValues();
                    v.PIPoint = bucket[i];
                    for (int j = 0; j < bucket[i].StubEvents.Count; j++)
                    {
                        v.Add(bucket[i].StubEvents[j]);
                    }
                    result.Add(v);
                }
                return result;
            }
            finally
            {
                Interlocked.Decrement(ref active);
            }
        };

        PIPointList points = new PIPointList();
        for (int t = 0; t < 16; t++)
        {
            PIPoint p = new PIPoint("Tag_" + t.ToString("D2"));
            p.StubHooks = hooks;
            p.StubEvents.Add(new AFValue(t * 10.0, new AFTime(1000.0 + t), AFValueStatus.Good));
            points.Add(p);
        }

        List<AFTimeRange> ranges = new List<AFTimeRange>();
        ranges.Add(new AFTimeRange(new AFTime(0.0), new AFTime(5000.0)));

        HashSet<string> seen = new HashSet<string>();
        using (ParallelBatchReader reader = ParallelBatchFetcher.OpenRecordedParallel(
            points, ranges, AFBoundaryType.Inside, null, false, 0,
            PIPageType.EventCount, 500, 15.0,
            maxConcurrency: 4, queueCapacity: 8, batchMaxTags: 3, batchMaxEvents: 1000))
        {
            BatchColumnPackResult batch;
            while ((batch = reader.ReadNextBatch()) != null)
            {
                Assert(batch.WindowIndex == 0, "single window index == 0");
                for (int i = 0; i < batch.TagCount; i++)
                {
                    Assert(seen.Add(batch.PointNames[i]), "duplicate tag " + batch.PointNames[i]);
                }
            }
        }

        Assert(seen.Count == 16, "all 16 tags retrieved");
        Assert(peak >= 2 && peak <= 4, "peak concurrency expected 2..4, got " + peak);
        Assert(pagingChecked == 4, "all 4 buckets received configured PIPagingConfiguration, got " + pagingChecked);
    }

    private static void TestParallelMultiWindowStrictOrderingAndBackpressure()
    {
        // Window 0 を遅くし、Window 1..5 が先に終わる状況でも厳密に WindowIndex 昇順（0..5）で返ることを検証
        int inFlight = 0;
        int maxInFlight = 0;
        StubQueryHooks hooks = new StubQueryHooks();
        hooks.RecordedHandler = delegate(PIPointList bucket, AFTimeRange range, PIPagingConfiguration paging)
        {
            int cur = Interlocked.Increment(ref inFlight);
            while (true)
            {
                int prev = Volatile.Read(ref maxInFlight);
                if (cur <= prev || Interlocked.CompareExchange(ref maxInFlight, cur, prev) == prev)
                {
                    break;
                }
            }
            try
            {
                int wIdx = (int)(range.StartTime.UtcSeconds / 100.0);
                // 偶数窓を意図的に遅らせる
                Thread.Sleep(wIdx % 2 == 0 ? 35 : 5);
                List<AFValues> result = new List<AFValues>();
                for (int i = 0; i < bucket.Count; i++)
                {
                    AFValues v = new AFValues();
                    v.PIPoint = bucket[i];
                    v.Add(new AFValue(wIdx * 100.0 + i, new AFTime(range.StartTime.UtcSeconds + 1.0), AFValueStatus.Good));
                    result.Add(v);
                }
                return result;
            }
            finally
            {
                Interlocked.Decrement(ref inFlight);
            }
        };

        PIPointList points = new PIPointList();
        for (int t = 0; t < 4; t++)
        {
            PIPoint p = new PIPoint("WTag_" + t);
            p.StubHooks = hooks;
            points.Add(p);
        }

        List<AFTimeRange> ranges = new List<AFTimeRange>();
        for (int w = 0; w < 6; w++)
        {
            ranges.Add(new AFTimeRange(new AFTime(w * 100.0), new AFTime((w + 1) * 100.0)));
        }

        int lastWindow = -1;
        int totalTags = 0;
        // queueCapacity=3 で狭いキューバックプレッシャー下でもデッドロックしないことを検証
        using (ParallelBatchReader reader = ParallelBatchFetcher.OpenRecordedParallel(
            points, ranges, AFBoundaryType.Inside, null, false, 0,
            PIPageType.TagCount, 100, 0.0,
            maxConcurrency: 3, queueCapacity: 3, batchMaxTags: 2, batchMaxEvents: 1000))
        {
            BatchColumnPackResult batch;
            while ((batch = reader.ReadNextBatch()) != null)
            {
                Assert(batch.WindowIndex >= lastWindow,
                    "window order violated: " + batch.WindowIndex + " < " + lastWindow);
                lastWindow = batch.WindowIndex;
                totalTags += batch.TagCount;
            }
        }
        Assert(lastWindow == 5, "last window == 5");
        Assert(totalTags == 24, "6 windows * 4 tags == 24");
        Assert(maxInFlight <= 3, "concurrency capped at 3, got " + maxInFlight);
    }

    private static void TestParallelInterpolatedAndPlot()
    {
        PIPointList points = new PIPointList();
        for (int t = 0; t < 6; t++)
        {
            PIPoint p = new PIPoint("P_" + t);
            p.StubEvents.Add(new AFValue(t + 1.0, new AFTime(10.0), AFValueStatus.Good));
            p.StubEvents.Add(new AFValue(t + 2.0, new AFTime(20.0), AFValueStatus.Good));
            points.Add(p);
        }
        List<AFTimeRange> ranges = new List<AFTimeRange>();
        ranges.Add(new AFTimeRange(new AFTime(0.0), new AFTime(30.0)));

        int interpEvents = 0;
        using (ParallelBatchReader reader = ParallelBatchFetcher.OpenInterpolatedParallel(
            points, ranges, new AFTimeSpan(10.0), null, false,
            PIPageType.TagCount, 100, 0.0, 3, 6, 4, 1000))
        {
            BatchColumnPackResult batch;
            while ((batch = reader.ReadNextBatch()) != null)
            {
                interpEvents += batch.TotalEventCount;
            }
        }
        Assert(interpEvents == 12, "interp events == 12");

        int plotEvents = 0;
        using (ParallelBatchReader reader = ParallelBatchFetcher.OpenPlotParallel(
            points, ranges, 50,
            PIPageType.TagCount, 100, 0.0, 3, 6, 4, 1000))
        {
            BatchColumnPackResult batch;
            while ((batch = reader.ReadNextBatch()) != null)
            {
                plotEvents += batch.TotalEventCount;
            }
        }
        Assert(plotEvents == 12, "plot events == 12");
    }

    private static void TestParallelErrorPropagationAndPagingError()
    {
        // 1. OperationCanceledException + paging.Error (単一 PIException) → PIException をそのまま再送出
        StubQueryHooks piErrHooks = new StubQueryHooks();
        piErrHooks.RecordedHandler = delegate(PIPointList bucket, AFTimeRange range, PIPagingConfiguration paging)
        {
            PIPointList.SetPagingError(paging, new PIException("[-11091] ArcMaxCollect"));
            throw new OperationCanceledException("canceled by paging");
        };
        PIPointList pts1 = new PIPointList();
        PIPoint p1 = new PIPoint("ErrTag1");
        p1.StubHooks = piErrHooks;
        pts1.Add(p1);
        List<AFTimeRange> ranges = new List<AFTimeRange>();
        ranges.Add(new AFTimeRange(new AFTime(0.0), new AFTime(10.0)));

        AssertThrows<PIException>(delegate
        {
            using (ParallelBatchReader reader = ParallelBatchFetcher.OpenRecordedParallel(
                pts1, ranges, AFBoundaryType.Inside, null, false, 0,
                PIPageType.TagCount, 100, 0.0, 2, 4, 10, 100))
            {
                while (reader.ReadNextBatch() != null)
                {
                }
            }
        }, "PIException extracted from paging.Error");

        // 2. OperationCanceledException + paging.Error (単一内部の AggregateException) → 内部例外を展開
        StubQueryHooks singleAggHooks = new StubQueryHooks();
        singleAggHooks.RecordedHandler = delegate(PIPointList bucket, AFTimeRange range, PIPagingConfiguration paging)
        {
            PIPointList.SetPagingError(paging, new AggregateException(new ArgumentException("bad expr")));
            throw new OperationCanceledException("canceled");
        };
        PIPointList pts2 = new PIPointList();
        PIPoint p2 = new PIPoint("ErrTag2");
        p2.StubHooks = singleAggHooks;
        pts2.Add(p2);

        AssertThrows<ArgumentException>(delegate
        {
            using (ParallelBatchReader reader = ParallelBatchFetcher.OpenRecordedParallel(
                pts2, ranges, AFBoundaryType.Inside, null, false, 0,
                PIPageType.TagCount, 100, 0.0, 2, 4, 10, 100))
            {
                while (reader.ReadNextBatch() != null)
                {
                }
            }
        }, "single AggregateException unwrapped");

        // 3. OperationCanceledException + 複数内部の AggregateException → AggregateException を平坦化して再送出
        StubQueryHooks multiAggHooks = new StubQueryHooks();
        multiAggHooks.RecordedHandler = delegate(PIPointList bucket, AFTimeRange range, PIPagingConfiguration paging)
        {
            PIPointList.SetPagingError(
                paging,
                new AggregateException(new PIException("e1"), new PIException("e2")));
            throw new OperationCanceledException("canceled");
        };
        PIPointList pts3 = new PIPointList();
        PIPoint p3 = new PIPoint("ErrTag3");
        p3.StubHooks = multiAggHooks;
        pts3.Add(p3);

        AssertThrows<AggregateException>(delegate
        {
            using (ParallelBatchReader reader = ParallelBatchFetcher.OpenRecordedParallel(
                pts3, ranges, AFBoundaryType.Inside, null, false, 0,
                PIPageType.TagCount, 100, 0.0, 2, 4, 10, 100))
            {
                while (reader.ReadNextBatch() != null)
                {
                }
            }
        }, "multi AggregateException preserved");
    }

    private static void TestParallelEarlyDisposeCancellation()
    {
        // 大量バッチが生成される途中で 1 バッチだけ読んで Dispose() してもハングしないことを検証
        StubQueryHooks hooks = new StubQueryHooks();
        hooks.RecordedHandler = delegate(PIPointList bucket, AFTimeRange range, PIPagingConfiguration paging)
        {
            return InfiniteStream(bucket);
        };
        PIPointList points = new PIPointList();
        for (int t = 0; t < 4; t++)
        {
            PIPoint p = new PIPoint("Cancel_" + t);
            p.StubHooks = hooks;
            points.Add(p);
        }
        List<AFTimeRange> ranges = new List<AFTimeRange>();
        for (int w = 0; w < 10; w++)
        {
            ranges.Add(new AFTimeRange(new AFTime(w * 10.0), new AFTime((w + 1) * 10.0)));
        }

        Stopwatch sw = Stopwatch.StartNew();
        using (ParallelBatchReader reader = ParallelBatchFetcher.OpenRecordedParallel(
            points, ranges, AFBoundaryType.Inside, null, false, 0,
            PIPageType.TagCount, 100, 0.0, 4, 2, 1, 10))
        {
            BatchColumnPackResult first = reader.ReadNextBatch();
            Assert(first != null && first.TagCount == 1, "first batch before early dispose");
        }
        sw.Stop();
        Assert(sw.ElapsedMilliseconds < 5000, "early Dispose must finish promptly, took " + sw.ElapsedMilliseconds + "ms");
    }

    private static IEnumerable<AFValues> InfiniteStream(PIPointList bucket)
    {
        int n = 0;
        while (n < 100000)
        {
            AFValues v = new AFValues();
            v.PIPoint = bucket[0];
            v.Add(new AFValue(n, new AFTime(1.0), AFValueStatus.Good));
            yield return v;
            n++;
        }
    }

    private static void TestParallelValidationAndEmptyPoints()
    {
        PIPointList empty = new PIPointList();
        List<AFTimeRange> ranges = new List<AFTimeRange>();
        ranges.Add(new AFTimeRange(new AFTime(0.0), new AFTime(10.0)));

        using (ParallelBatchReader reader = ParallelBatchFetcher.OpenRecordedParallel(
            empty, ranges, AFBoundaryType.Inside, null, false, 0,
            PIPageType.TagCount, 100, 0.0, 4, 8, 10, 1000))
        {
            Assert(reader.ReadNextBatch() == null, "empty PIPointList returns null");
        }

        AssertThrows<ArgumentOutOfRangeException>(delegate
        {
            ParallelBatchFetcher.OpenRecordedParallel(
                empty, ranges, AFBoundaryType.Inside, null, false, 0,
                PIPageType.TagCount, 100, 0.0, 0, 8, 10, 1000);
        }, "maxConcurrency=0");

        AssertThrows<ArgumentOutOfRangeException>(delegate
        {
            ParallelBatchFetcher.OpenRecordedParallel(
                empty, ranges, AFBoundaryType.Inside, null, false, 0,
                PIPageType.TagCount, 100, 0.0, 65, 8, 10, 1000);
        }, "maxConcurrency > 64");

        AssertThrows<ArgumentOutOfRangeException>(delegate
        {
            ParallelBatchFetcher.OpenPlotParallel(
                empty, ranges, 0, PIPageType.TagCount, 100, 0.0, 2, 4, 10, 1000);
        }, "plot intervals=0");

        AssertThrows<ArgumentException>(delegate
        {
            ParallelBatchFetcher.OpenRecordedParallel(
                empty, new List<AFTimeRange>(), AFBoundaryType.Inside, null, false, 0,
                PIPageType.TagCount, 100, 0.0, 2, 4, 10, 1000);
        }, "empty timeRanges");
    }

    private static AFValues MakeSummaryValues(PIPoint point, double start, params double[] vals)
    {
        AFValues list = new AFValues();
        list.PIPoint = point;
        for (int i = 0; i < vals.Length; i++)
        {
            list.Add(new AFValue(vals[i], new AFTime(start + i * 10.0), AFValueStatus.Good));
        }
        return list;
    }

    private static long Offset(BatchColumnPackResult batch, int index)
    {
        return BitConverter.ToInt64(batch.OffsetsBytes, index * 8);
    }

    private static void TestSummariesBatchStream()
    {
        PIPoint a = new PIPoint("SumA");
        PIPoint broken = new PIPoint("SumBroken");
        PIPoint b = new PIPoint("SumB");

        List<IDictionary<AFSummaryTypes, AFValues>> stream = new List<IDictionary<AFSummaryTypes, AFValues>>();
        Dictionary<AFSummaryTypes, AFValues> first = new Dictionary<AFSummaryTypes, AFValues>();
        first.Add(AFSummaryTypes.Maximum, MakeSummaryValues(a, 0.0, 5.0, 6.0, 7.0));
        first.Add(AFSummaryTypes.Average, MakeSummaryValues(a, 0.0, 1.0, 2.0, 3.0));
        stream.Add(first);

        // エラーは要求した各種別にエラーの値が入る（Data Call Error Handling）。タグ 1 件のエラーにする
        Dictionary<AFSummaryTypes, AFValues> error = new Dictionary<AFSummaryTypes, AFValues>();
        foreach (AFSummaryTypes type in new AFSummaryTypes[] { AFSummaryTypes.Maximum, AFSummaryTypes.Average })
        {
            AFValues errVals = new AFValues();
            errVals.PIPoint = broken;
            errVals.Add(new AFValue(new PIException("[-11059] No Good Data"), new AFTime(0.0), AFValueStatus.Bad));
            error.Add(type, errVals);
        }
        stream.Add(error);

        Dictionary<AFSummaryTypes, AFValues> second = new Dictionary<AFSummaryTypes, AFValues>();
        second.Add(AFSummaryTypes.Maximum, MakeSummaryValues(b, 0.0, 9.0));
        second.Add(AFSummaryTypes.Average, MakeSummaryValues(b, 0.0));
        stream.Add(second);

        List<BatchColumnPackResult> batches = new List<BatchColumnPackResult>();
        using (BatchColumnReader reader = ColumnExtractor.OpenSummariesBatchStream(stream, 2, 1000))
        {
            BatchColumnPackResult batch;
            while ((batch = reader.ReadNextBatch()) != null)
            {
                batches.Add(batch);
            }
        }

        // タグ数の上限 2 は 1 タグの結果（種別の数だけのエントリー）を 1 件として数える
        Assert(batches.Count == 2, "summaries batches == 2, got " + batches.Count);
        BatchColumnPackResult b0 = batches[0];
        Assert(b0.TagCount == 2, "summaries b0 entries == 2");
        Assert(b0.PointNames[0] == "SumA" && b0.PointNames[1] == "SumA", "summaries b0 names");
        Assert(b0.EntryKeys.Length == 2 && b0.EntryKeys[0] == 8 && b0.EntryKeys[1] == 2, "summaries b0 keys");
        Assert(Offset(b0, 0) == 0 && Offset(b0, 1) == 3 && Offset(b0, 2) == 6, "summaries b0 offsets");
        Assert(BitConverter.ToDouble(b0.ValuesBytes, 3 * 8) == 1.0, "summaries b0 average[0]");
        Assert(b0.ErrorPointNames.Length == 1 && b0.ErrorPointNames[0] == "SumBroken", "summaries b0 error");
        Assert(b0.ErrorMessages[0] == "[-11059] No Good Data", "summaries b0 error message");

        BatchColumnPackResult b1 = batches[1];
        Assert(b1.TagCount == 2 && b1.PointNames[0] == "SumB", "summaries b1 names");
        Assert(b1.EntryKeys[0] == 8 && b1.EntryKeys[1] == 2, "summaries b1 keys");
        Assert(Offset(b1, 1) == 1 && Offset(b1, 2) == 1, "summaries b1 offsets (empty average)");

        // 1 タグの結果がイベント数の上限を超えても分けずに 1 つのバッチで返す
        int big = 0;
        using (BatchColumnReader reader = ColumnExtractor.OpenSummariesBatchStream(stream, 10, 2))
        {
            BatchColumnPackResult batch;
            while ((batch = reader.ReadNextBatch()) != null)
            {
                if (batch.TagCount > 0 && batch.PointNames[0] == "SumA")
                {
                    Assert(batch.TagCount == 2 && batch.TotalEventCount == 6, "big summaries kept whole");
                    big++;
                }
            }
        }
        Assert(big == 1, "big summaries batch once");

        List<IDictionary<AFSummaryTypes, AFValues>> empty = new List<IDictionary<AFSummaryTypes, AFValues>>();
        empty.Add(new Dictionary<AFSummaryTypes, AFValues>());
        AssertThrows<ArgumentException>(delegate
        {
            using (BatchColumnReader reader = ColumnExtractor.OpenSummariesBatchStream(empty, 10, 10))
            {
                reader.ReadNextBatch();
            }
        }, "empty summaries dictionary");
        AssertThrows<ArgumentNullException>(
            delegate { ColumnExtractor.OpenSummariesBatchStream(null, 1, 1); },
            "OpenSummariesBatchStream null");
    }

    private static void TestSummaryBatchStream()
    {
        PIPoint a = new PIPoint("OneA");
        PIPoint broken = new PIPoint("OneBroken");
        List<IDictionary<AFSummaryTypes, AFValue>> stream = new List<IDictionary<AFSummaryTypes, AFValue>>();

        Dictionary<AFSummaryTypes, AFValue> first = new Dictionary<AFSummaryTypes, AFValue>();
        AFValue count = new AFValue(42, new AFTime(0.0), AFValueStatus.Good);
        count.PIPoint = a;
        AFValue minimum = new AFValue(-1.5, new AFTime(30.0), AFValueStatus.Good);
        minimum.PIPoint = a;
        first.Add(AFSummaryTypes.Count, count);
        first.Add(AFSummaryTypes.Minimum, minimum);
        stream.Add(first);

        Dictionary<AFSummaryTypes, AFValue> error = new Dictionary<AFSummaryTypes, AFValue>();
        AFValue errCount = new AFValue(new PIException("point removed"), new AFTime(0.0), AFValueStatus.Bad);
        errCount.PIPoint = broken;
        AFValue errMin = new AFValue(new PIException("point removed"), new AFTime(0.0), AFValueStatus.Bad);
        errMin.PIPoint = broken;
        error.Add(AFSummaryTypes.Count, errCount);
        error.Add(AFSummaryTypes.Minimum, errMin);
        stream.Add(error);

        using (BatchColumnReader reader = ColumnExtractor.OpenSummaryBatchStream(stream, 10, 100))
        {
            BatchColumnPackResult batch = reader.ReadNextBatch();
            Assert(batch != null && reader.ReadNextBatch() == null, "summary single batch");
            Assert(batch.TagCount == 2 && batch.TotalEventCount == 2, "summary entries");
            Assert(batch.EntryKeys[0] == 128 && batch.EntryKeys[1] == 4, "summary keys");
            Assert(Offset(batch, 1) == 1 && Offset(batch, 2) == 2, "summary offsets");
            Assert(BitConverter.ToInt64(batch.TimestampsUsBytes, 8) == 30000000L, "summary min time");
            Assert(BitConverter.ToDouble(batch.ValuesBytes, 0) == 42.0, "summary count value");
            Assert(batch.ErrorPointNames.Length == 1 && batch.ErrorPointNames[0] == "OneBroken", "summary error");
        }
    }

    private static void TestParallelSummariesAndSummary()
    {
        PIPointList points = new PIPointList();
        for (int t = 0; t < 5; t++)
        {
            points.Add(new PIPoint("S_" + t));
        }
        points[3].StubPointError = new PIException("summary failed");

        List<AFTimeRange> ranges = new List<AFTimeRange>();
        for (int w = 0; w < 4; w++)
        {
            ranges.Add(new AFTimeRange(new AFTime(w * 60.0), new AFTime((w + 1) * 60.0)));
        }

        int lastWindow = -1;
        int entries = 0;
        int errors = 0;
        Dictionary<string, int> eventsByTag = new Dictionary<string, int>();
        using (ParallelBatchReader reader = ParallelBatchFetcher.OpenSummariesParallel(
            points, ranges, new AFTimeSpan(20.0),
            AFSummaryTypes.Average | AFSummaryTypes.Maximum,
            AFCalculationBasis.TimeWeighted, AFTimestampCalculation.Auto,
            PIPageType.TagCount, 100, 0.0, 4, 4, 2, 1000))
        {
            BatchColumnPackResult batch;
            while ((batch = reader.ReadNextBatch()) != null)
            {
                Assert(batch.WindowIndex >= lastWindow, "summaries window order");
                lastWindow = batch.WindowIndex;
                Assert(batch.EntryKeys.Length == batch.TagCount, "summaries keys per entry");
                for (int i = 0; i < batch.TagCount; i++)
                {
                    Assert(batch.EntryKeys[i] == (i % 2 == 0 ? 2 : 8), "summaries key order");
                    long count = Offset(batch, i + 1) - Offset(batch, i);
                    Assert(count == 3, "3 intervals per window");
                    long firstTs = BitConverter.ToInt64(batch.TimestampsUsBytes, (int)Offset(batch, i) * 8);
                    Assert(firstTs == batch.WindowIndex * 60000000L, "interval start of window");
                    int seen;
                    eventsByTag.TryGetValue(batch.PointNames[i], out seen);
                    eventsByTag[batch.PointNames[i]] = seen + (int)count;
                }
                entries += batch.TagCount;
                errors += batch.ErrorPointNames.Length;
            }
        }
        Assert(lastWindow == 3, "summaries last window");
        Assert(entries == 4 * 4 * 2, "summaries entries == windows * tags * types");
        Assert(errors == 4, "summaries one error per window");
        Assert(eventsByTag["S_0"] == 24 && !eventsByTag.ContainsKey("S_3"), "summaries per tag events");

        int summaryEntries = 0;
        using (ParallelBatchReader reader = ParallelBatchFetcher.OpenSummaryParallel(
            points, new AFTimeRange(new AFTime(0.0), new AFTime(100.0)),
            AFSummaryTypes.Count | AFSummaryTypes.PercentGood,
            AFCalculationBasis.EventWeighted, AFTimestampCalculation.Auto,
            PIPageType.TagCount, 100, 0.0, 3, 4, 10, 1000))
        {
            BatchColumnPackResult batch;
            while ((batch = reader.ReadNextBatch()) != null)
            {
                Assert(batch.WindowIndex == 0, "summary single window");
                for (int i = 0; i < batch.TagCount; i++)
                {
                    Assert(Offset(batch, i + 1) - Offset(batch, i) == 1, "summary one event per entry");
                    Assert(batch.EntryKeys[i] == (i % 2 == 0 ? 128 : 8192), "summary key order");
                }
                summaryEntries += batch.TagCount;
            }
        }
        Assert(summaryEntries == 8, "summary entries == 4 tags * 2 types");
    }

    private static void TestParallelByCountAndAtTimes()
    {
        PIPointList points = new PIPointList();
        for (int t = 0; t < 3; t++)
        {
            PIPoint p = new PIPoint("C_" + t);
            for (int k = 0; k < 10; k++)
            {
                p.StubEvents.Add(new AFValue(t * 100.0 + k, new AFTime(k * 10.0), AFValueStatus.Good));
            }
            points.Add(p);
        }

        int byCountEvents = 0;
        using (ParallelBatchReader reader = ParallelBatchFetcher.OpenRecordedByCountParallel(
            points, new AFTime(25.0), 4, true, AFBoundaryType.Inside, null, false,
            PIPageType.TagCount, 100, 0.0, 3, 4, 10, 1000))
        {
            BatchColumnPackResult batch;
            while ((batch = reader.ReadNextBatch()) != null)
            {
                Assert(batch.EntryKeys.Length == 0, "by count has no entry keys");
                for (int i = 0; i < batch.TagCount; i++)
                {
                    long firstTs = BitConverter.ToInt64(batch.TimestampsUsBytes, (int)Offset(batch, i) * 8);
                    Assert(firstTs == 30000000L, "by count starts after start time");
                }
                byCountEvents += batch.TotalEventCount;
            }
        }
        Assert(byCountEvents == 12, "by count events == 3 tags * 4");

        int byCountInterp = 0;
        using (ParallelBatchReader reader = ParallelBatchFetcher.OpenInterpolatedByCountParallel(
            points, new AFTimeRange(new AFTime(0.0), new AFTime(90.0)), 5, null, false,
            PIPageType.TagCount, 100, 0.0, 2, 4, 10, 1000))
        {
            BatchColumnPackResult batch;
            while ((batch = reader.ReadNextBatch()) != null)
            {
                byCountInterp += batch.TotalEventCount;
            }
        }
        Assert(byCountInterp == 15, "interpolated by count events == 3 tags * 5");

        // 7 個の時刻を 3 個ずつ（3 つの部分）に分け、部分の順に返す
        List<AFTime> times = new List<AFTime>();
        for (int k = 0; k < 7; k++)
        {
            times.Add(new AFTime(k * 5.0));
        }
        Dictionary<string, List<long>> timesByTag = new Dictionary<string, List<long>>();
        int lastWindow = -1;
        using (ParallelBatchReader reader = ParallelBatchFetcher.OpenInterpolatedAtTimesParallel(
            points, times, 3, null, false,
            PIPageType.TagCount, 100, 0.0, 4, 4, 10, 1000))
        {
            BatchColumnPackResult batch;
            while ((batch = reader.ReadNextBatch()) != null)
            {
                Assert(batch.WindowIndex >= lastWindow, "at times chunk order");
                lastWindow = batch.WindowIndex;
                for (int i = 0; i < batch.TagCount; i++)
                {
                    List<long> list;
                    if (!timesByTag.TryGetValue(batch.PointNames[i], out list))
                    {
                        list = new List<long>();
                        timesByTag[batch.PointNames[i]] = list;
                    }
                    for (long e = Offset(batch, i); e < Offset(batch, i + 1); e++)
                    {
                        list.Add(BitConverter.ToInt64(batch.TimestampsUsBytes, (int)e * 8));
                    }
                }
            }
        }
        Assert(lastWindow == 2, "at times 3 chunks");
        foreach (KeyValuePair<string, List<long>> pair in timesByTag)
        {
            Assert(pair.Value.Count == 7, "at times all times for " + pair.Key);
            for (int k = 0; k < 7; k++)
            {
                Assert(pair.Value[k] == k * 5000000L, "at times order for " + pair.Key);
            }
        }

        // timesPerChunk が時刻の数以上なら 1 つの部分（分割しない要求と同じ）
        int singleChunkBatches = 0;
        using (ParallelBatchReader reader = ParallelBatchFetcher.OpenInterpolatedAtTimesParallel(
            points, times, int.MaxValue, null, false,
            PIPageType.TagCount, 100, 0.0, 2, 4, 10, 1000))
        {
            BatchColumnPackResult batch;
            while ((batch = reader.ReadNextBatch()) != null)
            {
                Assert(batch.WindowIndex == 0, "at times single chunk window");
                Assert(batch.TotalEventCount == batch.TagCount * 7, "at times single chunk events");
                singleChunkBatches++;
            }
        }
        Assert(singleChunkBatches >= 1, "at times single chunk batches");

        AssertThrows<ArgumentOutOfRangeException>(delegate
        {
            ParallelBatchFetcher.OpenRecordedByCountParallel(
                points, new AFTime(0.0), 0, true, AFBoundaryType.Inside, null, false,
                PIPageType.TagCount, 100, 0.0, 2, 4, 10, 1000);
        }, "by count count=0");
        AssertThrows<ArgumentOutOfRangeException>(delegate
        {
            ParallelBatchFetcher.OpenInterpolatedByCountParallel(
                points, new AFTimeRange(new AFTime(0.0), new AFTime(1.0)), 0, null, false,
                PIPageType.TagCount, 100, 0.0, 2, 4, 10, 1000);
        }, "interpolated by count numberOfValues=0");
        AssertThrows<ArgumentOutOfRangeException>(delegate
        {
            ParallelBatchFetcher.OpenInterpolatedAtTimesParallel(
                points, times, 0, null, false, PIPageType.TagCount, 100, 0.0, 2, 4, 10, 1000);
        }, "at times timesPerChunk=0");
        AssertThrows<ArgumentException>(delegate
        {
            ParallelBatchFetcher.OpenInterpolatedAtTimesParallel(
                points, new List<AFTime>(), 3, null, false, PIPageType.TagCount, 100, 0.0, 2, 4, 10, 1000);
        }, "at times empty times");
    }

    private static void TestErrorTagCountsAsOneItem()
    {
        PIPoint err1 = new PIPoint("Err1");
        PIPoint err2 = new PIPoint("Err2");
        PIPoint tagA = new PIPoint("TagA");
        PIPoint tagB = new PIPoint("TagB");

        AFValues errVals1 = new AFValues();
        errVals1.PIPoint = err1;
        errVals1.Add(new AFValue(new PIException("bad 1"), new AFTime(0.0), AFValueStatus.Bad));

        AFValues errVals2 = new AFValues();
        errVals2.PIPoint = err2;
        errVals2.Add(new AFValue(new PIException("bad 2"), new AFTime(0.0), AFValueStatus.Bad));

        AFValues okA = new AFValues();
        okA.PIPoint = tagA;
        okA.Add(new AFValue(1.0, new AFTime(1.0), AFValueStatus.Good));

        AFValues okB = new AFValues();
        okB.PIPoint = tagB;
        okB.Add(new AFValue(2.0, new AFTime(2.0), AFValueStatus.Good));

        // [Err1, TagA, TagB] with maxTags=2 -> batch0=[Err1, TagA], batch1=[TagB]
        List<AFValues> stream1 = new List<AFValues> { errVals1, okA, okB };
        List<BatchColumnPackResult> batches1 = new List<BatchColumnPackResult>();
        using (BatchColumnReader reader = ColumnExtractor.OpenBatchStream(stream1, 2, 1000))
        {
            BatchColumnPackResult batch;
            while ((batch = reader.ReadNextBatch()) != null)
            {
                batches1.Add(batch);
            }
        }
        Assert(batches1.Count == 2, "err+ok maxTags=2 batches == 2, got " + batches1.Count);
        Assert(batches1[0].ErrorPointNames.Length == 1 && batches1[0].TagCount == 1,
            "batch0 must contain both Err1 and TagA (1 error + 1 tag == maxTags 2)");
        Assert(batches1[1].ErrorPointNames.Length == 0 && batches1[1].TagCount == 1,
            "batch1 must contain TagB");

        // [Err1, Err2, TagA] with maxTags=2 -> batch0=[Err1, Err2], batch1=[TagA]
        List<AFValues> stream2 = new List<AFValues> { errVals1, errVals2, okA };
        List<BatchColumnPackResult> batches2 = new List<BatchColumnPackResult>();
        using (BatchColumnReader reader = ColumnExtractor.OpenBatchStream(stream2, 2, 1000))
        {
            BatchColumnPackResult batch;
            while ((batch = reader.ReadNextBatch()) != null)
            {
                batches2.Add(batch);
            }
        }
        Assert(batches2.Count == 2, "2 errors + ok maxTags=2 batches == 2, got " + batches2.Count);
        Assert(batches2[0].ErrorPointNames.Length == 2 && batches2[0].TagCount == 0,
            "batch0 must hold 2 error tags when maxTags=2");
        Assert(batches2[1].ErrorPointNames.Length == 0 && batches2[1].TagCount == 1,
            "batch1 must hold TagA");
    }

    private static void TestParallelUsesDistinctPointListInstances()
    {
        object sync = new object();
        List<PIPointList> seenLists = new List<PIPointList>();
        List<PIPointList> activeLists = new List<PIPointList>();
        bool sharedConcurrently = false;
        bool reusedAcrossCalls = false;

        StubQueryHooks hooks = new StubQueryHooks();
        hooks.RecordedHandler = delegate(PIPointList bucket, AFTimeRange range, PIPagingConfiguration paging)
        {
            lock (sync)
            {
                for (int i = 0; i < activeLists.Count; i++)
                {
                    if (object.ReferenceEquals(activeLists[i], bucket))
                    {
                        sharedConcurrently = true;
                    }
                }
                for (int i = 0; i < seenLists.Count; i++)
                {
                    if (object.ReferenceEquals(seenLists[i], bucket))
                    {
                        reusedAcrossCalls = true;
                    }
                }
                activeLists.Add(bucket);
                seenLists.Add(bucket);
            }
            try
            {
                Thread.Sleep(15);
                List<AFValues> res = new List<AFValues>();
                for (int i = 0; i < bucket.Count; i++)
                {
                    AFValues v = new AFValues();
                    v.PIPoint = bucket[i];
                    v.Add(new AFValue(1.0, range.StartTime, AFValueStatus.Good));
                    res.Add(v);
                }
                return res;
            }
            finally
            {
                lock (sync)
                {
                    activeLists.Remove(bucket);
                }
            }
        };

        PIPointList points = new PIPointList();
        for (int t = 0; t < 2; t++)
        {
            PIPoint p = new PIPoint("Iso_" + t);
            p.StubHooks = hooks;
            points.Add(p);
        }
        List<AFTimeRange> ranges = new List<AFTimeRange>();
        for (int w = 0; w < 8; w++)
        {
            ranges.Add(new AFTimeRange(new AFTime(w * 10.0), new AFTime((w + 1) * 10.0)));
        }

        int totalEvents = 0;
        using (ParallelBatchReader reader = ParallelBatchFetcher.OpenRecordedParallel(
            points, ranges, AFBoundaryType.Inside, null, false, 0,
            PIPageType.TagCount, 100, 0.0, 4, 8, 10, 1000))
        {
            BatchColumnPackResult batch;
            while ((batch = reader.ReadNextBatch()) != null)
            {
                totalEvents += batch.TotalEventCount;
            }
        }
        Assert(totalEvents == 16, "distinct PIPointList total events == 16");
        Assert(seenLists.Count == 8, "8 invocations observed, got " + seenLists.Count);
        Assert(!sharedConcurrently, "PIPointList instance must never be shared concurrently across workers");
        Assert(!reusedAcrossCalls, "each work item must construct its own PIPointList instance");
    }

    private static void TestParallelWindowTransitionStressNoUseAfterDispose()
    {
        PIPointList points = new PIPointList();
        for (int t = 0; t < 4; t++)
        {
            PIPoint p = new PIPoint("Stress_" + t);
            for (int w = 0; w < 200; w++)
            {
                p.StubEvents.Add(new AFValue(w * 1.0, new AFTime(w * 10.0), AFValueStatus.Good));
            }
            points.Add(p);
        }
        List<AFTimeRange> ranges = new List<AFTimeRange>();
        for (int w = 0; w < 200; w++)
        {
            ranges.Add(new AFTimeRange(new AFTime(w * 10.0), new AFTime(w * 10.0 + 5.0)));
        }

        int lastWindow = -1;
        int totalEvents = 0;
        using (ParallelBatchReader reader = ParallelBatchFetcher.OpenRecordedParallel(
            points, ranges, AFBoundaryType.Inside, null, false, 0,
            PIPageType.TagCount, 100, 0.0, 4, 4, 2, 1000))
        {
            BatchColumnPackResult batch;
            while ((batch = reader.ReadNextBatch()) != null)
            {
                Assert(batch.WindowIndex >= lastWindow, "stress window order");
                lastWindow = batch.WindowIndex;
                totalEvents += batch.TotalEventCount;
            }
        }
        Assert(lastWindow == 199, "stress lastWindow == 199, got " + lastWindow);
        Assert(totalEvents == 200 * 4, "stress totalEvents == 800, got " + totalEvents);
    }

    private static int GetReaderBufferCapacity(BatchColumnReader reader)
    {
        FieldInfo accField = typeof(BatchColumnReader).GetField(
            "_accumulator", BindingFlags.NonPublic | BindingFlags.Instance);
        Assert(accField != null, "_accumulator field exists");
        object acc = accField.GetValue(reader);
        FieldInfo qBufField = acc.GetType().GetField(
            "_qBuf", BindingFlags.NonPublic | BindingFlags.Instance);
        Assert(qBufField != null, "_qBuf field exists");
        byte[] qBuf = (byte[])qBufField.GetValue(acc);
        return qBuf.Length;
    }

    private static void TestBatchAccumulatorReleasesOversizedBuffer()
    {
        PIPoint big = new PIPoint("BigTag");
        PIPoint small = new PIPoint("SmallTag");
        AFValues bigVals = new AFValues();
        bigVals.PIPoint = big;
        for (int i = 0; i < 5000; i++)
        {
            bigVals.Add(new AFValue(i * 1.0, new AFTime(i * 1.0), AFValueStatus.Good));
        }
        AFValues smallVals = new AFValues();
        smallVals.PIPoint = small;
        smallVals.Add(new AFValue(1.0, new AFTime(1.0), AFValueStatus.Good));
        smallVals.Add(new AFValue(2.0, new AFTime(2.0), AFValueStatus.Good));

        List<AFValues> stream = new List<AFValues> { bigVals, smallVals };
        BatchColumnReader reader = ColumnExtractor.OpenBatchStream(stream, 10, 100);
        try
        {
            BatchColumnPackResult b0 = reader.ReadNextBatch();
            Assert(b0 != null && b0.TotalEventCount == 5000, "oversized batch0 count == 5000");
            int capAfterBig = GetReaderBufferCapacity(reader);
            Assert(capAfterBig == 0,
                "oversized accumulator buffer must be released after flush, got capacity " + capAfterBig);

            BatchColumnPackResult b1 = reader.ReadNextBatch();
            Assert(b1 != null && b1.TotalEventCount == 2, "small batch1 count == 2");
            Assert(reader.ReadNextBatch() == null, "stream exhausted");
        }
        finally
        {
            reader.Dispose();
        }
        Assert(GetReaderBufferCapacity(reader) == 0, "disposed reader releases accumulator buffers");
    }

    private static void TestOperationTimeoutBoundsAndSubMillisecond()
    {
        TimeSpan? observedTimeout = null;
        StubQueryHooks hooks = new StubQueryHooks();
        hooks.RecordedHandler = delegate(PIPointList bucket, AFTimeRange range, PIPagingConfiguration paging)
        {
            observedTimeout = paging.OperationTimeoutOverride;
            List<AFValues> res = new List<AFValues>();
            AFValues v = new AFValues();
            v.PIPoint = bucket[0];
            res.Add(v);
            return res;
        };

        PIPointList points = new PIPointList();
        PIPoint pt = new PIPoint("TimeoutTag");
        pt.StubHooks = hooks;
        points.Add(pt);
        List<AFTimeRange> ranges = new List<AFTimeRange>
        {
            new AFTimeRange(new AFTime(0.0), new AFTime(10.0))
        };

        // 0.0001s (100us) must not truncate to TimeSpan.Zero
        using (ParallelBatchReader reader = ParallelBatchFetcher.OpenRecordedParallel(
            points, ranges, AFBoundaryType.Inside, null, false, 0,
            PIPageType.TagCount, 100, 0.0001, 1, 2, 10, 1000))
        {
            while (reader.ReadNextBatch() != null)
            {
            }
        }
        Assert(observedTimeout.HasValue && observedTimeout.Value == TimeSpan.FromTicks(1000),
            "sub-ms timeout 0.0001s must preserve 100us (1000 ticks), got " + observedTimeout);

        // Smaller than 1 tick (would round to TimeSpan.Zero) must throw ArgumentOutOfRangeException
        AssertThrows<ArgumentOutOfRangeException>(delegate
        {
            ParallelBatchFetcher.OpenRecordedParallel(
                points, ranges, AFBoundaryType.Inside, null, false, 0,
                PIPageType.TagCount, 100, 1e-10, 1, 2, 10, 1000);
        }, "sub-tick operationTimeoutSeconds");

        // Overflowing TimeSpan.MaxValue must throw ArgumentOutOfRangeException (not OverflowException)
        AssertThrows<ArgumentOutOfRangeException>(delegate
        {
            ParallelBatchFetcher.OpenRecordedParallel(
                points, ranges, AFBoundaryType.Inside, null, false, 0,
                PIPageType.TagCount, 100, 1e20, 1, 2, 10, 1000);
        }, "overflow operationTimeoutSeconds");
    }

    private sealed class CountingValuesEnumerable : IEnumerable<AFValues>
    {
        private readonly AFValues _item;
        private readonly int[] _counter;

        public CountingValuesEnumerable(AFValues item, int[] counter)
        {
            _item = item;
            _counter = counter;
        }

        public IEnumerator<AFValues> GetEnumerator()
        {
            return new CountingEnumerator(_item, _counter);
        }

        System.Collections.IEnumerator System.Collections.IEnumerable.GetEnumerator()
        {
            return GetEnumerator();
        }

        private sealed class CountingEnumerator : IEnumerator<AFValues>
        {
            private readonly AFValues _item;
            private readonly int[] _counter;
            private int _state;

            public CountingEnumerator(AFValues item, int[] counter)
            {
                _item = item;
                _counter = counter;
                _state = 0;
            }

            public AFValues Current { get { return _state == 1 ? _item : null; } }
            object System.Collections.IEnumerator.Current { get { return Current; } }

            public bool MoveNext()
            {
                Interlocked.Increment(ref _counter[0]);
                if (_state == 0)
                {
                    _state = 1;
                    return true;
                }
                _state = 2;
                return false;
            }

            public void Reset() { throw new NotSupportedException(); }
            public void Dispose() { }
        }
    }

    private static void TestParallelCancellationChecksBeforeMoveNext()
    {
        ManualResetEventSlim bucket0Entered = new ManualResetEventSlim(false);
        ManualResetEventSlim cancelTriggered = new ManualResetEventSlim(false);
        int[] moveNextCalls = new int[1];

        StubQueryHooks hooks = new StubQueryHooks();
        hooks.RecordedHandler = delegate(PIPointList bucket, AFTimeRange range, PIPagingConfiguration paging)
        {
            if (bucket[0].Name == "CancelSlow")
            {
                bucket0Entered.Set();
                cancelTriggered.Wait(5000);
                // Allow RecordFatalError -> _cts.Cancel() to complete on sibling worker
                Thread.Sleep(30);
                AFValues v = new AFValues();
                v.PIPoint = bucket[0];
                v.Add(new AFValue(1.0, new AFTime(0.0), AFValueStatus.Good));
                return new CountingValuesEnumerable(v, moveNextCalls);
            }
            bucket0Entered.Wait(5000);
            cancelTriggered.Set();
            throw new PIException("sibling failure");
        };

        PIPointList points = new PIPointList();
        PIPoint p0 = new PIPoint("CancelSlow");
        p0.StubHooks = hooks;
        PIPoint p1 = new PIPoint("CancelFail");
        p1.StubHooks = hooks;
        points.Add(p0);
        points.Add(p1);

        List<AFTimeRange> ranges = new List<AFTimeRange>
        {
            new AFTimeRange(new AFTime(0.0), new AFTime(10.0))
        };

        AssertThrows<PIException>(delegate
        {
            using (ParallelBatchReader reader = ParallelBatchFetcher.OpenRecordedParallel(
                points, ranges, AFBoundaryType.Inside, null, false, 0,
                PIPageType.TagCount, 100, 0.0, 2, 4, 10, 1000))
            {
                while (reader.ReadNextBatch() != null)
                {
                }
            }
        }, "sibling failure propagates PIException");

        Assert(Volatile.Read(ref moveNextCalls[0]) == 0,
            "canceled worker must not call source.MoveNext(), called " + moveNextCalls[0]);
    }

    private static void TestSummaryPartialErrorPointNameFallback()
    {
        PIPoint tagA = new PIPoint("SumFallbackA");
        PIPoint tagB = new PIPoint("SumFallbackB");

        // Summaries Case A: valid first, error with null PIPoint second
        Dictionary<AFSummaryTypes, AFValues> sA = new Dictionary<AFSummaryTypes, AFValues>();
        sA.Add(AFSummaryTypes.Average, MakeSummaryValues(tagA, 0.0, 1.0));
        AFValues errNoPointA = new AFValues();
        errNoPointA.Add(new AFValue(new PIException("partial err A"), new AFTime(0.0), AFValueStatus.Bad));
        sA.Add(AFSummaryTypes.Maximum, errNoPointA);

        // Summaries Case B: error with null PIPoint first, valid second
        Dictionary<AFSummaryTypes, AFValues> sB = new Dictionary<AFSummaryTypes, AFValues>();
        AFValues errNoPointB = new AFValues();
        errNoPointB.Add(new AFValue(new PIException("partial err B"), new AFTime(0.0), AFValueStatus.Bad));
        sB.Add(AFSummaryTypes.Average, errNoPointB);
        sB.Add(AFSummaryTypes.Maximum, MakeSummaryValues(tagB, 0.0, 2.0));

        List<IDictionary<AFSummaryTypes, AFValues>> sStream = new List<IDictionary<AFSummaryTypes, AFValues>> { sA, sB };
        using (BatchColumnReader reader = ColumnExtractor.OpenSummariesBatchStream(sStream, 10, 100))
        {
            BatchColumnPackResult batch = reader.ReadNextBatch();
            Assert(batch != null && batch.ErrorPointNames.Length == 2, "2 partial summary errors");
            Assert(batch.ErrorPointNames[0] == "SumFallbackA",
                "Summaries partial error fallback A, got '" + batch.ErrorPointNames[0] + "'");
            Assert(batch.ErrorPointNames[1] == "SumFallbackB",
                "Summaries partial error fallback B, got '" + batch.ErrorPointNames[1] + "'");
        }

        // Summaries null value after error must still throw ArgumentException
        Dictionary<AFSummaryTypes, AFValues> sNullAfterErr = new Dictionary<AFSummaryTypes, AFValues>();
        sNullAfterErr.Add(AFSummaryTypes.Average, errNoPointB);
        sNullAfterErr.Add(AFSummaryTypes.Maximum, null);
        AssertThrows<ArgumentException>(delegate
        {
            using (BatchColumnReader reader = ColumnExtractor.OpenSummariesBatchStream(
                new List<IDictionary<AFSummaryTypes, AFValues>> { sNullAfterErr }, 10, 100))
            {
                reader.ReadNextBatch();
            }
        }, "Summaries null value after error");

        // Summary (single AFValue per type) Case A & B
        Dictionary<AFSummaryTypes, AFValue> oneA = new Dictionary<AFSummaryTypes, AFValue>();
        AFValue okOneA = new AFValue(1.0, new AFTime(0.0), AFValueStatus.Good);
        okOneA.PIPoint = tagA;
        oneA.Add(AFSummaryTypes.Average, okOneA);
        oneA.Add(AFSummaryTypes.Maximum, new AFValue(new PIException("one err A"), new AFTime(0.0), AFValueStatus.Bad));

        Dictionary<AFSummaryTypes, AFValue> oneB = new Dictionary<AFSummaryTypes, AFValue>();
        oneB.Add(AFSummaryTypes.Average, new AFValue(new PIException("one err B"), new AFTime(0.0), AFValueStatus.Bad));
        AFValue okOneB = new AFValue(2.0, new AFTime(0.0), AFValueStatus.Good);
        okOneB.PIPoint = tagB;
        oneB.Add(AFSummaryTypes.Maximum, okOneB);

        List<IDictionary<AFSummaryTypes, AFValue>> oneStream = new List<IDictionary<AFSummaryTypes, AFValue>> { oneA, oneB };
        using (BatchColumnReader reader = ColumnExtractor.OpenSummaryBatchStream(oneStream, 10, 100))
        {
            BatchColumnPackResult batch = reader.ReadNextBatch();
            Assert(batch != null && batch.ErrorPointNames.Length == 2, "2 partial single-summary errors");
            Assert(batch.ErrorPointNames[0] == "SumFallbackA",
                "Summary partial error fallback A, got '" + batch.ErrorPointNames[0] + "'");
            Assert(batch.ErrorPointNames[1] == "SumFallbackB",
                "Summary partial error fallback B, got '" + batch.ErrorPointNames[1] + "'");
        }
    }

    private static void TestBatchCopyToValidatesAllPointersBeforeCopying()
    {
        PIPoint p = new PIPoint("CopyOrder");
        AFValues vals = new AFValues();
        vals.PIPoint = p;
        vals.Add(new AFValue(1.5, new AFTime(10.0), AFValueStatus.Good));
        List<AFValues> stream = new List<AFValues> { vals };

        BatchColumnPackResult batch;
        using (BatchColumnReader reader = ColumnExtractor.OpenBatchStream(stream, 10, 100))
        {
            batch = reader.ReadNextBatch();
        }
        Assert(batch != null && batch.TotalEventCount == 1, "CopyTo order test batch");

        byte[] offsetsOut = new byte[batch.OffsetsBytes.Length];
        for (int i = 0; i < offsetsOut.Length; i++)
        {
            offsetsOut[i] = 0x5A;
        }
        GCHandle hOff = GCHandle.Alloc(offsetsOut, GCHandleType.Pinned);
        try
        {
            AssertThrows<ArgumentException>(delegate
            {
                batch.CopyTo(hOff.AddrOfPinnedObject().ToInt64(), 0, 0, 0, 0);
            }, "CopyTo missing column pointers");
        }
        finally
        {
            hOff.Free();
        }
        for (int i = 0; i < offsetsOut.Length; i++)
        {
            Assert(offsetsOut[i] == 0x5A,
                "offsetsOut[" + i + "] must remain untouched when column pointer validation fails");
        }
    }

    private static void Benchmark100kAndParallel()
    {
        const int n = 100000;
        AFValues values = new AFValues();
        for (int i = 0; i < n; i++)
        {
            values.Add(new AFValue(i * 0.5, new AFTime(1735689600.0 + i), AFValueStatus.Good));
        }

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
        Console.WriteLine(string.Format("C# ExtractColumns (100k, SOH scratch): {0:F2} ms", minMs));

        // 擬似 I/O レイテンシ（1 窓 20ms × 8 窓）での直列 (1) 対 有界並列 (4) の比較
        StubQueryHooks latencyHooks = new StubQueryHooks();
        latencyHooks.RecordedHandler = delegate(PIPointList bucket, AFTimeRange range, PIPagingConfiguration paging)
        {
            Thread.Sleep(20);
            List<AFValues> res = new List<AFValues>();
            for (int i = 0; i < bucket.Count; i++)
            {
                AFValues v = new AFValues();
                v.PIPoint = bucket[i];
                v.Add(new AFValue(1.0, range.StartTime, AFValueStatus.Good));
                res.Add(v);
            }
            return res;
        };
        PIPointList pts = new PIPointList();
        PIPoint pt = new PIPoint("BenchTag");
        pt.StubHooks = latencyHooks;
        pts.Add(pt);
        List<AFTimeRange> windows = new List<AFTimeRange>();
        for (int w = 0; w < 8; w++)
        {
            windows.Add(new AFTimeRange(new AFTime(w * 100.0), new AFTime((w + 1) * 100.0)));
        }

        // ウォームアップ
        using (ParallelBatchReader warm = ParallelBatchFetcher.OpenRecordedParallel(
            pts, windows, AFBoundaryType.Inside, null, false, 0,
            PIPageType.TagCount, 100, 0.0, 4, 8, 10, 1000))
        {
            while (warm.ReadNextBatch() != null)
            {
            }
        }

        Stopwatch swSeq = Stopwatch.StartNew();
        using (ParallelBatchReader seq = ParallelBatchFetcher.OpenRecordedParallel(
            pts, windows, AFBoundaryType.Inside, null, false, 0,
            PIPageType.TagCount, 100, 0.0, 1, 4, 10, 1000))
        {
            while (seq.ReadNextBatch() != null)
            {
            }
        }
        swSeq.Stop();

        Stopwatch swPar = Stopwatch.StartNew();
        using (ParallelBatchReader par = ParallelBatchFetcher.OpenRecordedParallel(
            pts, windows, AFBoundaryType.Inside, null, false, 0,
            PIPageType.TagCount, 100, 0.0, 4, 8, 10, 1000))
        {
            while (par.ReadNextBatch() != null)
            {
            }
        }
        swPar.Stop();
        Console.WriteLine(string.Format(
            "C# ParallelBatchFetcher (8 windows x 20ms I/O): seq={0:F1} ms, par(4)={1:F1} ms ({2:F2}x)",
            swSeq.Elapsed.TotalMilliseconds,
            swPar.Elapsed.TotalMilliseconds,
            swSeq.Elapsed.TotalMilliseconds / Math.Max(0.1, swPar.Elapsed.TotalMilliseconds)));
    }
}
