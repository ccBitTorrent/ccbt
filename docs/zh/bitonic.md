# Bitonic - 终端仪表板

**Bitonic** 是 ccBitTorrent 的主要入口点，提供实时交互式终端仪表板，用于监控和管理种子、对等节点、速度和系统指标。

- 入口点: [ccbt/interface/terminal_dashboard.py:main](https://github.com/ccBitTorrent/ccbittorrent/blob/main/ccbt/interface/terminal_dashboard.py#L3914)
- 定义位置: [pyproject.toml:81](https://github.com/ccBitTorrent/ccbittorrent/blob/main/pyproject.toml#L81)
- 主类: [ccbt/interface/terminal_dashboard.py:TerminalDashboard](https://github.com/ccBitTorrent/ccbittorrent/blob/main/ccbt/interface/terminal_dashboard.py#L3009)

## 启动 Bitonic

使用专用入口点启动 Bitonic:
```bash
uv run bitonic
```

或通过 CLI:
```bash
uv run ccbt dashboard
```

带选项:
```bash
# 自定义刷新间隔（秒）
uv run bitonic --refresh 2.0

# 通过 CLI 使用警报规则
uv run ccbt dashboard --rules /path/to/alert-rules.json
```

实现: [ccbt/cli/monitoring_commands.py:dashboard](https://github.com/ccBitTorrent/ccbittorrent/blob/main/ccbt/cli/monitoring_commands.py#L20)

## 完整用户旅程示例

![Bitonic Global Configuration](../assets/screenshots/tui/config-global.png)

## 终端仪表板可视化

### 主仪表板布局

![Bitonic Dashboard Overview](../assets/screenshots/tui/dashboard-overview.png)

### 键盘快捷键

#### 主仪表板操作
- `p` - 暂停种子
- `r` - 恢复种子
- `q` - 退出
- `i` - 快速添加种子
- `o` - 高级添加种子
- `b` - 浏览添加种子
- `?` - 帮助

#### 配置
- `g` - 全局配置
- `t` - 种子配置

#### 监控屏幕
- `s` - 系统资源
- `m` - 性能指标
- `n` - 网络质量
- `h` - 历史趋势
- `a` - 警报仪表板
- `e` - 指标浏览器
- `x` - 安全扫描

#### 协议管理
- `Ctrl+X` - Xet 管理
- `Ctrl+Y` - IPFS 管理
- `Ctrl+S` - SSL 配置
- `Ctrl+P` - 代理配置
- `Ctrl+R` - 抓取结果
- `Ctrl+N` - NAT 管理
- `Ctrl+U` - uTP 配置

#### 导航
- `F2` - 导航菜单

## 添加种子 

添加种子屏幕是一个包含 11 个步骤的完整模态表单 引导用户添加种子 包含所有可用的配置选项. 它提供了一个结构化的、用户友好的界面 用于配置具有高级功能的种子下载.

### 流程

```

### 步骤 1: 种子输入

![Bitonic Add Torrent Wizard](../assets/screenshots/tui/add-torrent-wizard.png)

### 步骤 2: 输出目录

```

### Step 3: 文件 选择ion

```

### 步骤 4: 速率限制

```

### 步骤 5: 队列优先级

```

### 步骤 6: 恢复选项

```

### 步骤 7: Xet 协议选项

```

### 步骤 8: IPFS 协议选项

```

### 步骤 9: 抓取选项

```

### 步骤 10: uTP 协议选项

```

### 步骤 11: NAT 遍历选项

```

## Widget Hierarchy

```

## Available Screens

### Monitoring Screens
1. **SystemResourcesScreen** - CPU, memory, disk, network usage
2. **PerformanceMetricsScreen** - Performance metrics from MetricsCollector
3. **NetworkQualityScreen** - Network quality metrics for peers
4. **HistoricalTrendsScreen** - Historical trends with sparklines
5. **AlertsDashboardScreen** - Enhanced alerts with filtering
6. **MetricsExplorerScreen** - Explore all metrics with export
7. **QueueMetricsScreen** - Queue metrics (position, priority, waiting time)
8. **DiskIOMetricsScreen** - Disk I/O statistics
9. **TrackerMetricsScreen** - Tracker metrics (announce/scrape success)
10. **PerformanceAnalysisScreen** - Performance analysis from CLI
11. **DiskAnalysisScreen** - Disk analysis from disk-detect/stats

### Configuration Screens
1. **GlobalConfigMainScreen** - Main global config with section selector
2. **GlobalConfigDetailScreen** - Detail screen for global config sections
3. **PerTorrentConfigMainScreen** - Main per-torrent config with torrent selector
4. **TorrentConfigDetailScreen** - Detail screen for per-torrent config

### Protocol Management Screens
1. **XetManagementScreen** - Xet protocol management
2. **IPFSManagementScreen** - IPFS protocol management
3. **SSLConfigScreen** - SSL/TLS configuration
4. **ProxyConfigScreen** - Proxy configuration
5. **ScrapeResultsScreen** - View cached scrape results
6. **NATManagementScreen** - NAT traversal (NAT-PMP, UPnP)
7. **UTPConfigScreen** - uTP configuration

### Utility Screens
1. **帮助Screen** - Keyboard shortcuts and help
2. **NavigationMenuScreen** - Navigation menu/sidebar
3. **AddTorrentScreen** - Advanced torrent addition (multi-step form)
4. **文件选择ionScreen** - 文件 selection management
5. **ConfirmationDialog** - Modal confirmation dialog

## Screen Layout Examples

### 系统资源 Screen
```

### 性能指标 Screen
```

### 网络质量 Screen
![Bitonic Network Quality](../assets/screenshots/tui/monitoring-network-quality.png)

### 历史趋势 Screen
```

### 警报仪表板 Screen
![Bitonic Alerts Dashboard](../assets/screenshots/tui/monitoring-alerts.png)

### 指标浏览器 Screen
```

### Queue Metrics Screen
```

### Disk I/O Metrics Screen
```

### Tracker Metrics Screen
```

### 导航菜单 Screen
```

### 帮助 Screen
![Bitonic Quick Add Modal](../assets/screenshots/tui/quick-add-modal.png)

### Global Config Main Screen
```

### Global Config Detail Screen
```

### Per-Torrent Config Main Screen
```

### Torrent Config Detail Screen
```

### 文件 选择ion Screen
![Bitonic Terminal Dashboard](../assets/screenshots/tui/dashboard-overview.png)

### Add Torrent Screen (Multi-step Form)
```

### Xet 管理 Screen
![Bitonic XET Workspace Tab](../assets/screenshots/tui/xet-workspace-tab.png)

### IPFS 管理 Screen
![Bitonic IPFS Tab](../assets/screenshots/tui/ipfs-content-tab.png)

### SSL 配置 Screen
```

### 代理配置 Screen
```

### 抓取结果 Screen
```

### NAT 管理 Screen
```

### uTP 配置 Screen
```

### Confirmation Dialog (Modal)
```

## 功能

### 实时更新
实时种子状态和进度跟踪，按可配置的间隔更新。参见 [ccbt/interface/terminal_dashboard.py:_poll_once](https://github.com/ccBitTorrent/ccbittorrent/blob/main/ccbt/interface/terminal_dashboard.py#L389)。

### 对等节点监控
查看已连接的对等节点、其速度和客户端信息。参见 [ccbt/interface/terminal_dashboard.py:PeersTable](https://github.com/ccBitTorrent/ccbittorrent/blob/main/ccbt/interface/terminal_dashboard.py#L228)。

### 速度可视化
带有迷你图的下载/上传速度图表。参见 [ccbt/interface/terminal_dashboard.py:SpeedSparklines](https://github.com/ccBitTorrent/ccbittorrent/blob/main/ccbt/interface/terminal_dashboard.py#L250)。

### 警报系统
重要事件的实时通知。警报显示参见 [ccbt/interface/terminal_dashboard.py:491](https://github.com/ccBitTorrent/ccbittorrent/blob/main/ccbt/interface/terminal_dashboard.py#L491)。

### 交互式控制
常用操作的键盘快捷键。参见 [ccbt/interface/terminal_dashboard.py:on_key](https://github.com/ccBitTorrent/ccbittorrent/blob/main/ccbt/interface/terminal_dashboard.py#L3240)。

### 多种子支持
同时监控多个下载。参见 [ccbt/interface/terminal_dashboard.py:TorrentsTable](https://github.com/ccBitTorrent/ccbittorrent/blob/main/ccbt/interface/terminal_dashboard.py#L221)。

### 监控屏幕
用于详细监控指标的专用屏幕：
- **系统资源** (`s`) - CPU、内存、磁盘、网络 I/O 使用率
- **性能指标** (`m`) - 来自 MetricsCollector 和 MetricsPlugin 的性能数据
- **网络质量** (`n`) - 对等节点连接质量和网络统计
- **历史趋势** (`h`) - 带有迷你图的历史指标趋势
- **警报仪表板** (`a`) - 警报规则、活动警报和警报历史
- **指标浏览器** (`e`) - 浏览和探索所有可用指标

详细信息请参见[监控屏幕](#monitoring-screens)部分。

## 仪表板布局

仪表板使用 [Textual](https://textual.textualize.io/) 构建，并组织成面板：

### 布局结构
- **页眉**：时钟和应用程序标题。参见 [ccbt/interface/terminal_dashboard.py:323](https://github.com/ccBitTorrent/ccbittorrent/blob/main/ccbt/interface/terminal_dashboard.py#L323)
- **主体**：分为左右两部分。参见 [ccbt/interface/terminal_dashboard.py:324](https://github.com/ccBitTorrent/ccbittorrent/blob/main/ccbt/interface/terminal_dashboard.py#L324)
- **左面板**：概览和速度图表
- **右面板**：种子、对等节点、详细信息和日志
- **页脚**：状态栏和警报。参见 [ccbt/interface/terminal_dashboard.py:333-334](https://github.com/ccBitTorrent/ccbittorrent/blob/main/ccbt/interface/terminal_dashboard.py#L333-L334)

CSS 样式： [ccbt/interface/terminal_dashboard.py:279-297](https://github.com/ccBitTorrent/ccbittorrent/blob/main/ccbt/interface/terminal_dashboard.py#L279-L297)

### Panels

#### 概览面板
显示全局统计信息。实现： [ccbt/interface/terminal_dashboard.py:Overview](https://github.com/ccBitTorrent/ccbittorrent/blob/main/ccbt/interface/terminal_dashboard.py#L174)
- 下载速度：当前全局下载速率
- 上传速度：当前全局上传速率
- 已连接对等节点：已连接对等节点的总数
- 活动种子：正在下载/做种的种子数量
- 平均进度：总体进度百分比

#### 种子面板
在表格中显示所有活动种子。实现： [ccbt/interface/terminal_dashboard.py:TorrentsTable](https://github.com/ccBitTorrent/ccbittorrent/blob/main/ccbt/interface/terminal_dashboard.py#L196)
- 信息哈希：种子标识符
- 名称：种子名称
- 状态：当前状态（下载中、做种中、已暂停）
- 进度：完成百分比
- 下载/上传速率：传输速度

#### 对等节点面板
显示所选种子的对等节点。实现： [ccbt/interface/terminal_dashboard.py:PeersTable](https://github.com/ccBitTorrent/ccbittorrent/blob/main/ccbt/interface/terminal_dashboard.py#L228)
- IP 地址：对等节点的 IP 地址
- 端口：对等节点的端口
- 下载/上传速率：与对等节点的传输速度
- 阻塞：对等节点是否被阻塞
- 客户端：BitTorrent 客户端标识

#### 速度迷你图
实时速度可视化。实现： [ccbt/interface/terminal_dashboard.py:SpeedSparklines](https://github.com/ccBitTorrent/ccbittorrent/blob/main/ccbt/interface/terminal_dashboard.py#L250)
- 下载图表：显示下载速度历史的迷你图
- 上传图表：显示上传速度历史的迷你图
- 保持最后 120 个样本（1 秒刷新时约 2 分钟）。参见 [ccbt/interface/terminal_dashboard.py:269](https://github.com/ccBitTorrent/ccbittorrent/blob/main/ccbt/interface/terminal_dashboard.py#L269)

#### 详细信息面板
显示所选种子的详细信息。实现： [ccbt/interface/terminal_dashboard.py:428-439](https://github.com/ccBitTorrent/ccbittorrent/blob/main/ccbt/interface/terminal_dashboard.py#L428-L439)

#### 警报面板
显示警报规则和活动警报。实现： [ccbt/interface/terminal_dashboard.py:3059-3102](https://github.com/ccBitTorrent/ccbittorrent/blob/main/ccbt/interface/terminal_dashboard.py#L3059-L3102)

## 监控屏幕

Bitonic 提供从主仪表板访问的专用监控屏幕。每个屏幕专注于具有详细指标和可视化的特定监控领域。

### 系统资源屏幕

**访问**：从主仪表板按 `s`

**目的**：显示系统资源使用情况（CPU、内存、磁盘、网络 I/O）。

**功能**：
- 带进度条的 CPU 使用百分比
- 带进度条的内存使用百分比
- 带进度条的磁盘使用百分比
- 进程数
- 网络 I/O 统计（发送/接收的字节数）

**实现**： [ccbt/interface/terminal_dashboard.py:SystemResourcesScreen](https://github.com/ccBitTorrent/ccbittorrent/blob/main/ccbt/interface/terminal_dashboard.py#L690)

**导航**：按 `Escape` 或 `q` 返回主仪表板

### 性能指标屏幕

**访问**：从主仪表板按 `m`

**目的**：显示来自 MetricsCollector 和 MetricsPlugin 的性能指标。

**功能**：
- 对等节点连接数
- 下载/上传速度
- 片段完成/失败统计
- 跟踪器请求/响应统计
- 来自 MetricsPlugin 的事件驱动指标（如果可用）
- 指标收集统计

**实现**： [ccbt/interface/terminal_dashboard.py:PerformanceMetricsScreen](https://github.com/ccBitTorrent/ccbittorrent/blob/main/ccbt/interface/terminal_dashboard.py#L811)

**数据源**：
- `MetricsCollector.get_performance_metrics()`
- `MetricsCollector.get_metrics_statistics()`
- `MetricsPlugin.get_aggregates()`（如果可用）

**导航**：按 `Escape` 或 `q` 返回主仪表板

### 网络质量屏幕

**访问**：从主仪表板按 `n`

**目的**：显示对等节点和连接的网络质量指标。

**功能**：
- 全局网络统计
- 每个种子的网络质量表
- 带视觉指示器的对等节点连接质量指标
- 连接质量评分（0-100）

**实现**： [ccbt/interface/terminal_dashboard.py:NetworkQualityScreen](https://github.com/ccBitTorrent/ccbittorrent/blob/main/ccbt/interface/terminal_dashboard.py#L889)

**质量计算**：
- 基于对等节点速度和阻塞状态
- 视觉指示器：████████（优秀）、██████░░（良好）、████░░░░（一般）、██░░░░░░（差）

**导航**：按 `Escape` 或 `q` 返回主仪表板

### 历史趋势屏幕

**访问**：从主仪表板按 `h`

**目的**：使用迷你图显示各种指标的历史趋势。

**功能**：
- 用于不同指标的多个迷你图小部件
- 历史数据存储（最后 120 个样本，约 2 分钟）
- 包含当前、最小值、最大值和平均值的摘要表
- 自动指标格式化（速率、百分比、计数）

**跟踪的指标**：
- 下载/上传速率
- CPU 使用率
- 内存使用率
- 对等节点连接

**实现**： [ccbt/interface/terminal_dashboard.py:HistoricalTrendsScreen](https://github.com/ccBitTorrent/ccbittorrent/blob/main/ccbt/interface/terminal_dashboard.py#L1059)

**导航**：按 `Escape` 或 `q` 返回主仪表板

### 警报仪表板屏幕

**访问**：从主仪表板按 `a`

**目的**：具有过滤和管理功能的增强警报显示。

**功能**：
- 警报规则表（名称、指标、条件、严重程度、启用状态）
- 活动警报表（严重程度、规则、指标、值、时间戳）
- 警报历史（最后 50 个警报，带解决状态）
- 警报统计（已触发、已解决、已发送的通知）

**实现**： [ccbt/interface/terminal_dashboard.py:AlertsDashboardScreen](https://github.com/ccBitTorrent/ccbittorrent/blob/main/ccbt/interface/terminal_dashboard.py#L1201)

**严重程度格式**：
- **CRITICAL**：粗体红色
- **ERROR**：红色
- **WARNING**：黄色
- **INFO**：暗淡

**导航**：按 `Escape` 或 `q` 返回主仪表板

### 指标浏览器屏幕

**访问**：从主仪表板按 `e`

**目的**：通过过滤和详细视图探索所有可用指标。

**功能**：
- 来自 MetricsCollector 的完整指标列表
- 按指标名称或描述过滤/搜索
- 详细指标信息面板
- 指标类型、描述、聚合、保留
- 当前值和聚合值
- 标签和元数据

**实现**： [ccbt/interface/terminal_dashboard.py:MetricsExplorerScreen](https://github.com/ccBitTorrent/ccbittorrent/blob/main/ccbt/interface/terminal_dashboard.py#L1376)

**使用方法**：
- 在过滤器输入中键入并按 `Enter` 过滤指标
- 使用箭头键导航以选择指标
- 在下面的详细信息面板中查看详细信息

**导航**：按 `Escape` 或 `q` 返回主仪表板

## 配置屏幕

Bitonic 提供用于管理全局和每个种子设置的配置屏幕。

### 全局配置屏幕

**访问**：从主仪表板按 `g`

**目的**：配置全局应用程序设置。

**功能**：
- 基于部分的配置导航
- 带验证的可编辑配置字段
- 保存到运行时或文件
- 带确认对话框的未保存更改检测

**实现**： [ccbt/interface/terminal_dashboard.py:GlobalConfigMainScreen](https://github.com/ccBitTorrent/ccbittorrent/blob/main/ccbt/interface/terminal_dashboard.py#L1793)

**可用部分**：
- 网络配置
- 磁盘 I/O 设置
- 发现（DHT、PEX、跟踪器）
- 可观测性（日志、指标、跟踪）
- 安全设置
- 以及更多...

**导航**：按 `Escape` 或 `q` 返回主仪表板

### 每个种子配置屏幕

**访问**：从主仪表板按 `t`

**目的**：配置单个种子的设置。

**功能**：
- 种子选择界面
- 速率限制配置（下载/上传）
- 队列优先级管理
- 文件选择状态
- 种子操作（宣布、抓取、暂停、恢复等）

**实现**： [ccbt/interface/terminal_dashboard.py:PerTorrentConfigMainScreen](https://github.com/ccBitTorrent/ccbittorrent/blob/main/ccbt/interface/terminal_dashboard.py#L2241)

**可用操作**：
- 设置速率限制（KiB/s，0 = 无限制）
- 更改队列优先级
- 强制宣布（`a` 键）
- 强制抓取（`s` 键）
- 刷新 PEX（`e` 键）
- 重新哈希种子（`h` 键）
- 暂停/恢复种子（`p`/`r` 键）
- 删除种子（`Delete` 键）

**导航**：按 `Escape` 或 `q` 返回主仪表板

## 键盘快捷键

所有键盘快捷键在 [ccbt/interface/terminal_dashboard.py:on_key](https://github.com/ccBitTorrent/ccbittorrent/blob/main/ccbt/interface/terminal_dashboard.py#L505) 和 [ccbt/interface/terminal_dashboard.py:BINDINGS](https://github.com/ccBitTorrent/ccbittorrent/blob/main/ccbt/interface/terminal_dashboard.py#L337) 中定义。

### 导航
- `↑/↓` - 导航种子列表（DataTable 导航）
- `Enter` - 处理文件浏览器选择。参见 [ccbt/interface/terminal_dashboard.py:714](https://github.com/ccBitTorrent/ccbittorrent/blob/main/ccbt/interface/terminal_dashboard.py#L714)

### 种子控制
- `P` / `p` - 暂停所选种子。参见 [ccbt/interface/terminal_dashboard.py:534](https://github.com/ccBitTorrent/ccbittorrent/blob/main/ccbt/interface/terminal_dashboard.py#L534)
- `R` / `r` - 恢复所选种子。参见 [ccbt/interface/terminal_dashboard.py:541](https://github.com/ccBitTorrent/ccbittorrent/blob/main/ccbt/interface/terminal_dashboard.py#L541)
- `Delete` - 删除所选种子（带确认）。参见 [ccbt/interface/terminal_dashboard.py:510](https://github.com/ccBitTorrent/ccbittorrent/blob/main/ccbt/interface/terminal_dashboard.py#L510)
- `y` - 确认删除。参见 [ccbt/interface/terminal_dashboard.py:523](https://github.com/ccBitTorrent/ccbittorrent/blob/main/ccbt/interface/terminal_dashboard.py#L523)
- `n` - 取消删除。参见 [ccbt/interface/terminal_dashboard.py:530](https://github.com/ccBitTorrent/ccbittorrent/blob/main/ccbt/interface/terminal_dashboard.py#L530)

### 高级操作
- `a` / `A` - 强制宣布（选择种子时）。参见 [ccbt/interface/terminal_dashboard.py:3182](https://github.com/ccBitTorrent/ccbittorrent/blob/main/ccbt/interface/terminal_dashboard.py#L3182)
- `s` / `S` - 强制抓取（选择种子时）。参见 [ccbt/interface/terminal_dashboard.py:3197](https://github.com/ccBitTorrent/ccbittorrent/blob/main/ccbt/interface/terminal_dashboard.py#L3197)
- `e` / `E` - 刷新 PEX（选择种子时）。参见 [ccbt/interface/terminal_dashboard.py:3207](https://github.com/ccBitTorrent/ccbittorrent/blob/main/ccbt/interface/terminal_dashboard.py#L3207)
- `h` / `H` - 重新哈希种子（选择种子时）。参见 [ccbt/interface/terminal_dashboard.py:3217](https://github.com/ccBitTorrent/ccbittorrent/blob/main/ccbt/interface/terminal_dashboard.py#L3217)
- `x` / `X` - 导出会话快照。参见 [ccbt/interface/terminal_dashboard.py:3227](https://github.com/ccBitTorrent/ccbittorrent/blob/main/ccbt/interface/terminal_dashboard.py#L3227)

### 监控屏幕导航
- `s` - 打开系统资源屏幕。参见 [ccbt/interface/terminal_dashboard.py:action_system_resources](https://github.com/ccBitTorrent/ccbittorrent/blob/main/ccbt/interface/terminal_dashboard.py#L3880)
- `m` - 打开性能指标屏幕。参见 [ccbt/interface/terminal_dashboard.py:action_performance_metrics](https://github.com/ccBitTorrent/ccbittorrent/blob/main/ccbt/interface/terminal_dashboard.py#L3884)
- `n` - 打开网络质量屏幕。参见 [ccbt/interface/terminal_dashboard.py:action_network_quality](https://github.com/ccBitTorrent/ccbittorrent/blob/main/ccbt/interface/terminal_dashboard.py#L3888)
- `h` - 打开历史趋势屏幕。参见 [ccbt/interface/terminal_dashboard.py:action_historical_trends](https://github.com/ccBitTorrent/ccbittorrent/blob/main/ccbt/interface/terminal_dashboard.py#L3892)
- `a` - 打开警报仪表板屏幕。参见 [ccbt/interface/terminal_dashboard.py:action_alerts_dashboard](https://github.com/ccBitTorrent/ccbittorrent/blob/main/ccbt/interface/terminal_dashboard.py#L3896)
- `e` - 打开指标浏览器屏幕。参见 [ccbt/interface/terminal_dashboard.py:action_metrics_explorer](https://github.com/ccBitTorrent/ccbittorrent/blob/main/ccbt/interface/terminal_dashboard.py#L3900)

### 配置屏幕
- `g` - 打开全局配置屏幕。参见 [ccbt/interface/terminal_dashboard.py:action_global_config](https://github.com/ccBitTorrent/ccbittorrent/blob/main/ccbt/interface/terminal_dashboard.py#L3870)
- `t` - 打开每个种子配置屏幕。参见 [ccbt/interface/terminal_dashboard.py:action_torrent_config](https://github.com/ccBitTorrent/ccbittorrent/blob/main/ccbt/interface/terminal_dashboard.py#L3875)

### 速率限制
- `1` - 禁用速率限制。参见 [ccbt/interface/terminal_dashboard.py:627](https://github.com/ccBitTorrent/ccbittorrent/blob/main/ccbt/interface/terminal_dashboard.py#L627)
- `2` - 将速率限制设置为 1024 KiB/s。参见 [ccbt/interface/terminal_dashboard.py:635](https://github.com/ccBitTorrent/ccbittorrent/blob/main/ccbt/interface/terminal_dashboard.py#L635)

### 仪表板控制
- `Q` / `q` - 退出仪表板。参见 [ccbt/interface/terminal_dashboard.py:507](https://github.com/ccBitTorrent/ccbittorrent/blob/main/ccbt/interface/terminal_dashboard.py#L507)
- `/` - 打开过滤器输入。参见 [ccbt/interface/terminal_dashboard.py:548](https://github.com/ccBitTorrent/ccbittorrent/blob/main/ccbt/interface/terminal_dashboard.py#L548)
- `:` - 打开命令面板。参见 [ccbt/interface/terminal_dashboard.py:561](https://github.com/ccBitTorrent/ccbittorrent/blob/main/ccbt/interface/terminal_dashboard.py#L561)
- `m` / `M` - 切换指标收集间隔。参见 [ccbt/interface/terminal_dashboard.py:645](https://github.com/ccBitTorrent/ccbittorrent/blob/main/ccbt/interface/terminal_dashboard.py#L645)
- `R` - 切换仪表板刷新间隔。参见 [ccbt/interface/terminal_dashboard.py:659](https://github.com/ccBitTorrent/ccbittorrent/blob/main/ccbt/interface/terminal_dashboard.py#L659)
- `t` / `T` - 切换浅色/深色主题。参见 [ccbt/interface/terminal_dashboard.py:673](https://github.com/ccBitTorrent/ccbittorrent/blob/main/ccbt/interface/terminal_dashboard.py#L673)
- `c` / `C` - 切换紧凑模式。参见 [ccbt/interface/terminal_dashboard.py:681](https://github.com/ccBitTorrent/ccbittorrent/blob/main/ccbt/interface/terminal_dashboard.py#L681)
- `k` / `K` - 确认所有活动警报。参见 [ccbt/interface/terminal_dashboard.py:723](https://github.com/ccBitTorrent/ccbittorrent/blob/main/ccbt/interface/terminal_dashboard.py#L723)

### 添加种子
- `i` / `I` - 快速添加种子。参见 [ccbt/interface/terminal_dashboard.py:702](https://github.com/ccBitTorrent/ccbittorrent/blob/main/ccbt/interface/terminal_dashboard.py#L702)
- `o` / `O` - 高级添加种子。参见 [ccbt/interface/terminal_dashboard.py:706](https://github.com/ccBitTorrent/ccbittorrent/blob/main/ccbt/interface/terminal_dashboard.py#L706)
- `b` / `B` - 浏览种子文件。参见 [ccbt/interface/terminal_dashboard.py:710](https://github.com/ccBitTorrent/ccbittorrent/blob/main/ccbt/interface/terminal_dashboard.py#L710)

## 配置

仪表板设置在 [ccbt.toml:185-191](https://github.com/ccBitTorrent/ccbittorrent/blob/main/ccbt.toml#L185-L191) 中配置：

- `refresh_interval`：UI 刷新间隔（秒）（默认值：1.0）
- `default_view`：默认仪表板视图

警报规则从 [ccbt.toml:170](https://github.com/ccBitTorrent/ccbittorrent/blob/main/ccbt.toml#L170) 中指定的路径（`alerts_rules_path`）加载。自动加载参见 [ccbt/interface/terminal_dashboard.py:363-381](https://github.com/ccBitTorrent/ccbittorrent/blob/main/ccbt/interface/terminal_dashboard.py#L363-L381)。

## 命令面板

按 `:` 打开命令面板。可用命令：
- `pause` - 暂停所选种子
- `resume` - 恢复所选种子
- `remove` - 删除所选种子
- `announce` - 强制宣布
- `scrape` - 强制抓取
- `pex` - 刷新 PEX
- `rehash` - 重新哈希种子
- `limit <down> <up>` - 设置速率限制（KiB/s）
- `backup <path>` - 备份检查点
- `restore <path>` - 恢复检查点

实现： [ccbt/interface/terminal_dashboard.py:_run_command](https://github.com/ccBitTorrent/ccbittorrent/blob/main/ccbt/interface/terminal_dashboard.py#L776)

## 过滤

按 `/` 按名称或状态过滤种子。实现： [ccbt/interface/terminal_dashboard.py:_apply_filter_and_update](https://github.com/ccBitTorrent/ccbittorrent/blob/main/ccbt/interface/terminal_dashboard.py#L762)

## 与监控的集成

Bitonic 与 ccBitTorrent 的监控系统集成：
- 通过 [ccbt/monitoring/metrics_collector.py](https://github.com/ccBitTorrent/ccbittorrent/blob/main/ccbt/monitoring/metrics_collector.py) 进行指标收集
- 通过 [ccbt/monitoring/alert_manager.py](https://github.com/ccBitTorrent/ccbittorrent/blob/main/ccbt/monitoring/alert_manager.py) 进行警报管理
- 通过 [ccbt/plugins/base.py](https://github.com/ccBitTorrent/ccbittorrent/blob/main/ccbt/plugins/base.py) 的插件系统
- 用于事件驱动指标的 MetricsPlugin 集成。参见 [ccbt/interface/terminal_dashboard.py:_get_metrics_plugin](https://github.com/ccBitTorrent/ccbittorrent/blob/main/ccbt/interface/terminal_dashboard.py#L626)
- 系统指标跟踪。参见 [ccbt/interface/terminal_dashboard.py:3001-3019](https://github.com/ccBitTorrent/ccbittorrent/blob/main/ccbt/interface/terminal_dashboard.py#L3001-L3019)

### 指标源

Bitonic 显示来自多个源的指标：

1. **MetricsCollector**：系统级和性能指标
   - CPU、内存、磁盘使用率
   - 网络 I/O 统计
   - 对等节点连接、速度、片段统计

2. **MetricsPlugin**：事件驱动指标
   - 片段下载速度
   - 种子平均速度
   - 基于事件的聚合

3. **AsyncSessionManager**：会话级统计
   - 全局下载/上传速率
   - 每个种子的状态
   - 对等节点信息

### 插件管理器集成

Bitonic 使用全局插件管理器单例来访问插件：
- 通过 `get_plugin_manager()` 函数访问。参见 [ccbt/plugins/base.py:get_plugin_manager](https://github.com/ccBitTorrent/ccbittorrent/blob/main/ccbt/plugins/base.py#L403)
- 通过多种方法发现 MetricsPlugin（PluginManager、事件总线、会话属性）
- 当插件不可用时的优雅处理

## 故障排除

### 仪表板无法启动
1. 检查是否安装了 Textual：`uv pip install textual>=0.73.0`
2. 验证终端支持 Unicode 和颜色
3. 检查终端中的错误消息

实现处理 Textual 可用性： [ccbt/interface/terminal_dashboard.py:46-172](https://github.com/ccBitTorrent/ccbittorrent/blob/main/ccbt/interface/terminal_dashboard.py#L46-L172)

### 性能问题
1. 增加刷新间隔：`--refresh 2.0` 或按 `R` 循环间隔
2. 使用紧凑模式：按 `c` 切换
3. 如果不需要，禁用速度图表

### 缺少数据
1. 确保种子正在积极下载
2. 检查网络连接
3. 验证对等节点连接已建立

## 架构

Bitonic 使用：
- **Textual**：终端 UI 框架。参见 [ccbt/interface/terminal_dashboard.py:47-60](https://github.com/ccBitTorrent/ccbittorrent/blob/main/ccbt/interface/terminal_dashboard.py#L47-L60)
- **Rich**：富文本和美观的格式
- **AsyncSessionManager**：会话管理。参见 [ccbt/session/session.py:AsyncSessionManager](https://github.com/ccBitTorrent/ccbittorrent/blob/main/ccbt/session/session.py#L605)
- **MetricsCollector**：指标收集（通过 `get_metrics_collector()` 的单例）
- **AlertManager**：警报管理（通过 `get_alert_manager()` 的单例）
- **PluginManager**：插件管理（通过 `get_plugin_manager()` 的单例）

### 屏幕架构

Bitonic 遵循分层屏幕结构：

```

**基类**：
- **MonitoringScreen**：所有监控屏幕的基类，具有通用功能（刷新间隔、导航、错误处理）。参见 [ccbt/interface/terminal_dashboard.py:MonitoringScreen](https://github.com/ccBitTorrent/ccbittorrent/blob/main/ccbt/interface/terminal_dashboard.py#L558)
- **ConfigScreen**：配置屏幕的基类，具有未保存更改检测。参见 [ccbt/interface/terminal_dashboard.py:ConfigScreen](https://github.com/ccBitTorrent/ccbittorrent/blob/main/ccbt/interface/terminal_dashboard.py#L433)

**可重用小部件**：
- **ProgressBarWidget**：用于百分比的进度条。参见 [ccbt/interface/terminal_dashboard.py:ProgressBarWidget](https://github.com/ccBitTorrent/ccbittorrent/blob/main/ccbt/interface/terminal_dashboard.py#L309)
- **MetricsTableWidget**：表格格式的指标显示。参见 [ccbt/interface/terminal_dashboard.py:MetricsTableWidget](https://github.com/ccBitTorrent/ccbittorrent/blob/main/ccbt/interface/terminal_dashboard.py#L335)
- **SparklineGroup**：带标签的多个迷你图。参见 [ccbt/interface/terminal_dashboard.py:SparklineGroup](https://github.com/ccBitTorrent/ccbittorrent/blob/main/ccbt/interface/terminal_dashboard.py#L379)

**确认对话框**：
- **ConfirmationDialog**：用于确认提示的模态对话框（例如，未保存的更改）。参见 [ccbt/interface/terminal_dashboard.py:ConfirmationDialog](https://github.com/ccBitTorrent/ccbittorrent/blob/main/ccbt/interface/terminal_dashboard.py#L471)

更多信息，请参见：
- [API 参考](API.md) - 包括监控功能的 Python API 文档
- [btbt CLI 参考](btbt-cli.md) - 命令行界面