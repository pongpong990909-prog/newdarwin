# Darwin2 Strategy Profile

当前推荐的 ETHUSDC 方案已经固化到：

```text
config/profiles/ethusdc_guard2.json
```

这个 profile 不是新的模型，而是把已经验证过的分析规则保存成一份可复用配置：

- 使用 365 天样本和 365 天 manifest。
- 只接受 `strong` 级别机会。
- 单次组合回测最多同时持有 3 个机会。
- 每天最多新开 3 个机会。
- 每个机会按 25% 权益权重计入组合结果。
- 屏蔽历史回测里表现较差的 3 个状态/周期/方向组合。
- 当组合权益从高点回撤达到 2% 后，进入 48 小时保护期，保护期内每天最多新开 1 个机会。

## 验证命令

```bash
python scripts/portfolio_oos.py --profile config/profiles/ethusdc_guard2.json --out-dir data/reports/365d/profile_guard2
python scripts/report_drawdown.py --input data/reports/365d/profile_guard2/portfolio_oos.json --out-dir data/reports/365d/profile_guard2
python scripts/report_portfolio_exposure.py --input data/reports/365d/profile_guard2/portfolio_oos.json --out-dir data/reports/365d/profile_guard2
python scripts/analyze_latest.py --profile config/profiles/ethusdc_guard2.json --use-cache --out data/reports/365d/profile_guard2/latest_analysis.json
```

## 当前基准结果

基于已生成的 365 天 ETHUSDC 样本，profile 回测结果为：

- 样本外窗口：5 轮。
- 关闭机会：101 笔。
- 复利收益：12.595566%。
- 最差单轮回撤：3.269287%。

这与此前手工传参跑出的 `dd_block_guard2` 结果一致。

## ETHUSDC 收益增强版本

`ethusdc_guard2` 是低回撤参考版本，不再作为 ETHUSDC 的主推收益版本。当前新增两个 ETHUSDC 收益增强 profile：

```text
config/profiles/ethusdc_balanced40.json
config/profiles/ethusdc_return50.json
```

两者都保留 `downtrend.low,mid,short` 这个高贡献收益桶，只屏蔽两个长期负贡献组合：

- `downtrend.mid,mid,short`
- `range.mid,mid,long`

当前基准结果：

- `ethusdc_balanced40`: 27.49% return, 6.81% worst drawdown, 5/5 positive windows.
- `ethusdc_return50`: 35.03% return, 8.45% worst drawdown, 5/5 positive windows.

新增高收益 ETHUSDC profile：

```text
config/profiles/ethusdc_return75.json
config/profiles/ethusdc_aggressive100.json
```

当前基准结果：

- `ethusdc_return75`: 70.18% return, 11.55% worst drawdown, 5/5 positive windows.
- `ethusdc_aggressive100`: 100.25% return, 15.20% worst drawdown, 5/5 positive windows.

注意：`ethusdc_return75` 和 `ethusdc_aggressive100` 的屏蔽桶来自完整 OOS 结果的事后筛选。严格训练内自动筛桶测试没有复现这个收益，所以这两个版本只能作为研究候选，不能作为生产级主推 profile。

当前不依赖事后筛桶的 ETHUSDC 基线：

- strong signal, 50% allocation: 23.24% return, 8.46% worst drawdown, 4/5 positive windows.
- strong signal, 75% allocation: 34.78% return, 12.58% worst drawdown, 4/5 positive windows.
- strong signal, 100% allocation: 45.94% return, 16.62% worst drawdown, 3/5 positive windows.

## 静态长周期权重

用户更倾向于使用长周期样本训练一份固定权重清单，而不是使用动态滚动权重。当前新增静态权重验证脚本：

```text
scripts/static_manifest_oos.py
```

365 天 ETHUSDC 样本内的静态权重结果：

- 210d train, 50% allocation: 15.45% return, 7.65% worst drawdown.
- 210d train, 75% allocation: 22.74% return, 11.40% worst drawdown.
- 210d train, 100% allocation: 29.57% return, 15.09% worst drawdown.

这比动态滚动强信号版本低，但逻辑更稳定，符合“长周期固定权重”的方向。当前 365 天数据不足以最终冻结权重，下一步应生成 2 年以上 ETHUSDC 样本，用更长训练段验证静态 manifest。

## 730 天 ETHUSDC 审计

已经缓存 730 天 ETHUSDC 15m 数据：

```text
data/long/cache/ETHUSDC/15m.jsonl
data/long/samples/ETHUSDC_samples_730d.jsonl
data/long/manifests/ETHUSDC_manifest_730d.json
```

数据规模：

- bars: 70080
- samples: 36117
- manifest rows: 924
- active rows: 870

静态长周期验证结果不理想：

- static365_75: -20.13% return, 36.84% worst drawdown.
- static455_75: -11.19% return, 26.07% worst drawdown.
- static540_75: -15.57% return, 19.75% worst drawdown.
- static600_75: -6.47% return, 14.16% worst drawdown.

对照：

- rolling365_75: -17.54% return, 18.57% worst drawdown, 5/11 positive windows.
- rolling180_75: 38.76% return, 20.44% worst drawdown, 9/17 positive windows.

这说明当前信号权重跨 2 年存在明显市场阶段漂移。下一步应做稳定性评分，而不是直接冻结一份长周期静态 manifest。

## 稳定性权重层

新增稳定性 manifest 构建脚本：

```text
scripts/build_stability_manifest.py
```

当前最好结果：

- train: 540 days
- segment: 90 days
- unstable mode: scale edge by 0.25
- manifest: `data/long/stability_540_scale25/ETHUSDC_stability_manifest_540d.json`
- validation result: 11.35% return, 14.14% worst drawdown

对比原始 540 天静态权重：

- raw static540, 75%: -15.57% return, 19.75% worst drawdown
- stability static540, 75%: 11.35% return, 14.14% worst drawdown

结论：稳定性评分能修复一部分长周期静态权重问题，但收益还不够。下一步应在稳定权重底座上加入近期阶段调整，而不是重新回到完全动态权重。

## 近期阶段调整

新增近期阶段调整脚本：

```text
scripts/build_regime_adjusted_manifest.py
```

当前最好版本：

```text
data/long/regime_540_recent120/ETHUSDC_regime_adjusted_manifest_540d_recent120d.json
```

逻辑：

- 长周期底座：540 天稳定性 manifest。
- 近期阶段：训练窗口最后 120 天。
- 近期强同向则提高置信度。
- 近期反向则大幅降权。
- 不使用验证尾部数据调权。

结果：

- 50% allocation: 13.73% return, 7.05% worst drawdown.
- 75% allocation: 20.77% return, 10.43% worst drawdown.
- 100% allocation: 27.89% return, 13.70% worst drawdown.

这是目前最符合“长周期静态权重 + 不完全动态重训”方向的版本。下一步应做 anchored static-regime OOS，多段验证它是否稳定。

## Anchored 多段验证

已经完成 anchored static-regime OOS：

```text
scripts/anchored_regime_oos.py
```

核心参数：

- train: 365 days
- recent regime: 120 days
- test: 60 days
- step: 60 days

结果不通过主 profile 标准：

- all horizons, 75% allocation: -21.45% return, 24.69% worst drawdown, 2/5 positive windows.
- all horizons, 50% allocation: -13.66% return, 17.13% worst drawdown, 2/5 positive windows.
- short horizon only, 75% allocation: -2.78% return, 13.95% worst drawdown, 2/5 positive windows.
- short horizon + long only, 75% allocation: 2.00% return, 5.55% worst drawdown, 3/5 positive windows.

结论：`regime_adjusted` 是比原始静态权重更好的研究方向，但多段严格验证没有通过，不能固化成主 profile。下一步应改信号层和目标函数，而不是继续堆过滤条件。
