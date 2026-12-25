# VeriDeck 系统架构与博弈论评估设计

## 1. 四层系统架构

1. **DSL Compiler (`dsl_parser`)**：将 `.card` 文本解析为静态 `CardDatabase` 与扁平 `Bytecode` 数组。加载期一次性完成，运行期零字符串开销。
2. **Data-Oriented Simulation Core (`state` + `engine`)**：
   - `GameState` 全部使用固定上限数组（`std::array`），无堆内存分配、无虚函数、无智能指针。
   - 任意搜索节点只需按值拷贝 `GameState`（几 KB 级别），极度契合 L1/L2 缓存与多线程并行。
   - 使用显式 `uint64_t seed` 驱动 `xoshiro256**`，支持 100% 确定性复现。
3. **Dual-Layer AI (`ismcts` + Deck Evolution)**：
   - **对局层**：SO-ISMCTS（Single-Observer Information Set MCTS），每次模拟前基于当前玩家视角对未知区域（对手手牌 + 双方牌库顺序）执行确定化采样（Determinization），结合 UCB1 树策略与轻量局势启发式 Rollout。
   - **构筑层（M4 扩展）**：遗传算法维护卡组种群，自动搜索当前牌池中的纳什均衡构筑与隐藏毒瘤套路。
4. **Game-Theoretic Diagnostics (`python/analyze_report.py`)**：
   - 读取批量模拟导出的结构化对局遥测数据（JSON），输出统计指标与单文件交互式 HTML 体检报告。

## 2. 平衡性评估数学模型

对称规则下“全局胜率 50%”不等于平衡，VeriDeck 从以下六个维度量化失衡：

### 2.1 单卡反幸存者偏差指标
- **抽到胜率（Drawn Winrate）**：对局中某卡进入玩家手牌（含起手）的场次胜率。对比基准胜率 50%，显著偏高为超模怪，显著偏低为卡手废牌。
- **打出胜率（Played Winrate）**：某卡被实际打出的场次胜率。若 `Played WR >> Drawn WR`，通常是终结技/顺风牌，不应仅凭打出胜率误判超模。
- **95% Wilson 置信区间**：防止小样本偶然波动误报。

### 2.2 环境克制与纳什均衡
对 $N$ 套卡组跑出 $N \times N$ 胜率矩阵 $M$，构造零和收益矩阵 $A = M - 0.5$，通过线性规划求解混合策略纳什均衡分布 $p^* = (p_1^*, \dots, p_N^*)$：
- **垄断告警**：$\max_i p_i^* > 0.65$ 说明存在支配型毒瘤套路。
- **环境多样性香农熵**：$H(p^*) = -\sum_{i} p_i^* \log_2 p_i^*$，归一化熵 $H(p^*) / \log_2 N$ 越接近 1，环境越健康。
- **极化度（猜拳指数）**：非对角元素中 $|M_{ij} - 0.5| > 0.25$ 的比例。

### 2.3 先后手平衡
统计镜像对局与全环境下的先手胜率 $W_{\text{first}}$，健康区间默认设为 $[47\%, 53\%]$。

### 2.4 技巧深度（Skill Expression）
固定牌池，用高预算 IS-MCTS（如 400 iters）对战低预算 AI（如 30 iters 或 Random），胜率差越大说明策略空间越深，发牌随机性越可控。

### 2.5 节奏与滚雪球
统计对局回合数分布与极速斩杀占比（如 $\le 4$ 回合结束的对局比例），检测畸形 OTK。
