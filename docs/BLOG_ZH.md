# 你付费购买的模型，真的按约定提供了服务吗？

我让自己的 API 写了两次版本号排序函数。两次返回的 Python 代码一字不差，单测也都通过了。拿同一个 8B 模型做参照，核验整条回复，只有一条达标。另一道题恰好反过来，程序有 bug，回复却达标了。

这两道题都可以[在浏览器里复验](https://s-jol.github.io/FlashProve-Serve/compare.html#Q06)。我做 [FlashProve-Serve](https://s-jol.github.io/FlashProve-Serve/)，是想让客户拿着当时收到的回复，事后也能查。前提是服务商在请求发生时就接入协议，为交付签名。

## 同一轮实验里的两道题

我在贪心解码（temperature = 0）下跑同样十道编程题。原版 BF16 的十条回复全部达标，换模组的十条全部超限，4-bit 组只有 T06 超限。下面这段代码同时出现在原版和 4-bit 版的 T06 回复里。

```python
def sort_semver(versions):
    return sorted(versions, key=lambda x: [int(part) for part in x.split('.')])
```

[T06](https://s-jol.github.io/FlashProve-Serve/compare.html#Q06) 把 `1.2.9` 排在 `1.10.0` 前面，符合题意。两次回复的差别出在代码以外。原版用了 1,432 个隐藏推理（思维链 / CoT）token，评级为第 1 档。4-bit 版共 636 个 token，其中 572 个属于隐藏推理，另外 64 个对客户可见，含控制符。整条回复落在第 6 档。

再看 [T08](https://s-jol.github.io/FlashProve-Serve/compare.html#Q08)。4-bit 版把 Alice 算了两遍，单测当场报错。这条回复长 771 个 token，第 5 档对应的偏差上界是 57,536，恰好等于单条规则允许的最大值，所以仍然达标。

## 客户需要保留什么

[FlashProve 2](https://www.anthropic.com/research/progress-on-flashprove) 提供推理证明和评分规则。它的客户端通常需要拿到待核验请求的全部 token。API 往往不公开系统提示词和隐藏推理，我把最后一步拆开，公开部分由客户计算，私有部分由服务商出具零知识证明。

调用前，客户固定模型配置的摘要，锁定分词方式、解码规则、模型承诺和验证密钥。vLLM 网关为请求和流式交付签名，留下精确的 token 边界和私有片段的承诺。客户保存原始流和回执，事后再用请求 ID 发起审计请求。服务商可以另外排队出证。

本次实验每十笔请求共享一份 964 字节的 PLONK 私有证明，另有 **5 份 FlashProve 2 批证明，每份约 14.7 MB**。试着[拿掉私有证明](https://s-jol.github.io/FlashProve-Serve/remove.html)，签名和批证明仍能通过，但单条分数暂时无法确认。把证明放回去，才能核验这条回复确实超限。

## 走小模型服务路径会怎样

换模组还经过了分词转换，结果反映的是整条服务路径的差异。[实验记录与对照条件](EVIDENCE.md#what-the-recorded-results-can-establish)列出了具体步骤。

### T07 把数值限制在区间内

```python
# 小模型服务路径生成的 T07 代码
def clamp_values(nums, lo, hi):
    return [max(lo, min(num, hi)) for num in nums]
```

[核验 T07 的两条回复](https://s-jol.github.io/FlashProve-Serve/compare.html#T07)，两份程序都能用。原版是第 1 档，偏差上界 4,752，限值 76,032。换模组是第 6 档，上界 2,069,760，限值 55,232。两个上界都由档位和回复长度决定。把这两个数相除，算不出实际偏差相差几倍。

### T01 返回值对了，原始日志却被改了

```python
log = [[1, 3], [3, 5]]
print(merge_outages(log))  # 两个版本都返回 [[1, 5]]
print(log)                 # 再看看原始记录
```

两份程序都返回 `[[1, 5]]`。换模组生成的函数改动了原列表里的第一项，调用方的日志变成了 `[[1, 5], [3, 5]]`。[重放这个例子](https://s-jol.github.io/FlashProve-Serve/compare.html#bug)。

## LinearSplit 如何让客户的 CPU 扫描词表

先看普通单轮请求。客户要在素域里核对下面这个等式。`m` 是掩码，`G` 和 `K` 分别是截断偏差总和与超过截断值的 token 数的上界。`c` 是可选的公开保护项。验证器给出系数 `k` 和行权重 `r_t`。第 `t` 行的 token 是 `x_t`，`j_t` 标记这一行是否计分，结束标志生效时 `e_t` 标记最后一行计分位置。

```math
a_{\text{val}} = m + k_0 G + k_1 K + c + \sum_{t=0}^{L-1} r_t \big(k_2 x_t + k_3 x_{t+1} + k_4 j_t + k_5 e_t + k_6 j_t S_t\big)
```

采样时，`N(t,v)` 是由种子决定的候选 token 噪声，`w_v` 是相应的验证权重。词表有 128,256 项，直接算下面这一项需要做 8,016 次 BLAKE2b 压缩。

```math
S_t = \sum_{v=0}^{|V|-1} w_v \big(N(t,v) - N(t, x_{t+1}) + \mathbf{1}[v \lt x_{t+1}]\big)
```

把与选中 token 有关的项移到右边，得到

```math
S_t = \underbrace{\sum_{v=0}^{|V|-1} w_v N(t,v)}_{\text{independent of } x_{t+1}} + \sum_{u \lt x_{t+1}} w_u - \left(\sum_{u=0}^{|V|-1} w_u\right) N(t, x_{t+1})
```

第一项只用公开信息，客户不知道隐藏推理的原文也能算。留在 zkVM 里的是选中 token 对应的一个噪声块，只需做一次压缩。贪心解码会跳过噪声计算。可以[跑一次带采样的账单核验](https://s-jol.github.io/FlashProve-Serve/bill.html)，也可以[看完整推导](PROTOCOL.md)。

单看这个等式，每次新取的均匀随机掩码能隐藏私有项的和。协议仍会公开长度、分数和承诺。多次使用同一份系统提示词承诺，会让这些请求可以互相关联。权重公开时，如果客户知道种子和完整提示词，也可能在本地重现隐藏推理。

![系统架构与 LinearSplit](../paper/figures/fig_arch_split.png)

## 接入网关以后，我查了哪些地方

把一个隐藏 token 改记为可见，整条序列没变，账单却变了。证明程序检查私有片段内的禁用 token，客户端再查推理结束标记、停止符和长度预算。五项计数可以从序列核验，KV 缓存命中量仍由服务商签名声明。

我让测试方拿着服务商的签名私钥，在小模型上跑了 [60 个对抗和故障用例](EVIDENCE.md#adversarial-and-fault-tests)。**全部符合预期，零误接受。** 各层检查共拒绝了 54 个篡改用例。其余 6 个故意让证明缺失、截断，或让配置和密钥不在信任范围内。客户端都返回了 `FAULT_OR_UNSETTLED`，既不放行，也不把证据不足当成欺诈。

我检查 SP1 v6.10.0 的 PLONK 封装时，发现它没传 `WithStatisticalZeroKnowledge()`。实测的 gnark 分支默认已经对 L、R、O、Z 做了盲化。[补丁](../hidden-zk/prover/patches/gnark_stat_zk.patch)为商多项式 H 增加统计盲化。[差分测试](../benchmarks/hidden_zk_zk_option.json)固定随机输入后，两个版本的证明都通过了验证，H 的差异恰好对应新增的盲化项。

不同 token 序列可能解码出相同的文字，所以网关在流里记录每个 token 的字节长度和控制符 ID。并发 64 时，网关每秒生成 3,563.3 个 token，原生 vLLM 为 3,582.7 个，保留了 99.5% 的吞吐。原生基线也加载了空闲采样器。这里统计了隐藏推理，1,024 笔网关请求中，只有 1 笔在达到 256 个 token 的上限前输出了首个可见 token。出证另行调度。

适配 Qwen3-4B 时，我还修正了 GPU 对不同缩放系数的神经元的分组方式。在同一批 24,552 个位置上，首选 token 与 float32 参照结果的分歧率从 23.27% 降到 0.5661%。随后有两笔真实请求在这个模型自己的配置下通过核验。

## 五种配置、50 份回复的完整对照

![五种部署 50 份审计回复](../paper/figures/fig_antinerf_5arm.png)

| 服务配置 | 代码通过单测 | 整条回复超限 | 出现过的评级 |
|---|---:|---:|---|
| 原版 8B | 10/10 | 0/10 | 第 1 档 |
| 4-bit 量化 | 9/10 | 1/10 | 第 4–6 档 |
| 换模组 | 6/10 | 10/10 | 第 6 档 |
| 修改系统提示词 | 9/10 | 0/10 | 第 1–4 档 |
| 推理限 128 个 token | 10/10 | 0/10 | 第 1–3 档 |

我在一张 H800 上按五种配置分别核验 T01 到 T10。50 份证据全部通过验证。平均每十笔出证耗时 11.2 分钟，客户用 CPU 离线核验平均每笔 0.71 秒。[实验记录](../benchmarks/h800_8k_5arm/results.json)还有两组只跑了推理，没出证，分别是 `quant_fp8` 的 30 题和 `user_tamper` 的 5 题。

四种改动合计 40 条回复，29 条仍符合单条规则。4-bit 组有 1 条落在第 4 档，8 条落在第 5 档，1 条落在第 6 档。在这些回复长度下，单条规则允许第 5 档，所以 9 条达标。

另一项 [float32 代理实验](../benchmarks/score_t07.json)换了量化方式，每 30 条回复判一次。温度为 1 时，BF16 和 INT8 各 8 组全部通过，NF4 的 8 组全部未通过，其中 7 组为 `not passed`，1 组为 `ALARM`。这项实验复用了提示词，用浮点结果估算分数，没有生成完整证明。

## 稀释效应、随机采样与集群算力成本

![隐藏推理长度如何影响整段评分](../paper/figures/fig_boundaries.png)

在温度 179/256 的代理实验里，我把可见答案限制在 48 个 token 以内，改变计入评分的原版隐藏推理长度。看 47 个长推理样本，末尾由 3B 模型续写。加上 960 个原版推理 token 后，分组计价均值从 28.0 降到 5.58，低于 7.75 的阈值。最后只有单独检查大偏差 token 数量的规则拦下了这批回复。

NF4 尾段原本就低于 7.75。加上隐藏推理后，平均长度才够 64 个 token，可以作出分组判定。计入全部隐藏推理时，原版 BF16 和 NF4 尾段的重采样结果相同，98.4% 通过，1.6% 无法判定，0% 未通过。另一项[贪心解码回执研究](EVIDENCE.md#whole-replies-and-individual-tokens)中，13 条被修改的回复里有 11 条仍符合整条规则，固定前缀后逐个核对才发现对应位置的分歧。

下表是[算力估算](../benchmarks/fleet_cost.json)。Base A 和 Base B 是 H100 上两种 vLLM 预填充吞吐基线，A 较保守，B 吞吐更高。我把 RTX PRO 6000 上实测的 HiddenZK 耗时按 1:1 折算为 H100 时间，每 64 笔共享一份私有证明。

| 工作负载 | Base A @ 1% | Base A @ 5% | Base B @ 1% | Base B @ 5% |
|---|---:|---:|---:|---:|
| 单轮 1K | +6.1% | +28.4% | +10.8% | +52.1% |
| 单轮 8K | +9.2% | +44.3% | +15.4% | +75.0% |
| 单轮 32K | +11.4% | +54.8% | +17.1% | +83.6% |

把解码成本也算进去，30 轮 Agent 会话按 1% 覆盖率估算，GPU 用时增加 61.3%，覆盖率升到 5% 时增加 304.7%。

在另一组 [8B 采样实验](EVIDENCE.md#sampled-8b-chats)中，温度设为 179/256，16 轮和 32 轮对话都通过了双层核验。对 32 轮对话复用前缀后，预热的 FlashProve 2 出证时间从 166.4 秒降到 59.7 秒。服务记录里，HiddenZK 单独用了 282.6 秒。这组对照测的是前缀复用，LinearSplit 节省的 GPU 时间还需要单独测量。

证明给出回复相对模型承诺的偏差上界。客户还需要独立证据确认承诺对应哪份权重。仅凭分数，无法断定当时后台加载了哪个模型，也无法保证答案正确。

## 在本地复验

下载 [v2.0.4 复验包](https://github.com/s-JoL/FlashProve-Serve/releases/download/v2.0.4/FlashProve-Serve-replay.zip)，解压进入 `FlashProve-Serve/`，使用 Node.js 22.12+ 和 Python 3。

```sh
node demo/verify.mjs T06 T08
node demo/verify.mjs
python3 demo/replay.py
```

如果你也在研究推理服务和验证系统，欢迎[联系我交流或合作](mailto:sl12160010@gmail.com)。
