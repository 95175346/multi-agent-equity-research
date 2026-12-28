"""跨阶段传递少量可复核事实，不从模型正文反推金额或数据可用性。"""

import re
from datetime import date
from decimal import Decimal

from pydantic import BaseModel, ConfigDict

from ..data.financial_evidence import cny_to_yi
from ..schemas.fundamentals import FundamentalMetric
from .metric_scope import metric_scope_issues

_CASH = r"经营(?:活动(?:产生的)?)?(?:性)?现金流(?:量)?(?:净额)?"
_PROFIT = r"(?:归母)?净利润"
_COMPARISON = re.compile(
    rf"(?P<left>{_CASH}|{_PROFIT})[为达约仅有人民币，,（()）\d.亿元]*"
    rf"(?:显著|明显|远|大幅|略)?(?P<op>高于|超过|超|低于|小于|大于|等于|[><=])"
    rf"(?:同期)?(?P<right>{_CASH}|{_PROFIT})"
)
NEWS_CONFLICT = "新闻缺失不能断言事件未发生"
_NO_EVENTS = re.compile(
    r"(?:无|没有|未出现|未发生|未有|不存在|未发布|没有发布)(?:任何|可验证的?|重大|明显|实质性|相关|新增|公司|负面|利空)*"
    r"(?:公告|新闻|事件披露|负面消息|利空)(?!数据|来源|标题|材料|覆盖|证据|样本|可用|可供|可查)"
    r"|(?:无|没有|未发生|未出现)(?:重大)?负面事件"
)
_REJECTED_INFERENCE = re.compile(
    r'(?:不得(?:据此)?|不据此)推断(?:["“]?(?:' + _NO_EVENTS.pattern + r')["”]?){1,3}'
)
_FUTURE_WINDOW = re.compile(
    r"未来(?:一段时间|[一二三四五六七八九十半两\d]+个?(?:交易日|日|天|周|月|季度|年))内?[，,]"
    r"(?!(?:公司|市场|该股)?(?:目前|当前|此前|本期|截至|已经|过去|今日))"
)


def unavailable_news_report(analysis_date: date | str, status: str) -> str:
    """实时分析和历史分支回放使用同一份缺数说明。"""
    reason = "标题查询失败" if status == "error" else "未取得有效新闻标题"
    cutoff = f"截至 {analysis_date}，" if analysis_date else ""
    return (f"## 新闻数据可用性\n{cutoff}{reason}。"
            "当前资料不足，无法判断是否有公告或其他事件，也无法评估新闻影响。")


class EvidenceChecks(BaseModel):
    model_config = ConfigDict(frozen=True)

    news_unavailable: bool = False
    period: str = ""
    cash: Decimal | None = None
    profit: Decimal | None = None

    @property
    def instruction(self) -> str:
        lines = []
        if self.news_unavailable:
            lines.append("新闻工具未取得有效标题。只能说明数据不足，无法判断事件是否发生。"
                         "仅在资料限制中说明，禁止推断没有公告、负面事件或风险消失。"
                         "不把数据缺失作为方向证据。")
        if self.cash is not None and self.profit is not None:
            op = "高于" if self.cash > self.profit else "低于" if self.cash < self.profit else "等于"
            lines.append(f"截至{self.period}的同口径财务快照：经营现金流{self.cash}亿元，"
                         f"{op}归母净利润{self.profit}亿元。引用时原样使用，优先于转述。"
                         "仅凭此关系不能判断盈利质量。")
        return "\n【本期工具证据核对】\n" + "\n".join(lines) if lines else ""

    def summary(self) -> str:
        """交付给读者和下游的工具事实，省略模型指令。"""
        facts = []
        if self.cash is not None and self.profit is not None:
            facts.append(f"截至{self.period}，经营现金流{self.cash}亿元，归母净利润{self.profit}亿元。")
        if self.news_unavailable:
            facts.append("未取得有效新闻标题，事件情况待核实。")
        return "".join(facts)

    def issues(self, text: str) -> list[str]:
        """只检测明确的断言和本期直接比较，不做开放式事实判断。"""
        text = re.sub(r"[ \t*]", "", text)
        issues = []
        if self.news_unavailable:
            # 保留紧邻的未来时间状语，如“未来一周内，公司未出现负面事件”。
            news_text = _FUTURE_WINDOW.sub(lambda match: match[0][:-1], text)
            for clause in re.split(r"[，,。；;！？\n]", news_text):
                # 仅跳过被明确否定的推断，同句后面的肯定断言仍要检查。
                clause = _REJECTED_INFERENCE.sub("", clause)
                if _NO_EVENTS.search(clause) and not re.search(
                    r"(?:不能|不可|不应|不代表|无法|不等于|并非|是否|难以|不意味着|若|假设|未来|前提|不说明)", clause
                ):
                    issues.append(NEWS_CONFLICT)
                    break
        if self.cash is None or self.profit is None:
            return issues
        for sentence in re.split(r"[。；！？\n]", text):
            if re.search(r"去年|上年|上期|历史|预测|预计|单季", sentence):
                continue
            for label, pattern, expected in (("经营现金流", _CASH, self.cash),
                                             ("归母净利润", "归母净利润", self.profit)):
                for value in re.findall(
                    rf"{pattern}(?:为|达|仅为|约为|约|：|（)?(?:人民币)?(-?\d+(?:,\d{{3}})*(?:\.\d+)?)亿元",
                    sentence,
                ):
                    amount = Decimal(value.replace(",", ""))
                    if abs(amount - expected) > Decimal("0.5") * Decimal(10) ** amount.as_tuple().exponent:
                        issues.append(f"{label}金额与本期快照不符")
            for match in _COMPARISON.finditer(sentence):
                left_cash = "现金" in match["left"]
                if left_cash == ("现金" in match["right"]):
                    continue
                a, b = (self.cash, self.profit) if left_cash else (self.profit, self.cash)
                op = match["op"]
                if op in ("高于", "超过", "超", "大于", ">"):
                    correct = a > b
                elif op in ("低于", "小于", "<"):
                    correct = a < b
                else:
                    correct = a == b
                if not correct:
                    issues.append("经营现金流与净利润比较方向错误")
        return list(dict.fromkeys(issues))


def reviewed_text(text: str, checks: EvidenceChecks, *, percentile_scope: str = "") -> tuple[str, list[str]]:
    """内容告警与执行失败分开。隔离冲突行，保留其余正文和工具摘要。"""
    def inspect(draft: str) -> list[str]:
        return checks.issues(draft) + metric_scope_issues(draft, percentile_scope)

    issues = inspect(text)
    if not issues:
        return text, []
    retained = "\n".join(line for line in text.splitlines() if not inspect(line)).strip()
    # 跨行关联的冲突不能靠删除单行解决。
    if inspect(retained):
        retained = ""
    facts = checks.summary()
    if percentile_scope:
        facts += next((line for line in percentile_scope.splitlines() if line.startswith("历史分位（")), "")
    warning = "> 部分表述与本期证据冲突，已隔离待核实。工具记录如下。"
    return "\n\n".join(filter(None, (retained, warning, facts))), issues


def financial_checks(metrics: dict[str, FundamentalMetric] | None) -> EvidenceChecks:
    metrics = metrics or {}
    a, b = metrics.get("operating_cash_flow"), metrics.get("net_profit_attributable")
    if (not a or not b or not a.period_end or a.period_end != b.period_end
            or a.basis != b.basis or a.window_start != b.window_start
            or any(m.unit != "currency" or m.currency != "CNY" for m in (a, b))):
        return EvidenceChecks()

    return EvidenceChecks(period=a.period_end.isoformat(), cash=cny_to_yi(a.value), profit=cny_to_yi(b.value))
