# アーキテクチャ概要

このドキュメントは、ccBitTorrentのアーキテクチャ、コンポーネント、データフローの技術的な概要を提供します。

## エントリーポイント

ccBitTorrentは、異なるユースケースに対応する複数のエントリーポイントを提供します：

1. **基本CLI (`ccbt`)**：単一トレントダウンロード用のシンプルなコマンドラインインターフェース
   - エントリーポイント：`ccbt/__main__.py:main`
   - 使用方法：`python -m ccbt torrent.torrent` または `python -m ccbt "magnet:..."`

2. **非同期CLI (`ccbt async`)**：完全なセッション管理を備えた高性能非同期インターフェース
   - エントリーポイント：`ccbt/session/async_main.py:main`
   - デーモンモード、複数トレント、高度な機能をサポート

3. **拡張CLI (`btbt`)**：包括的な機能を備えたリッチなコマンドラインインターフェース
   - エントリーポイント：`ccbt/cli/main.py:main`
   - 対話型コマンド、監視、高度な設定を提供

4. **ターミナルダッシュボード (`bitonic`)**：ライブで対話型のターミナルダッシュボード（TUI）
   - エントリーポイント：`ccbt/interface/terminal_dashboard.py:main`
   - トレント、ピア、システムメトリクスのリアルタイム可視化

## システムアーキテクチャ

![ccBitTorrent System Architecture](../assets/screenshots/diagrams/system-architecture.png)

## コアコンポーネント

### サービスアーキテクチャ

ccBitTorrentは、いくつかのコアサービスを使用するサービス指向アーキテクチャを使用します：

- **PeerService**：ピア接続と通信を管理
  - 実装：`ccbt/services/peer_service.py`
  - ピア接続、帯域幅、ピース統計を追跡
  
- **StorageService**：高性能チャンク書き込みによるファイルシステム操作を管理
  - 実装：`ccbt/services/storage_service.py`
  - ファイル作成、データ読み書き操作を処理
  
- **TrackerService**：トラッカー通信とヘルスモニタリングを管理
  - 実装：`ccbt/services/tracker_service.py`
  - HTTPおよびUDPトラッカーをサポート（BEP 48のscrapeサポート付き）

すべてのサービスは、ライフサイクル管理、ヘルスチェック、状態追跡を提供する基本`Service`クラスを継承します。

::: ccbt.services.base.Service

### AsyncSessionManager

BitTorrentセッション全体を管理する中央オーケストレーター。実装は`ccbt/session/session.py`に1つのみ。`ccbt/session/async_main.py`は再エクスポート。

主なコンポーネント：`dht_client`、`peer_service`、`queue_manager`、`nat_manager`、`private_torrents`（BEP 27）、`scrape_cache`（BEP 48）、バックグラウンドタスク。

::: ccbt.session.session.AsyncSessionManager

**責任：**
- トレントライフサイクル管理
- `PeerService`を介したピア接続調整
- プロトコル管理（`BitTorrentProtocol`、`IPFSProtocol`）
- リソース割り当てと制限
- `EventBus`を介したイベント配信
- チェックポイント管理
- DHTクライアント管理
- トレント優先順位付け用のキュー管理
- `NATManager`を介したNATトラバーサル
- トラッカーscraping（BEP 48）

#### セッションコントローラー（リファクタリング）

保守性を向上させるため、セッションロジックは`ccbt/session/`の下のフォーカスされたコントローラーに段階的に抽出されています：

- `models.py`：`TorrentStatus`列挙型と`SessionContext`
- `types.py`：プロトコル（`DHTClientProtocol`、`TrackerClientProtocol`、`PeerManagerProtocol`、`PieceManagerProtocol`）
- `tasks.py`：バックグラウンドタスク管理用の`TaskSupervisor`
- `checkpointing.py`：保存/読み込みとバッチ処理用の`CheckpointController`
- `discovery.py`：DHT/トラッカー発見と重複排除用の`DiscoveryController`
- `peer_events.py`：コールバック配線用の`PeerEventsBinder`
- `lifecycle.py`：開始/一時停止/再開/停止のシーケンシング用の`LifecycleController`
- `metrics_status.py`：メトリクスとステータス集約ヘルパー
- `adapters.py`：プロトコルの背後で具体的なクライアントを統一する`DHTAdapter`と`TrackerAdapter`

### ピア接続マネージャー

高度なパイプライン処理でピア接続をすべて処理します。`AsyncPeerConnectionManager`は、トレントセッションの個別のピア接続を管理します。

::: ccbt.peer.async_peer_connection.AsyncPeerConnectionManager

**機能：**
- 非同期TCP接続
- リクエストパイプライン処理（16-64の未処理リクエスト）
- 適応的ブロックサイズ
- 接続プール
- Choking/unchokingアルゴリズム
- BitTorrentプロトコルハンドシェイク
- 拡張プロトコルサポート（Fast、PEX、DHT、WebSeed、SSL、XET）

### ピースマネージャー

高度なピース選択アルゴリズムを実装します。`AsyncPieceManager`は、ピースのダウンロード、検証、完了追跡を調整します。

::: ccbt.piece.async_piece_manager.AsyncPieceManager

**アルゴリズム：**
- **Rarest-First**：最適なスウォームの健全性
- **Sequential**：ストリーミングメディア用
- **Round-Robin**：シンプルなフォールバック
- **Endgame Mode**：完了のための重複リクエスト
- 部分ダウンロード用のファイル選択サポート

### ディスクI/Oマネージャー

複数の戦略で最適化されたディスク操作。ディスクI/Oシステムは`init_disk_io()`を介して初期化され、セッションマネージャーを通じて管理されます。

::: ccbt.storage.disk_io.DiskIOManager

**最適化：**
- ファイル事前割り当て（sparse/full）
- 書き込みバッチ処理とバッファリング
- メモリマッピングI/O
- io_uringサポート（Linux）
- 高性能ストレージ用の直接I/O
- 並列ハッシュ検証
- 再開機能用のチェックポイント管理

## データフロー

### ダウンロードプロセス

![Download & Verification Pipeline](../assets/screenshots/diagrams/download-pipeline.png)

### イベントシステム

システムは疎結合のためのイベント駆動アーキテクチャを使用します。イベントはグローバル`EventBus`を通じて発行され、任意のコンポーネントが購読できます。

**実装：** `ccbt/utils/events.py`

イベントシステムには包括的なイベントタイプが含まれます：

`EventType`列挙型はピア・ピース・トレント・トラッカー・DHT・プロトコル・拡張・セキュリティイベントを定義し、`emit_event()`でグローバルバスに発行されます。

::: ccbt.utils.events.EventType
::: ccbt.utils.events.EventBus

## 設定システム

### 階層的設定

設定は、優先順位順に複数のソースから設定を読み込む`ConfigManager`によって管理されます。

**実装：** `ccbt/config/config.py`

`ConfigManager`クラスは設定の読み込み・検証・ホットリロードを処理します。

::: ccbt.config.config.ConfigManager

**設定ソース（順序）：**
1. デフォルト値（Pydanticモデルから）
2. 設定ファイル（現在のディレクトリの`ccbt.toml`、`~/.config/ccbt/ccbt.toml`、または`~/.ccbt.toml`）
3. 環境変数（`CCBT_*`）
4. CLI引数
5. トレントごとのオーバーライド

### ホットリロード

`ConfigManager`は、アプリケーションを再起動せずに設定ファイルのホットリロードをサポートします。設定ファイルが検出されると、ホットリロードが自動的に開始されます。

## 監視と可観測性

### メトリクス収集

メトリクス収集は`init_metrics()`を介して初期化され、Prometheus互換のメトリクスを提供します。

**実装：** `ccbt/monitoring/metrics_collector.py`

メトリクスはセッションマネージャーの`start()`メソッドで初期化され、設定で有効になっている場合は`session.metrics`を介してアクセスできます。

### アラートシステム

アラートシステムは、さまざまなシステム条件に対するルールベースのアラートを提供します。

**実装：** `ccbt/monitoring/alert_manager.py`

### トレーシング

パフォーマンス分析とデバッグ用の分散トレーシングサポート。

**実装：** `ccbt/monitoring/tracing.py`

## セキュリティ機能

### セキュリティマネージャー

`SecurityManager`は、IPフィルタリング、ピア検証、レート制限、異常検出を含む包括的なセキュリティ機能を提供します。

**実装：** `ccbt/security/security_manager.py`

セキュリティマネージャーはセッションマネージャーの`start()`メソッドで初期化され、設定からIPフィルターを読み込むことができます。

### ピア検証

ピア検証は、ブロックされたIPと疑わしい動作パターンをチェックする`PeerValidator`によって処理されます。

**実装：** `ccbt/security/peer_validator.py`

### レート制限

帯域幅管理のための適応的レート制限は、`RateLimiter`と`AdaptiveLimiter`（MLベース）によって提供されます。

**実装：** `ccbt/security/rate_limiter.py`、`ccbt/ml/adaptive_limiter.py`

## 拡張性

### プラグインシステム

プラグインシステムにより、オプションのプラグインと拡張機能を登録および管理できます。

**実装：** `ccbt/plugins/base.py`

プラグインは`PluginManager`に登録でき、さまざまなシステムイベントのフックを提供します。

### プロトコル拡張

BitTorrentプロトコル拡張は、Fast Extension、PEX、DHT、WebSeed、SSL、XET拡張を処理する`ExtensionManager`によって管理されます。

**実装：** `ccbt/extensions/manager.py`

`ExtensionManager`は Protocol / SSL / Fast / PEX / DHT 拡張を初期化します。

::: ccbt.extensions.manager.ExtensionManager

### プロトコルマネージャー

`ProtocolManager`は、サーキットブレーカーサポートとパフォーマンス追跡を備えた複数のプロトコル（BitTorrent、IPFS、WebTorrent、XET、Hybrid）を管理します。

**実装：** `ccbt/protocols/base.py`

`ProtocolManager`はサーキットブレーカーとパフォーマンス追跡で複数プロトコルを管理します。

::: ccbt.protocols.base.ProtocolManager

## パフォーマンス最適化

### 全体でのAsync/Await

すべてのI/O操作は非同期です：
- ネットワーク操作
- ディスクI/O
- ハッシュ検証
- 設定読み込み

### メモリ管理

- 可能な限りゼロコピーメッセージ処理
- 高スループットシナリオ用のリングバッファ
- メモリマッピングファイルI/O
- 効率的なデータ構造

### 接続プール

接続プールは、TCP接続を効率的に再利用し、接続制限を管理するためにピア接続層に実装されています。

**実装：** `ccbt/peer/connection_pool.py`

## テストアーキテクチャ

### テストカテゴリ

- **ユニットテスト**：個別コンポーネントのテスト
- **統合テスト**：コンポーネント間相互作用のテスト
- **パフォーマンステスト**：ベンチマークとプロファイリング
- **カオステスト**：障害注入と回復力テスト

### テストユーティリティ

テストユーティリティとモックは、ユニット、統合、プロパティ、パフォーマンステスト用に`tests/`ディレクトリで利用できます。

## 将来のアーキテクチャの考慮事項

### スケーラビリティ

- 複数のセッションマネージャーによる水平スケーリング
- 分散ピア発見
- インスタンス間の負荷分散

### クラウド統合

- クラウドストレージバックエンド
- サーバーレスデプロイメントオプション
- コンテナオーケストレーション

### 高度な機能

- ピア選択のための機械学習
- ブロックチェーンベースのピア発見
- **IPFS統合**（実装済み）
- WebTorrent互換性

## IPFSプロトコル統合

### アーキテクチャ概要

IPFSプロトコル統合は、IPFSデーモンを介して分散コンテンツアドレッシングとピアツーピアネットワーキング機能を提供します。

**実装：** `ccbt/protocols/ipfs.py`

### 統合ポイント

![IPFS Protocol Integration](../assets/screenshots/diagrams/ipfs-integration.png)

### プロトコルライフサイクル

1. **初期化**：プロトコルが作成され、`ProtocolManager`に登録されます
2. **接続**：`start()`がHTTP APIを介してIPFSデーモンに接続します
3. **検証**：ノードIDが照会され、接続が検証されます
4. **操作**：コンテンツ操作、ピア接続、メッセージング
5. **クリーンアップ**：`stop()`が切断し、リソースをクリーンアップします

### セッションマネージャー統合

IPFSプロトコルは設定で有効な場合、セッションマネージャー起動時に自動登録されます。

::: ccbt.protocols.ipfs.IPFSProtocol

### コンテンツアドレッシング

IPFSは、不変のコンテンツアドレッシングにContent Identifiers（CIDs）を使用します：

- **CIDv0**：Base58エンコード、レガシー形式（例：`Qm...`）
- **CIDv1**：Multibaseエンコード、モダン形式（例：`bafybei...`）
- コンテンツはその暗号化ハッシュによってアドレス指定されます
- 同じコンテンツは常に同じCIDを生成します

### トレントからIPFSへの変換

トレントはIPFSコンテンツに変換できます：

1. トレントメタデータがJSONにシリアライズされます
2. メタデータがIPFSに追加され、CIDが生成されます
3. ピースハッシュがブロックとして参照されます
4. 設定されている場合、コンテンツが自動的にピン留めされます

### ピア通信

- **Pubsub**：トピックベースのメッセージング（`/ccbt/peer/{peer_id}`）
- **Multiaddr**：ピアアドレスの標準形式
- **DHT**：ピア発見用の分散ハッシュテーブル
- **メッセージキュー**：信頼性の高い配信のためのピアごとのキュー

### コンテンツ操作

- **Add**：コンテンツがIPFSに追加され、CIDが返されます
- **Get**：CIDによってコンテンツが取得されます
- **Pin**：コンテンツがピン留めされ、ガベージコレクションを防ぎます
- **Unpin**：コンテンツがピン留め解除され、ガベージコレクションされる可能性があります
- **Stats**：コンテンツ統計（サイズ、ブロック、リンク）

### 設定

IPFS設定はメイン`Config`モデルの一部です。IPFS設定の詳細については、設定ドキュメントを参照してください。

### エラーハンドリング

- 接続失敗：指数バックオフによる自動再試行
- タイムアウト：操作ごとの設定可能なタイムアウト
- デーモン利用不可：優雅な劣化、プロトコルは登録されたまま
- コンテンツが見つからない：`None`を返し、警告をログに記録

### パフォーマンスの考慮事項

- **非同期操作**：すべてのIPFS API呼び出しは`asyncio.to_thread`を使用してブロッキングを回避します
- **キャッシング**：発見結果とコンテンツ統計がTTL付きでキャッシュされます
- **ゲートウェイフォールバック**：デーモンが利用できない場合、パブリックゲートウェイが使用されます
- **接続プール**：IPFSデーモンへのHTTP接続を再利用します

### シーケンス図

```

特定のコンポーネントに関するより詳細な情報については、個別のドキュメントファイルとソースコードを参照してください。

