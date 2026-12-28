"""从上游工具证据生成确定性的指标口径摘要，避免模型跨报告混用窗口。"""

from __future__ import annotations

from collections import defaultdict
from collections.abc import Mapping
from dataclasses import dataclass
import re
from typing import Any

_METRIC_LABELS = {
    "pe": "PE",
    "pe_ttm": "PE(TTM)",
    "pb": "PB",
    "ps_ttm": "PS(TTM)",
    "pcf_ttm": "PCF(TTM)",
}


def _normalize_metric_label(label: str) -> str:
    aliases = {
        "PE_TTM": "PE(TTM)", "PS(TTM)": "PS(TTM)", "PS_TTM": "PS(TTM)", "PS": "PS(TTM)",
        "PCF_TTM": "PCF(TTM)", "PCF": "PCF(TTM)", "PE": "PE", "PB": "PB",
    }
    return aliases.get(label, label)


def _mapping(value: Any) -> Mapping[str, Any]:
    if hasattr(value, "model_dump"):
        value = value.model_dump(mode="json")
    return value if isinstance(value, Mapping) else {}


def _sequence(value: Any) -> list[Any]:
    if hasattr(value, "model_dump"):
        value = value.model_dump(mode="json")
    return value if isinstance(value, list) else []


def _format_pct(value: Any) -> str | None:
    if not isinstance(value, (int, float)):
        return None
    return f"{float(value):.2f}%"


def _percentile_position(value: Any) -> str:
    if not isinstance(value, (int, float)):
        return "方向未提供"
    percentile = float(value)
    if percentile >= 75:
        return "高百分位：数值越高表示当前指标越接近历史区间上端"
    if percentile <= 25:
        return "低百分位：数值越低表示当前指标越接近历史区间下端"
    return "中间百分位"


def _percentile_text(label: str, value: Any) -> str | None:
    rendered = _format_pct(value)
    if rendered is None:
        return None
    return f"{label} {rendered}（{_percentile_position(value)}）"


def _format_number(value: Any) -> str | None:
    if not isinstance(value, (int, float)):
        return None
    number = float(value)
    if number.is_integer():
        return str(int(number))
    return f"{number:.2f}".rstrip("0").rstrip(".")


def _strip_decimal_zeros(value: str) -> str:
    return value.rstrip("0").rstrip(".") if "." in value else value


def _sample_text(value: Any) -> str:
    if isinstance(value, (int, float)):
        return f"{int(value)} 个有效交易日"
    return "有效交易日样本数未提供"


def _fundamentals_scope(branch: Mapping[str, Any]) -> list[str]:
    evidence = _mapping(branch.get("evidence"))
    lines: list[str] = []
    historical = _mapping(evidence.get("historical_valuation"))
    status = historical.get("status") or "missing"
    if status == "available":
        source = str(historical.get("source") or "未标注")
        groups: dict[tuple[Any, Any, Any], list[str]] = defaultdict(list)
        for key, raw in _mapping(historical.get("data")).items():
            metric = _mapping(raw)
            if metric.get("unit") not in (None, "percent"):
                continue
            rendered = _percentile_text(_METRIC_LABELS.get(str(key), str(key)), metric.get("value"))
            if rendered is None:
                continue
            groups[(
                metric.get("window_start") or "未提供",
                metric.get("actual_data_date") or "未提供",
                metric.get("sample_count"),
            )].append(rendered)
        for (start, end, sample_count), values in groups.items():
            lines.append(
                f"- fundamentals_report 历史分位（窗口 {start} 至 {end}，"
                f"{_sample_text(sample_count)}，来源 {source}）：{'、'.join(values)}。"
            )
    else:
        reason = historical.get("reason")
        suffix = f"（{reason}）" if reason else ""
        lines.append(f"- fundamentals_report 历史分位：{status}{suffix}。")

    peer = _mapping(evidence.get("peer_comparison"))
    peer_status = peer.get("status") or "missing"
    if peer_status == "available":
        peer_data = _mapping(peer.get("data"))
        industry = peer_data.get("industry") or "行业未提供"
        lines.append(
            f"- fundamentals_report 同业对比：available，行业 {industry}，"
            f"来源 {peer.get('source') or '未标注'}。"
        )
    else:
        reason = peer.get("reason")
        suffix = f"（{reason}）" if reason else ""
        lines.append(f"- fundamentals_report 同业对比：{peer_status}{suffix}。")
    return lines


def _valuation_scope(branch: Mapping[str, Any]) -> list[str]:
    evidence = _mapping(branch.get("evidence"))
    historical_lines: list[str] = []
    peer_lines: list[str] = []
    for entry in _sequence(evidence.get("results")):
        item = _mapping(entry)
        tool = item.get("tool")
        result = _mapping(item.get("result"))
        if tool == "get_current_valuation_snapshot_tool":
            status = result.get("status") or "missing"
            if status == "available":
                data = _mapping(result.get("data"))
                parts = []
                for key, label in (("pe", "PE（静态）"), ("pe_ttm", "PE(TTM)"), ("pb", "PB"), ("ps_ttm", "PS(TTM)")):
                    rendered = _format_number(data.get(key))
                    if rendered is not None:
                        parts.append(f"{label} {rendered}")
                if parts:
                    historical_lines.append(
                        f"- valuation_report 估值快照（实际日期 {result.get('date') or '未提供'}，"
                        f"来源 {result.get('source') or '未标注'}）：{'，'.join(parts)}。"
                    )
        elif tool == "get_historical_valuation_percentile_tool":
            status = result.get("status") or "missing"
            if status != "available":
                reason = result.get("reason")
                suffix = f"（{reason}）" if reason else ""
                historical_lines.append(f"- valuation_report 历史分位：{status}{suffix}。")
                continue
            start = result.get("window_start") or "未提供"
            end = result.get("window_end") or "未提供"
            years = result.get("lookback_years")
            source = str(result.get("source") or "未标注")
            groups: dict[Any, list[str]] = defaultdict(list)
            for key, raw in _mapping(result.get("data")).items():
                metric = _mapping(raw)
                if metric.get("status") not in (None, "available"):
                    continue
                rendered = _percentile_text(_METRIC_LABELS.get(str(key), str(key)), metric.get("percentile"))
                if rendered is None:
                    continue
                groups[metric.get("sample_count")].append(rendered)
            for sample_count, values in groups.items():
                window = f"窗口 {start} 至 {end}"
                if isinstance(years, (int, float)):
                    window += f"，近 {int(years)} 年"
                historical_lines.append(
                    f"- valuation_report 历史分位（{window}，{_sample_text(sample_count)}，"
                    f"来源 {source}）：{'、'.join(values)}。"
                )
        elif tool == "get_peer_comparison":
            status = result.get("status") or "missing"
            if status == "available":
                industry = result.get("industry") or "行业未提供"
                parts = []
                target = _format_number(result.get("target_static_pe"))
                median = _format_number(result.get("industry_static_pe_median"))
                mean = _format_number(result.get("industry_static_pe_mean"))
                sample = _format_number(result.get("sample_count"))
                if target is not None:
                    parts.append(f"个股静态PE {target}")
                if median is not None:
                    parts.append(f"静态PE中位数 {median}")
                if mean is not None:
                    parts.append(f"算术平均 {mean}")
                if sample is not None:
                    parts.append(f"样本 {sample}")
                detail = f"，{'，'.join(parts)}" if parts else ""
                coverage = str(result.get("coverage") or "").strip()
                suffix = f" {coverage}" if coverage else ""
                peer_lines.append(
                    f"- valuation_report 同业对比：available，行业 {industry}{detail}，"
                    f"来源 {result.get('source') or '未标注'}。{suffix}"
                )
            else:
                reason = result.get("reason")
                suffix = f"（{reason}）" if reason else ""
                peer_lines.append(f"- valuation_report 同业对比：{status}{suffix}。")
    return historical_lines + peer_lines


def historical_percentile_summary(metrics: Mapping[str, Any] | None) -> str:
    """把基本面工具返回的历史分位渲染为确定性解释，供成稿前提示使用。"""

    if not metrics:
        return ""
    values: list[str] = []
    window_start = None
    actual_date = None
    sample_count = None
    for key, raw in metrics.items():
        metric = _mapping(raw)
        if metric.get("unit") not in (None, "percent"):
            continue
        rendered = _percentile_text(_METRIC_LABELS.get(str(key), str(key)), metric.get("value"))
        if rendered is None:
            continue
        values.append(rendered)
        window_start = window_start or metric.get("window_start")
        actual_date = actual_date or metric.get("actual_data_date")
        sample_count = sample_count or metric.get("sample_count")
    if not values:
        return ""
    return (
        "【确定性历史分位解释】\n"
        f"历史分位（窗口 {window_start or '未提供'} 至 {actual_date or '未提供'}，"
        f"{_sample_text(sample_count)}）：{'、'.join(values)}。\n"
        "百分位范围为 0–100，越接近 100 表示当前指标在样本窗口中越高，越接近 0 表示越低。"
        "高分位不得写成低位、极低或仅高于少量交易日。PE（静态）与 PE(TTM)（滚动）分位不同，不得互称或套用。"
    )


def build_metric_scope(branch_results: Mapping[str, Any] | None) -> str:
    """生成只包含工具证据和窗口绑定的下游提示块。"""

    branches = branch_results or {}
    fundamentals = _fundamentals_scope(_mapping(branches.get("fundamentals_analyst")))
    valuation = _valuation_scope(_mapping(branches.get("valuation_analyst")))
    if not fundamentals and not valuation:
        return ""
    lines = [
        "【确定性指标口径】",
        "以下内容直接由本次上游工具证据生成。引用历史分位时必须保留所属报告、窗口和样本范围，禁止跨报告套用窗口。",
        *fundamentals,
        *valuation,
    ]
    has_fundamental_hist = any("fundamentals_report 历史分位（窗口" in line for line in fundamentals)
    has_valuation_hist = any("valuation_report 历史分位（窗口" in line for line in valuation)
    if has_fundamental_hist and has_valuation_hist:
        lines.append(
            "- 口径约束：两份报告的历史分位窗口相互独立，必须分别保留窗口和数值，"
            "不得把一个报告的窗口套给另一个报告的数值。"
        )
    lines.append(
        "- 百分位解释：历史分位范围为 0–100，越接近 100 表示当前指标在样本窗口中越高，"
        "越接近 0 表示越低；高百分位不能写成低位或极低。"
    )
    lines.append("- 同业统计名称：中位数和算术平均数是不同口径，不得互相替换或混称。跨口径比较必须标明目标指标与行业指标是否为滚动或静态。")
    lines.append("- 估值指标名称：PE（静态）与 PE(TTM)（滚动）是不同指标，分位与数值不得互相套用。")
    return "\n".join(lines)


_METRIC_TOKEN_RE = re.compile(
    r"PE\(TTM\)|PE_TTM|PE(?!\()|PB|PS\(TTM\)|PS_TTM|PS(?!\()|PCF\(TTM\)|PCF_TTM"
)


def _direction_describes_metric(sentence: str, metric: str, pattern: str) -> bool:
    tokens = [
        (_normalize_metric_label(match.group(0)), match.start())
        for match in _METRIC_TOKEN_RE.finditer(sentence)
    ]
    if not tokens:
        return False
    target = _normalize_metric_label(metric)
    for match in re.finditer(pattern, sentence):
        position = match.start()
        nearest, _ = min(tokens, key=lambda item: abs(item[1] - position))
        if nearest == target:
            return True
    return False


def _metric_present(metric: str, sentence: str) -> bool:
    if metric in {"PE", "PS", "PCF"}:
        return bool(re.search(rf"{re.escape(metric)}(?!\(TTM\)|_TTM)", sentence))
    return metric in sentence


@dataclass(frozen=True)
class _WindowSpec:
    report: str
    start: str
    end: str
    sample_count: int
    values: tuple[tuple[str, float], ...]


_WINDOW_LINE_RE = re.compile(
    r"^-\s+(fundamentals_report|valuation_report)\s*历史分位（窗口\s*"
    r"(\d{4}-\d{2}-\d{2})\s*至\s*(\d{4}-\d{2}-\d{2})[^）]*?"
    r"(\d+)\s*个有效交易日[^）]*）：(.+)$"
)
_METRIC_PCT_RE = re.compile(
    r"(PE\(TTM\)|PE|PB|PS\(TTM\)|PS|PCF\(TTM\)|PCF)\s*(\d+(?:\.\d+)?)%"
)


def _pct_token(value: float) -> str:
    return f"{float(value):.2f}".rstrip("0").rstrip(".") + "%"


def _normalized_dates(text: str) -> str:
    return re.sub(
        r"(20\d{2})年(\d{1,2})月(\d{1,2})日",
        lambda match: f"{match.group(1)}-{int(match.group(2)):02d}-{int(match.group(3)):02d}",
        text,
    )


def _window_specs(scope: str) -> list[_WindowSpec]:
    specs: list[_WindowSpec] = []
    for raw_line in scope.splitlines():
        match = _WINDOW_LINE_RE.match(raw_line.strip())
        if not match:
            continue
        values = tuple(
            (_normalize_metric_label(item.group(1)), float(item.group(2)))
            for item in _METRIC_PCT_RE.finditer(match.group(5))
        )
        if not values:
            continue
        specs.append(_WindowSpec(
            report=match.group(1),
            start=match.group(2),
            end=match.group(3),
            sample_count=int(match.group(4)),
            values=values,
        ))
    return specs


def _window_coverage_issues(text: str, scope: str) -> list[str]:
    specs = _window_specs(scope)
    if len(specs) < 2:
        return []
    normalized = _normalized_dates(text)
    metric_to_specs: dict[str, set[int]] = defaultdict(set)
    for index, spec in enumerate(specs):
        for metric, _ in spec.values:
            metric_to_specs[metric].add(index)
    overlapping = {metric for metric, indexes in metric_to_specs.items() if len(indexes) > 1}
    if not overlapping:
        return []
    cited_specs: set[int] = set()
    cited_metrics: set[str] = set()
    for index, spec in enumerate(specs):
        for metric, value in spec.values:
            if metric in overlapping and _pct_token(value) in normalized:
                cited_specs.add(index)
                cited_metrics.add(metric)
    if not cited_specs:
        return []

    required = set()
    for metric in cited_metrics:
        required.update(metric_to_specs[metric])
    missing: list[str] = []
    for index in sorted(required):
        spec = specs[index]
        cited_values = [value for metric, value in spec.values if metric in cited_metrics]
        has_dates = spec.start in normalized and spec.end in normalized
        has_count = bool(re.search(rf"{spec.sample_count}个(?:有效)?交易日", normalized))
        has_value = any(_pct_token(value) in normalized for value in cited_values)
        if not (has_dates and has_count and has_value):
            rendered = "、".join(
                f"{metric} {_pct_token(value)}"
                for metric, value in spec.values if metric in cited_metrics
            )
            missing.append(
                f"{spec.report}窗口 {spec.start} 至 {spec.end}"
                f"（{spec.sample_count}个有效交易日，{rendered}）"
            )
    issues: list[str] = []
    if missing:
        issues.append("多窗口历史分位缺少完整对照：报告引用同一指标的不同窗口时，应同时保留 " + "；".join(missing))

    token_owners: dict[str, set[int]] = defaultdict(set)
    marker_owners: dict[str, set[int]] = defaultdict(set)
    for index, spec in enumerate(specs):
        for _, value in spec.values:
            token_owners[_pct_token(value)].add(index)
        marker_owners[spec.start].add(index)
        marker_owners[spec.end].add(index)
    unique_markers = {
        marker: next(iter(owners))
        for marker, owners in marker_owners.items()
        if len(owners) == 1
    }
    if not unique_markers:
        return issues
    for sentence in re.split(r"[。；;\n]", normalized):
        if not any(marker in sentence for marker in unique_markers):
            continue
        segments: list[tuple[str, set[int]]] = []
        current = ""
        current_specs: set[int] = set()
        for part in re.split(r"[，,]", sentence):
            part_specs = {
                index for marker, index in unique_markers.items() if marker in part
            }
            if part_specs and current_specs and not part_specs.issubset(current_specs):
                segments.append((current, current_specs))
                current = part
                current_specs = set(part_specs)
            else:
                current = (current + "，" + part) if current else part
                current_specs |= part_specs
        if current:
            segments.append((current, current_specs))
        for region, region_specs in segments:
            if len(region_specs) != 1:
                continue
            spec_index = next(iter(region_specs))
            wrong_tokens = [
                token for token, owners in token_owners.items()
                if spec_index not in owners and token in region
            ]
            if wrong_tokens:
                correct = specs[next(iter(token_owners[wrong_tokens[0]]))]
                issues.append(
                    f"窗口与分位数值疑似错配：{wrong_tokens[0]} 属于 {correct.start} 至 {correct.end} 窗口，"
                    f"却靠近 {specs[spec_index].start} 至 {specs[spec_index].end} 窗口"
                )
                break
        if any(issue.startswith("窗口与分位数值疑似错配") for issue in issues):
            break
    return issues


def _peer_coverage_issues(text: str, scope: str) -> list[str]:
    peer_line = next((line for line in scope.splitlines() if "valuation_report 同业对比" in line), "")
    median_match = re.search(r"静态PE中位数\s*(\d+(?:\.\d+)?)", peer_line)
    mean_match = re.search(r"算术平均\s*(\d+(?:\.\d+)?)", peer_line)
    if not (median_match and mean_match):
        return []
    normalized = text.replace(" ", "")
    if not re.search(r"同业|同行|行业[^。；;\n]{0,12}(?:PE|市盈率|估值)", normalized):
        return []
    median = _strip_decimal_zeros(median_match.group(1))
    mean = _strip_decimal_zeros(mean_match.group(1))
    issues: list[str] = []
    if re.search(
        r"同业对比(?:维度|数据)?(?:缺失|完全缺失|未提供)|同业数据缺失|没有任何同业",
        normalized,
    ):
        issues.append("同业对比覆盖范围错误：确定性口径已返回静态PE中位数和算术平均，不能概括为整体缺失")
    missing = []
    if median not in normalized:
        missing.append(f"静态PE中位数 {median}")
    if mean not in normalized:
        missing.append(f"算术平均 {mean}")
    if missing:
        issues.append("同业对比说明不完整：确定性口径已提供 " + "、".join(missing))
    if not re.search(
        r"缺少|缺乏|缺失|未提供|仅(?:有|提供|获取|覆盖)?|局限|不完整|无法[^。；;\n]{0,12}(?:多维|滚动|排名|可比)|样本[^。；;\n]{0,6}有限",
        normalized,
    ):
        issues.append("同业对比说明缺少覆盖边界：应写明已返回静态PE统计量，同时说明多维同业指标缺口")
    return issues


_REPORT_LABELS = {
    "fundamentals_report": "基本面报告",
    "valuation_report": "估值报告",
}


def _peer_statistics(scope: str) -> dict[str, str]:
    peer_line = next((line for line in scope.splitlines() if "valuation_report 同业对比" in line), "")
    median_match = re.search(r"静态PE中位数\s*(\d+(?:\.\d+)?)", peer_line)
    mean_match = re.search(r"算术平均\s*(\d+(?:\.\d+)?)", peer_line)
    if not (median_match and mean_match):
        return {}
    sample_match = re.search(r"样本\s*(\d+(?:\.\d+)?)", peer_line)
    if "个股排名缺失" in peer_line or "仅比较同日静态PE" in peer_line:
        limitation = "缺少滚动PE、PB、PS及可比公司排名等多维同业指标"
    else:
        limitation = "多维同业指标覆盖有限"
    return {
        "median": _strip_decimal_zeros(median_match.group(1)),
        "mean": _strip_decimal_zeros(mean_match.group(1)),
        "sample": (_strip_decimal_zeros(sample_match.group(1)) if sample_match else ""),
        "limitation": limitation,
    }


def metric_scope_disclosure(metric_scope: str) -> str:
    """把确定性窗口与同业覆盖范围写成可直接附入最终简报的简短说明。"""
    scope = str(metric_scope or "")
    if not scope:
        return ""
    specs = _window_specs(scope)
    sentences: list[str] = []
    for spec in specs:
        values = "、".join(
            f"{metric} {_format_pct(value)}" for metric, value in spec.values
        )
        label = _REPORT_LABELS.get(spec.report, spec.report)
        sentences.append(
            f"{label}历史分位窗口为 {spec.start} 至 {spec.end}"
            f"（{spec.sample_count} 个有效交易日），{values}。"
        )
    peer = _peer_statistics(scope)
    if peer:
        sample = f"（样本 {peer['sample']}）" if peer.get("sample") else ""
        sentences.append(
            f"同业对比已返回行业静态PE中位数 {peer['median']}、"
            f"算术平均 {peer['mean']}{sample}，{peer['limitation']}。"
        )
    if len(specs) > 1:
        sentences.append("不同历史窗口口径相互独立，需分别解读。")
    return "指标口径说明：" + "".join(sentences) if sentences else ""


def repair_peer_coverage_text(report: str, metric_scope: str) -> tuple[str, bool]:
    """仅在已有同业统计基准时，纠正风险报告中的绝对缺失表述。"""
    scope = str(metric_scope or "")
    if not report.strip() or not scope:
        return report, False
    peer = _peer_statistics(scope)
    if not peer:
        return report, False
    sample = f"，样本 {peer['sample']}" if peer.get("sample") else ""
    replacement = (
        f"同业对比数据不完整（已返回行业静态PE中位数 {peer['median']}、"
        f"算术平均 {peer['mean']}{sample}；{peer['limitation']}）"
    )
    patterns = (
        r"同业对比(?:维度|数据)?完全缺失",
        r"同业对比(?:维度|数据)?缺失",
        r"同业数据缺失",
    )
    updated = report
    for pattern in patterns:
        updated, count = re.subn(pattern, replacement, updated, count=1)
        if count:
            break
    return updated, updated != report


def _repair_peer_statistic_labels(report: str, peer: Mapping[str, str]) -> str:
    """Correct deterministic median/mean label swaps without changing values."""

    median = str(peer.get("median") or "")
    mean = str(peer.get("mean") or "")
    if not median or not mean or median == mean:
        return report
    # "行业均值（6.83倍）" must be "行业静态PE中位数（6.83倍）".
    pattern_median_as_mean = re.compile(
        rf"(?P<prefix>行业|算术)?均值(?P<sep>[（(:：为约\s]{{0,8}})(?P<num>{re.escape(median)})(?P<unit>倍)?"
    )
    def replace_median(match: re.Match[str]) -> str:
        label = "行业静态PE中位数" if match.group("prefix") == "行业" else "静态PE中位数"
        return f"{label}{match.group('sep')}{match.group('num')}{match.group('unit') or ''}"
    report = pattern_median_as_mean.sub(replace_median, report)
    # "中位数（8.74倍）" must be "算术平均（8.74倍）".
    pattern_mean_as_median = re.compile(
        rf"中位数(?P<sep>[（(:：为约\s]{{0,8}})(?P<num>{re.escape(mean)})(?P<unit>倍)?"
    )
    report = pattern_mean_as_median.sub(
        lambda match: f"算术平均{match.group('sep')}{match.group('num')}{match.group('unit') or ''}",
        report,
    )
    return report


def _repair_peer_only_median_sentences(report: str, peer: Mapping[str, str]) -> str:
    """Correct sentences that imply only median exists when mean is also available."""

    median = str(peer.get("median") or "")
    mean = str(peer.get("mean") or "")
    if not median or not mean:
        return report
    parts = re.split(r"([。；;\n])", report)
    median_match = re.compile(
        rf"中位数(?P<sep>\s*)(?P<num>{re.escape(median)})(?P<unit>倍)?"
    )
    for index in range(0, len(parts), 2):
        sentence = parts[index]
        if (
            "同业对比仅提供" not in sentence
            or "中位数" not in sentence
            or re.search(r"算术平均|均值", sentence)
        ):
            continue
        sentence = sentence.replace("同业对比仅提供", "同业对比已提供", 1)
        sentence = median_match.sub(
            lambda match: (
                f"中位数{match.group('sep')}{match.group('num')}"
                f"{match.group('unit') or ''}和算术平均{mean}倍"
            ),
            sentence,
            count=1,
        )
        parts[index] = sentence
    return "".join(parts)


def repair_metric_scope_text(report: str, metric_scope: str) -> tuple[str, bool]:
    """在模型重试后仍遗漏口径时做确定性补充，保证最终简报事实完整。"""
    scope = str(metric_scope or "")
    if not report.strip() or not scope:
        return report, False
    original = report
    peer = _peer_statistics(scope)
    if peer:
        report = _repair_peer_statistic_labels(report, peer)
        report = _repair_peer_only_median_sentences(report, peer)
        for pattern, replacement in (
            (r"同业对比维度缺失", "同业对比维度不完整"),
            (r"同业对比数据缺失", "同业对比数据不完整"),
            (r"同业数据缺失", "同业数据不完整"),
            (r"同业对比完全缺失", "同业对比部分可用"),
        ):
            report = re.sub(pattern, replacement, report)
    issues = metric_scope_issues(
        report, scope,
        require_window_coverage=True,
        require_peer_statistics=True,
    )
    if not issues:
        return report, report != original
    disclosure = metric_scope_disclosure(scope)
    if not disclosure:
        return report, report != original
    heading = "## 当前判断的限制"
    next_heading = report.find("\n## ", report.find(heading) + len(heading)) if heading in report else -1
    paragraph = disclosure
    if next_heading >= 0:
        report = report[:next_heading].rstrip() + "\n\n" + paragraph + "\n\n" + report[next_heading:].lstrip("\n")
    elif heading in report:
        report = report.rstrip() + "\n\n" + paragraph + "\n"
    else:
        report = report.rstrip() + "\n\n" + paragraph + "\n"
    return report, report != original


def metric_scope_issues(
    report: str,
    metric_scope: str,
    *,
    require_window_coverage: bool = False,
    require_peer_statistics: bool = False,
) -> list[str]:
    """核对报告中最容易被模型误读的分位方向、窗口覆盖与同业统计名称。"""

    text = str(report or "").replace(" ", "")
    scope = str(metric_scope or "")
    if not text or not scope:
        return []

    issues: list[str] = []
    percentile_rules: list[tuple[str, float, str]] = []
    value_owners: dict[str, str] = {}
    for raw_line in scope.splitlines():
        if "历史分位（窗口" not in raw_line:
            continue
        for match in re.finditer(
            r"(PE\(TTM\)|PE_TTM|PE|PB|PS\(TTM\)|PS_TTM|PS|PCF\(TTM\)|PCF_TTM)\s*"
            r"(\d+(?:\.\d+)?)%（(高|低|中间)百分位",
            raw_line,
        ):
            metric, value, position = match.group(1), float(match.group(2)), match.group(3)
            percentile_rules.append((metric, value, position))
            value_owners[f"{value:.2f}".rstrip("0").rstrip(".")] = metric

    for metric, value, position in percentile_rules:
        numbers = [f"{value:.2f}%", f"{value:.2f}".rstrip("0").rstrip(".") + "%"]
        if not any(number in text for number in numbers):
            continue
        for sentence in re.split(r"[。；;\n]", text):
            if not _metric_present(metric, sentence):
                continue
            # "绝对值偏低" describes the metric level, not its historical percentile.
            direction_sentence = re.sub(
                r"(?:绝对值|绝对水平|绝对估值)(?:仍|虽)?(?:处于|为)?(?:偏低|低位|极低|偏高|高位)",
                "",
                sentence,
            )
            if position == "高" and _direction_describes_metric(
                direction_sentence, metric, r"低于历史(?:均值|中位|中枢)|偏向低位|偏低|低位|极低|低于其历史分位|仅高于约"
            ):
                issues.append(f"报告把高百分位描述成低位：{metric} {value:.2f}% 应为高百分位")
                break
            if position == "低" and _direction_describes_metric(
                direction_sentence, metric, r"高于历史中位|偏向高位|偏高|高位|极高分位|高于历史分位"
            ):
                issues.append(f"报告把低百分位描述成高位：{metric} {value:.2f}% 应为低百分位")
                break
            if not any(number in sentence for number in numbers):
                continue
            if position == "高":
                inverted = re.search(r"仅高于(?:约)?(\d+(?:\.\d+)?)%", sentence)
                if inverted and float(inverted.group(1)) <= 30:
                    issues.append(f"报告把高百分位倒置：{metric} {value:.2f}% 被描述为仅高于少量历史交易日")
                    break
        for sentence in re.split(r"[。；;\n]", text):
            for match in re.finditer(
                r"(PE\(TTM\)|PE_TTM|PE(?!\()|PB|PS\(TTM\)|PS_TTM|PS(?!\()|PCF\(TTM\)|PCF_TTM)[^。；;\n，,、（）]{0,35}?(\d+(?:\.\d+)?)%",
                sentence,
            ):
                claimed_metric = _normalize_metric_label(match.group(1))
                claimed_value = match.group(2).rstrip("0").rstrip(".")
                owner = _normalize_metric_label(value_owners.get(claimed_value, ""))
                if owner and owner != claimed_metric and not (
                    claimed_metric == "PE" and owner == "PE(TTM)"
                ):
                    issues.append(
                        f"历史分位归属疑似错误：{claimed_metric} 被绑定到 {owner} 的 {match.group(2)}% 分位"
                    )

    window_rules = re.findall(
        r"(fundamentals_report|valuation_report)\s*历史分位（窗口\s*(\d{4}-\d{2}-\d{2})\s*至\s*(\d{4}-\d{2}-\d{2})[^）]*?"
        r"(\d+)\s*个有效交易日",
        scope,
    )
    for report_name, start, end, expected_count in window_rules:
        pattern = re.compile(re.escape(start) + r"\s*至\s*" + re.escape(end) + r"[^。；;\n]{0,45}?(\d+)\s*个有效交易日")
        for match in pattern.finditer(text):
            if match.group(1) != expected_count:
                issues.append(
                    f"窗口与样本数不一致：{report_name}窗口 {start} 至 {end} 应为 {expected_count} 个有效交易日，"
                    f"报告写成 {match.group(1)} 个"
                )

    snapshot_line = next(
        (line for line in scope.splitlines() if "valuation_report 估值快照" in line), ""
    )
    static_match = re.search(r"PE（静态）\s*([\d.]+)", snapshot_line)
    ttm_match = re.search(r"PE\(TTM\)\s*([\d.]+)", snapshot_line)
    if static_match and ttm_match and static_match.group(1) != ttm_match.group(1):
        static_value, ttm_value = static_match.group(1), ttm_match.group(1)
        static_short = f"{float(static_value):.2f}".rstrip("0").rstrip(".")
        ttm_short = f"{float(ttm_value):.2f}".rstrip("0").rstrip(".")
        for sentence in re.split(r"[。；;\n]", text):
            for match in re.finditer(r"静态(?:市盈率|PE)[^。；;\n]{0,18}?(\d+(?:\.\d+)?)", sentence):
                observed = match.group(1).rstrip("0").rstrip(".")
                if observed == ttm_short and observed != static_short:
                    issues.append(
                        f"静态PE数值疑似错误：报告把 PE(TTM) {ttm_value} 写成了静态市盈率，静态PE应为 {static_value}"
                    )
            if "PE(TTM)" in sentence and re.search(
                rf"PE\(TTM\)[^。；;\n]{{0,12}}?{re.escape(static_short)}", sentence
            ) and not re.search(
                rf"PE\(TTM\)[^。；;\n]{{0,12}}?{re.escape(ttm_short)}", sentence
            ):
                issues.append(
                    f"PE(TTM)数值疑似错误：报告把静态PE {static_value} 写成了 PE(TTM)，应为 {ttm_value}"
                )

    peer_line = next((line for line in scope.splitlines() if "valuation_report 同业对比" in line), "")
    if "静态PE中位数" in peer_line:
        for sentence in re.split(r"[。；;\n]", text):
            if "PE(TTM)" in sentence and re.search(r"行业(?:静态市盈率|静态PE|市盈率)", sentence):
                if not re.search(r"口径不同|不可直接比较|仅比较静态", sentence):
                    issues.append("估值比较口径疑似不一致：PE(TTM) 不应直接与行业静态PE中位数比较")

    median_match = re.search(r"静态PE中位数\s*(\d+(?:\.\d+)?)", scope)
    mean_match = re.search(r"算术平均\s*(\d+(?:\.\d+)?)", scope)
    if median_match and mean_match:
        median = median_match.group(1)
        mean = mean_match.group(1)
        if median != mean:
            median = _strip_decimal_zeros(median)
            mean = _strip_decimal_zeros(mean)
            if re.search(rf"(?:行业|算术)?均值[（(:：为约\s]{{0,8}}{re.escape(median)}(?:倍)?", text):
                issues.append(f"同业统计名称疑似错误：把行业静态PE中位数 {median} 写成了均值")
            if re.search(rf"中位数[（(:：为约\s]{{0,8}}{re.escape(mean)}(?:倍)?", text):
                issues.append(f"同业统计名称疑似错误：把行业静态PE算术平均 {mean} 写成了中位数")
    if median_match and re.search(r"(?:缺乏|缺少|未提供|没有|缺失)[^。；;\n]{0,4}中位数", text):
        issues.append("同业统计覆盖疑似错误：确定性口径已提供静态PE中位数，报告却说缺失")
    if mean_match and re.search(r"(?:缺乏|缺少|未提供|没有|缺失)[^。；;\n]{0,4}(?:算术平均|均值)", text):
        issues.append("同业统计覆盖疑似错误：确定性口径已提供算术平均数，报告却说缺失")
    if mean_match:
        for sentence in re.split(r"[。；;\n]", text):
            if re.search(r"同业对比仅提供[^。；;\n]{0,12}中位数", sentence) and not re.search(
                r"算术平均|均值", sentence
            ):
                issues.append("同业统计覆盖疑似错误：确定性口径同时提供中位数和算术平均数，报告却写成仅提供中位数")
                break
    if require_window_coverage:
        issues.extend(_window_coverage_issues(text, scope))
    if require_peer_statistics:
        issues.extend(_peer_coverage_issues(text, scope))

    return list(dict.fromkeys(issues))



def metric_scope_facts(metric_scope: str) -> dict[str, Any]:
    """Return structured window and peer facts for evaluation and reporting."""
    scope = str(metric_scope or "")
    windows = [
        {
            "report": spec.report,
            "start": spec.start,
            "end": spec.end,
            "sample_count": spec.sample_count,
            "values": [
                {"metric": metric, "percentile": value}
                for metric, value in spec.values
            ],
        }
        for spec in _window_specs(scope)
    ]
    peer = _peer_statistics(scope)
    return {"windows": windows, "peer": peer or None}
