# Darwin2 设计说明

## 为什么重写

旧 Darwin 的有效内核是：

- 市场状态分桶
- 信号检测
- 历史样本统计
- 权重 manifest
- 回放验证

但旧系统也有几个需要清理的问题：

- 训练时用未来结果择优 long/short，容易偏乐观
- T1/T2 口径复杂，不利于解释
- 评分阈值和交易规则分散在多个脚本中
- live 层文档和仓库文件不一致

Darwin2 第一版只重建分析内核，不做自动交易。

## 核心原则

### 1. 训练层同时追踪 long / short

同一个触发点不再事后选择更好的方向，而是同时结算：

```text
ultra / long
ultra / short
short / long
short / short
mid / long
mid / short
```

这样可以区分：

- 多头强、空头弱
- 空头强、多头弱
- 多空都弱
- 多空都强但方向不清

### 2. 周期层独立统计

每个周期独立结算、独立统计、独立评分。

默认周期：

| horizon | 窗口 | 止盈止损 |
| --- | --- | --- |
| ultra | 15m - 2h | 0.6% |
| short | 2h - 24h | 1.5% |
| mid | 1d - 7d | 4.0% |

窗口和止盈止损都在 `config/default_config.json` 中配置。

### 3. 对称止盈止损

不再使用 T1 / T2。

每个方向只有三种结果：

```text
tp_hit
sl_hit
timeout
```

止盈和止损使用相同百分比，因此胜率、亏损率和 edge 更容易解释。

### 4. 底层概率，展示层正负分

manifest 保存 long / short 的独立统计：

```text
state_bucket + signal_id + horizon + direction
```

分析输出时合成：

```text
signed_score = long_edge - short_edge
```

`signed_score > 0` 表示偏多，`signed_score < 0` 表示偏空。

## 评分口径

单个方向的基础 edge：

```text
edge = tp_prob - sl_prob - timeout_prob * timeout_penalty
```

其中：

- `tp_prob` 是止盈概率
- `sl_prob` 是止损概率
- `timeout_prob` 是周期内未触发止盈止损概率
- `timeout_penalty` 默认较小，只惩罚无效率

多个信号同时触发时，分析器按信号统计的样本量做加权平均。

## 当前非目标

第一版暂不做：

- 自动下单
- 交易所连接
- 风控执行
- 在线数据库
- Web UI

这些都应在分析内核稳定后再接入。

