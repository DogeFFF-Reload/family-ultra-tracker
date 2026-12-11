# 校准记录

面板把每个人的用量换算成“用了全车周额度的百分之几”，靠的是各模型的**权重**。权重的单位是“每百万加权 token 消耗全车周额度的百分比”，其中加权 token = 输入 + 输出 × 5 + 缓存读取 × 0.1。

权重是用全家相邻两次官方读数之间的额度上涨，对同一时段各模型的用量做非负最小二乘拟合得出的，详见 [PLAN.md](PLAN.md)。

## 第一次实测：2026-12-11

数据来源：一个 6 人 Google AI Ultra（20x）家庭组。下表是表格里“校准记录”工作表的数据，不含任何成员的用量。

### Claude/GPT 组（已校准，21 个样本，可解释 94% 的上涨）

| 模型 | 权重（%/百万加权 token） | 相对 sonnet-high |
|---|---:|---:|
| claude-opus-5-5-high | 7.687 | ≈ 3.1× |
| claude-opus-5-5-medium | 3.629 | ≈ 1.5× |
| claude-sonnet-5-5-high | 2.475 | 1× |

拟合效果好。同样的 token 数，Opus high 消耗的额度大约是 Sonnet high 的 3 倍。

这三个数已经写进 `apps-script/Logic.gs` 的 `FUT_REFERENCE_WEIGHTS`，作为**参考权重**使用：

- 一个组还在“校准中”（样本不够）时，先用参考权重估算每人份额，不再按原始 token 平分；
- 表格里没出现过的模型（比如 GPT、Sonnet medium）按三者的中间值 3.629 计算；
- 表格自己的样本够了以后，一律用自己拟合的权重，参考权重不再起作用；
- 换算结果超过官方值时会按比例缩小，剩下的计入“未归属”，这一点和已校准时一样。

### Gemini 组（已校准，85 个样本，只能解释 69% 的上涨）

| 模型 | 权重 |
|---|---:|
| gemini-4-hydrogen-low | 19.953 |
| gemini-4-carbon-high | 0.419 |
| gemini-4-neon-high | 0.276 |
| gemini-4-hydrogen-high | 0.177 |
| gemini-4-neon-medium | 0.140 |
| gemini-4-neon-xhigh | 0.124 |
| gemini-4-hydrogen-tiered-xhigh | 0.104 |
| gemini-4-hydrogen-tiered-high | 0.060 |
| gemini-4-carbon-medium | 0 |
| gemini-4-hydrogen-medium | 0 |

这组数据还不可靠：

- 全车 Gemini 只用了约 18%，额度涨得慢，噪声占比大；
- hydrogen-low 的权重明显是异常值，很可能是它的样本太少；
- 有两个模型被拟合成 0。

所以 Gemini **没有**放进参考权重，还没校准好的 Gemini 组仍然按原始用量估算。等样本多了再拟合一次。

## 注意

- 参考权重只适用于同样大小的额度池（Ultra 20x 家庭组）。别的套餐池子大小不同，百分比的绝对值会差很多，但模型之间的相对倍数仍有参考价值。
- 两个组的权重不能互相比较：它们各自对应自己那组的周额度。
