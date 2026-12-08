"""ラッパーの例外の基底。adapters の例外はこれらを継承する。"""


class AfsdkWrapperError(Exception):
    """ラッパーが送出するすべての例外の基底クラス。"""


class InvalidArgumentError(AfsdkWrapperError):
    """引数の不正。"""
