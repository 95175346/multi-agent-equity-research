"""可以通过工具结果回传的数据错误。"""

class MarketEvidenceError(ValueError):
    """工具可安全回传给模型和调用方的行情取证错误。"""
