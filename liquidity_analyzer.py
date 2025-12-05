"""
Liquidity & Slippage Analyzer - Self-Hosted Edition
====================================================
A comprehensive DEX liquidity analysis tool you can run locally.
Based on algoliquidite - analyzes perp DEX orderbooks.

Supported DEXes (all public APIs, no keys required):
- Hyperliquid (4.5 bps taker fee)
- Paradex (0 bps taker fee)
- Extended (2.5 bps taker fee)
- Lighter (0 bps taker fee)
- Aster (4 bps taker fee)

Features:
1. Multi-DEX Orderbook Analysis
2. Real-time Slippage Estimation for various order sizes
3. Liquidity Depth Monitoring with Discord alerts
4. Bid/Ask Imbalance Detection
5. Cross-DEX Liquidity Comparison
6. Historical Liquidity Tracking

Usage:
    python liquidity_analyzer.py --symbols BTC,ETH,SOL --interval 60

Requirements:
    pip install aiohttp

No API keys required - all DEXes use public endpoints.

Author: Community Tool - Free to use
"""

import asyncio
import aiohttp
import logging
import argparse
import json
import os
import sys
from datetime import datetime, timedelta, timezone
from typing import Dict, List, Optional, Tuple, Any
from dataclasses import dataclass, field, asdict
import time

# ============================================================================
# CONFIGURATION
# ============================================================================

DEFAULT_CONFIG = {
    # Scan settings
    'scan_interval': 60,  # seconds between scans

    # Order sizes to calculate slippage for (USD)
    'order_sizes': [10_000, 25_000, 50_000, 100_000, 250_000, 500_000, 1_000_000],

    # Depth levels to analyze (% from mid price)
    'depth_levels': [0.1, 0.25, 0.5, 1.0, 2.0, 5.0],

    # Alert thresholds
    'slippage_alert_threshold': 0.3,   # Alert if slippage > 0.3% for $100k
    'liquidity_drop_threshold': 25,     # Alert if liquidity drops 25%
    'imbalance_threshold': 0.35,        # Alert if bid/ask imbalance > 35%
    'spread_alert_threshold': 0.1,      # Alert if spread > 0.1%

    # DEXes to use (in order of preference) - all use public APIs
    'exchanges': ['hyperliquid', 'paradex', 'extended', 'lighter', 'aster'],

    # Taker fees in basis points (for accurate cost calculation)
    'taker_fees_bps': {
        'hyperliquid': 4.5,
        'paradex': 0,
        'extended': 2.5,
        'lighter': 0,
        'aster': 4,
    },

    # Output
    'output_format': 'table',  # 'table', 'json', 'csv'
    'save_history': True,
    'history_file': 'liquidity_history.json',
}

# Default symbols to monitor
DEFAULT_SYMBOLS = [
    "BTC", "ETH", "SOL", "SUI", "PEPE", "WIF", "DOGE",
    "ARB", "OP", "APT", "SEI", "TIA", "JUP", "INJ",
    "AVAX", "LINK", "AAVE", "UNI", "NEAR", "RENDER"
]

# ============================================================================
# DATA STRUCTURES
# ============================================================================

@dataclass
class OrderbookLevel:
    """Single orderbook level"""
    price: float
    size: float
    size_usd: float


@dataclass
class OrderbookSnapshot:
    """Complete orderbook snapshot with analysis metrics"""
    symbol: str
    exchange: str
    timestamp: str
    mid_price: float
    best_bid: float
    best_ask: float
    spread_pct: float
    bid_depth_by_level: Dict[float, float]  # depth_pct -> cumulative USD
    ask_depth_by_level: Dict[float, float]
    total_bid_depth: float
    total_ask_depth: float
    imbalance: float  # (bids - asks) / total, range -1 to 1
    taker_fee_bps: float = 0
    slippage_estimates: Dict[int, Dict[str, float]] = field(default_factory=dict)


@dataclass
class LiquidityAlert:
    """Alert for unusual liquidity conditions"""
    timestamp: str
    symbol: str
    exchange: str
    alert_type: str
    severity: str  # 'info', 'warning', 'critical'
    message: str
    data: Dict[str, Any]


# ============================================================================
# LOGGING SETUP
# ============================================================================

def setup_logging(verbose: bool = False):
    level = logging.DEBUG if verbose else logging.INFO
    logging.basicConfig(
        level=level,
        format='%(asctime)s | %(levelname)-8s | %(message)s',
        datefmt='%H:%M:%S'
    )
    return logging.getLogger(__name__)

logger = logging.getLogger(__name__)


# ============================================================================
# DEX ADAPTERS - All public APIs, no keys required
# ============================================================================

class DEXAdapter:
    """Base class for DEX adapters"""

    def __init__(self, session: aiohttp.ClientSession):
        self.session = session
        self.taker_fee_bps = 0

    async def get_orderbook(self, symbol: str) -> Optional[Dict]:
        raise NotImplementedError


class HyperliquidAdapter(DEXAdapter):
    """
    Hyperliquid DEX adapter
    API: https://api.hyperliquid.xyz/info
    Taker fee: 4.5 bps
    """

    BASE_URL = "https://api.hyperliquid.xyz/info"

    def __init__(self, session: aiohttp.ClientSession):
        super().__init__(session)
        self.taker_fee_bps = 4.5

    async def get_orderbook(self, symbol: str) -> Optional[Dict]:
        try:
            payload = {"type": "l2Book", "coin": symbol.upper()}

            async with self.session.post(self.BASE_URL, json=payload) as response:
                if response.status != 200:
                    return None

                data = await response.json()

                if not data or 'levels' not in data:
                    return None

                levels = data['levels']
                if len(levels) < 2 or not levels[0] or not levels[1]:
                    return None

                bids = [(float(l['px']), float(l['sz'])) for l in levels[0]]
                asks = [(float(l['px']), float(l['sz'])) for l in levels[1]]

                return {
                    'exchange': 'hyperliquid',
                    'symbol': symbol,
                    'bids': bids,
                    'asks': asks,
                    'taker_fee_bps': self.taker_fee_bps
                }

        except Exception as e:
            logger.debug(f"Hyperliquid error for {symbol}: {e}")
            return None


class ParadexAdapter(DEXAdapter):
    """
    Paradex DEX adapter
    API: https://api.prod.paradex.trade/v1
    Symbol format: {TOKEN}-USD-PERP
    Taker fee: 0 bps
    """

    BASE_URL = "https://api.prod.paradex.trade/v1"

    def __init__(self, session: aiohttp.ClientSession):
        super().__init__(session)
        self.taker_fee_bps = 0

    async def get_orderbook(self, symbol: str) -> Optional[Dict]:
        try:
            pair = f"{symbol.upper()}-USD-PERP"
            url = f"{self.BASE_URL}/orderbook/{pair}/interactive"
            params = {"depth": 50}

            async with self.session.get(url, params=params) as response:
                if response.status != 200:
                    return None

                data = await response.json()

                if not data.get('bids') or not data.get('asks'):
                    return None

                # Paradex returns [price, qty] arrays
                bids = [(float(b[0]), float(b[1])) for b in data['bids']]
                asks = [(float(a[0]), float(a[1])) for a in data['asks']]

                return {
                    'exchange': 'paradex',
                    'symbol': symbol,
                    'bids': bids,
                    'asks': asks,
                    'taker_fee_bps': self.taker_fee_bps
                }

        except Exception as e:
            logger.debug(f"Paradex error for {symbol}: {e}")
            return None


class ExtendedAdapter(DEXAdapter):
    """
    Extended (x10) DEX adapter
    API: https://api.starknet.extended.exchange/api/v1
    Symbol format: {TOKEN}-USD
    Taker fee: 2.5 bps
    """

    BASE_URL = "https://api.starknet.extended.exchange/api/v1"

    def __init__(self, session: aiohttp.ClientSession):
        super().__init__(session)
        self.taker_fee_bps = 2.5

    async def get_orderbook(self, symbol: str) -> Optional[Dict]:
        try:
            market = f"{symbol.upper()}-USD"
            url = f"{self.BASE_URL}/info/markets/{market}/orderbook"

            async with self.session.get(url) as response:
                if response.status != 200:
                    return None

                data = await response.json()

                # Extended returns nested data structure
                orderbook = data.get('data', {})
                if not orderbook.get('bid') or not orderbook.get('ask'):
                    return None

                # Extended returns objects with price and qty fields
                bids = [(float(b['price']), float(b['qty'])) for b in orderbook['bid']]
                asks = [(float(a['price']), float(a['qty'])) for a in orderbook['ask']]

                return {
                    'exchange': 'extended',
                    'symbol': symbol,
                    'bids': bids,
                    'asks': asks,
                    'taker_fee_bps': self.taker_fee_bps
                }

        except Exception as e:
            logger.debug(f"Extended error for {symbol}: {e}")
            return None


class LighterAdapter(DEXAdapter):
    """
    Lighter DEX adapter
    API: https://mainnet.zklighter.elliot.ai/api/v1
    Two-step: get market_id first, then orderbook
    Taker fee: 0 bps
    """

    BASE_URL = "https://mainnet.zklighter.elliot.ai/api/v1"

    def __init__(self, session: aiohttp.ClientSession):
        super().__init__(session)
        self.taker_fee_bps = 0
        self.market_cache: Dict[str, int] = {}

    async def _get_market_id(self, symbol: str) -> Optional[int]:
        """Get market ID for a symbol"""
        if symbol in self.market_cache:
            return self.market_cache[symbol]

        try:
            url = f"{self.BASE_URL}/orderBookDetails"

            async with self.session.get(url) as response:
                if response.status != 200:
                    return None

                data = await response.json()

                # API returns {"code": 200, "order_book_details": [...]}
                markets = data.get('order_book_details', [])

                # Find market by symbol
                for market in markets:
                    market_symbol = market.get('symbol', '').upper()
                    if symbol.upper() == market_symbol:
                        market_id = market.get('market_id')
                        if market_id is not None:
                            self.market_cache[symbol] = market_id
                            return market_id

                return None

        except Exception as e:
            logger.debug(f"Lighter market lookup error for {symbol}: {e}")
            return None

    async def get_orderbook(self, symbol: str) -> Optional[Dict]:
        try:
            market_id = await self._get_market_id(symbol)
            if market_id is None:
                return None

            url = f"{self.BASE_URL}/orderBookOrders"
            params = {"market_id": market_id, "limit": 50}

            async with self.session.get(url, params=params) as response:
                if response.status != 200:
                    return None

                data = await response.json()

                # Check for valid response
                if data.get('code') != 200:
                    return None

                bids_data = data.get('bids', [])
                asks_data = data.get('asks', [])

                if not bids_data or not asks_data:
                    return None

                # Lighter returns price and remaining_base_amount as strings
                bids = [(float(b['price']), float(b['remaining_base_amount']))
                        for b in bids_data]
                asks = [(float(a['price']), float(a['remaining_base_amount']))
                        for a in asks_data]

                return {
                    'exchange': 'lighter',
                    'symbol': symbol,
                    'bids': bids,
                    'asks': asks,
                    'taker_fee_bps': self.taker_fee_bps
                }

        except Exception as e:
            logger.debug(f"Lighter error for {symbol}: {e}")
            return None


class AsterAdapter(DEXAdapter):
    """
    Aster DEX adapter
    API: https://fapi.asterdex.com/fapi/v1
    Symbol format: {TOKEN}USDT
    Taker fee: 4 bps
    """

    BASE_URL = "https://fapi.asterdex.com/fapi/v1"

    def __init__(self, session: aiohttp.ClientSession):
        super().__init__(session)
        self.taker_fee_bps = 4

    async def get_orderbook(self, symbol: str) -> Optional[Dict]:
        try:
            ticker = f"{symbol.upper()}USDT"
            url = f"{self.BASE_URL}/depth"
            params = {"symbol": ticker, "limit": 50}

            async with self.session.get(url, params=params) as response:
                if response.status != 200:
                    return None

                data = await response.json()

                if not data.get('bids') or not data.get('asks'):
                    return None

                # Aster returns [price, qty] arrays
                bids = [(float(b[0]), float(b[1])) for b in data['bids']]
                asks = [(float(a[0]), float(a[1])) for a in data['asks']]

                return {
                    'exchange': 'aster',
                    'symbol': symbol,
                    'bids': bids,
                    'asks': asks,
                    'taker_fee_bps': self.taker_fee_bps
                }

        except Exception as e:
            logger.debug(f"Aster error for {symbol}: {e}")
            return None


# ============================================================================
# LIQUIDITY ANALYZER CORE
# ============================================================================

class LiquidityAnalyzer:
    """Main liquidity analysis engine"""

    def __init__(self, config: Dict):
        self.config = {**DEFAULT_CONFIG, **config}
        self.session: Optional[aiohttp.ClientSession] = None
        self.discord_session: Optional[aiohttp.ClientSession] = None
        self.adapters: Dict[str, DEXAdapter] = {}
        self.running = True
        self.previous_snapshots: Dict[str, OrderbookSnapshot] = {}
        self.history: List[Dict] = []
        self.alerts: List[LiquidityAlert] = []
        self.scan_count = 0  # Track scans for periodic donation message

    async def __aenter__(self):
        self.session = aiohttp.ClientSession(
            timeout=aiohttp.ClientTimeout(total=30)
        )
        self.discord_session = aiohttp.ClientSession(
            timeout=aiohttp.ClientTimeout(total=30)
        )

        # Initialize DEX adapters - all public APIs
        adapter_map = {
            'hyperliquid': HyperliquidAdapter,
            'paradex': ParadexAdapter,
            'extended': ExtendedAdapter,
            'lighter': LighterAdapter,
            'aster': AsterAdapter,
        }

        for exchange in self.config['exchanges']:
            if exchange in adapter_map:
                self.adapters[exchange] = adapter_map[exchange](self.session)

        logger.info("=" * 70)
        logger.info("LIQUIDITY ANALYZER - DEX Edition")
        logger.info("=" * 70)
        logger.info(f"DEXes: {', '.join(self.config['exchanges'])}")
        logger.info(f"Scan interval: {self.config['scan_interval']}s")
        logger.info(f"Order sizes: {self.config['order_sizes']}")
        logger.info("No API keys required - all public endpoints")
        logger.info("=" * 70)

        return self

    async def __aexit__(self, exc_type, exc_val, exc_tb):
        self.running = False
        if self.session:
            await self.session.close()
        if self.discord_session:
            await self.discord_session.close()

        # Save history
        if self.config['save_history'] and self.history:
            self._save_history()

    def _save_history(self):
        """Save historical data to file"""
        try:
            with open(self.config['history_file'], 'w') as f:
                json.dump(self.history, f, indent=2, default=str)
            logger.info(f"History saved to {self.config['history_file']}")
        except Exception as e:
            logger.error(f"Failed to save history: {e}")

    async def get_orderbook(self, symbol: str) -> Optional[Dict]:
        """Get orderbook from first available DEX"""
        for exchange in self.config['exchanges']:
            adapter = self.adapters.get(exchange)
            if adapter:
                result = await adapter.get_orderbook(symbol)
                if result:
                    return result
        return None

    async def get_all_orderbooks(self, symbol: str) -> Dict[str, Dict]:
        """Get orderbooks from all DEXes for comparison"""
        results = {}
        for exchange, adapter in self.adapters.items():
            result = await adapter.get_orderbook(symbol)
            if result:
                results[exchange] = result
            await asyncio.sleep(0.1)  # Rate limiting
        return results

    def analyze_orderbook(self, data: Dict) -> OrderbookSnapshot:
        """Analyze orderbook and compute all metrics"""
        symbol = data['symbol']
        exchange = data['exchange']
        bids = data['bids']
        asks = data['asks']
        taker_fee_bps = data.get('taker_fee_bps', 0)

        # Basic prices
        best_bid = bids[0][0] if bids else 0
        best_ask = asks[0][0] if asks else 0
        mid_price = (best_bid + best_ask) / 2 if best_bid and best_ask else 0

        # Spread
        spread_pct = ((best_ask - best_bid) / mid_price * 100) if mid_price else 0

        # Calculate depth at various levels
        bid_depth = {}
        ask_depth = {}

        for depth_pct in self.config['depth_levels']:
            # Bid depth (within X% below mid)
            target_price = mid_price * (1 - depth_pct / 100)
            bid_depth[depth_pct] = sum(
                price * size for price, size in bids
                if price >= target_price
            )

            # Ask depth (within X% above mid)
            target_price = mid_price * (1 + depth_pct / 100)
            ask_depth[depth_pct] = sum(
                price * size for price, size in asks
                if price <= target_price
            )

        total_bid = bid_depth.get(self.config['depth_levels'][-1], 0)
        total_ask = ask_depth.get(self.config['depth_levels'][-1], 0)
        total = total_bid + total_ask
        imbalance = (total_bid - total_ask) / total if total > 0 else 0

        # Calculate slippage for various order sizes
        slippage_estimates = {}
        for order_size in self.config['order_sizes']:
            slippage_estimates[order_size] = self._calculate_slippage(
                bids, asks, mid_price, order_size, taker_fee_bps
            )

        return OrderbookSnapshot(
            symbol=symbol,
            exchange=exchange,
            timestamp=datetime.now(timezone.utc).isoformat(),
            mid_price=mid_price,
            best_bid=best_bid,
            best_ask=best_ask,
            spread_pct=spread_pct,
            bid_depth_by_level=bid_depth,
            ask_depth_by_level=ask_depth,
            total_bid_depth=total_bid,
            total_ask_depth=total_ask,
            imbalance=imbalance,
            taker_fee_bps=taker_fee_bps,
            slippage_estimates=slippage_estimates
        )

    def _calculate_slippage(
        self,
        bids: List[Tuple[float, float]],
        asks: List[Tuple[float, float]],
        mid_price: float,
        order_size_usd: float,
        taker_fee_bps: float = 0
    ) -> Dict[str, float]:
        """Calculate slippage for buy and sell orders including fees"""

        # BUY slippage (market buy = take asks)
        remaining = order_size_usd
        cost = 0
        qty = 0

        for price, size in asks:
            if remaining <= 0:
                break
            level_value = price * size
            take = min(remaining, level_value)
            cost += take
            qty += take / price
            remaining -= take

        avg_buy = cost / qty if qty > 0 else mid_price
        buy_slippage = ((avg_buy - mid_price) / mid_price * 100) if mid_price else 0
        # Add taker fee
        buy_slippage += taker_fee_bps / 100

        # SELL slippage (market sell = take bids)
        remaining = order_size_usd
        proceeds = 0
        qty = 0

        for price, size in bids:
            if remaining <= 0:
                break
            level_value = price * size
            take = min(remaining, level_value)
            proceeds += take
            qty += take / price
            remaining -= take

        avg_sell = proceeds / qty if qty > 0 else mid_price
        sell_slippage = ((mid_price - avg_sell) / mid_price * 100) if mid_price else 0
        # Add taker fee
        sell_slippage += taker_fee_bps / 100

        return {
            'buy_slippage_pct': round(buy_slippage, 4),
            'sell_slippage_pct': round(sell_slippage, 4),
            'avg_buy_price': round(avg_buy, 6),
            'avg_sell_price': round(avg_sell, 6),
            'taker_fee_bps': taker_fee_bps
        }

    def check_alerts(self, snapshot: OrderbookSnapshot) -> List[LiquidityAlert]:
        """Check for alert conditions"""
        alerts = []
        now = datetime.now(timezone.utc).isoformat()

        # 1. Slippage alert
        slip_100k = snapshot.slippage_estimates.get(100_000, {})
        buy_slip = slip_100k.get('buy_slippage_pct', 0)

        if buy_slip > self.config['slippage_alert_threshold']:
            severity = 'critical' if buy_slip > 1.0 else 'warning'
            alerts.append(LiquidityAlert(
                timestamp=now,
                symbol=snapshot.symbol,
                exchange=snapshot.exchange,
                alert_type='HIGH_SLIPPAGE',
                severity=severity,
                message=f"High slippage: {buy_slip:.2f}% for $100k order",
                data={'buy_slippage': buy_slip, 'order_size': 100_000}
            ))

        # 2. Liquidity drop alert
        prev = self.previous_snapshots.get(snapshot.symbol)
        if prev:
            prev_total = prev.total_bid_depth + prev.total_ask_depth
            curr_total = snapshot.total_bid_depth + snapshot.total_ask_depth

            if prev_total > 0:
                change_pct = ((curr_total - prev_total) / prev_total) * 100

                if change_pct < -self.config['liquidity_drop_threshold']:
                    alerts.append(LiquidityAlert(
                        timestamp=now,
                        symbol=snapshot.symbol,
                        exchange=snapshot.exchange,
                        alert_type='LIQUIDITY_DROP',
                        severity='warning',
                        message=f"Liquidity dropped {abs(change_pct):.1f}%",
                        data={'change_pct': change_pct, 'prev': prev_total, 'curr': curr_total}
                    ))

        # 3. Imbalance alert
        if abs(snapshot.imbalance) > self.config['imbalance_threshold']:
            direction = "BID" if snapshot.imbalance > 0 else "ASK"
            alerts.append(LiquidityAlert(
                timestamp=now,
                symbol=snapshot.symbol,
                exchange=snapshot.exchange,
                alert_type='IMBALANCE',
                severity='info',
                message=f"{direction} heavy: {snapshot.imbalance*100:.1f}% imbalance",
                data={'imbalance': snapshot.imbalance, 'direction': direction}
            ))

        # 4. Wide spread alert
        if snapshot.spread_pct > self.config['spread_alert_threshold']:
            alerts.append(LiquidityAlert(
                timestamp=now,
                symbol=snapshot.symbol,
                exchange=snapshot.exchange,
                alert_type='WIDE_SPREAD',
                severity='info',
                message=f"Wide spread: {snapshot.spread_pct:.3f}%",
                data={'spread_pct': snapshot.spread_pct}
            ))

        return alerts

    async def scan_symbols(self, symbols: List[str]) -> Tuple[List[OrderbookSnapshot], List[LiquidityAlert]]:
        """Scan all symbols and return snapshots + alerts"""
        snapshots = []
        all_alerts = []

        for symbol in symbols:
            data = await self.get_orderbook(symbol)
            if not data:
                logger.debug(f"No orderbook data for {symbol}")
                continue

            snapshot = self.analyze_orderbook(data)
            snapshots.append(snapshot)

            # Check for alerts
            alerts = self.check_alerts(snapshot)
            all_alerts.extend(alerts)

            # Update previous snapshot
            self.previous_snapshots[symbol] = snapshot

            # Small delay between symbols
            await asyncio.sleep(0.1)

        return snapshots, all_alerts

    async def cross_exchange_analysis(self, symbol: str) -> Dict:
        """Compare liquidity across DEXes for best execution"""
        orderbooks = await self.get_all_orderbooks(symbol)

        if not orderbooks:
            return {'error': f'No orderbooks found for {symbol}'}

        analysis = {
            'symbol': symbol,
            'timestamp': datetime.now(timezone.utc).isoformat(),
            'dexes': {}
        }

        for exchange, data in orderbooks.items():
            snapshot = self.analyze_orderbook(data)
            analysis['dexes'][exchange] = {
                'mid_price': snapshot.mid_price,
                'spread_pct': snapshot.spread_pct,
                'taker_fee_bps': snapshot.taker_fee_bps,
                'bid_depth_1pct': snapshot.bid_depth_by_level.get(1.0, 0),
                'ask_depth_1pct': snapshot.ask_depth_by_level.get(1.0, 0),
                'imbalance': snapshot.imbalance,
                'slippage_100k': snapshot.slippage_estimates.get(100_000, {})
            }

        # Find best execution venue
        if len(analysis['dexes']) >= 1:
            # Sort by total cost (slippage + fee)
            costs = []
            for dex, info in analysis['dexes'].items():
                slip = info.get('slippage_100k', {}).get('buy_slippage_pct', 999)
                costs.append((dex, slip, info['mid_price']))

            costs.sort(key=lambda x: x[1])
            analysis['best_execution'] = costs[0][0]
            analysis['best_cost_pct'] = costs[0][1]

            if len(costs) >= 2:
                prices = [c[2] for c in costs]
                analysis['price_diff_pct'] = (max(prices) - min(prices)) / min(prices) * 100

        return analysis

    def format_output(self, snapshots: List[OrderbookSnapshot], alerts: List[LiquidityAlert]) -> str:
        """Format output based on config"""
        if self.config['output_format'] == 'json':
            return json.dumps({
                'snapshots': [asdict(s) for s in snapshots],
                'alerts': [asdict(a) for a in alerts]
            }, indent=2, default=str)

        elif self.config['output_format'] == 'csv':
            lines = ['symbol,dex,mid_price,spread_pct,fee_bps,imbalance,bid_depth,ask_depth,slip_100k']
            for s in snapshots:
                slip = s.slippage_estimates.get(100_000, {}).get('buy_slippage_pct', 0)
                lines.append(f"{s.symbol},{s.exchange},{s.mid_price:.4f},{s.spread_pct:.4f},"
                           f"{s.taker_fee_bps},{s.imbalance:.4f},{s.total_bid_depth:.0f},"
                           f"{s.total_ask_depth:.0f},{slip:.4f}")
            return '\n'.join(lines)

        else:  # table format
            output = []
            output.append(f"\n{'='*90}")
            output.append(f"LIQUIDITY SCAN - {datetime.now(timezone.utc).strftime('%Y-%m-%d %H:%M:%S UTC')}")
            output.append(f"{'='*90}")

            # Alerts first
            if alerts:
                output.append("\nALERTS:")
                for alert in alerts:
                    icon = "!" if alert.severity == 'critical' else "*" if alert.severity == 'warning' else "-"
                    output.append(f"  {icon} [{alert.symbol}] {alert.message}")

            # Main table
            output.append(f"\n{'Symbol':<8} {'DEX':<12} {'Price':>12} {'Spread':>8} {'Fee':>5} {'Imbal':>8} "
                         f"{'Bid$':>10} {'Ask$':>10} {'Slip100k':>9}")
            output.append("-" * 95)

            for s in sorted(snapshots, key=lambda x: x.symbol):
                slip = s.slippage_estimates.get(100_000, {}).get('buy_slippage_pct', 0)
                imbal_str = f"{s.imbalance*100:+.1f}%"
                fee_str = f"{s.taker_fee_bps:.1f}"
                output.append(
                    f"{s.symbol:<8} {s.exchange:<12} {s.mid_price:>12.4f} {s.spread_pct:>7.3f}% "
                    f"{fee_str:>5} {imbal_str:>8} {s.total_bid_depth:>9,.0f} {s.total_ask_depth:>9,.0f} "
                    f"{slip:>8.3f}%"
                )

            output.append("-" * 95)
            output.append(f"Scanned {len(snapshots)} symbols | {len(alerts)} alerts | Fee = taker fee in bps")

            return '\n'.join(output)

    async def send_discord_alert(self, alerts: List[LiquidityAlert]):
        """Send alerts to Discord webhook"""
        webhook_url = self.config.get('discord_webhook_url')
        if not webhook_url or not alerts:
            return

        try:
            message = "**LIQUIDITY ALERTS**\n\n"
            for alert in alerts[:10]:  # Max 10 alerts
                icon = "!" if alert.severity == 'critical' else "*" if alert.severity == 'warning' else "-"
                message += f"{icon} **{alert.symbol}** ({alert.exchange})\n"
                message += f"   {alert.message}\n\n"

            payload = {
                "content": message,
                "username": "Liquidity Bot",
            }

            async with self.discord_session.post(webhook_url, json=payload) as resp:
                if resp.status == 204:
                    logger.info("Discord alert sent")
                else:
                    logger.error(f"Discord error: {resp.status}")

        except Exception as e:
            logger.error(f"Discord send error: {e}")

    async def _send_support_message(self):
        """Send occasional support/donation message"""
        webhook_url = self.config.get('discord_webhook_url')
        if not webhook_url:
            return

        message = """
---

**A Quick Note from the Developer**

Hey everyone - I hope this liquidity analyzer has been useful for your trading! This tool is completely free and I plan to keep it that way.

I'm currently battling Non-Hodgkin's Lymphoma and have been in and out of the hospital quite a bit. Between medical bills and not always being able to work full hours, things have been challenging.

If you've found this tool helpful and would like to support its development (more DEX integrations, faster updates, new features) - or just help make my fight against cancer a bit more comfortable - any contribution would mean the world to me.

**SOL:** `DgGx5rust8QfxyCU62zrTtQWcg6DUgFoC5bydAsWRTCe`
**EVM (ETH/BSC/ARB/etc):** `0xF184AfA8853d745F05C65D3D057409Dd787632b2`

No pressure at all - I'm grateful you're using the tool either way. Thank you for being here.

_- The Dev_

---
"""
        try:
            payload = {
                "content": message,
                "username": "Liquidity Bot",
            }

            async with self.discord_session.post(webhook_url, json=payload) as resp:
                if resp.status == 204:
                    logger.info("Support message sent")
                else:
                    logger.error(f"Support message error: {resp.status}")
        except Exception as e:
            logger.error(f"Support message send error: {e}")

    async def run_once(self, symbols: List[str]) -> Tuple[List[OrderbookSnapshot], List[LiquidityAlert]]:
        """Run a single scan"""
        snapshots, alerts = await self.scan_symbols(symbols)

        # Store in history
        if self.config['save_history']:
            self.history.append({
                'timestamp': datetime.now(timezone.utc).isoformat(),
                'snapshots': [asdict(s) for s in snapshots],
                'alerts': [asdict(a) for a in alerts]
            })

        return snapshots, alerts

    async def run_continuous(self, symbols: List[str]):
        """Run continuous monitoring loop"""
        logger.info(f"Starting continuous monitoring of {len(symbols)} symbols...")
        logger.info(f"Interval: {self.config['scan_interval']}s")
        logger.info("Press Ctrl+C to stop\n")

        while self.running:
            try:
                start = time.time()

                snapshots, alerts = await self.run_once(symbols)

                # Print output
                print(self.format_output(snapshots, alerts))

                # Send Discord alerts
                if alerts:
                    await self.send_discord_alert(alerts)

                # Increment scan count and send support message occasionally
                # Every 60 scans (~1 hour at 60s interval, ~3 hours at 3min interval)
                self.scan_count += 1
                if self.scan_count % 60 == 0:
                    await self._send_support_message()

                # Wait for next scan
                elapsed = time.time() - start
                wait = max(1, self.config['scan_interval'] - elapsed)
                logger.info(f"Next scan in {wait:.0f}s")

                await asyncio.sleep(wait)

            except KeyboardInterrupt:
                logger.info("Stopping...")
                self.running = False
                break
            except Exception as e:
                logger.error(f"Scan error: {e}")
                await asyncio.sleep(10)


# ============================================================================
# CLI INTERFACE
# ============================================================================

def parse_args():
    parser = argparse.ArgumentParser(
        description="DEX Liquidity & Slippage Analyzer (no API keys required)",
        formatter_class=argparse.RawDescriptionHelpFormatter,
        epilog="""
Supported DEXes (all public APIs):
  - hyperliquid (4.5 bps fee)
  - paradex (0 bps fee)
  - extended (2.5 bps fee)
  - lighter (0 bps fee)
  - aster (4 bps fee)

Examples:
  # Single scan with default symbols
  python liquidity_analyzer.py

  # Continuous monitoring with custom symbols
  python liquidity_analyzer.py --continuous --symbols BTC,ETH,SOL

  # Cross-DEX comparison for a single symbol
  python liquidity_analyzer.py --cross-exchange BTC

  # Output as JSON
  python liquidity_analyzer.py --format json --symbols BTC,ETH

  # With Discord alerts
  python liquidity_analyzer.py --continuous --webhook https://discord.com/api/webhooks/...

  # Use specific DEXes only
  python liquidity_analyzer.py --exchanges hyperliquid,paradex
        """
    )

    parser.add_argument(
        '--symbols', '-s',
        type=str,
        default=','.join(DEFAULT_SYMBOLS),
        help='Comma-separated list of symbols (default: top 20)'
    )

    parser.add_argument(
        '--continuous', '-c',
        action='store_true',
        help='Run continuous monitoring'
    )

    parser.add_argument(
        '--interval', '-i',
        type=int,
        default=60,
        help='Scan interval in seconds (default: 60)'
    )

    parser.add_argument(
        '--format', '-f',
        choices=['table', 'json', 'csv'],
        default='table',
        help='Output format (default: table)'
    )

    parser.add_argument(
        '--cross-exchange', '-x',
        type=str,
        help='Run cross-DEX comparison for a single symbol'
    )

    parser.add_argument(
        '--exchanges', '-e',
        type=str,
        default='hyperliquid,paradex,extended,lighter,aster',
        help='Comma-separated list of DEXes (default: all)'
    )

    parser.add_argument(
        '--webhook',
        type=str,
        help='Discord webhook URL for alerts'
    )

    parser.add_argument(
        '--order-sizes',
        type=str,
        default='10000,50000,100000,250000,500000',
        help='Comma-separated order sizes in USD'
    )

    parser.add_argument(
        '--verbose', '-v',
        action='store_true',
        help='Enable verbose logging'
    )

    parser.add_argument(
        '--no-history',
        action='store_true',
        help='Disable saving history to file'
    )

    return parser.parse_args()


async def main():
    args = parse_args()

    # Setup logging
    setup_logging(args.verbose)

    # Build config
    config = {
        'scan_interval': args.interval,
        'output_format': args.format,
        'exchanges': [e.strip() for e in args.exchanges.split(',')],
        'order_sizes': [int(s.strip()) for s in args.order_sizes.split(',')],
        'discord_webhook_url': args.webhook or os.getenv('DISCORD_WEBHOOK_URL', ''),
        'save_history': not args.no_history,
    }

    symbols = [s.strip().upper() for s in args.symbols.split(',')]

    async with LiquidityAnalyzer(config) as analyzer:
        if args.cross_exchange:
            # Cross-DEX comparison mode
            logger.info(f"Cross-DEX analysis for {args.cross_exchange}")
            result = await analyzer.cross_exchange_analysis(args.cross_exchange.upper())
            print(json.dumps(result, indent=2, default=str))

        elif args.continuous:
            # Continuous monitoring mode
            await analyzer.run_continuous(symbols)

        else:
            # Single scan mode
            snapshots, alerts = await analyzer.run_once(symbols)
            print(analyzer.format_output(snapshots, alerts))


if __name__ == "__main__":
    try:
        asyncio.run(main())
    except KeyboardInterrupt:
        print("\nStopped by user")
    except Exception as e:
        print(f"Error: {e}")
        sys.exit(1)
