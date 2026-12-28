import unittest

from research_engine.reports.social_checks import check_social_report
from research_engine.schemas.social import SocialEvidence


class SocialReportChecksTest(unittest.TestCase):
    def test_news_fallback_claims_warn_without_rejecting_report(self):
        evidence = SocialEvidence(
            symbol="600519",
            requested_date="2026-12-12",
            status="available",
            source="get_stock_sentiment_unified",
            data="## 新闻情绪分析（备用数据源）\n情绪评级：偏多",
        )
        report = (
            "这是新闻回退摘要，但全部来自统一新闻源，且已经引发广泛讨论；"
            "少数高影响力新闻提升投资者对估值合理性的认可，并由官方公告和财经媒体转载。"
        )
        warnings = check_social_report(report, evidence)
        self.assertEqual(len(warnings), 5)
        self.assertTrue(any("来源一致性" in warning for warning in warnings))
        self.assertTrue(any("传播范围" in warning for warning in warnings))
        self.assertTrue(any("高影响力" in warning for warning in warnings))
        self.assertTrue(any("投资者认知" in warning for warning in warnings))
        self.assertTrue(any("来源类型" in warning for warning in warnings))

    def test_true_social_evidence_does_not_get_fallback_warning(self):
        evidence = SocialEvidence(
            symbol="600519",
            requested_date="2026-12-12",
            status="available",
            source="get_stock_sentiment_unified",
            data="真实社交媒体情绪数据：偏多，消息数5",
        )
        self.assertEqual(check_social_report("当前情绪偏多。", evidence), [])


if __name__ == "__main__":
    unittest.main()
