using System;
using System.Collections.Concurrent;
using System.Collections.Generic;
using System.Runtime.ExceptionServices;
using System.Threading;
using System.Threading.Tasks;
using OSIsoft.AF.Asset;
using OSIsoft.AF.Data;
using OSIsoft.AF.PI;
using OSIsoft.AF.Time;

namespace AfsdkWrapper.Bridge
{
    /// <summary>
    /// .NET 側の有界並列ワーカーと有界キューを用いて、時間窓順を厳密に保ちながら
    /// BatchColumnPackResult を遅延読み出しするパイプラインリーダー。
    /// </summary>
    public sealed class ParallelBatchReader : IDisposable
    {
        internal delegate IEnumerable<AFValues> BulkQueryFunc(
            PIPointList bucket,
            AFTimeRange timeRange,
            PIPagingConfiguration pagingConfig);

        private sealed class WindowState
        {
            public readonly BlockingCollection<BatchColumnPackResult> Queue;
            public int RemainingBuckets;

            public WindowState(int slotCapacity, int bucketCount)
            {
                Queue = new BlockingCollection<BatchColumnPackResult>(slotCapacity);
                RemainingBuckets = bucketCount;
            }
        }

        private struct WorkItem
        {
            public int WindowIndex;
            public int BucketIndex;
            public WindowState State;
        }

        private readonly PIPointList[] _buckets;
        private readonly AFTimeRange[] _timeRanges;
        private readonly BulkQueryFunc _queryFunc;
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
            _buckets = new PIPointList[0];
            _timeRanges = new AFTimeRange[0];
            _activeWindows = new Dictionary<int, WindowState>();
            _workers = new Task[0];
            _currentWindow = 0;
            _nextAdmitWindow = 0;
            _workersWaited = true;
            _disposed = false;
        }

        internal ParallelBatchReader(
            PIPointList[] buckets,
            AFTimeRange[] timeRanges,
            BulkQueryFunc queryFunc,
            PIPageType pageType,
            int pageSize,
            TimeSpan? operationTimeout,
            int maxConcurrency,
            int queueCapacity,
            int batchMaxTags,
            int batchMaxEvents)
        {
            _buckets = buckets;
            _timeRanges = timeRanges;
            _queryFunc = queryFunc;
            _pageType = pageType;
            _pageSize = pageSize;
            _operationTimeout = operationTimeout;
            _batchMaxTags = batchMaxTags;
            _batchMaxEvents = batchMaxEvents;

            int wCount = timeRanges.Length;
            int bCount = buckets.Length;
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
            if (_timeRanges.Length == 0)
            {
                return null;
            }

            while (_currentWindow < _timeRanges.Length)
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
                ws.Queue.Dispose();
                _currentWindow++;

                if (_nextAdmitWindow < _timeRanges.Length)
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
            WindowState ws = new WindowState(_slotCapacity, _buckets.Length);
            _activeWindows[w] = ws;
            for (int b = 0; b < _buckets.Length; b++)
            {
                WorkItem item = new WorkItem();
                item.WindowIndex = w;
                item.BucketIndex = b;
                item.State = ws;
                _workQueue.Add(item);
            }
            if (_nextAdmitWindow == _timeRanges.Length)
            {
                _workQueue.CompleteAdding();
            }
        }

        private void WorkerLoop()
        {
            BatchAccumulator accumulator = new BatchAccumulator();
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

            accumulator.Reset();
            try
            {
                IEnumerable<AFValues> stream = _queryFunc(
                    _buckets[item.BucketIndex],
                    _timeRanges[item.WindowIndex],
                    paging);

                using (IEnumerator<AFValues> enumerator = stream.GetEnumerator())
                {
                    while (enumerator.MoveNext())
                    {
                        token.ThrowIfCancellationRequested();
                        AFValues current = enumerator.Current;
                        if (current == null)
                        {
                            throw new ArgumentException("AFValues stream contains null entry");
                        }
                        if (accumulator.WouldExceedLimits(current.Count, _batchMaxTags, _batchMaxEvents))
                        {
                            item.State.Queue.Add(accumulator.Flush(item.WindowIndex), token);
                        }
                        accumulator.Append(current);
                        if (accumulator.TotalItems >= _batchMaxTags
                            || accumulator.TotalEventCount >= _batchMaxEvents)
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
                    item.State.Queue.CompleteAdding();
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
                pair.Value.Queue.Dispose();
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
            return OpenParallelCore(
                points,
                timeRanges,
                delegate(PIPointList bucket, AFTimeRange range, PIPagingConfiguration paging)
                {
                    return bucket.RecordedValues(
                        range,
                        boundaryType,
                        filterExpression,
                        includeFilteredValues,
                        paging,
                        maxCount);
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
            return OpenParallelCore(
                points,
                timeRanges,
                delegate(PIPointList bucket, AFTimeRange range, PIPagingConfiguration paging)
                {
                    return bucket.InterpolatedValues(
                        range,
                        interval,
                        filterExpression,
                        includeFilteredValues,
                        paging);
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
            return OpenParallelCore(
                points,
                timeRanges,
                delegate(PIPointList bucket, AFTimeRange range, PIPagingConfiguration paging)
                {
                    return bucket.PlotValues(range, intervals, paging);
                },
                pageType,
                pageSize,
                operationTimeoutSeconds,
                maxConcurrency,
                queueCapacity,
                batchMaxTags,
                batchMaxEvents);
        }

        private static ParallelBatchReader OpenParallelCore(
            PIPointList points,
            IList<AFTimeRange> timeRanges,
            ParallelBatchReader.BulkQueryFunc queryFunc,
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
            if (timeRanges == null)
            {
                throw new ArgumentNullException("timeRanges");
            }
            if (timeRanges.Count == 0)
            {
                throw new ArgumentException("timeRanges must not be empty", "timeRanges");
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
                timeout = TimeSpan.FromSeconds(operationTimeoutSeconds);
            }

            if (points.Count == 0)
            {
                return ParallelBatchReader.Empty();
            }

            AFTimeRange[] rangeCopy = new AFTimeRange[timeRanges.Count];
            for (int i = 0; i < timeRanges.Count; i++)
            {
                rangeCopy[i] = timeRanges[i];
            }

            int bucketCount = ComputeBucketCount(points.Count, rangeCopy.Length, maxConcurrency);
            PIPointList[] buckets = SplitPointList(points, bucketCount);

            return new ParallelBatchReader(
                buckets,
                rangeCopy,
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

        internal static PIPointList[] SplitPointList(PIPointList points, int bucketCount)
        {
            if (bucketCount <= 1)
            {
                PIPointList single = new PIPointList();
                for (int i = 0; i < points.Count; i++)
                {
                    single.Add(points[i]);
                }
                return new PIPointList[] { single };
            }

            PIPointList[] buckets = new PIPointList[bucketCount];
            int total = points.Count;
            int baseSize = total / bucketCount;
            int remainder = total % bucketCount;
            int cursor = 0;

            for (int b = 0; b < bucketCount; b++)
            {
                int size = baseSize + (b < remainder ? 1 : 0);
                PIPointList bucket = new PIPointList();
                for (int k = 0; k < size; k++)
                {
                    bucket.Add(points[cursor++]);
                }
                buckets[b] = bucket;
            }
            return buckets;
        }
    }
}
