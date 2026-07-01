# Darwin2

Darwin2 是基于旧 Darwin 底层思想重写的交易机会分析系统。

第一版目标不是自动下单，而是提供更干净的分析内核：

- 同时追踪 long / short 两个方向
- 同时评估超短线、短线、中线三个周期
- 不再使用 T1 / T2 分层
- 每个周期使用对称止盈止损结算
- 底层保留双方向概率，展示层合成正负分

## 核心数据流

```text
market snapshot
  -> context bucket
  -> triggered signals
  -> symmetric outcome labels
  -> horizon/direction stats
  -> manifest
  -> opportunity analysis
```

## 目录

```text
config/              默认系统配置
darwin2/core/        周期、结算、评分、manifest 核心逻辑
darwin2/training/    样本聚合与 manifest 构建
tests/               基础单元测试
docs/                设计说明
```

## 当前状态

这是新版系统的第一版骨架，已经包含：

- 多周期双方向结算
- 对称止盈止损结果标注
- 信号级概率统计
- manifest 构建
- 分析评分输出
- 基础测试

## 快速验证

```bash
python scripts/run_builtin_tests.py
python scripts/demo_analysis.py
```

`demo_analysis.py` 会构造一小组样本，生成 manifest，并输出一次机会分析结果。

## 生成样本

```bash
python scripts/generate_samples.py --symbol ETHUSDC --days 90
```

输出：

- `data/samples/ETHUSDC_samples_90d.jsonl`
- `data/manifests/ETHUSDC_manifest_90d.json`
- `data/cache/ETHUSDC/15m.jsonl`

## 诊断与分析

```bash
python scripts/report_manifest.py
python scripts/analyze_latest.py --symbol ETHUSDC --days 90
python scripts/rolling_oos.py
python scripts/portfolio_oos.py
python scripts/portfolio_sweep.py
python scripts/report_portfolio_exposure.py
python scripts/compare_portfolios.py
python scripts/mid_threshold_sweep.py
python scripts/report_mid_buckets.py
python scripts/report_drawdown.py
```

输出：

- `data/reports/manifest_report.md`
- `data/reports/manifest_report.json`
- `data/reports/latest_analysis.json`
- `data/reports/rolling_oos.md`
- `data/reports/rolling_oos.json`
- `data/reports/365d/portfolio_oos.md`
- `data/reports/365d/portfolio_oos.json`
- `data/reports/365d/portfolio_sweep.md`
- `data/reports/365d/portfolio_sweep.json`
- `data/reports/365d/strong/portfolio_exposure.md`
- `data/reports/365d/strong/portfolio_exposure.json`
- `data/reports/365d/portfolio_variant_comparison.md`
- `data/reports/365d/mid_threshold_sweep.md`
- `data/reports/365d/strong/mid_bucket_diagnostics.md`
- `data/reports/365d/mid_bucket_filtered/drawdown_report.md`
