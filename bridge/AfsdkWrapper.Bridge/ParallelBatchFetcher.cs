using System;
using System.Collections.Concurrent;
using System.Collections.Generic;
using System.Runtime.ExceptionServices;
using System.Threading;
using System.Threading.Tasks;
using OSIsoft.AF.Data;
using OSIsoft.AF.PI;
using OSIsoft.AF.Time;

namespace AfsdkWrapper.Bridge
{
    /// <summary>
    /// .NET 側の有界並列ワーカーと有界キューを用いて、時間窓順を厳密に保ちながら
    /// BatchColumnPackResult を遅延読み出しするパイプラインリーダー。
    /// 「時間窓」は要求の分割単位で、時間範囲（RecordedValues など）または時刻の列の部分
    /// （InterpolatedValuesAtTimes）を表す。分割しない要求は時間窓 1 つとして扱う。
    /// </summary>
    public sealed class ParallelBatchReader : IDisposable
    {
        /// <summary>タグのバケットと時間窓の番号から、一括取得の結果の反復を開く。</summary>
        internal delegate IBatchSource BatchQueryFunc(
            PIPointList bucket,
            int windowIndex,
            PIPagingConfiguration pagingConfig);

        private sealed class WindowState
        {
            private readonly object _syncRoot = new object();
            public readonly BlockingCollection<BatchColumnPackResult> Queue;
            public int RemainingBuckets;
            private bool _disposed;

            public WindowState(int slotCapacity, int bucketCount)
            {
                Queue = new BlockingCollection<BatchColumnPackResult>(slotCapacity);
                RemainingBuckets = bucketCount;
                _disposed = false;
            }

            public void MarkComplete()
            {
                lock (_syncRoot)
                {
                    if (!_disposed)
                    {
                        Queue.CompleteAdding();
                    }
                }
            }

            public void DisposeQueue()
            {
                lock (_syncRoot)
                {
                    if (!_disposed)
                    {
                        _disposed = true;
                        Queue.Dispose();
                    }
                }
            }
        }

        private struct WorkItem
        {
            public int WindowIndex;
            public int BucketIndex;
            public WindowState State;
        }

        private readonly PIPoint[][] _bucketPoints;
        private readonly int _windowCount;
        private readonly BatchQueryFunc _queryFunc;
        private readonly PIPageType _pageType;
        private readonly int _pageSize;
        private readonly TimeSpan? _operationTimeout;
        private readonly int _batchMaxTags;
        private readonly int _batchMaxEvents;
        private readonly int _activeWindowCount;
        private readonly int _slotCapacity;

        private readonly CancellationTokenSource _cts;
        private readonly BlockingCollection<WorkItem> _workQueue;
        private readonly Dictionary<int, WindowState> _activeWindows;
        private readonly Task[] _workers;

        private Exception _fatalError;
        private int _currentWindow;
        private int _nextAdmitWindow;
        private bool _workersWaited;
        private bool _disposed;

        internal static ParallelBatchReader Empty()
        {
            return new ParallelBatchReader();
        }

        private ParallelBatchReader()
        {
            _bucketPoints = new PIPoint[0][];
            _windowCount = 0;
            _activeWindows = new Dictionary<int, WindowState>();
            _workers = new Task[0];
            _currentWindow = 0;
            _nextAdmitWindow = 0;
            _workersWaited = true;
            _disposed = false;
        }

        internal ParallelBatchReader(
            PIPoint[][] bucketPoints,
            int windowCount,
            BatchQueryFunc queryFunc,
            PIPageType pageType,
            int pageSize,
            TimeSpan? operationTimeout,
            int maxConcurrency,
            int queueCapacity,
            int batchMaxTags,
            int batchMaxEvents)
        {
            _bucketPoints = bucketPoints;
            _windowCount = windowCount;
            _queryFunc = queryFunc;
            _pageType = pageType;
            _pageSize = pageSize;
            _operationTimeout = operationTimeout;
            _batchMaxTags = batchMaxTags;
            _batchMaxEvents = batchMaxEvents;

            int wCount = windowCount;
            int bCount = bucketPoints.Length;
            int activeWindows = (maxConcurrency + bCount - 1) / bCount;
            if (activeWindows < 1)
            {
                activeWindows = 1;
            }
            if (activeWindows > wCount)
            {
                activeWindows = wCount;
            }
            _activeWindowCount = activeWindows;

            int slotCap = queueCapacity / _activeWindowCount;
            if (slotCap < 1)
            {
                slotCap = 1;
            }
            _slotCapacity = slotCap;

            _cts = new CancellationTokenSource();
            _workQueue = new BlockingCollection<WorkItem>();
            _activeWindows = new Dictionary<int, WindowState>(_activeWindowCount);
            _currentWindow = 0;
            _nextAdmitWindow = 0;

            for (int w = 0; w < _activeWindowCount; w++)
            {
                AdmitNextWindow();
            }

            long totalWorkItems = (long)wCount * bCount;
            int workerCount = maxConcurrency;
            if (totalWorkItems < workerCount)
            {
                workerCount = (int)totalWorkItems;
            }
            _workers = new Task[workerCount];
            for (int i = 0; i < workerCount; i++)
            {
                _workers[i] = Task.Factory.StartNew(
                    WorkerLoop,
                    TaskCreationOptions.LongRunning);
            }
        }

        public BatchColumnPackResult ReadNextBatch()
        {
            if (_disposed)
            {
                throw new ObjectDisposedException("ParallelBatchReader");
            }
            if (_windowCount == 0)
            {
                return null;
            }

            while (_currentWindow < _windowCount)
            {
                Exception err = Volatile.Read(ref _fatalError);
                if (err != null)
                {
                    WaitWorkersQuietly();
                    ExceptionDispatchInfo.Capture(err).Throw();
                }

                WindowState ws = _activeWindows[_currentWindow];
                BatchColumnPackResult batch = null;
                bool taken = false;
                try
                {
                    taken = ws.Queue.TryTake(out batch, Timeout.Infinite, _cts.Token);
                }
                catch (OperationCanceledException)
                {
                    WaitWorkersQuietly();
                    Exception fatal = Volatile.Read(ref _fatalError);
                    if (fatal != null)
                    {
                        ExceptionDispatchInfo.Capture(fatal).Throw();
                    }
                    throw;
                }

                if (taken)
                {
                    return batch;
                }

                Exception errAfterWindow = Volatile.Read(ref _fatalError);
                if (errAfterWindow != null)
                {
                    WaitWorkersQuietly();
                    ExceptionDispatchInfo.Capture(errAfterWindow).Throw();
                }

                // 現在の時間窓のキューを読み切ったため解放し、次の時間窓を投入する
                _activeWindows.Remove(_currentWindow);
                ws.DisposeQueue();
                _currentWindow++;

                if (_nextAdmitWindow < _windowCount)
                {
                    AdmitNextWindow();
                }
            }

            WaitWorkersQuietly();
            Exception finalErr = Volatile.Read(ref _fatalError);
            if (finalErr != null)
            {
                ExceptionDispatchInfo.Capture(finalErr).Throw();
            }
            return null;
        }

        private void AdmitNextWindow()
        {
            int w = _nextAdmitWindow;
            _nextAdmitWindow++;
            WindowState ws = new WindowState(_slotCapacity, _bucketPoints.Length);
            _activeWindows[w] = ws;
            for (int b = 0; b < _bucketPoints.Length; b++)
            {
                WorkItem item = new WorkItem();
                item.WindowIndex = w;
                item.BucketIndex = b;
                item.State = ws;
                _workQueue.Add(item);
            }
            if (_nextAdmitWindow == _windowCount)
            {
                _workQueue.CompleteAdding();
            }
        }

        private void WorkerLoop()
        {
            BatchAccumulator accumulator = new BatchAccumulator(
                ColumnExtractor.ComputeMaxRetainedEvents(_batchMaxEvents));
            CancellationToken token = _cts.Token;

            try
            {
                foreach (WorkItem item in _workQueue.GetConsumingEnumerable(token))
                {
                    token.ThrowIfCancellationRequested();
                    ExecuteWorkItem(item, accumulator, token);
                }
            }
            catch (OperationCanceledException)
            {
                // キャンセル・早期終了時は静かに抜ける
            }
            catch (Exception ex)
            {
                RecordFatalError(ex);
            }
            finally
            {
                accumulator.ReleaseBuffers();
            }
        }

        private void ExecuteWorkItem(
            WorkItem item,
            BatchAccumulator accumulator,
            CancellationToken token)
        {
            PIPagingConfiguration paging = new PIPagingConfiguration(_pageType, _pageSize);
            if (_operationTimeout.HasValue)
            {
                paging.OperationTimeoutOverride = _operationTimeout.Value;
            }

            // AF SDK の PIPointList はインスタンスメンバーのスレッドセーフ保証がないため、
            // 作業実行ごとに独立した PIPointList を組み立てて呼び出す
            PIPoint[] points = _bucketPoints[item.BucketIndex];
            PIPointList bucket = new PIPointList();
            for (int i = 0; i < points.Length; i++)
            {
                bucket.Add(points[i]);
            }

            accumulator.Reset();
            try
            {
                using (IBatchSource source = _queryFunc(
                    bucket,
                    item.WindowIndex,
                    paging))
                {
                    while (true)
                    {
                        token.ThrowIfCancellationRequested();
                        if (!source.MoveNext())
                        {
                            break;
                        }
                        token.ThrowIfCancellationRequested();
                        if (accumulator.WouldExceedLimits(
                            source.CurrentEventCount, _batchMaxTags, _batchMaxEvents))
                        {
                            item.State.Queue.Add(accumulator.Flush(item.WindowIndex), token);
                        }
                        source.AppendCurrent(accumulator);
                        if (accumulator.IsFull(_batchMaxTags, _batchMaxEvents))
                        {
                            item.State.Queue.Add(accumulator.Flush(item.WindowIndex), token);
                        }
                    }
                }

                if (accumulator.HasData)
                {
                    item.State.Queue.Add(accumulator.Flush(item.WindowIndex), token);
                }
            }
            catch (OperationCanceledException oce)
            {
                if (!token.IsCancellationRequested)
                {
                    RecordFatalError(ExtractPagingError(paging, oce));
                }
                throw;
            }
            catch (Exception ex)
            {
                RecordFatalError(ex);
                throw;
            }
            finally
            {
                if (Interlocked.Decrement(ref item.State.RemainingBuckets) == 0)
                {
                    item.State.MarkComplete();
                }
            }
        }

        private static Exception ExtractPagingError(
            PIPagingConfiguration paging,
            OperationCanceledException fallback)
        {
            Exception err = paging != null ? paging.Error : null;
            if (err == null)
            {
                return fallback;
            }
            AggregateException agg = err as AggregateException;
            if (agg != null)
            {
                AggregateException flat = agg.Flatten();
                if (flat.InnerExceptions.Count == 1)
                {
                    return flat.InnerExceptions[0];
                }
                return flat;
            }
            return err;
        }

        private void RecordFatalError(Exception ex)
        {
            if (Interlocked.CompareExchange(ref _fatalError, ex, null) == null)
            {
                try
                {
                    _cts.Cancel();
                }
                catch (ObjectDisposedException)
                {
                }
            }
        }

        private void WaitWorkersQuietly()
        {
            if (_workersWaited)
            {
                return;
            }
            _workersWaited = true;
            if (_workers.Length == 0)
            {
                return;
            }
            try
            {
                Task.WaitAll(_workers);
            }
            catch (AggregateException)
            {
            }
        }

        public void Dispose()
        {
            if (_disposed)
            {
                return;
            }
            _disposed = true;

            if (_cts != null)
            {
                try
                {
                    _cts.Cancel();
                }
                catch (ObjectDisposedException)
                {
                }
            }

            WaitWorkersQuietly();

            foreach (KeyValuePair<int, WindowState> pair in _activeWindows)
            {
                pair.Value.DisposeQueue();
            }
            _activeWindows.Clear();

            if (_workQueue != null)
            {
                _workQueue.Dispose();
            }
            if (_cts != null)
            {
                _cts.Dispose();
            }
        }
    }

    /// <summary>
    /// PIPointList の複数タグ・複数時間窓一括取得を .NET 側の有界並列ワーカーと有界キューで実行する静的ファサード。
    /// </summary>
    public static class ParallelBatchFetcher
    {
        public const int MaxAllowedConcurrency = 64;

        public static ParallelBatchReader OpenRecordedParallel(
            PIPointList points,
            IList<AFTimeRange> timeRanges,
            AFBoundaryType boundaryType,
            string filterExpression,
            bool includeFilteredValues,
            int maxCount,
            PIPageType pageType,
            int pageSize,
            double operationTimeoutSeconds,
            int maxConcurrency,
            int queueCapacity,
            int batchMaxTags,
            int batchMaxEvents)
        {
            if (maxCount < 0)
            {
                throw new ArgumentOutOfRangeException("maxCount", "maxCount must be non-negative");
            }
            AFTimeRange[] ranges = CopyTimeRanges(timeRanges);
            return OpenParallelCore(
                points,
                ranges.Length,
                delegate(PIPointList bucket, int window, PIPagingConfiguration paging)
                {
                    return new ValuesBatchSource(bucket.RecordedValues(
                        ranges[window],
                        boundaryType,
                        filterExpression,
                        includeFilteredValues,
                        paging,
                        maxCount));
                },
                pageType,
                pageSize,
                operationTimeoutSeconds,
                maxConcurrency,
                queueCapacity,
                batchMaxTags,
                batchMaxEvents);
        }

        public static ParallelBatchReader OpenInterpolatedParallel(
            PIPointList points,
            IList<AFTimeRange> timeRanges,
            AFTimeSpan interval,
            string filterExpression,
            bool includeFilteredValues,
            PIPageType pageType,
            int pageSize,
            double operationTimeoutSeconds,
            int maxConcurrency,
            int queueCapacity,
            int batchMaxTags,
            int batchMaxEvents)
        {
            AFTimeRange[] ranges = CopyTimeRanges(timeRanges);
            return OpenParallelCore(
                points,
                ranges.Length,
                delegate(PIPointList bucket, int window, PIPagingConfiguration paging)
                {
                    return new ValuesBatchSource(bucket.InterpolatedValues(
                        ranges[window],
                        interval,
                        filterExpression,
                        includeFilteredValues,
                        paging));
                },
                pageType,
                pageSize,
                operationTimeoutSeconds,
                maxConcurrency,
                queueCapacity,
                batchMaxTags,
                batchMaxEvents);
        }

        public static ParallelBatchReader OpenPlotParallel(
            PIPointList points,
            IList<AFTimeRange> timeRanges,
            int intervals,
            PIPageType pageType,
            int pageSize,
            double operationTimeoutSeconds,
            int maxConcurrency,
            int queueCapacity,
            int batchMaxTags,
            int batchMaxEvents)
        {
            if (intervals <= 0)
            {
                throw new ArgumentOutOfRangeException("intervals", "intervals must be positive");
            }
            AFTimeRange[] ranges = CopyTimeRanges(timeRanges);
            return OpenParallelCore(
                points,
                ranges.Length,
                delegate(PIPointList bucket, int window, PIPagingConfiguration paging)
                {
                    return new ValuesBatchSource(bucket.PlotValues(ranges[window], intervals, paging));
                },
                pageType,
                pageSize,
                operationTimeoutSeconds,
                maxConcurrency,
                queueCapacity,
                batchMaxTags,
                batchMaxEvents);
        }

        /// <summary>
        /// PIPointList.Summaries を時間窓ごと・タグのバケットごとに並列で呼び、サマリーの CSR バッチ
        /// （EntryKeys 付き。1 タグの結果は 1 つのバッチに収める）を時間窓の順に返す。
        /// </summary>
        public static ParallelBatchReader OpenSummariesParallel(
            PIPointList points,
            IList<AFTimeRange> timeRanges,
            AFTimeSpan summaryDuration,
            AFSummaryTypes summaryTypes,
            AFCalculationBasis calculationBasis,
            AFTimestampCalculation timeType,
            PIPageType pageType,
            int pageSize,
            double operationTimeoutSeconds,
            int maxConcurrency,
            int queueCapacity,
            int batchMaxTags,
            int batchMaxEvents)
        {
            AFTimeRange[] ranges = CopyTimeRanges(timeRanges);
            return OpenParallelCore(
                points,
                ranges.Length,
                delegate(PIPointList bucket, int window, PIPagingConfiguration paging)
                {
                    return new SummariesBatchSource(bucket.Summaries(
                        ranges[window],
                        summaryDuration,
                        summaryTypes,
                        calculationBasis,
                        timeType,
                        paging));
                },
                pageType,
                pageSize,
                operationTimeoutSeconds,
                maxConcurrency,
                queueCapacity,
                batchMaxTags,
                batchMaxEvents);
        }

        /// <summary>
        /// PIPointList.Summary（期間全体のサマリー）をタグのバケットごとに並列で呼び、
        /// サマリーの CSR バッチ（EntryKeys 付き、各エントリー 1 件）を返す（時間窓は 1 つ）。
        /// </summary>
        public static ParallelBatchReader OpenSummaryParallel(
            PIPointList points,
            AFTimeRange timeRange,
            AFSummaryTypes summaryTypes,
            AFCalculationBasis calculationBasis,
            AFTimestampCalculation timeType,
            PIPageType pageType,
            int pageSize,
            double operationTimeoutSeconds,
            int maxConcurrency,
            int queueCapacity,
            int batchMaxTags,
            int batchMaxEvents)
        {
            return OpenParallelCore(
                points,
                1,
                delegate(PIPointList bucket, int window, PIPagingConfiguration paging)
                {
                    return new SummaryBatchSource(bucket.Summary(
                        timeRange,
                        summaryTypes,
                        calculationBasis,
                        timeType,
                        paging));
                },
                pageType,
                pageSize,
                operationTimeoutSeconds,
                maxConcurrency,
                queueCapacity,
                batchMaxTags,
                batchMaxEvents);
        }

        /// <summary>
        /// PIPointList.RecordedValuesByCount をタグのバケットごとに並列で呼ぶ（時間窓は 1 つ）。
        /// 件数を分けた続きの取得（カーソル）は呼び出し側が行う。
        /// </summary>
        public static ParallelBatchReader OpenRecordedByCountParallel(
            PIPointList points,
            AFTime startTime,
            int count,
            bool forward,
            AFBoundaryType boundaryType,
            string filterExpression,
            bool includeFilteredValues,
            PIPageType pageType,
            int pageSize,
            double operationTimeoutSeconds,
            int maxConcurrency,
            int queueCapacity,
            int batchMaxTags,
            int batchMaxEvents)
        {
            if (count <= 0)
            {
                throw new ArgumentOutOfRangeException("count", "count must be positive");
            }
            return OpenParallelCore(
                points,
                1,
                delegate(PIPointList bucket, int window, PIPagingConfiguration paging)
                {
                    return new ValuesBatchSource(bucket.RecordedValuesByCount(
                        startTime,
                        count,
                        forward,
                        boundaryType,
                        filterExpression,
                        includeFilteredValues,
                        paging));
                },
                pageType,
                pageSize,
                operationTimeoutSeconds,
                maxConcurrency,
                queueCapacity,
                batchMaxTags,
                batchMaxEvents);
        }

        /// <summary>
        /// PIPointList.InterpolatedValuesByCount をタグのバケットごとに並列で呼ぶ（時間窓は 1 つ。
        /// 等間隔の時刻は AF SDK が範囲と件数から決めるため、時間の分割は行わない）。
        /// </summary>
        public static ParallelBatchReader OpenInterpolatedByCountParallel(
            PIPointList points,
            AFTimeRange timeRange,
            int numberOfValues,
            string filterExpression,
            bool includeFilteredValues,
            PIPageType pageType,
            int pageSize,
            double operationTimeoutSeconds,
            int maxConcurrency,
            int queueCapacity,
            int batchMaxTags,
            int batchMaxEvents)
        {
            if (numberOfValues <= 0)
            {
                throw new ArgumentOutOfRangeException("numberOfValues", "numberOfValues must be positive");
            }
            return OpenParallelCore(
                points,
                1,
                delegate(PIPointList bucket, int window, PIPagingConfiguration paging)
                {
                    return new ValuesBatchSource(bucket.InterpolatedValuesByCount(
                        timeRange,
                        numberOfValues,
                        filterExpression,
                        includeFilteredValues,
                        paging));
                },
                pageType,
                pageSize,
                operationTimeoutSeconds,
                maxConcurrency,
                queueCapacity,
                batchMaxTags,
                batchMaxEvents);
        }

        /// <summary>
        /// 時刻の列を timesPerChunk 件ずつの部分（時間窓）に分け、PIPointList.InterpolatedValuesAtTimes を
        /// 部分ごと・タグのバケットごとに並列で呼ぶ。結果は部分の順に返す（単調性の検査は呼び出し側）。
        /// </summary>
        public static ParallelBatchReader OpenInterpolatedAtTimesParallel(
            PIPointList points,
            IList<AFTime> times,
            int timesPerChunk,
            string filterExpression,
            bool includeFilteredValues,
            PIPageType pageType,
            int pageSize,
            double operationTimeoutSeconds,
            int maxConcurrency,
            int queueCapacity,
            int batchMaxTags,
            int batchMaxEvents)
        {
            if (times == null)
            {
                throw new ArgumentNullException("times");
            }
            if (times.Count == 0)
            {
                throw new ArgumentException("times must not be empty", "times");
            }
            if (timesPerChunk <= 0)
            {
                throw new ArgumentOutOfRangeException("timesPerChunk", "timesPerChunk must be positive");
            }
            List<AFTime>[] chunks = SplitTimes(times, timesPerChunk);
            return OpenParallelCore(
                points,
                chunks.Length,
                delegate(PIPointList bucket, int window, PIPagingConfiguration paging)
                {
                    return new ValuesBatchSource(bucket.InterpolatedValuesAtTimes(
                        chunks[window],
                        filterExpression,
                        includeFilteredValues,
                        paging));
                },
                pageType,
                pageSize,
                operationTimeoutSeconds,
                maxConcurrency,
                queueCapacity,
                batchMaxTags,
                batchMaxEvents);
        }

        private static AFTimeRange[] CopyTimeRanges(IList<AFTimeRange> timeRanges)
        {
            if (timeRanges == null)
            {
                throw new ArgumentNullException("timeRanges");
            }
            if (timeRanges.Count == 0)
            {
                throw new ArgumentException("timeRanges must not be empty", "timeRanges");
            }
            AFTimeRange[] copy = new AFTimeRange[timeRanges.Count];
            for (int i = 0; i < timeRanges.Count; i++)
            {
                copy[i] = timeRanges[i];
            }
            return copy;
        }

        internal static List<AFTime>[] SplitTimes(IList<AFTime> times, int timesPerChunk)
        {
            int total = times.Count;
            int chunkCount = (int)(((long)total + timesPerChunk - 1) / timesPerChunk);
            List<AFTime>[] chunks = new List<AFTime>[chunkCount];
            int cursor = 0;
            for (int c = 0; c < chunkCount; c++)
            {
                int size = total - cursor < timesPerChunk ? total - cursor : timesPerChunk;
                List<AFTime> chunk = new List<AFTime>(size);
                for (int k = 0; k < size; k++)
                {
                    chunk.Add(times[cursor++]);
                }
                chunks[c] = chunk;
            }
            return chunks;
        }

        private static ParallelBatchReader OpenParallelCore(
            PIPointList points,
            int windowCount,
            ParallelBatchReader.BatchQueryFunc queryFunc,
            PIPageType pageType,
            int pageSize,
            double operationTimeoutSeconds,
            int maxConcurrency,
            int queueCapacity,
            int batchMaxTags,
            int batchMaxEvents)
        {
            ColumnExtractor.EnsureLittleEndian();
            if (points == null)
            {
                throw new ArgumentNullException("points");
            }
            if (pageSize <= 0)
            {
                throw new ArgumentOutOfRangeException("pageSize", "pageSize must be positive");
            }
            if (maxConcurrency <= 0 || maxConcurrency > MaxAllowedConcurrency)
            {
                throw new ArgumentOutOfRangeException(
                    "maxConcurrency",
                    string.Format("maxConcurrency must be between 1 and {0}", MaxAllowedConcurrency));
            }
            if (queueCapacity <= 0)
            {
                throw new ArgumentOutOfRangeException("queueCapacity", "queueCapacity must be positive");
            }
            if (batchMaxTags <= 0)
            {
                throw new ArgumentOutOfRangeException("batchMaxTags", "batchMaxTags must be positive");
            }
            if (batchMaxEvents <= 0)
            {
                throw new ArgumentOutOfRangeException("batchMaxEvents", "batchMaxEvents must be positive");
            }
            if (double.IsNaN(operationTimeoutSeconds)
                || double.IsInfinity(operationTimeoutSeconds)
                || operationTimeoutSeconds < 0.0)
            {
                throw new ArgumentOutOfRangeException(
                    "operationTimeoutSeconds",
                    "operationTimeoutSeconds must be a finite non-negative number");
            }

            TimeSpan? timeout = null;
            if (operationTimeoutSeconds > 0.0)
            {
                double ticks = Math.Round(
                    operationTimeoutSeconds * TimeSpan.TicksPerSecond,
                    MidpointRounding.ToEven);
                // long.MaxValue (2^63 - 1) rounds up to 2^63 in IEEE 754 double
                if (ticks < 1.0 || ticks >= 9223372036854775808.0)
                {
                    throw new ArgumentOutOfRangeException(
                        "operationTimeoutSeconds",
                        "operationTimeoutSeconds must be within positive TimeSpan range");
                }
                timeout = TimeSpan.FromTicks((long)ticks);
            }

            if (points.Count == 0)
            {
                return ParallelBatchReader.Empty();
            }

            int bucketCount = ComputeBucketCount(points.Count, windowCount, maxConcurrency);
            PIPoint[][] bucketPoints = SplitPointBuckets(points, bucketCount);

            return new ParallelBatchReader(
                bucketPoints,
                windowCount,
                queryFunc,
                pageType,
                pageSize,
                timeout,
                maxConcurrency,
                queueCapacity,
                batchMaxTags,
                batchMaxEvents);
        }

        internal static int ComputeBucketCount(int pointCount, int windowCount, int maxConcurrency)
        {
            if (pointCount <= 1 || windowCount >= maxConcurrency)
            {
                return 1;
            }
            int needed = (maxConcurrency + windowCount - 1) / windowCount;
            if (needed < 1)
            {
                needed = 1;
            }
            if (needed > pointCount)
            {
                needed = pointCount;
            }
            return needed;
        }

        internal static PIPoint[][] SplitPointBuckets(PIPointList points, int bucketCount)
        {
            if (bucketCount <= 1)
            {
                PIPoint[] single = new PIPoint[points.Count];
                for (int i = 0; i < points.Count; i++)
                {
                    single[i] = points[i];
                }
                return new PIPoint[][] { single };
            }

            PIPoint[][] buckets = new PIPoint[bucketCount][];
            int total = points.Count;
            int baseSize = total / bucketCount;
            int remainder = total % bucketCount;
            int cursor = 0;

            for (int b = 0; b < bucketCount; b++)
            {
                int size = baseSize + (b < remainder ? 1 : 0);
                PIPoint[] bucket = new PIPoint[size];
                for (int k = 0; k < size; k++)
                {
                    bucket[k] = points[cursor++];
                }
                buckets[b] = bucket;
            }
            return buckets;
        }
    }
}
