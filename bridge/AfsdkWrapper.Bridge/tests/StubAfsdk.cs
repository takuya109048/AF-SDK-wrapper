using System;
using System.Collections.Generic;
using OSIsoft.AF.Time;

// 開発環境でのローカル単体テスト用最小スタブ。
// 型名・名前空間・構造体/クラス区分・プロパティ型は AVEVA AF SDK 公式リファレンスに一致させる。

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

    public class AFValue
    {
        public AFTime Timestamp { get; set; }
        public object Value { get; set; }
        public AFValueStatus Status { get; set; }

        public AFValue(object value, AFTime timestamp, AFValueStatus status)
        {
            Value = value;
            Timestamp = timestamp;
            Status = status;
        }
    }

    public class AFValues : List<AFValue>
    {
    }
}
