# Bitonic - Panel de Terminal

**Bitonic** es el punto de entrada principal de ccBitTorrent, proporcionando un panel de terminal interactivo en vivo para monitorear y gestionar torrents, pares, velocidades y métricas del sistema.

- Punto de entrada: [ccbt/interface/terminal_dashboard.py:main](https://github.com/ccBittorrent/ccbt/blob/main/ccbt/interface/terminal_dashboard.py#L3914)
- Definido en: [pyproject.toml:81](https://github.com/ccBittorrent/ccbt/blob/main/pyproject.toml#L81)
- Clase principal: [ccbt/interface/terminal_dashboard.py:TerminalDashboard](https://github.com/ccBittorrent/ccbt/blob/main/ccbt/interface/terminal_dashboard.py#L3009)

## Iniciar Bitonic

Inicie Bitonic usando el punto de entrada dedicado:
```bash
uv run bitonic
```

O mediante la CLI:
```bash
uv run ccbt dashboard
```

Con opciones:
```bash
# Intervalo de actualización personalizado (segundos)
uv run bitonic --refresh 2.0

# Mediante CLI con reglas de alerta
uv run ccbt dashboard --rules /path/to/alert-rules.json
```

ImplementaciÃ³n: [ccbt/cli/monitoring_commands.py:dashboard](https://github.com/ccBittorrent/ccbt/blob/main/ccbt/cli/monitoring_commands.py#L20)

## Ejemplo Completo de Viaje del Usuario

![Bitonic Add Torrent Wizard](../assets/screenshots/tui/add-torrent-wizard.png)

## Terminal Dashboard Visualization

### Main Dashboard Layout

![Bitonic Dashboard Overview](../assets/screenshots/tui/dashboard-overview.png)

### Key Bindings

#### Main Dashboard Actions
- `p` - Pause torrent
- `r` - Resume torrent
- `q` - Quit
- `i` - Quick add torrent
- `o` - Advanced add torrent
- `b` - Browse add torrent
- `?` - Help

#### Configuration
- `g` - Global config
- `t` - Torrent config

#### Monitoring Screens
- `s` - System Resources
- `m` - Performance Metrics
- `n` - Network Quality
- `h` - Historical Trends
- `a` - Alerts Dashboard
- `e` - Metrics Explorer
- `x` - Security Scan

#### Protocol Management
- `Ctrl+X` - Xet Management
- `Ctrl+Y` - IPFS Management
- `Ctrl+S` - SSL Config
- `Ctrl+P` - Proxy Config
- `Ctrl+R` - Scrape Results
- `Ctrl+N` - NAT Management
- `Ctrl+U` - uTP Config

#### Navigation
- `F2` - Navigation Menu

## Add a Torrent 

The Add Torrent Screen is a comprehensive 11-step modal form that guides users through adding a torrent with all available configuration options. It provides a structured, user-friendly interface for configuring torrent downloads with advanced features.

### Process Flow

```

### Step 1: Torrent Input

```

### Step 2: Output Directory

```

### Step 3: File Selection

```

### Step 4: Rate Limits

```

### Step 5: Queue Priority

```

### Step 6: Resume Option

```

### Step 7: Xet Protocol Options

```

### Step 8: IPFS Protocol Options

```

### Step 9: Scrape Options

```

### Step 10: uTP Protocol Options

```

### Step 11: NAT Traversal Options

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
1. **HelpScreen** - Keyboard shortcuts and help
2. **NavigationMenuScreen** - Navigation menu/sidebar
3. **AddTorrentScreen** - Advanced torrent addition (multi-step form)
4. **FileSelectionScreen** - File selection management
5. **ConfirmationDialog** - Modal confirmation dialog

## Screen Layout Examples

### System Resources Screen
![Bitonic System Resources](../assets/screenshots/tui/monitoring-system-resources.png)

### Performance Metrics Screen
```

### Network Quality Screen
![Bitonic Network Quality](../assets/screenshots/tui/monitoring-network-quality.png)

### Historical Trends Screen
```

### Alerts Dashboard Screen
![Bitonic Alerts Dashboard](../assets/screenshots/tui/monitoring-alerts.png)

### Metrics Explorer Screen
```

### Queue Metrics Screen
```

### Disk I/O Metrics Screen
![Bitonic Global Configuration](../assets/screenshots/tui/config-global.png)

### Tracker Metrics Screen
```

### Navigation Menu Screen
```

### Help Screen
![Bitonic Quick Add Modal](../assets/screenshots/tui/quick-add-modal.png)

### Global Config Main Screen
```

### Global Config Detail Screen
```

### Per-Torrent Config Main Screen
```

### Torrent Config Detail Screen
```

### File Selection Screen
![Bitonic Terminal Dashboard](../assets/screenshots/tui/dashboard-overview.png)

### Add Torrent Screen (Multi-step Form)
```

### Xet Management Screen
![Bitonic XET Workspace Tab](../assets/screenshots/tui/xet-workspace-tab.png)

### IPFS Management Screen
![Bitonic IPFS Tab](../assets/screenshots/tui/ipfs-content-tab.png)

### SSL Config Screen
```

### Proxy Config Screen
```

### Scrape Results Screen
```

### NAT Management Screen
```

### uTP Config Screen
```

### Confirmation Dialog (Modal)
```

## Features

### Real-time Updates
Live torrent status and progress tracking, updated at configurable intervals. See [ccbt/interface/terminal_dashboard.py:_poll_once](https://github.com/ccBittorrent/ccbt/blob/main/ccbt/interface/terminal_dashboard.py#L389).

### Peer Monitoring
View connected peers, their speeds, and client information. See [ccbt/interface/terminal_dashboard.py:PeersTable](https://github.com/ccBittorrent/ccbt/blob/main/ccbt/interface/terminal_dashboard.py#L228).

### Speed Visualization
Download/upload speed graphs with sparklines. See [ccbt/interface/terminal_dashboard.py:SpeedSparklines](https://github.com/ccBittorrent/ccbt/blob/main/ccbt/interface/terminal_dashboard.py#L250).

### Alert System
Real-time notifications for important events. See [ccbt/interface/terminal_dashboard.py:491](https://github.com/ccBittorrent/ccbt/blob/main/ccbt/interface/terminal_dashboard.py#L491) for alert display.

### Interactive Controls
Keyboard shortcuts for common operations. See [ccbt/interface/terminal_dashboard.py:on_key](https://github.com/ccBittorrent/ccbt/blob/main/ccbt/interface/terminal_dashboard.py#L3240).

### Multi-torrent Support
Monitor multiple downloads simultaneously. See [ccbt/interface/terminal_dashboard.py:TorrentsTable](https://github.com/ccBittorrent/ccbt/blob/main/ccbt/interface/terminal_dashboard.py#L221).

### Monitoring Screens
Specialized screens for detailed monitoring metrics:
- **System Resources** (`s`) - CPU, memory, disk, network I/O usage
- **Performance Metrics** (`m`) - Performance data from MetricsCollector and MetricsPlugin
- **Network Quality** (`n`) - Peer connection quality and network statistics
- **Historical Trends** (`h`) - Historical metric trends with sparklines
- **Alerts Dashboard** (`a`) - Alert rules, active alerts, and alert history
- **Metrics Explorer** (`e`) - Browse and explore all available metrics

See [Monitoring Screens](#monitoring-screens) section for details.

## Dashboard Layout

The dashboard is built with [Textual](https://textual.textualize.io/) and organized into panels:

### Layout Structure
- **Header**: Clock and application title. See [ccbt/interface/terminal_dashboard.py:323](https://github.com/ccBittorrent/ccbt/blob/main/ccbt/interface/terminal_dashboard.py#L323)
- **Body**: Split into left and right sections. See [ccbt/interface/terminal_dashboard.py:324](https://github.com/ccBittorrent/ccbt/blob/main/ccbt/interface/terminal_dashboard.py#L324)
- **Left Panel**: Overview and speed graphs
- **Right Panel**: Torrents, peers, details, and logs
- **Footer**: Status bar and alerts. See [ccbt/interface/terminal_dashboard.py:333-334](https://github.com/ccBittorrent/ccbt/blob/main/ccbt/interface/terminal_dashboard.py#L333-L334)

CSS styling: [ccbt/interface/terminal_dashboard.py:279-297](https://github.com/ccBittorrent/ccbt/blob/main/ccbt/interface/terminal_dashboard.py#L279-L297)

### Panels

#### Overview Panel
Displays global statistics. ImplementaciÃ³n: [ccbt/interface/terminal_dashboard.py:Overview](https://github.com/ccBittorrent/ccbt/blob/main/ccbt/interface/terminal_dashboard.py#L174)
- Download Speed: Current global download rate
- Upload Speed: Current global upload rate
- Connected Peers: Total number of connected peers
- Active Torrents: Number of downloading/seeding torrents
- Average Progress: Overall progress percentage

#### Torrents Panel
Shows all active torrents in a table. ImplementaciÃ³n: [ccbt/interface/terminal_dashboard.py:TorrentsTable](https://github.com/ccBittorrent/ccbt/blob/main/ccbt/interface/terminal_dashboard.py#L196)
- Info Hash: Torrent identifier
- Name: Torrent name
- Status: Current status (downloading, seeding, paused)
- Progress: Completion percentage
- Down/Up Rates: Transfer speeds

#### Peers Panel
Displays peers for the selected torrent. ImplementaciÃ³n: [ccbt/interface/terminal_dashboard.py:PeersTable](https://github.com/ccBittorrent/ccbt/blob/main/ccbt/interface/terminal_dashboard.py#L228)
- IP Address: Peer's IP address
- Port: Peer's port
- Down/Up Rates: Transfer speeds to/from peer
- Choked: Whether peer is choked
- Client: BitTorrent client identification

#### Speed Sparklines
Real-time speed visualization. ImplementaciÃ³n: [ccbt/interface/terminal_dashboard.py:SpeedSparklines](https://github.com/ccBittorrent/ccbt/blob/main/ccbt/interface/terminal_dashboard.py#L250)
- Download Graph: Sparkline showing download speed history
- Upload Graph: Sparkline showing upload speed history
- Maintains last 120 samples (~2 minutes at 1s refresh). See [ccbt/interface/terminal_dashboard.py:269](https://github.com/ccBittorrent/ccbt/blob/main/ccbt/interface/terminal_dashboard.py#L269)

#### Details Panel
Shows detailed information for the selected torrent. ImplementaciÃ³n: [ccbt/interface/terminal_dashboard.py:428-439](https://github.com/ccBittorrent/ccbt/blob/main/ccbt/interface/terminal_dashboard.py#L428-L439)

#### Alerts Panel
Displays alert rules and active alerts. ImplementaciÃ³n: [ccbt/interface/terminal_dashboard.py:3059-3102](https://github.com/ccBittorrent/ccbt/blob/main/ccbt/interface/terminal_dashboard.py#L3059-L3102)

## Monitoring Screens

Bitonic provides specialized monitoring screens accessible from the main dashboard. Each screen focuses on a specific monitoring domain with detailed metrics and visualizations.

### System Resources Screen

**Access**: Press `s` from main dashboard

**Purpose**: Display system resource usage (CPU, memory, disk, network I/O).

**Features**:
- CPU usage percentage with progress bar
- Memory usage percentage with progress bar
- Disk usage percentage with progress bar
- Process count
- Network I/O statistics (bytes sent/received)

**Implementation**: [ccbt/interface/terminal_dashboard.py:SystemResourcesScreen](https://github.com/ccBittorrent/ccbt/blob/main/ccbt/interface/terminal_dashboard.py#L690)

**Navigation**: Press `Escape` or `q` to return to main dashboard

### Performance Metrics Screen

**Access**: Press `m` from main dashboard

**Purpose**: Display performance metrics from MetricsCollector and MetricsPlugin.

**Features**:
- Peer connections count
- Download/upload speeds
- Pieces completed/failed statistics
- Tracker request/response statistics
- Event-driven metrics from MetricsPlugin (if available)
- Metrics collection statistics

**Implementation**: [ccbt/interface/terminal_dashboard.py:PerformanceMetricsScreen](https://github.com/ccBittorrent/ccbt/blob/main/ccbt/interface/terminal_dashboard.py#L811)

**Data Sources**:
- `MetricsCollector.get_performance_metrics()`
- `MetricsCollector.get_metrics_statistics()`
- `MetricsPlugin.get_aggregates()` (if available)

**Navigation**: Press `Escape` or `q` to return to main dashboard

### Network Quality Screen

**Access**: Press `n` from main dashboard

**Purpose**: Display network quality metrics for peers and connections.

**Features**:
- Global network statistics
- Per-torrent network quality table
- Peer connection quality metrics with visual indicators
- Connection quality scoring (0-100)

**Implementation**: [ccbt/interface/terminal_dashboard.py:NetworkQualityScreen](https://github.com/ccBittorrent/ccbt/blob/main/ccbt/interface/terminal_dashboard.py#L889)

**Quality Calculation**:
- Based on peer speeds and choke status
- Visual indicators: ████████ (excellent), ██████░░ (good), ████░░░░ (fair), ██░░░░░░ (poor)

**Navigation**: Press `Escape` or `q` to return to main dashboard

### Historical Trends Screen

**Access**: Press `h` from main dashboard

**Purpose**: Display historical trends for various metrics using sparklines.

**Features**:
- Multiple sparkline widgets for different metrics
- Historical data storage (last 120 samples, ~2 minutes)
- Summary table with current, min, max, and average values
- Automatic metric formatting (rates, percentages, counts)

**Metrics Tracked**:
- Download/upload rates
- CPU usage
- Memory usage
- Peer connections

**Implementation**: [ccbt/interface/terminal_dashboard.py:HistoricalTrendsScreen](https://github.com/ccBittorrent/ccbt/blob/main/ccbt/interface/terminal_dashboard.py#L1059)

**Navigation**: Press `Escape` or `q` to return to main dashboard

### Alerts Dashboard Screen

**Access**: Press `a` from main dashboard

**Purpose**: Enhanced alerts display with filtering and management.

**Features**:
- Alert rules table (name, metric, condition, severity, enabled status)
- Active alerts table (severity, rule, metric, value, timestamp)
- Alert history (last 50 alerts with resolution status)
- Alert statistics (triggered, resolved, notifications sent)

**Implementation**: [ccbt/interface/terminal_dashboard.py:AlertsDashboardScreen](https://github.com/ccBittorrent/ccbt/blob/main/ccbt/interface/terminal_dashboard.py#L1201)

**Severity Formatting**:
- **CRITICAL**: Bold red
- **ERROR**: Red
- **WARNING**: Yellow
- **INFO**: Dim

**Navigation**: Press `Escape` or `q` to return to main dashboard

### Metrics Explorer Screen

**Access**: Press `e` from main dashboard

**Purpose**: Explore all available metrics with filtering and detailed views.

**Features**:
- Complete metrics list from MetricsCollector
- Filter/search by metric name or description
- Detailed metric information panel
- Metric type, description, aggregation, retention
- Current and aggregated values
- Labels and metadata

**Implementation**: [ccbt/interface/terminal_dashboard.py:MetricsExplorerScreen](https://github.com/ccBittorrent/ccbt/blob/main/ccbt/interface/terminal_dashboard.py#L1376)

**Usage**:
- Type in filter input and press `Enter` to filter metrics
- Navigate with arrow keys to select metrics
- View detailed information in the details panel below

**Navigation**: Press `Escape` or `q` to return to main dashboard

## Configuration Screens

Bitonic provides configuration screens for managing global and per-torrent settings.

### Global Configuration Screen

**Access**: Press `g` from main dashboard

**Purpose**: Configure global application settings.

**Features**:
- Section-based configuration navigation
- Editable configuration fields with validation
- Save to runtime or file
- Unsaved changes detection with confirmation dialog

**Implementation**: [ccbt/interface/terminal_dashboard.py:GlobalConfigMainScreen](https://github.com/ccBittorrent/ccbt/blob/main/ccbt/interface/terminal_dashboard.py#L1793)

**Sections Available**:
- Network configuration
- Disk I/O settings
- Discovery (DHT, PEX, trackers)
- Observability (logging, metrics, tracing)
- Security settings
- And more...

**Navigation**: Press `Escape` or `q` to return to main dashboard

### Per-Torrent Configuration Screen

**Access**: Press `t` from main dashboard

**Purpose**: Configure settings for individual torrents.

**Features**:
- Torrent selection interface
- Rate limit configuration (download/upload)
- Queue priority management
- File selection status
- Torrent operations (announce, scrape, pause, resume, etc.)

**Implementation**: [ccbt/interface/terminal_dashboard.py:PerTorrentConfigMainScreen](https://github.com/ccBittorrent/ccbt/blob/main/ccbt/interface/terminal_dashboard.py#L2241)

**Operations Available**:
- Set rate limits (KiB/s, 0 = unlimited)
- Change queue priority
- Force announce (`a` key)
- Force scrape (`s` key)
- Refresh PEX (`e` key)
- Rehash torrent (`h` key)
- Pause/Resume torrent (`p`/`r` keys)
- Remove torrent (`Delete` key)

**Navigation**: Press `Escape` or `q` to return to main dashboard

## Keyboard Shortcuts

All keyboard shortcuts are defined in [ccbt/interface/terminal_dashboard.py:on_key](https://github.com/ccBittorrent/ccbt/blob/main/ccbt/interface/terminal_dashboard.py#L505) and [ccbt/interface/terminal_dashboard.py:BINDINGS](https://github.com/ccBittorrent/ccbt/blob/main/ccbt/interface/terminal_dashboard.py#L337).

### Navigation
- `↑/↓` - Navigate torrent list (DataTable navigation)
- `Enter` - Handle file browser selection. See [ccbt/interface/terminal_dashboard.py:714](https://github.com/ccBittorrent/ccbt/blob/main/ccbt/interface/terminal_dashboard.py#L714)

### Torrent Control
- `P` / `p` - Pause selected torrent. See [ccbt/interface/terminal_dashboard.py:534](https://github.com/ccBittorrent/ccbt/blob/main/ccbt/interface/terminal_dashboard.py#L534)
- `R` / `r` - Resume selected torrent. See [ccbt/interface/terminal_dashboard.py:541](https://github.com/ccBittorrent/ccbt/blob/main/ccbt/interface/terminal_dashboard.py#L541)
- `Delete` - Delete selected torrent (with confirmation). See [ccbt/interface/terminal_dashboard.py:510](https://github.com/ccBittorrent/ccbt/blob/main/ccbt/interface/terminal_dashboard.py#L510)
- `y` - Confirm deletion. See [ccbt/interface/terminal_dashboard.py:523](https://github.com/ccBittorrent/ccbt/blob/main/ccbt/interface/terminal_dashboard.py#L523)
- `n` - Cancel deletion. See [ccbt/interface/terminal_dashboard.py:530](https://github.com/ccBittorrent/ccbt/blob/main/ccbt/interface/terminal_dashboard.py#L530)

### Advanced Actions
- `a` / `A` - Force announce (when torrent selected). See [ccbt/interface/terminal_dashboard.py:3182](https://github.com/ccBittorrent/ccbt/blob/main/ccbt/interface/terminal_dashboard.py#L3182)
- `s` / `S` - Force scrape (when torrent selected). See [ccbt/interface/terminal_dashboard.py:3197](https://github.com/ccBittorrent/ccbt/blob/main/ccbt/interface/terminal_dashboard.py#L3197)
- `e` / `E` - Refresh PEX (when torrent selected). See [ccbt/interface/terminal_dashboard.py:3207](https://github.com/ccBittorrent/ccbt/blob/main/ccbt/interface/terminal_dashboard.py#L3207)
- `h` / `H` - Rehash torrent (when torrent selected). See [ccbt/interface/terminal_dashboard.py:3217](https://github.com/ccBittorrent/ccbt/blob/main/ccbt/interface/terminal_dashboard.py#L3217)
- `x` / `X` - Export session snapshot. See [ccbt/interface/terminal_dashboard.py:3227](https://github.com/ccBittorrent/ccbt/blob/main/ccbt/interface/terminal_dashboard.py#L3227)

### Monitoring Screens Navigation
- `s` - Open System Resources screen. See [ccbt/interface/terminal_dashboard.py:action_system_resources](https://github.com/ccBittorrent/ccbt/blob/main/ccbt/interface/terminal_dashboard.py#L3880)
- `m` - Open Performance Metrics screen. See [ccbt/interface/terminal_dashboard.py:action_performance_metrics](https://github.com/ccBittorrent/ccbt/blob/main/ccbt/interface/terminal_dashboard.py#L3884)
- `n` - Open Network Quality screen. See [ccbt/interface/terminal_dashboard.py:action_network_quality](https://github.com/ccBittorrent/ccbt/blob/main/ccbt/interface/terminal_dashboard.py#L3888)
- `h` - Open Historical Trends screen. See [ccbt/interface/terminal_dashboard.py:action_historical_trends](https://github.com/ccBittorrent/ccbt/blob/main/ccbt/interface/terminal_dashboard.py#L3892)
- `a` - Open Alerts Dashboard screen. See [ccbt/interface/terminal_dashboard.py:action_alerts_dashboard](https://github.com/ccBittorrent/ccbt/blob/main/ccbt/interface/terminal_dashboard.py#L3896)
- `e` - Open Metrics Explorer screen. See [ccbt/interface/terminal_dashboard.py:action_metrics_explorer](https://github.com/ccBittorrent/ccbt/blob/main/ccbt/interface/terminal_dashboard.py#L3900)

### Configuration Screens
- `g` - Open Global Configuration screen. See [ccbt/interface/terminal_dashboard.py:action_global_config](https://github.com/ccBittorrent/ccbt/blob/main/ccbt/interface/terminal_dashboard.py#L3870)
- `t` - Open Per-Torrent Configuration screen. See [ccbt/interface/terminal_dashboard.py:action_torrent_config](https://github.com/ccBittorrent/ccbt/blob/main/ccbt/interface/terminal_dashboard.py#L3875)

### Rate Limiting
- `1` - Disable rate limits. See [ccbt/interface/terminal_dashboard.py:627](https://github.com/ccBittorrent/ccbt/blob/main/ccbt/interface/terminal_dashboard.py#L627)
- `2` - Set rate limits to 1024 KiB/s. See [ccbt/interface/terminal_dashboard.py:635](https://github.com/ccBittorrent/ccbt/blob/main/ccbt/interface/terminal_dashboard.py#L635)

### Dashboard Control
- `Q` / `q` - Quit dashboard. See [ccbt/interface/terminal_dashboard.py:507](https://github.com/ccBittorrent/ccbt/blob/main/ccbt/interface/terminal_dashboard.py#L507)
- `/` - Open filter input. See [ccbt/interface/terminal_dashboard.py:548](https://github.com/ccBittorrent/ccbt/blob/main/ccbt/interface/terminal_dashboard.py#L548)
- `:` - Open command palette. See [ccbt/interface/terminal_dashboard.py:561](https://github.com/ccBittorrent/ccbt/blob/main/ccbt/interface/terminal_dashboard.py#L561)
- `m` / `M` - Toggle metrics collection interval. See [ccbt/interface/terminal_dashboard.py:645](https://github.com/ccBittorrent/ccbt/blob/main/ccbt/interface/terminal_dashboard.py#L645)
- `R` - Toggle dashboard refresh interval. See [ccbt/interface/terminal_dashboard.py:659](https://github.com/ccBittorrent/ccbt/blob/main/ccbt/interface/terminal_dashboard.py#L659)
- `t` / `T` - Toggle light/dark theme. See [ccbt/interface/terminal_dashboard.py:673](https://github.com/ccBittorrent/ccbt/blob/main/ccbt/interface/terminal_dashboard.py#L673)
- `c` / `C` - Toggle compact mode. See [ccbt/interface/terminal_dashboard.py:681](https://github.com/ccBittorrent/ccbt/blob/main/ccbt/interface/terminal_dashboard.py#L681)
- `k` / `K` - Acknowledge all active alerts. See [ccbt/interface/terminal_dashboard.py:723](https://github.com/ccBittorrent/ccbt/blob/main/ccbt/interface/terminal_dashboard.py#L723)

### Adding Torrents
- `i` / `I` - Quick add torrent. See [ccbt/interface/terminal_dashboard.py:702](https://github.com/ccBittorrent/ccbt/blob/main/ccbt/interface/terminal_dashboard.py#L702)
- `o` / `O` - Advanced add torrent. See [ccbt/interface/terminal_dashboard.py:706](https://github.com/ccBittorrent/ccbt/blob/main/ccbt/interface/terminal_dashboard.py#L706)
- `b` / `B` - Browse for torrent file. See [ccbt/interface/terminal_dashboard.py:710](https://github.com/ccBittorrent/ccbt/blob/main/ccbt/interface/terminal_dashboard.py#L710)

## Configuration

Dashboard settings are configured in [ccbt.toml:185-191](https://github.com/ccBittorrent/ccbt/blob/main/ccbt.toml#L185-L191):

- `refresh_interval`: UI refresh interval in seconds (default: 1.0)
- `default_view`: Default dashboard view

Alert rules are loaded from the path specified in [ccbt.toml:170](https://github.com/ccBittorrent/ccbt/blob/main/ccbt.toml#L170) (`alerts_rules_path`). See [ccbt/interface/terminal_dashboard.py:363-381](https://github.com/ccBittorrent/ccbt/blob/main/ccbt/interface/terminal_dashboard.py#L363-L381) for automatic loading.

## Command Palette

Press `:` to open the command palette. Available commands:
- `pause` - Pause selected torrent
- `resume` - Resume selected torrent
- `remove` - Remove selected torrent
- `announce` - Force announce
- `scrape` - Force scrape
- `pex` - Refresh PEX
- `rehash` - Rehash torrent
- `limit <down> <up>` - Set rate limits (KiB/s)
- `backup <path>` - Backup checkpoint
- `restore <path>` - Restore checkpoint

ImplementaciÃ³n: [ccbt/interface/terminal_dashboard.py:_run_command](https://github.com/ccBittorrent/ccbt/blob/main/ccbt/interface/terminal_dashboard.py#L776)

## Filtering

Press `/` to filter torrents by name or status. ImplementaciÃ³n: [ccbt/interface/terminal_dashboard.py:_apply_filter_and_update](https://github.com/ccBittorrent/ccbt/blob/main/ccbt/interface/terminal_dashboard.py#L762)

## Integration with Monitoring

Bitonic integrates with ccBitTorrent's monitoring system:
- Metrics collection via [ccbt/monitoring/metrics_collector.py](https://github.com/ccBittorrent/ccbt/blob/main/ccbt/monitoring/metrics_collector.py)
- Alert management via [ccbt/monitoring/alert_manager.py](https://github.com/ccBittorrent/ccbt/blob/main/ccbt/monitoring/alert_manager.py)
- Plugin system via [ccbt/plugins/base.py](https://github.com/ccBittorrent/ccbt/blob/main/ccbt/plugins/base.py)
- MetricsPlugin integration for event-driven metrics. See [ccbt/interface/terminal_dashboard.py:_get_metrics_plugin](https://github.com/ccBittorrent/ccbt/blob/main/ccbt/interface/terminal_dashboard.py#L626)
- System metrics tracking. See [ccbt/interface/terminal_dashboard.py:3001-3019](https://github.com/ccBittorrent/ccbt/blob/main/ccbt/interface/terminal_dashboard.py#L3001-L3019)

### Metrics Sources

Bitonic displays metrics from multiple sources:

1. **MetricsCollector**: System-level and performance metrics
   - CPU, memory, disk usage
   - Network I/O statistics
   - Peer connections, speeds, pieces statistics

2. **MetricsPlugin**: Event-driven metrics
   - Piece download speeds
   - Torrent average speeds
   - Event-based aggregations

3. **AsyncSessionManager**: Session-level statistics
   - Global download/upload rates
   - Per-torrent status
   - Peer information

### Plugin Manager Integration

Bitonic uses the global plugin manager singleton to access plugins:
- Access via `get_plugin_manager()` function. See [ccbt/plugins/base.py:get_plugin_manager](https://github.com/ccBittorrent/ccbt/blob/main/ccbt/plugins/base.py#L403)
- MetricsPlugin discovery through multiple methods (PluginManager, event bus, session attributes)
- Graceful handling when plugins are not available

## Troubleshooting

### Dashboard Won't Start
1. Check if Textual is installed: `uv pip install textual>=0.73.0`
2. Verify terminal supports Unicode and colors
3. Check error messages in the terminal

Implementation handles Textual availability: [ccbt/interface/terminal_dashboard.py:46-172](https://github.com/ccBittorrent/ccbt/blob/main/ccbt/interface/terminal_dashboard.py#L46-L172)

### Performance Issues
1. Increase refresh interval: `--refresh 2.0` or press `R` to cycle intervals
2. Use compact mode: Press `c` to toggle
3. Disable speed graphs if not needed

### Missing Data
1. Ensure torrents are actively downloading
2. Check network connectivity
3. Verify peer connections are established

## Architecture

Bitonic uses:
- **Textual**: Terminal UI framework. See [ccbt/interface/terminal_dashboard.py:47-60](https://github.com/ccBittorrent/ccbt/blob/main/ccbt/interface/terminal_dashboard.py#L47-L60)
- **Rich**: Rich text and beautiful formatting
- **AsyncSessionManager**: Session management. See [ccbt/session/session.py:AsyncSessionManager](https://github.com/ccBittorrent/ccbt/blob/main/ccbt/session/session.py#L605)
- **MetricsCollector**: Metrics collection (singleton via `get_metrics_collector()`)
- **AlertManager**: Alert management (singleton via `get_alert_manager()`)
- **PluginManager**: Plugin management (singleton via `get_plugin_manager()`)

### Screen Architecture

Bitonic follows a hierarchical screen structure:

```

**Base Classes**:
- **MonitoringScreen**: Base class for all monitoring screens with common functionality (refresh intervals, navigation, error handling). See [ccbt/interface/terminal_dashboard.py:MonitoringScreen](https://github.com/ccBittorrent/ccbt/blob/main/ccbt/interface/terminal_dashboard.py#L558)
- **ConfigScreen**: Base class for configuration screens with unsaved changes detection. See [ccbt/interface/terminal_dashboard.py:ConfigScreen](https://github.com/ccBittorrent/ccbt/blob/main/ccbt/interface/terminal_dashboard.py#L433)

**Reusable Widgets**:
- **ProgressBarWidget**: Progress bars for percentages. See [ccbt/interface/terminal_dashboard.py:ProgressBarWidget](https://github.com/ccBittorrent/ccbt/blob/main/ccbt/interface/terminal_dashboard.py#L309)
- **MetricsTableWidget**: Metrics display in table format. See [ccbt/interface/terminal_dashboard.py:MetricsTableWidget](https://github.com/ccBittorrent/ccbt/blob/main/ccbt/interface/terminal_dashboard.py#L335)
- **SparklineGroup**: Multiple sparklines with labels. See [ccbt/interface/terminal_dashboard.py:SparklineGroup](https://github.com/ccBittorrent/ccbt/blob/main/ccbt/interface/terminal_dashboard.py#L379)

**Confirmation Dialogs**:
- **ConfirmationDialog**: Modal dialog for confirmation prompts (e.g., unsaved changes). See [ccbt/interface/terminal_dashboard.py:ConfirmationDialog](https://github.com/ccBittorrent/ccbt/blob/main/ccbt/interface/terminal_dashboard.py#L471)

For more information, see:
- [API Reference](API.md) - Python API documentation including monitoring features
- [btbt CLI Reference](btbt-cli.md) - Command-line interface