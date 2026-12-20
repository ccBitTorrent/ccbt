# Bitonic - ターミナルダッシュボード

**Bitonic** は ccBitTorrent のメインエントリーポイントで、トレント、ピア、速度、システムメトリクスを監視および管理するためのライブで対話的なターミナルダッシュボードを提供します。

- エントリーポイント: [ccbt/interface/terminal_dashboard.py:main](https://github.com/ccBitTorrent/ccbittorrent/blob/main/ccbt/interface/terminal_dashboard.py#L3914)
- 定義場所: [pyproject.toml:81](https://github.com/ccBitTorrent/ccbittorrent/blob/main/pyproject.toml#L81)
- メインクラス: [ccbt/interface/terminal_dashboard.py:TerminalDashboard](https://github.com/ccBitTorrent/ccbittorrent/blob/main/ccbt/interface/terminal_dashboard.py#L3009)

## Bitonic の起動

専用のエントリーポイントを使用して Bitonic を起動:
```bash
uv run bitonic
```

または CLI 経由:
```bash
uv run ccbt dashboard
```

オプション付き:
```bash
# カスタム更新間隔（秒）
uv run bitonic --refresh 2.0

# アラートルール付き CLI 経由
uv run ccbt dashboard --rules /path/to/alert-rules.json
```

実装: [ccbt/cli/monitoring_commands.py:dashboard](https://github.com/ccBitTorrent/ccbittorrent/blob/main/ccbt/cli/monitoring_commands.py#L20)

## 完全なユーザージャーニーの例

![Bitonic Global Configuration](../assets/screenshots/tui/config-global.png)

## ターミナルダッシュボードの視覚化

### メインダッシュボードのレイアウト

![Bitonic Dashboard Overview](../assets/screenshots/tui/dashboard-overview.png)

### キーバインド

#### メインダッシュボードのアクション
- `p` - トレントを一時停止
- `r` - トレントを再開
- `q` - 終了
- `i` - クイックトレント追加
- `o` - 高度なトレント追加
- `b` - トレントファイルを参照して追加
- `?` - ヘルプ

#### 設定
- `g` - グローバル設定
- `t` - トレント設定

#### 監視画面
- `s` - システムリソース
- `m` - パフォーマンスメトリクス
- `n` - ネットワーク品質
- `h` - 履歴トレンド
- `a` - アラートダッシュボード
- `e` - メトリクスエクスプローラー
- `x` - セキュリティスキャン

#### プロトコル管理
- `Ctrl+X` - Xet 管理
- `Ctrl+Y` - IPFS 管理
- `Ctrl+S` - SSL 設定
- `Ctrl+P` - プロキシ設定
- `Ctrl+R` - スクレイプ結果
- `Ctrl+N` - NAT 管理
- `Ctrl+U` - uTP 設定

#### ナビゲーション
- `F2` - ナビゲーションメニュー

## トレントの追加 

トレント追加画面は、11ステップの包括的なモーダルフォーム ユーザーがトレントを追加する際にガイド すべての利用可能な設定オプションとともに. 構造化されたユーザーフレンドリーなインターフェースを提供 高度な機能でトレントダウンロードを設定するため.

### プロセスフロー

```

### ステップ 1: トレント入力

![Bitonic Add Torrent Wizard](../assets/screenshots/tui/add-torrent-wizard.png)

### ステップ 2: 出力ディレクトリ

```

### Step 3: ファイル 選択ion

```

### ステップ 4: レート制限

```

### ステップ 5: キュー優先度

```

### ステップ 6: 再開オプション

```

### ステップ 7: Xet プロトコルオプション

```

### ステップ 8: IPFS プロトコルオプション

```

### ステップ 9: スクレイプオプション

```

### ステップ 10: uTP プロトコルオプション

```

### ステップ 11: NAT トラバーサルオプション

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
1. **ヘルプScreen** - Keyboard shortcuts and help
2. **NavigationMenuScreen** - Navigation menu/sidebar
3. **AddTorrentScreen** - Advanced torrent addition (multi-step form)
4. **ファイル選択ionScreen** - ファイル selection management
5. **ConfirmationDialog** - Modal confirmation dialog

## Screen Layout Examples

### システムリソース Screen
```

### パフォーマンスメトリクス Screen
```

### ネットワーク品質 Screen
![Bitonic Network Quality](../assets/screenshots/tui/monitoring-network-quality.png)

### 履歴トレンド Screen
```

### アラートダッシュボード Screen
![Bitonic Alerts Dashboard](../assets/screenshots/tui/monitoring-alerts.png)

### メトリクスエクスプローラー Screen
```

### Queue Metrics Screen
```

### Disk I/O Metrics Screen
```

### Tracker Metrics Screen
```

### ナビゲーションメニュー Screen
```

### ヘルプ Screen
![Bitonic Quick Add Modal](../assets/screenshots/tui/quick-add-modal.png)

### Global Config Main Screen
```

### Global Config Detail Screen
```

### Per-Torrent Config Main Screen
```

### Torrent Config Detail Screen
```

### ファイル 選択ion Screen
![Bitonic Terminal Dashboard](../assets/screenshots/tui/dashboard-overview.png)

### Add Torrent Screen (Multi-step Form)
```

### Xet 管理 Screen
![Bitonic XET Workspace Tab](../assets/screenshots/tui/xet-workspace-tab.png)

### IPFS 管理 Screen
![Bitonic IPFS Tab](../assets/screenshots/tui/ipfs-content-tab.png)

### SSL 設定 Screen
```

### プロキシ設定 Screen
```

### スクレイプ結果 Screen
```

### NAT 管理 Screen
```

### uTP 設定 Screen
```

### Confirmation Dialog (Modal)
```

## 機能

### リアルタイム更新
ライブのトレントステータスと進捗追跡、設定可能な間隔で更新されます。参照：[ccbt/interface/terminal_dashboard.py:_poll_once](https://github.com/ccBitTorrent/ccbittorrent/blob/main/ccbt/interface/terminal_dashboard.py#L389)。

### ピア監視
接続されたピア、その速度、クライアント情報を表示します。参照：[ccbt/interface/terminal_dashboard.py:PeersTable](https://github.com/ccBitTorrent/ccbittorrent/blob/main/ccbt/interface/terminal_dashboard.py#L228)。

### 速度可視化
スパークライン付きのダウンロード/アップロード速度グラフ。参照：[ccbt/interface/terminal_dashboard.py:SpeedSparklines](https://github.com/ccBitTorrent/ccbittorrent/blob/main/ccbt/interface/terminal_dashboard.py#L250)。

### アラートシステム
重要なイベントのリアルタイム通知。アラート表示については[ccbt/interface/terminal_dashboard.py:491](https://github.com/ccBitTorrent/ccbittorrent/blob/main/ccbt/interface/terminal_dashboard.py#L491)を参照してください。

### インタラクティブコントロール
一般的な操作のキーボードショートカット。参照：[ccbt/interface/terminal_dashboard.py:on_key](https://github.com/ccBitTorrent/ccbittorrent/blob/main/ccbt/interface/terminal_dashboard.py#L3240)。

### マルチトレントサポート
複数のダウンロードを同時に監視します。参照：[ccbt/interface/terminal_dashboard.py:TorrentsTable](https://github.com/ccBitTorrent/ccbittorrent/blob/main/ccbt/interface/terminal_dashboard.py#L221)。

### 監視画面
詳細な監視メトリクスのための専門画面：
- **システムリソース** (`s`) - CPU、メモリ、ディスク、ネットワークI/O使用率
- **パフォーマンスメトリクス** (`m`) - MetricsCollectorとMetricsPluginからのパフォーマンスデータ
- **ネットワーク品質** (`n`) - ピア接続品質とネットワーク統計
- **履歴トレンド** (`h`) - スパークライン付きの履歴メトリクストレンド
- **アラートダッシュボード** (`a`) - アラートルール、アクティブなアラート、アラート履歴
- **メトリクスエクスプローラー** (`e`) - 利用可能なすべてのメトリクスを閲覧・探索

詳細については[監視画面](#monitoring-screens)セクションを参照してください。

## ダッシュボードレイアウト

ダッシュボードは[Textual](https://textual.textualize.io/)で構築され、パネルに整理されています：

### レイアウト構造
- **ヘッダー**：時計とアプリケーションタイトル。参照：[ccbt/interface/terminal_dashboard.py:323](https://github.com/ccBitTorrent/ccbittorrent/blob/main/ccbt/interface/terminal_dashboard.py#L323)
- **ボディ**：左右のセクションに分割。参照：[ccbt/interface/terminal_dashboard.py:324](https://github.com/ccBitTorrent/ccbittorrent/blob/main/ccbt/interface/terminal_dashboard.py#L324)
- **左パネル**：概要と速度グラフ
- **右パネル**：トレント、ピア、詳細、ログ
- **フッター**：ステータスバーとアラート。参照：[ccbt/interface/terminal_dashboard.py:333-334](https://github.com/ccBitTorrent/ccbittorrent/blob/main/ccbt/interface/terminal_dashboard.py#L333-L334)

CSSスタイリング：[ccbt/interface/terminal_dashboard.py:279-297](https://github.com/ccBitTorrent/ccbittorrent/blob/main/ccbt/interface/terminal_dashboard.py#L279-L297)

### Panels

#### 概要パネル
グローバル統計を表示します。実装：[ccbt/interface/terminal_dashboard.py:Overview](https://github.com/ccBitTorrent/ccbittorrent/blob/main/ccbt/interface/terminal_dashboard.py#L174)
- ダウンロード速度：現在のグローバルダウンロードレート
- アップロード速度：現在のグローバルアップロードレート
- 接続ピア：接続されたピアの総数
- アクティブトレント：ダウンロード/シード中のトレント数
- 平均進捗：全体的な進捗パーセンテージ

#### トレントパネル
テーブル内のすべてのアクティブなトレントを表示します。実装：[ccbt/interface/terminal_dashboard.py:TorrentsTable](https://github.com/ccBitTorrent/ccbittorrent/blob/main/ccbt/interface/terminal_dashboard.py#L196)
- 情報ハッシュ：トレント識別子
- 名前：トレント名
- ステータス：現在のステータス（ダウンロード中、シード中、一時停止）
- 進捗：完了パーセンテージ
- ダウン/アップレート：転送速度

#### ピアパネル
選択されたトレントのピアを表示します。実装：[ccbt/interface/terminal_dashboard.py:PeersTable](https://github.com/ccBitTorrent/ccbittorrent/blob/main/ccbt/interface/terminal_dashboard.py#L228)
- IPアドレス：ピアのIPアドレス
- ポート：ピアのポート
- ダウン/アップレート：ピアへの/からの転送速度
- チョーク：ピアがチョークされているかどうか
- クライアント：BitTorrentクライアント識別

#### 速度スパークライン
リアルタイム速度可視化。実装：[ccbt/interface/terminal_dashboard.py:SpeedSparklines](https://github.com/ccBitTorrent/ccbittorrent/blob/main/ccbt/interface/terminal_dashboard.py#L250)
- ダウンロードグラフ：ダウンロード速度履歴を示すスパークライン
- アップロードグラフ：アップロード速度履歴を示すスパークライン
- 最後の120サンプルを維持（1秒更新で約2分）。参照：[ccbt/interface/terminal_dashboard.py:269](https://github.com/ccBitTorrent/ccbittorrent/blob/main/ccbt/interface/terminal_dashboard.py#L269)

#### 詳細パネル
選択されたトレントの詳細情報を表示します。実装：[ccbt/interface/terminal_dashboard.py:428-439](https://github.com/ccBitTorrent/ccbittorrent/blob/main/ccbt/interface/terminal_dashboard.py#L428-L439)

#### アラートパネル
アラートルールとアクティブなアラートを表示します。実装：[ccbt/interface/terminal_dashboard.py:3059-3102](https://github.com/ccBitTorrent/ccbittorrent/blob/main/ccbt/interface/terminal_dashboard.py#L3059-L3102)

## 監視画面

Bitonicは、メインダッシュボードからアクセス可能な専門的な監視画面を提供します。各画面は、詳細なメトリクスと可視化を備えた特定の監視ドメインに焦点を当てています。

### システムリソース画面

**アクセス**：メインダッシュボードから`s`キーを押す

**目的**：システムリソース使用率（CPU、メモリ、ディスク、ネットワークI/O）を表示します。

**機能**：
- プログレスバー付きのCPU使用率パーセンテージ
- プログレスバー付きのメモリ使用率パーセンテージ
- プログレスバー付きのディスク使用率パーセンテージ
- プロセス数
- ネットワークI/O統計（送信/受信バイト数）

**実装**：[ccbt/interface/terminal_dashboard.py:SystemResourcesScreen](https://github.com/ccBitTorrent/ccbittorrent/blob/main/ccbt/interface/terminal_dashboard.py#L690)

**ナビゲーション**：`Escape`または`q`キーを押してメインダッシュボードに戻る

### パフォーマンスメトリクス画面

**アクセス**：メインダッシュボードから`m`キーを押す

**目的**：MetricsCollectorとMetricsPluginからのパフォーマンスメトリクスを表示します。

**機能**：
- ピア接続数
- ダウンロード/アップロード速度
- ピース完了/失敗統計
- トラッカーリクエスト/レスポンス統計
- MetricsPluginからのイベント駆動メトリクス（利用可能な場合）
- メトリクス収集統計

**実装**：[ccbt/interface/terminal_dashboard.py:PerformanceMetricsScreen](https://github.com/ccBitTorrent/ccbittorrent/blob/main/ccbt/interface/terminal_dashboard.py#L811)

**データソース**：
- `MetricsCollector.get_performance_metrics()`
- `MetricsCollector.get_metrics_statistics()`
- `MetricsPlugin.get_aggregates()`（利用可能な場合）

**ナビゲーション**：`Escape`または`q`キーを押してメインダッシュボードに戻る

### ネットワーク品質画面

**アクセス**：メインダッシュボードから`n`キーを押す

**目的**：ピアと接続のネットワーク品質メトリクスを表示します。

**機能**：
- グローバルネットワーク統計
- トレントごとのネットワーク品質テーブル
- 視覚的インジケーター付きのピア接続品質メトリクス
- 接続品質スコア（0-100）

**実装**：[ccbt/interface/terminal_dashboard.py:NetworkQualityScreen](https://github.com/ccBitTorrent/ccbittorrent/blob/main/ccbt/interface/terminal_dashboard.py#L889)

**品質計算**：
- ピア速度とチョークステータスに基づく
- 視覚的インジケーター：████████（優秀）、██████░░（良好）、████░░░░（普通）、██░░░░░░（不良）

**ナビゲーション**：`Escape`または`q`キーを押してメインダッシュボードに戻る

### 履歴トレンド画面

**アクセス**：メインダッシュボードから`h`キーを押す

**目的**：スパークラインを使用してさまざまなメトリクスの履歴トレンドを表示します。

**機能**：
- 異なるメトリクス用の複数のスパークラインウィジェット
- 履歴データストレージ（最後の120サンプル、約2分）
- 現在、最小、最大、平均値を含むサマリーテーブル
- 自動メトリクスフォーマット（レート、パーセンテージ、カウント）

**追跡されるメトリクス**：
- ダウンロード/アップロードレート
- CPU使用率
- メモリ使用率
- ピア接続

**実装**：[ccbt/interface/terminal_dashboard.py:HistoricalTrendsScreen](https://github.com/ccBitTorrent/ccbittorrent/blob/main/ccbt/interface/terminal_dashboard.py#L1059)

**ナビゲーション**：`Escape`または`q`キーを押してメインダッシュボードに戻る

### アラートダッシュボード画面

**アクセス**：メインダッシュボードから`a`キーを押す

**目的**：フィルタリングと管理機能を備えた拡張アラート表示。

**機能**：
- アラートルールテーブル（名前、メトリクス、条件、重大度、有効ステータス）
- アクティブアラートテーブル（重大度、ルール、メトリクス、値、タイムスタンプ）
- アラート履歴（解決ステータス付きの最後の50アラート）
- アラート統計（トリガー、解決、送信された通知）

**実装**：[ccbt/interface/terminal_dashboard.py:AlertsDashboardScreen](https://github.com/ccBitTorrent/ccbittorrent/blob/main/ccbt/interface/terminal_dashboard.py#L1201)

**重大度フォーマット**：
- **CRITICAL**：太字の赤
- **ERROR**：赤
- **WARNING**：黄
- **INFO**：薄い

**ナビゲーション**：`Escape`または`q`キーを押してメインダッシュボードに戻る

### メトリクスエクスプローラー画面

**アクセス**：メインダッシュボードから`e`キーを押す

**目的**：フィルタリングと詳細ビューで利用可能なすべてのメトリクスを探索します。

**機能**：
- MetricsCollectorからの完全なメトリクスリスト
- メトリクス名または説明によるフィルタ/検索
- 詳細なメトリクス情報パネル
- メトリクスタイプ、説明、集約、保持
- 現在および集約値
- ラベルとメタデータ

**実装**：[ccbt/interface/terminal_dashboard.py:MetricsExplorerScreen](https://github.com/ccBitTorrent/ccbittorrent/blob/main/ccbt/interface/terminal_dashboard.py#L1376)

**使用方法**：
- フィルター入力にタイプして`Enter`を押してメトリクスをフィルタリング
- 矢印キーでナビゲートしてメトリクスを選択
- 下の詳細パネルで詳細情報を表示

**ナビゲーション**：`Escape`または`q`キーを押してメインダッシュボードに戻る

## 設定画面

Bitonicは、グローバルおよびトレントごとの設定を管理するための設定画面を提供します。

### グローバル設定画面

**アクセス**：メインダッシュボードから`g`キーを押す

**目的**：グローバルアプリケーション設定を構成します。

**機能**：
- セクションベースの設定ナビゲーション
- 検証付きの編集可能な設定フィールド
- ランタイムまたはファイルへの保存
- 確認ダイアログ付きの未保存変更の検出

**実装**：[ccbt/interface/terminal_dashboard.py:GlobalConfigMainScreen](https://github.com/ccBitTorrent/ccbittorrent/blob/main/ccbt/interface/terminal_dashboard.py#L1793)

**利用可能なセクション**：
- ネットワーク設定
- ディスクI/O設定
- ディスカバリー（DHT、PEX、トラッカー）
- 可観測性（ロギング、メトリクス、トレーシング）
- セキュリティ設定
- その他...

**ナビゲーション**：`Escape`または`q`キーを押してメインダッシュボードに戻る

### トレントごとの設定画面

**アクセス**：メインダッシュボードから`t`キーを押す

**目的**：個別のトレントの設定を構成します。

**機能**：
- トレント選択インターフェース
- レート制限設定（ダウンロード/アップロード）
- キュー優先度管理
- ファイル選択ステータス
- トレント操作（アナウンス、スクレイプ、一時停止、再開など）

**実装**：[ccbt/interface/terminal_dashboard.py:PerTorrentConfigMainScreen](https://github.com/ccBitTorrent/ccbittorrent/blob/main/ccbt/interface/terminal_dashboard.py#L2241)

**利用可能な操作**：
- レート制限を設定（KiB/s、0 = 無制限）
- キュー優先度を変更
- 強制アナウンス（`a`キー）
- 強制スクレイプ（`s`キー）
- PEXを更新（`e`キー）
- トレントを再ハッシュ（`h`キー）
- トレントを一時停止/再開（`p`/`r`キー）
- トレントを削除（`Delete`キー）

**ナビゲーション**：`Escape`または`q`キーを押してメインダッシュボードに戻る

## キーボードショートカット

すべてのキーボードショートカットは[ccbt/interface/terminal_dashboard.py:on_key](https://github.com/ccBitTorrent/ccbittorrent/blob/main/ccbt/interface/terminal_dashboard.py#L505)と[ccbt/interface/terminal_dashboard.py:BINDINGS](https://github.com/ccBitTorrent/ccbittorrent/blob/main/ccbt/interface/terminal_dashboard.py#L337)で定義されています。

### ナビゲーション
- `↑/↓` - トレントリストをナビゲート（DataTableナビゲーション）
- `Enter` - ファイルブラウザーの選択を処理。参照：[ccbt/interface/terminal_dashboard.py:714](https://github.com/ccBitTorrent/ccbittorrent/blob/main/ccbt/interface/terminal_dashboard.py#L714)

### トレント制御
- `P` / `p` - 選択されたトレントを一時停止。参照：[ccbt/interface/terminal_dashboard.py:534](https://github.com/ccBitTorrent/ccbittorrent/blob/main/ccbt/interface/terminal_dashboard.py#L534)
- `R` / `r` - 選択されたトレントを再開。参照：[ccbt/interface/terminal_dashboard.py:541](https://github.com/ccBitTorrent/ccbittorrent/blob/main/ccbt/interface/terminal_dashboard.py#L541)
- `Delete` - 選択されたトレントを削除（確認付き）。参照：[ccbt/interface/terminal_dashboard.py:510](https://github.com/ccBitTorrent/ccbittorrent/blob/main/ccbt/interface/terminal_dashboard.py#L510)
- `y` - 削除を確認。参照：[ccbt/interface/terminal_dashboard.py:523](https://github.com/ccBitTorrent/ccbittorrent/blob/main/ccbt/interface/terminal_dashboard.py#L523)
- `n` - 削除をキャンセル。参照：[ccbt/interface/terminal_dashboard.py:530](https://github.com/ccBitTorrent/ccbittorrent/blob/main/ccbt/interface/terminal_dashboard.py#L530)

### 高度なアクション
- `a` / `A` - 強制アナウンス（トレントが選択されている場合）。参照：[ccbt/interface/terminal_dashboard.py:3182](https://github.com/ccBitTorrent/ccbittorrent/blob/main/ccbt/interface/terminal_dashboard.py#L3182)
- `s` / `S` - 強制スクレイプ（トレントが選択されている場合）。参照：[ccbt/interface/terminal_dashboard.py:3197](https://github.com/ccBitTorrent/ccbittorrent/blob/main/ccbt/interface/terminal_dashboard.py#L3197)
- `e` / `E` - PEXを更新（トレントが選択されている場合）。参照：[ccbt/interface/terminal_dashboard.py:3207](https://github.com/ccBitTorrent/ccbittorrent/blob/main/ccbt/interface/terminal_dashboard.py#L3207)
- `h` / `H` - トレントを再ハッシュ（トレントが選択されている場合）。参照：[ccbt/interface/terminal_dashboard.py:3217](https://github.com/ccBitTorrent/ccbittorrent/blob/main/ccbt/interface/terminal_dashboard.py#L3217)
- `x` / `X` - セッションスナップショットをエクスポート。参照：[ccbt/interface/terminal_dashboard.py:3227](https://github.com/ccBitTorrent/ccbittorrent/blob/main/ccbt/interface/terminal_dashboard.py#L3227)

### 監視画面ナビゲーション
- `s` - システムリソース画面を開く。参照：[ccbt/interface/terminal_dashboard.py:action_system_resources](https://github.com/ccBitTorrent/ccbittorrent/blob/main/ccbt/interface/terminal_dashboard.py#L3880)
- `m` - パフォーマンスメトリクス画面を開く。参照：[ccbt/interface/terminal_dashboard.py:action_performance_metrics](https://github.com/ccBitTorrent/ccbittorrent/blob/main/ccbt/interface/terminal_dashboard.py#L3884)
- `n` - ネットワーク品質画面を開く。参照：[ccbt/interface/terminal_dashboard.py:action_network_quality](https://github.com/ccBitTorrent/ccbittorrent/blob/main/ccbt/interface/terminal_dashboard.py#L3888)
- `h` - 履歴トレンド画面を開く。参照：[ccbt/interface/terminal_dashboard.py:action_historical_trends](https://github.com/ccBitTorrent/ccbittorrent/blob/main/ccbt/interface/terminal_dashboard.py#L3892)
- `a` - アラートダッシュボード画面を開く。参照：[ccbt/interface/terminal_dashboard.py:action_alerts_dashboard](https://github.com/ccBitTorrent/ccbittorrent/blob/main/ccbt/interface/terminal_dashboard.py#L3896)
- `e` - メトリクスエクスプローラー画面を開く。参照：[ccbt/interface/terminal_dashboard.py:action_metrics_explorer](https://github.com/ccBitTorrent/ccbittorrent/blob/main/ccbt/interface/terminal_dashboard.py#L3900)

### 設定画面
- `g` - グローバル設定画面を開く。参照：[ccbt/interface/terminal_dashboard.py:action_global_config](https://github.com/ccBitTorrent/ccbittorrent/blob/main/ccbt/interface/terminal_dashboard.py#L3870)
- `t` - トレントごとの設定画面を開く。参照：[ccbt/interface/terminal_dashboard.py:action_torrent_config](https://github.com/ccBitTorrent/ccbittorrent/blob/main/ccbt/interface/terminal_dashboard.py#L3875)

### レート制限
- `1` - レート制限を無効化。参照：[ccbt/interface/terminal_dashboard.py:627](https://github.com/ccBitTorrent/ccbittorrent/blob/main/ccbt/interface/terminal_dashboard.py#L627)
- `2` - レート制限を1024 KiB/sに設定。参照：[ccbt/interface/terminal_dashboard.py:635](https://github.com/ccBitTorrent/ccbittorrent/blob/main/ccbt/interface/terminal_dashboard.py#L635)

### ダッシュボード制御
- `Q` / `q` - ダッシュボードを終了。参照：[ccbt/interface/terminal_dashboard.py:507](https://github.com/ccBitTorrent/ccbittorrent/blob/main/ccbt/interface/terminal_dashboard.py#L507)
- `/` - フィルター入力を開く。参照：[ccbt/interface/terminal_dashboard.py:548](https://github.com/ccBitTorrent/ccbittorrent/blob/main/ccbt/interface/terminal_dashboard.py#L548)
- `:` - コマンドパレットを開く。参照：[ccbt/interface/terminal_dashboard.py:561](https://github.com/ccBitTorrent/ccbittorrent/blob/main/ccbt/interface/terminal_dashboard.py#L561)
- `m` / `M` - メトリクス収集間隔を切り替え。参照：[ccbt/interface/terminal_dashboard.py:645](https://github.com/ccBitTorrent/ccbittorrent/blob/main/ccbt/interface/terminal_dashboard.py#L645)
- `R` - ダッシュボード更新間隔を切り替え。参照：[ccbt/interface/terminal_dashboard.py:659](https://github.com/ccBitTorrent/ccbittorrent/blob/main/ccbt/interface/terminal_dashboard.py#L659)
- `t` / `T` - ライト/ダークテーマを切り替え。参照：[ccbt/interface/terminal_dashboard.py:673](https://github.com/ccBitTorrent/ccbittorrent/blob/main/ccbt/interface/terminal_dashboard.py#L673)
- `c` / `C` - コンパクトモードを切り替え。参照：[ccbt/interface/terminal_dashboard.py:681](https://github.com/ccBitTorrent/ccbittorrent/blob/main/ccbt/interface/terminal_dashboard.py#L681)
- `k` / `K` - すべてのアクティブなアラートを確認。参照：[ccbt/interface/terminal_dashboard.py:723](https://github.com/ccBitTorrent/ccbittorrent/blob/main/ccbt/interface/terminal_dashboard.py#L723)

### トレントの追加
- `i` / `I` - クイックトレント追加。参照：[ccbt/interface/terminal_dashboard.py:702](https://github.com/ccBitTorrent/ccbittorrent/blob/main/ccbt/interface/terminal_dashboard.py#L702)
- `o` / `O` - 高度なトレント追加。参照：[ccbt/interface/terminal_dashboard.py:706](https://github.com/ccBitTorrent/ccbittorrent/blob/main/ccbt/interface/terminal_dashboard.py#L706)
- `b` / `B` - トレントファイルを参照。参照：[ccbt/interface/terminal_dashboard.py:710](https://github.com/ccBitTorrent/ccbittorrent/blob/main/ccbt/interface/terminal_dashboard.py#L710)

## 設定

ダッシュボード設定は[ccbt.toml:185-191](https://github.com/ccBitTorrent/ccbittorrent/blob/main/ccbt.toml#L185-L191)で構成されます：

- `refresh_interval`：UI更新間隔（秒）（デフォルト：1.0）
- `default_view`：デフォルトダッシュボードビュー

アラートルールは[ccbt.toml:170](https://github.com/ccBitTorrent/ccbittorrent/blob/main/ccbt.toml#L170)で指定されたパス（`alerts_rules_path`）から読み込まれます。自動読み込みについては[ccbt/interface/terminal_dashboard.py:363-381](https://github.com/ccBitTorrent/ccbittorrent/blob/main/ccbt/interface/terminal_dashboard.py#L363-L381)を参照してください。

## コマンドパレット

`:`を押してコマンドパレットを開きます。利用可能なコマンド：
- `pause` - 選択されたトレントを一時停止
- `resume` - 選択されたトレントを再開
- `remove` - 選択されたトレントを削除
- `announce` - 強制アナウンス
- `scrape` - 強制スクレイプ
- `pex` - PEXを更新
- `rehash` - トレントを再ハッシュ
- `limit <down> <up>` - レート制限を設定（KiB/s）
- `backup <path>` - チェックポイントをバックアップ
- `restore <path>` - チェックポイントを復元

実装：[ccbt/interface/terminal_dashboard.py:_run_command](https://github.com/ccBitTorrent/ccbittorrent/blob/main/ccbt/interface/terminal_dashboard.py#L776)

## フィルタリング

`/`を押して、名前またはステータスでトレントをフィルタリングします。実装：[ccbt/interface/terminal_dashboard.py:_apply_filter_and_update](https://github.com/ccBitTorrent/ccbittorrent/blob/main/ccbt/interface/terminal_dashboard.py#L762)

## 監視との統合

BitonicはccBitTorrentの監視システムと統合されています：
- [ccbt/monitoring/metrics_collector.py](https://github.com/ccBitTorrent/ccbittorrent/blob/main/ccbt/monitoring/metrics_collector.py)によるメトリクス収集
- [ccbt/monitoring/alert_manager.py](https://github.com/ccBitTorrent/ccbittorrent/blob/main/ccbt/monitoring/alert_manager.py)によるアラート管理
- [ccbt/plugins/base.py](https://github.com/ccBitTorrent/ccbittorrent/blob/main/ccbt/plugins/base.py)によるプラグインシステム
- イベント駆動メトリクスのためのMetricsPlugin統合。参照：[ccbt/interface/terminal_dashboard.py:_get_metrics_plugin](https://github.com/ccBitTorrent/ccbittorrent/blob/main/ccbt/interface/terminal_dashboard.py#L626)
- システムメトリクストラッキング。参照：[ccbt/interface/terminal_dashboard.py:3001-3019](https://github.com/ccBitTorrent/ccbittorrent/blob/main/ccbt/interface/terminal_dashboard.py#L3001-L3019)

### メトリクスソース

Bitonicは複数のソースからのメトリクスを表示します：

1. **MetricsCollector**：システムレベルおよびパフォーマンスメトリクス
   - CPU、メモリ、ディスク使用率
   - ネットワークI/O統計
   - ピア接続、速度、ピース統計

2. **MetricsPlugin**：イベント駆動メトリクス
   - ピースダウンロード速度
   - トレント平均速度
   - イベントベースの集約

3. **AsyncSessionManager**：セッションレベルの統計
   - グローバルダウンロード/アップロードレート
   - トレントごとのステータス
   - ピア情報

### プラグインマネージャー統合

Bitonicはグローバルプラグインマネージャーシングルトンを使用してプラグインにアクセスします：
- `get_plugin_manager()`関数によるアクセス。参照：[ccbt/plugins/base.py:get_plugin_manager](https://github.com/ccBitTorrent/ccbittorrent/blob/main/ccbt/plugins/base.py#L403)
- 複数の方法によるMetricsPlugin検出（PluginManager、イベントバス、セッション属性）
- プラグインが利用できない場合の適切な処理

## トラブルシューティング

### ダッシュボードが起動しない
1. Textualがインストールされているか確認：`uv pip install textual>=0.73.0`
2. ターミナルがUnicodeと色をサポートしているか確認
3. ターミナルのエラーメッセージを確認

実装はTextualの可用性を処理します：[ccbt/interface/terminal_dashboard.py:46-172](https://github.com/ccBitTorrent/ccbittorrent/blob/main/ccbt/interface/terminal_dashboard.py#L46-L172)

### パフォーマンスの問題
1. 更新間隔を増やす：`--refresh 2.0`または`R`を押して間隔を切り替え
2. コンパクトモードを使用：`c`を押して切り替え
3. 不要な場合は速度グラフを無効化

### データが表示されない
1. トレントがアクティブにダウンロードされていることを確認
2. ネットワーク接続を確認
3. ピア接続が確立されていることを確認

## アーキテクチャ

Bitonicは以下を使用します：
- **Textual**：ターミナルUIフレームワーク。参照：[ccbt/interface/terminal_dashboard.py:47-60](https://github.com/ccBitTorrent/ccbittorrent/blob/main/ccbt/interface/terminal_dashboard.py#L47-L60)
- **Rich**：リッチテキストと美しいフォーマット
- **AsyncSessionManager**：セッション管理。参照：[ccbt/session/session.py:AsyncSessionManager](https://github.com/ccBitTorrent/ccbittorrent/blob/main/ccbt/session/session.py#L605)
- **MetricsCollector**：メトリクス収集（`get_metrics_collector()`によるシングルトン）
- **AlertManager**：アラート管理（`get_alert_manager()`によるシングルトン）
- **PluginManager**：プラグイン管理（`get_plugin_manager()`によるシングルトン）

### 画面アーキテクチャ

Bitonicは階層的な画面構造に従います：

```

**基底クラス**：
- **MonitoringScreen**：共通機能（更新間隔、ナビゲーション、エラーハンドリング）を持つすべての監視画面の基底クラス。参照：[ccbt/interface/terminal_dashboard.py:MonitoringScreen](https://github.com/ccBitTorrent/ccbittorrent/blob/main/ccbt/interface/terminal_dashboard.py#L558)
- **ConfigScreen**：未保存変更の検出を備えた設定画面の基底クラス。参照：[ccbt/interface/terminal_dashboard.py:ConfigScreen](https://github.com/ccBitTorrent/ccbittorrent/blob/main/ccbt/interface/terminal_dashboard.py#L433)

**再利用可能なウィジェット**：
- **ProgressBarWidget**：パーセンテージ用のプログレスバー。参照：[ccbt/interface/terminal_dashboard.py:ProgressBarWidget](https://github.com/ccBitTorrent/ccbittorrent/blob/main/ccbt/interface/terminal_dashboard.py#L309)
- **MetricsTableWidget**：テーブル形式でのメトリクス表示。参照：[ccbt/interface/terminal_dashboard.py:MetricsTableWidget](https://github.com/ccBitTorrent/ccbittorrent/blob/main/ccbt/interface/terminal_dashboard.py#L335)
- **SparklineGroup**：ラベル付きの複数のスパークライン。参照：[ccbt/interface/terminal_dashboard.py:SparklineGroup](https://github.com/ccBitTorrent/ccbittorrent/blob/main/ccbt/interface/terminal_dashboard.py#L379)

**確認ダイアログ**：
- **ConfirmationDialog**：確認プロンプト用のモーダルダイアログ（例：未保存の変更）。参照：[ccbt/interface/terminal_dashboard.py:ConfirmationDialog](https://github.com/ccBitTorrent/ccbittorrent/blob/main/ccbt/interface/terminal_dashboard.py#L471)

詳細については、以下を参照してください：
- [APIリファレンス](API.md) - 監視機能を含むPython APIドキュメント
- [btbt CLIリファレンス](btbt-cli.md) - コマンドラインインターフェース