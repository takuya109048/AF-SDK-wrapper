"""疑似 System.Collections.Generic 名前空間（List・Dictionary・KeyValuePair と例外）。

クラスの実体は afsdk_fake.net・afsdk_fake.exceptions に定義する。
"""

from afsdk_fake.exceptions import KeyNotFoundException
from afsdk_fake.net import Dictionary, KeyValuePair, List

__all__ = ["Dictionary", "KeyNotFoundException", "KeyValuePair", "List"]
